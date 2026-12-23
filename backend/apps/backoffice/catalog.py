"""Exclusão de produto e SKU pelo painel.

Item sem histórico (nunca vendido, nunca entrou em box, expedição, avaliação ou assinatura) é apagado de verdade,
junto com o saldo, lotes e movimentos de estoque dele. Item com histórico não pode sumir (LOJ-01: pedidos e kits
antigos apontam para ele), então é arquivado: fica inativo, sai da loja e do box, e o histórico continua de pé.
"""

from __future__ import annotations

from django.db import transaction
from django.db.models.deletion import ProtectedError, RestrictedError

from apps.catalog.models import MAX_PRODUCT_IMAGES, SKU, Product, ProductImage
from apps.core.exceptions import DomainError
from apps.core.services import audit
from apps.inventory.models import Lot, StockLevel, StockMovement

STOCK_MODELS = (StockLevel, Lot, StockMovement)
FRIENDLY = {"orders.orderline": "pedidos", "curation.kitline": "boxes montados", "reviews.review": "avaliações",
            "subscriptions.subscription": "assinaturas de ração", "logistics.shipmentline": "envios"}


def sku_history(sku: SKU, ignore: tuple[str, ...] = ()) -> list[str]:
    """Onde o SKU já foi usado (fora do próprio estoque). Lista vazia = pode apagar.

    ignore: rótulos de modelos (ex.: "purchasing.supplierproductlink") que são só configuração do SKU e somem junto
    com ele (CASCADE), então não contam como histórico.
    """
    found = []
    for rel in SKU._meta.related_objects:
        if rel.related_model in STOCK_MODELS or rel.many_to_many or rel.related_model._meta.label_lower in ignore:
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
        # Sai dos SKUs elegíveis do box. Nos modelos de box continua, e o modelo avisa "produto inativo".
        if rel.many_to_many and rel.get_accessor_name() != "box_templates":
            getattr(sku, rel.get_accessor_name()).clear()


def remove_sku(sku: SKU, actor, ignore: tuple[str, ...] = ()) -> dict:
    history = sku_history(sku, ignore)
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


def remove_product(product: Product, actor, ignore: tuple[str, ...] = ()) -> dict:
    skus = list(product.skus.select_related("stock"))
    history = sorted({h for s in skus for h in sku_history(s, ignore)})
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


# ---------------------------------------------------------------- fotos


def _renumber(product: Product) -> None:
    for i, img in enumerate(product.images.order_by("position", "id")):
        if img.position != i:
            img.position = i
            img.save(update_fields=["position"])


@transaction.atomic
def add_product_images(product: Product, files, actor) -> None:
    from django.core.exceptions import ValidationError
    from django.forms import ImageField as ImageFormField

    current = product.images.count()
    if current + len(files) > MAX_PRODUCT_IMAGES:
        free = MAX_PRODUCT_IMAGES - current
        raise DomainError(f"Cada produto aceita até {MAX_PRODUCT_IMAGES} fotos. "
                          + (f"Dá para adicionar mais {free}." if free > 0 else "Remova uma antes de enviar outra."))
    checker = ImageFormField()
    for f in files:
        try:
            checker.clean(f)  # garante que é imagem de verdade (Pillow)
        except ValidationError:
            raise DomainError(f"{getattr(f, 'name', 'Arquivo')} não é uma imagem válida (use JPG, PNG ou WebP).")
        f.seek(0)
    for i, f in enumerate(files):
        ProductImage.objects.create(product=product, image=f, position=current + i)
    _renumber(product)
    audit(actor, "product_images_added", product, changes={"count": len(files)})


@transaction.atomic
def remove_product_image(product: Product, image_id: int, actor) -> None:
    img = product.images.filter(pk=image_id).first()
    if img is None:
        raise DomainError("Foto não encontrada.")
    name = img.image.name
    img.delete()
    _renumber(product)
    transaction.on_commit(lambda: img.image.storage.delete(name))
    audit(actor, "product_image_removed", product, changes={"file": name})


@transaction.atomic
def reorder_product_images(product: Product, ids, actor) -> None:
    imgs = {i.pk: i for i in product.images.all()}
    try:
        ids = [int(x) for x in ids]
    except (TypeError, ValueError):
        raise DomainError("Ordem inválida.")
    if sorted(ids) != sorted(imgs):
        raise DomainError("A nova ordem precisa conter todas as fotos do produto.")
    for pos, pk in enumerate(ids):
        imgs[pk].position = pos
        imgs[pk].save(update_fields=["position"])
    audit(actor, "product_images_reordered", product)
