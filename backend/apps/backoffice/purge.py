"""Exclusão definitiva de produtos de teste (e de tudo o que só existe por causa deles).

Produto com histórico não pode ser apagado pelo botão normal (catalog.remove_product arquiva). Antes do lançamento,
porém, todo esse histórico é de teste: pedidos, boxes e envios feitos com produtos fictícios. Este módulo apaga de
verdade um conjunto de produtos JÁ ARQUIVADOS junto com:

- SKUs, fotos, saldo, lotes e movimentos de estoque deles;
- os documentos inteiros que usam esses SKUs: pedido avulso (com cobranças, estornos, créditos e envios), ciclo de
  assinatura cujo box tem o produto (com kit, cobrança e envio), assinatura de ração do SKU, envio, avaliação.

Um pedido ou box nunca fica pela metade: se uma linha usa o produto, o documento todo sai. Por isso a prévia mostra
tudo o que vai junto antes de confirmar. Clientes, cães, endereços, boxes (planos, ofertas, composições), cupons e
categorias nunca são apagados. Antes de apagar, uma cópia completa (JSON) dos registros fica guardada em
PurgeSnapshot e a ação vai para a auditoria.
"""

from __future__ import annotations

from collections import defaultdict

from django.apps import apps as django_apps
from django.conf import settings
from django.core import serializers
from django.db import models, transaction
from django.db.models.deletion import ProtectedError, RestrictedError

from apps.catalog.models import Product
from apps.core.exceptions import DomainError
from apps.core.services import audit

CONFIRM_WORD = "EXCLUIR"

# Linha de documento -> campo do documento. Chegou numa linha, apaga o documento inteiro.
PROMOTE = {
    "orders.orderline": "order",
    "curation.kitline": "kit",
    "curation.cyclekit": "cycle",
    "logistics.shipmentline": "shipment",
}

# Nunca entram na exclusão, mesmo que algo aponte para eles (a busca só anda "para baixo", mas fica a trava).
NEVER = {"accounts.user", "accounts.address", "pets.dog", "pets.dogprofileversion", "plans.plan",
         "plans.offerversion", "plans.compositionversion", "plans.compositionline", "plans.kitmodel",
         "catalog.category", "catalog.storecategory", "catalog.tag", "backoffice.coupon", "backoffice.campaign"}

# O que aparece na prévia, na ordem em que aparece, com nome amigável.
LABELS = [
    ("catalog.product", "Produtos"), ("catalog.sku", "SKUs"), ("catalog.productimage", "Fotos"),
    ("inventory.stocklevel", "Saldos de estoque"), ("inventory.lot", "Lotes"), ("inventory.stockmovement", "Movimentos de estoque"),
    ("orders.order", "Pedidos avulsos"), ("subscriptions.subscription", "Assinaturas de ração"),
    ("subscriptions.cycle", "Ciclos de assinatura"), ("curation.cyclekit", "Boxes montados"),
    ("payments.payment", "Cobranças"), ("payments.refund", "Estornos"), ("orders.storecreditentry", "Lançamentos de crédito"),
    ("logistics.shipment", "Envios"), ("logistics.incident", "Ocorrências de entrega"),
    ("fiscal.fiscaldocument", "Notas fiscais"), ("reviews.review", "Avaliações"),
    ("subscriptions.boxchange", "Trocas de box"),
]
# Linhas internas (vão junto com o documento, não precisam de destaque na prévia).
QUIET = {"orders.orderline", "curation.kitline", "logistics.shipmentline", "subscriptions.subscriptionevent",
         "reviews.reviewedit", "fiscal.fiscalcalculation", "fiscal.skufiscalreference",
         "tracking.acquisition"}


def _label(model) -> str:
    return model._meta.label_lower


def _on_delete(rel):
    return rel.field.remote_field.on_delete


def collect(products) -> dict:
    """Mapa model -> set(pk) de tudo o que sai junto com os produtos."""
    return collect_from(Product, [p.pk for p in products], NEVER)


def collect_from(root, root_pks, never, promote=None) -> dict:
    """Mapa model -> set(pk) de tudo o que depende dos registros `root_pks` de `root` (descendo pelos vínculos que
    impedem ou propagam a exclusão). Linhas de documento puxam o documento inteiro (PROMOTE); chegar num modelo de
    `never` aborta sem apagar nada."""
    promote = PROMOTE if promote is None else promote
    bag: dict = defaultdict(set)

    def add(model, pks):
        pks = set(pks) - bag[model]
        if not pks:
            return
        label = _label(model)
        if label in never:
            raise DomainError(f"A exclusão chegaria em {model._meta.verbose_name_plural}, que nunca é apagado. "
                              "Nada foi excluído; fale com o suporte técnico.")
        if label in promote:
            field = model._meta.get_field(promote[label])
            parents = model._base_manager.filter(pk__in=pks).values_list(field.attname, flat=True)
            add(field.related_model, {p for p in parents if p is not None})
        bag[model] |= pks
        for rel in model._meta.related_objects:
            if rel.many_to_many or _on_delete(rel) in (models.SET_NULL, models.SET_DEFAULT, models.DO_NOTHING):
                continue
            child = rel.related_model
            child_pks = child._base_manager.filter(**{f"{rel.field.name}__in": pks}).values_list("pk", flat=True)
            add(child, child_pks)

    add(root, root_pks)
    return bag


