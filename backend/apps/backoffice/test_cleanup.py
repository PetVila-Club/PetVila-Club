"""Limpeza do que sobra dos testes depois das exclusões pelo /admin.

- **Alertas órfãos**: um alerta operacional aponta para o registro por texto (`object_type`/`object_id`), então a
  exclusão de produtos ou de clientes não leva o alerta junto. Depois de cada exclusão, os alertas abertos que apontam
  para um registro que não existe mais são marcados como resolvidos (nada é apagado: a solução fica registrada).

- **Compras de teste feitas com conta da equipe**: a tela Clientes não mostra contas da equipe, então uma assinatura
  ou pedido de teste feito com o login de um administrador não tinha como sair. `purge_account_purchases` apaga as
  assinaturas, pedidos e cobranças dessa conta (e o que depende deles: ciclos, boxes, envios, notas...), mas mantém a
  conta, os endereços e os cães. Com o Asaas em produção, cobrança paga de verdade bloqueia; só cobrança simulada
  (id `*_fake_*`, criada sem chave do Asaas) pode sair.
"""

from __future__ import annotations

from collections import defaultdict

from django.apps import apps as django_apps
from django.conf import settings
from django.core import serializers
from django.db import transaction
from django.utils import timezone

from apps.core.exceptions import DomainError
from apps.core.services import audit

from . import purge
from .purge import CONFIRM_WORD

ORPHAN_RESOLUTION = "Resolvido automaticamente: o registro de origem foi excluído (dado de teste)."


def _model_for(label: str):
    try:
        return django_apps.get_model(label)
    except (LookupError, ValueError):
        return None


def orphan_alerts():
    """Alertas abertos cujo registro de origem não existe mais."""
    from apps.core.models import OperationalAlert

    out = []
    for alert in OperationalAlert.objects.exclude(status=OperationalAlert.Status.RESOLVED).exclude(object_type=""):
        model = _model_for(alert.object_type)
        if model is None:
            continue
        if not model._base_manager.filter(pk=alert.object_id).exists():
            out.append(alert)
    return out


def resolve_alerts(alerts, actor=None, resolution: str = ORPHAN_RESOLUTION) -> list[int]:
    from apps.core.models import OperationalAlert

    ids, touched = [], []
    for alert in alerts:
        if alert.status == OperationalAlert.Status.RESOLVED:
            continue
        alert.status = OperationalAlert.Status.RESOLVED
        alert.resolution = (alert.resolution + "\n" if alert.resolution else "") + resolution
        alert.save(update_fields=["status", "resolution", "updated_at"])
        ids.append(alert.pk)
        touched.append(alert)
    for alert in touched:
        audit(actor, "alert_auto_resolved", alert, changes={"resolution": resolution})
    return ids


def close_orphan_alerts(actor=None) -> list[int]:
    return resolve_alerts(orphan_alerts(), actor)


# ---------------------------------------------------------------- compras de teste de uma conta


def _is_simulated(payment) -> bool:
    return "_fake_" in (payment.external_id or "")


def collect_account_purchases(user) -> dict:
    """Assinaturas, pedidos e cobranças da conta e tudo o que depende deles. A conta, endereços e cães ficam."""
    Payment = django_apps.get_model("payments", "Payment")
    Subscription = django_apps.get_model("subscriptions", "Subscription")
    Order = django_apps.get_model("orders", "Order")
    bag: dict = defaultdict(set)
    for model in (Subscription, Order, Payment):
        pks = list(model._base_manager.filter(user=user).values_list("pk", flat=True))
        if pks:
            for m, ids in purge.collect_from(model, pks, purge.NEVER).items():
                bag[m] |= ids
    return bag


def account_purchases_preview(user) -> dict:
    Payment = django_apps.get_model("payments", "Payment")
    bag = collect_account_purchases(user)
    groups = {str(m._meta.verbose_name_plural): len(p) for m, p in bag.items()
              if p and purge._label(m) not in purge.QUIET}
    blockers = []
    paid = Payment.objects.filter(pk__in=bag.get(Payment, set()), confirmed_at__isnull=False)
    real = [p.external_id for p in paid if not _is_simulated(p)]
    if real and getattr(settings, "ASAAS_ENV", "sandbox") == "production":
        blockers.append(f"{len(real)} cobrança(s) paga(s) que não são simuladas ({', '.join(real[:5])}). Com o Asaas em "
                        "produção, dinheiro real não pode sumir da base: estorne e cancele pelo fluxo normal.")
    Subscription = django_apps.get_model("subscriptions", "Subscription")
    open_real = Subscription.objects.filter(pk__in=bag.get(Subscription, set()),
                                            status__in=("pending", "active", "past_due", "paused")) \
        .exclude(asaas_subscription_id="").exclude(asaas_subscription_id__contains="_fake_")
    if open_real.exists():
        blockers.append("Há assinatura aberta no Asaas. Cancele antes pelo fluxo normal.")
    return {"bag": bag, "groups": groups, "blockers": blockers}


def purge_account_purchases(user, actor, confirm: str) -> dict:
    if (confirm or "").strip().upper() != CONFIRM_WORD:
        raise DomainError(f"Para confirmar, digite {CONFIRM_WORD}.")
    from .customer_purge import _release_stock
    from .models import PurgeSnapshot

    info = account_purchases_preview(user)
    if info["blockers"]:
        raise DomainError(" ".join(info["blockers"]))
    bag = info["bag"]
    if not any(bag.values()):
        return {"result": "nothing", "removed": {}, "alerts_resolved": close_orphan_alerts(actor)}
    label = f"Compras de teste de {user.full_name or '—'} <{user.email}>"
    with transaction.atomic():
        snapshot = []
        for model, pks in bag.items():
            snapshot.extend(serializers.serialize("python", model._base_manager.filter(pk__in=pks)))
        record = PurgeSnapshot.objects.create(
            actor=actor if getattr(actor, "is_authenticated", False) else None,
            kind=PurgeSnapshot.Kind.CUSTOMER, summary=info["groups"], products=[label], data=purge._to_json(snapshot))
        _release_stock(bag, actor)
        purge._detach_inside(bag)
        purge._delete_all(bag)
        audit(actor, "account_test_purchases_purged", record, changes={"account": user.email, "removed": info["groups"]})
    return {"result": "deleted", "snapshot_id": record.pk, "removed": info["groups"], "at": timezone.now().isoformat()}
