"""Manter os boards limpos: arquivar o que já terminou e excluir de vez o que é teste.

Dois caminhos, como na exclusão de cliente:

- **Arquivar** (qualquer papel da operação): tira um pedido, kit ou expedição do board sem apagar nada. Só vale para o
  que já terminou (pedido entregue/cancelado/estornado, kit rejeitado ou fechado, expedição entregue/cancelada), para
  nenhum trabalho em andamento sumir da vista. O registro continua no histórico, nos relatórios e na ficha do cliente,
  e volta ao board com "Desarquivar".

- **Excluir de vez** (só gestor, digitando EXCLUIR): para pedidos e kits de teste. Apaga o documento inteiro e o que só
  existe por causa dele (cobranças, estornos, créditos, envios, notas, ocorrências). Antes de apagar: remove no Asaas as
  cobranças ainda em aberto, cancela a etiqueta do Melhor Envio que ainda não foi postada e libera as reservas de
  estoque. Uma cópia completa (JSON) fica em PurgeSnapshot e a ação vai para a auditoria.

  Bloqueios: cobrança paga com o Asaas em produção (venda real é registro fiscal: arquive) e etiqueta do Melhor Envio
  já postada ou entregue (pacote real na transportadora: arquive).

Excluir um kit não apaga o ciclo nem a assinatura: o ciclo volta para "Pago" (se ainda não saiu) e a rotina diária
sugere um kit novo enquanto a assinatura estiver ativa. Para sumir com uma assinatura de teste inteira, use "Excluir
cadastro" na ficha do cliente.
"""

from __future__ import annotations

from django.apps import apps as django_apps
from django.conf import settings
from django.core import serializers
from django.db import transaction
from django.utils import timezone

from apps.core.exceptions import DomainError
from apps.core.services import audit

from . import purge
from .customer_purge import OPEN_PAYMENTS, _release_stock
from .purge import CONFIRM_WORD

ARCHIVABLE = {
    "orders.order": ("delivered", "canceled", "refunded"),
    "curation.cyclekit": ("rejected", "closed"),
    "logistics.shipment": ("delivered", "canceled"),
}
ARCHIVE_HINT = {
    "orders.order": "Só dá para arquivar pedido entregue, cancelado ou estornado. Pedido em andamento fica no board "
                    "até terminar (pedido de teste: use Excluir).",
    "curation.cyclekit": "Só dá para arquivar kit rejeitado ou fechado. Kit em andamento fica no board até a curadoria "
                         "decidir (kit de teste: use Excluir).",
    "logistics.shipment": "Só dá para arquivar expedição entregue ou cancelada.",
}

# Nada acima do pedido/kit sai: cliente, cães, assinatura, ciclo, catálogo, estoque, boxes do Club, cupons.
NEVER = purge.NEVER | {
    "catalog.product", "catalog.sku", "catalog.productimage", "inventory.stocklevel", "inventory.lot",
    "inventory.stockmovement", "subscriptions.subscription", "subscriptions.cycle", "backoffice.purgesnapshot",
}
LABELS = [
    ("orders.order", "Pedido"), ("curation.cyclekit", "Kit"), ("payments.payment", "Cobranças"),
    ("payments.refund", "Estornos"), ("orders.storecreditentry", "Lançamentos de crédito"),
    ("logistics.shipment", "Envios"), ("logistics.incident", "Ocorrências de entrega"),
    ("fiscal.fiscaldocument", "Notas fiscais"),
]
# O kit é a raiz aqui: não sobe para o ciclo (que fica). Linhas de pedido/kit/envio ainda puxam o documento inteiro.
PROMOTE = {k: v for k, v in purge.PROMOTE.items() if k != "curation.cyclekit"}
LIVE_LABEL = ("posted", "delivered", "undelivered", "paused", "suspended")


def _label(obj) -> str:
    return obj._meta.label_lower


def can_archive(obj) -> bool:
    return obj.archived_at is None and obj.status in ARCHIVABLE[_label(obj)]


def set_archived(obj, actor, archived: bool):
    label = _label(obj)
    if archived:
        if obj.archived_at is not None:
            return obj
        if obj.status not in ARCHIVABLE[label]:
            raise DomainError(ARCHIVE_HINT[label])
        obj.archived_at = timezone.now()
    else:
        if obj.archived_at is None:
            return obj
        obj.archived_at = None
    obj.save(update_fields=["archived_at", "updated_at"])
    audit(actor, "board_archived" if archived else "board_unarchived", obj)
    return obj


# ---------------------------------------------------------------- exclusão de teste


def _models():
    get = django_apps.get_model
    return get("payments", "Payment"), get("logistics", "Shipment")


def _production() -> bool:
    return getattr(settings, "ASAAS_ENV", "sandbox") == "production"


def collect(obj) -> dict:
    return purge.collect_from(type(obj), [obj.pk], NEVER, PROMOTE)


def _paid_in_scope(obj, bag) -> int:
    Payment, _ = _models()
    ids = set(bag.get(Payment, set()))
    if _label(obj) == "curation.cyclekit" and obj.status == "closed":
        # Kit fechado de um ciclo pago de verdade é box real (estoque reservado, talvez enviado).
        ids |= set(Payment.objects.filter(cycle_id=obj.cycle_id).values_list("pk", flat=True))
    return Payment.objects.filter(pk__in=ids, confirmed_at__isnull=False).count() if ids else 0