def _describe(model, pk_set, limit=8) -> list[str]:
    return [str(o) for o in model._base_manager.filter(pk__in=list(pk_set)[:limit])]


def preview(products) -> dict:
    bag = collect(products)
    by_label = {_label(m): (m, pks) for m, pks in bag.items() if pks}
    groups = []
    for label, title in LABELS:
        if label in by_label:
            m, pks = by_label.pop(label)
            groups.append({"key": label, "label": title, "count": len(pks),
                           "examples": _describe(m, pks) if label not in ("catalog.productimage", "inventory.stockmovement") else []})
    for label, (m, pks) in sorted(by_label.items()):
        if label not in QUIET:
            groups.append({"key": label, "label": str(m._meta.verbose_name_plural).capitalize(), "count": len(pks), "examples": []})

    blockers = []
    Payment = django_apps.get_model("payments", "Payment")
    pay_ids = bag.get(Payment, set())
    if pay_ids and getattr(settings, "ASAAS_ENV", "sandbox") == "production":
        paid = Payment.objects.filter(pk__in=pay_ids, confirmed_at__isnull=False).count()
        if paid:
            blockers.append(f"{paid} cobrança(s) paga(s) com o Asaas em produção. Dinheiro real não pode sumir da base: "
                            "estorne e cancele pelo fluxo normal.")
    return {"products": [{"id": p.pk, "name": p.name, "skus": [s.code for s in p.skus.all()]} for p in products],
            "groups": groups, "blockers": blockers, "confirm_word": CONFIRM_WORD,
            "asaas_env": getattr(settings, "ASAAS_ENV", "sandbox")}


def _detach_inside(bag) -> None:
    """Solta as referências opcionais entre registros que vão sair juntos (reenvio de envio, troca de item do kit,
    ocorrência que gerou reenvio...), para a exclusão não esbarrar em PROTECT entre eles mesmos."""
    for model, pks in bag.items():
        for f in model._meta.concrete_fields:
            if f.is_relation and f.many_to_one and f.null and f.related_model in bag:
                model._base_manager.filter(pk__in=pks, **{f"{f.name}__in": bag[f.related_model]}).update(**{f.name: None})


def _delete_all(bag) -> dict:
    pending = {m: set(p) for m, p in bag.items() if p}
    deleted = {}
    for _ in range(len(pending) + 5):
        if not pending:
            # Alertas apontam para o registro por texto: os que ficaram sem origem saem da fila de abertos.
            from .test_cleanup import close_orphan_alerts

            close_orphan_alerts()
            return deleted
        progressed = False
        for model in list(pending):
            try:
                with transaction.atomic():
                    n, _detail = model._base_manager.filter(pk__in=pending[model]).delete()
            except (ProtectedError, RestrictedError):
                continue
            deleted[_label(model)] = len(pending.pop(model))
            progressed = True
        if not progressed:
            break
    names = ", ".join(sorted(_label(m) for m in pending))
    raise DomainError(f"Não deu para excluir tudo ({names} ainda tem vínculo). Nada foi excluído.")


def purge_products(products, actor, confirm: str) -> dict:
    products = list(products)
    if not products:
        raise DomainError("Escolha pelo menos um produto.")
    active = [p.name for p in products if p.is_active]
    if active:
        raise DomainError("Só produto arquivado pode ser excluído definitivamente. Arquive antes: " + ", ".join(active))
    if (confirm or "").strip().upper() != CONFIRM_WORD:
        raise DomainError(f"Para confirmar, digite {CONFIRM_WORD}.")
    info = preview(products)
    if info["blockers"]:
        raise DomainError(" ".join(info["blockers"]))

    from .models import PurgeSnapshot

    with transaction.atomic():
        bag = collect(products)
        snapshot = []
        for model, pks in bag.items():
            snapshot.extend(serializers.serialize("python", model._base_manager.filter(pk__in=pks)))
        summary = {g["label"]: g["count"] for g in info["groups"]}
        names = [p["name"] for p in info["products"]]
        record = PurgeSnapshot.objects.create(
            actor=actor if getattr(actor, "is_authenticated", False) else None,
            summary=summary, products=names,
            data=_to_json(snapshot))
        _detach_inside(bag)
        _delete_all(bag)
        audit(actor, "products_purged", record, changes={"products": names, "removed": summary})

    # Fotos saem do disco só depois que o banco confirmou.
    files = [o["fields"].get("image") for o in snapshot if o["model"] == "catalog.productimage"]
    if files:
        from django.core.files.storage import default_storage

        def _rm():
            for name in files:
                if name:
                    try:
                        default_storage.delete(name)
                    except Exception:  # noqa: BLE001 - foto órfã não pode derrubar a exclusão
                        pass
        transaction.on_commit(_rm)

    total = sum(summary.values())
    return {"result": "purged", "snapshot_id": record.pk, "removed": summary,
            "message": f"{len(names)} produto(s) excluído(s) de vez, com {total} registro(s) de teste ligados a eles. "
                       f"Cópia guardada (nº {record.pk})."}


def _to_json(objs) -> str:
    from django.core.serializers.json import DjangoJSONEncoder
    import json

    return json.dumps(objs, cls=DjangoJSONEncoder, ensure_ascii=False)
