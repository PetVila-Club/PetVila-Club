"""Exclusão de produto e SKU pelo painel.

Item sem histórico (nunca vendido, nunca entrou em box, expedição, avaliação ou assinatura) é apagado de verdade,
junto com o saldo, lotes e movimentos de estoque dele. Item com histórico não pode sumir (LOJ-01: pedidos e kits
antigos apontam para ele), então é arquivado: fica inativo, sai da loja e do box, e o histórico continua de pé.
"""

from __future__ import annotations

from django.db import transaction
from django.db.models.deletion import ProtectedError, RestrictedError

from apps.catalog.models import SKU, Product
from apps.core.services import audit
from apps.inventory.models import Lot, StockLevel, StockMovement

STOCK_MODELS = (StockLevel, Lot, StockMovement)
FRIENDLY = {"orders.orderline": "pedidos", "curation.kitline": "boxes montados", "reviews.review": "avaliações",
            "subscriptions.subscription": "assinaturas de ração", "logistics.shipmentline": "envios"}


def sku_history(sku: SKU) -> list[str]:
    """Onde o SKU já foi usado (fora do próprio estoque). Lista vazia = pode apagar."""
    found = []
    for rel in SKU._meta.related_objects:
        if rel.related_model in STOCK_MODELS or rel.many_to_many:
            continue
        if rel.related_model.objects.filter(**{rel.field.name: sku}).exists():
            meta = rel.related_model._meta
            found.append(FRIENDLY.get(meta.label_lower, str(meta.verbose_name_plural)))
    level = StockLevel.objects.filter(sku=sku).first()
    if level and level.reserved:
        found.append("reservas de estoque")
    return found


def _hard_delete_sku(sku: SKU) -> None:
    StockMovement.objects.filter(sku=sku).delete()
    Lot.objects.filter(sku=sku).delete()
    StockLevel.objects.filter(sku=sku).delete()
    for rel in SKU._meta.related_objects:
        if rel.many_to_many:
            getattr(sku, rel.get_accessor_name()).clear()
    sku.contains.clear()
    sku.delete()


def _archive_sku(sku: SKU) -> None:
    sku.is_active = False
    sku.sellable_in_store = False
    sku.save(update_fields=["is_active", "sellable_in_store"])
    for rel in SKU._meta.related_objects:
        if rel.many_to_many:  # sai dos SKUs elegíveis dos modelos de box
            getattr(sku, rel.get_accessor_name()).clear()


def remove_sku(sku: SKU, actor) -> dict:
    history = sku_history(sku)
    if not history:
        try:
            with transaction.atomic():
                code = sku.code
                audit(actor, "sku_deleted", sku)
                _hard_delete_sku(sku)
            return {"result": "deleted", "message": f"SKU {code} excluído."}
        except (ProtectedError, RestrictedError):
            history = ["outros registros"]
    _archive_sku(sku)
    audit(actor, "sku_archived", sku, changes={"history": history})
    return {"result": "archived",
            "message": f"SKU {sku.code} tem histórico ({', '.join(history)}), então foi arquivado: "
                       "saiu da loja e do box, e os pedidos antigos continuam intactos."}


def remove_product(product: Product, actor) -> dict:
    skus = list(product.skus.select_related("stock"))
    history = sorted({h for s in skus for h in sku_history(s)})
    if not history:
        try:
            with transaction.atomic():
                name = product.name
                audit(actor, "product_deleted", product)
                for s in skus:
                    _hard_delete_sku(s)
                product.delete()
            return {"result": "deleted", "message": f"{name} excluído."}
        except (ProtectedError, RestrictedError):
            history = ["outros registros"]
    for s in skus:
        _archive_sku(s)
    product.is_active = False
    product.save(update_fields=["is_active", "updated_at"])
    audit(actor, "product_archived", product, changes={"history": history})
    return {"result": "archived",
            "message": f"{product.name} tem histórico ({', '.join(history)}), então foi arquivado: saiu da loja "
                       "e do box e fica na aba Arquivados. Os pedidos antigos continuam intactos."}