def preview(obj) -> dict:
    Payment, Shipment = _models()
    bag = collect(obj)
    by_label = {purge._label(m): (m, pks) for m, pks in bag.items() if pks}
    groups = []
    for label, title in LABELS:
        if label in by_label:
            m, pks = by_label.pop(label)
            groups.append({"key": label, "label": title, "count": len(pks), "examples": purge._describe(m, pks)})
    for label, (m, pks) in sorted(by_label.items()):
        if label not in purge.QUIET:
            groups.append({"key": label, "label": str(m._meta.verbose_name_plural).capitalize(), "count": len(pks),
                           "examples": []})

    blockers, notes = [], []
    paid = _paid_in_scope(obj, bag)
    if paid and _production():
        blockers.append(f"{paid} cobrança(s) paga(s) com o Asaas em produção. Venda real é registro fiscal e não pode "
                        "sumir da base: use Arquivar para tirar do board.")
    elif paid:
        notes.append(f"{paid} cobrança(s) paga(s) no ambiente de testes do Asaas, sem dinheiro real.")

    from apps.logistics import labels

    shipments = Shipment.objects.filter(pk__in=bag.get(Shipment, set()))
    for s in shipments:
        active = labels.active_labels(s)
        if active:
            if any(x.external_status in LIVE_LABEL for x in active):
                blockers.append(f"A etiqueta do Melhor Envio de {s.number} já foi postada ({s.label_external_status}): "
                                "é um pacote real na transportadora. Use Arquivar.")
            else:
                notes.append(f"A etiqueta do Melhor Envio de {s.number} ainda não postada será cancelada antes "
                             "(o valor volta para a carteira do Melhor Envio).")
    n_open = Payment.objects.filter(pk__in=bag.get(Payment, set()), status__in=OPEN_PAYMENTS).count()
    if n_open:
        notes.append(f"{n_open} cobrança(s) em aberto serão removidas no Asaas antes.")
    if _label(obj) == "curation.cyclekit":
        notes.append("O ciclo e a assinatura continuam. Se a assinatura seguir ativa, a rotina diária sugere um kit novo "
                     "para este ciclo. Para apagar uma assinatura de teste inteira, use Excluir cadastro na ficha do cliente.")
        title = f"Kit {obj.cycle.code} · {obj.dog.name}"
    else:
        title = f"Pedido {obj.number}"
    return {"title": title, "groups": groups, "blockers": blockers, "notes": notes, "confirm_word": CONFIRM_WORD,
            "asaas_env": getattr(settings, "ASAAS_ENV", "sandbox"), "can_delete": not blockers,
            "can_archive": can_archive(obj)}


def _stop_providers(bag, actor) -> None:
    """Asaas e Melhor Envio param antes do banco apagar. 404 no Asaas é aceito; qualquer outro erro aborta."""
    from apps.logistics import labels
    from apps.payments.asaas import AsaasError, get_client

    Payment, Shipment = _models()
    for payment in Payment.objects.filter(pk__in=bag.get(Payment, set()), status__in=OPEN_PAYMENTS):
        try:
            get_client().delete_payment(payment.external_id)
        except AsaasError as exc:
            if exc.status != 404:
                raise DomainError(f"O Asaas não removeu a cobrança {payment.external_id}: {exc}. Nada foi excluído; "
                                  "tente de novo.", status_code=502) from exc
    for s in Shipment.objects.filter(pk__in=bag.get(Shipment, set())):
        for label in labels.active_labels(s):
            if label.external_status in labels.FINAL_PROVIDER_STATUS:
                continue
            try:
                if label.external_status in ("", "pending"):
                    labels.me.get_client().remove_from_cart(label.external_id)
                else:
                    labels.me.get_client().cancel(label.external_id, "Envio de teste excluído")
            except labels.me.MelhorEnvioError as exc:
                raise DomainError(f"O Melhor Envio não cancelou a etiqueta de {s.number}: {exc.message}. Nada foi "
                                  "excluído; tente de novo.", status_code=502) from exc
            audit(actor, "label_canceled", s, reason="Documento de teste excluído pelo painel",
                  changes={"id": label.external_id})


def delete(obj, actor, confirm: str) -> dict:
    if (confirm or "").strip().upper() != CONFIRM_WORD:
        raise DomainError(f"Para confirmar, digite {CONFIRM_WORD}.")
    info = preview(obj)
    if info["blockers"]:
        raise DomainError(" ".join(info["blockers"]))

    from apps.subscriptions.models import Cycle

    from .models import PurgeSnapshot

    is_kit = _label(obj) == "curation.cyclekit"
    _stop_providers(collect(obj), actor)
    with transaction.atomic():
        bag = collect(obj)
        snapshot = []
        for model, pks in bag.items():
            snapshot.extend(serializers.serialize("python", model._base_manager.filter(pk__in=pks)))
        summary = {g["label"]: g["count"] for g in info["groups"]}
        record = PurgeSnapshot.objects.create(
            actor=actor if getattr(actor, "is_authenticated", False) else None,
            kind=PurgeSnapshot.Kind.KIT if is_kit else PurgeSnapshot.Kind.ORDER,
            summary=summary, products=[info["title"]], data=purge._to_json(snapshot))
        _release_stock(bag, actor)
        purge._detach_inside(bag)
        purge._delete_all(bag)
        if is_kit:
            Cycle.objects.filter(pk=obj.cycle_id, status__in=[
                Cycle.Status.CURATION, Cycle.Status.APPROVED, Cycle.Status.RESERVED, Cycle.Status.PICKING,
            ]).update(status=Cycle.Status.PAID)
        audit(actor, "kit_deleted" if is_kit else "order_deleted", record,
              changes={"what": info["title"], "removed": summary})
    others = sum(v for k, v in summary.items() if k not in ("Pedido", "Kit"))
    extra = f", com {others} registro(s) ligados a ele" if others else ""
    return {"result": "deleted", "snapshot_id": record.pk, "removed": summary,
            "message": f"{info['title']} excluído de vez{extra}. Cópia guardada (nº {record.pk})."}
