"""Forma de pagamento da assinatura: troca de cartão, cartão ↔ Pix e aviso de cartão recusado (18/12/2026).

- Cartão recusado (PAYMENT_CREDIT_CARD_CAPTURE_REFUSED): o Asaas ainda tenta de novo nos dias seguintes, então a
  assinatura continua ativa. Já na primeira recusa o cliente recebe um e-mail para trocar o cartão ou mudar para
  Pix, a equipe recebe um alerta e a Minha Vila mostra o aviso. Se a cobrança vencer sem pagamento, segue o fluxo
  de inadimplência de sempre (on_cycle_overdue).
- Trocar o cartão: o cartão novo vai direto ao Asaas (POST /subscriptions/{id}/updateCreditCard), sem cobrança
  imediata, e vale para as cobranças pendentes e as próximas. Nada do cartão é guardado nem vai para log; ficam
  só os 4 últimos dígitos e a bandeira para mostrar ao cliente.
- Mudar para Pix: a assinatura e as cobranças pendentes dela passam a Pix no Asaas. O Asaas pode oferecer o Pix
  Automático na próxima cobrança (a rotina do Pix Automático acompanha).
- Mudar de Pix para cartão: troca o meio no Asaas e cadastra o cartão no mesmo passo. Se o cartão não passar,
  a assinatura volta para Pix. Mudar o meio cancela a autorização do Pix Automático, se houver.
"""

from __future__ import annotations

import logging

from django.db import transaction
from django.utils import timezone

from apps.core.exceptions import DomainError
from apps.core.models import OperationalAlert
from apps.core.services import audit, raise_alert
from apps.payments.asaas import AsaasError, get_client
from apps.payments.card import clean_card, holder_info

from .models import Subscription

logger = logging.getLogger(__name__)

OPEN = (Subscription.Status.PENDING, Subscription.Status.ACTIVE, Subscription.Status.PAST_DUE, Subscription.Status.PAUSED)
OPEN_PAYMENT = ("PENDING", "OVERDUE")


# ---------------- Cartão recusado ----------------


def on_card_refused(payment) -> str:
    """Primeira recusa do cartão numa mensalidade: avisa cliente e equipe sem esperar o vencimento."""
    from apps.notifications import services as emails
    from apps.notifications.services import money

    from .services import log_event

    if payment.is_paid or not payment.subscription_id:
        return "noop"
    with transaction.atomic():
        sub = Subscription.objects.select_for_update().get(pk=payment.subscription_id)
        if sub.status in (Subscription.Status.CANCELED, Subscription.Status.ENDED):
            return "noop"
        sub.card_refused_at = timezone.now()
        sub.save(update_fields=["card_refused_at", "updated_at"])
        log_event(sub, "card_refused", payment=payment.external_id)
        emails.card_refused(sub, payment)
    raise_alert(OperationalAlert.Kind.PAYMENT, f"Cartão recusado na assinatura {sub.number}",
                detail=(f"O banco recusou o cartão na mensalidade de {money(payment.value_cents)}. O Asaas tenta "
                        "de novo nos próximos dias e o cliente já foi avisado para trocar o cartão ou mudar para Pix "
                        "na Minha Vila. Se a cobrança vencer sem pagamento, a assinatura fica inadimplente e o box "
                        "não é liberado."),
                obj=sub, dedupe_key=f"card-refused:{payment.external_id}")
    return "card_refused"


def clear_card_refused(sub: Subscription) -> None:
    if sub.card_refused_at is not None:
        Subscription.objects.filter(pk=sub.pk).update(card_refused_at=None)
        sub.card_refused_at = None


# ---------------- Troca do meio de pagamento ----------------


def _lock_open(sub: Subscription) -> Subscription:
    sub = Subscription.objects.select_for_update().get(pk=sub.pk)
    if sub.status not in OPEN or sub.cancel_effective_date:
        raise DomainError("Esta assinatura não está mais ativa.", code="subscription_closed")
    if not sub.asaas_subscription_id:
        raise DomainError("Esta assinatura ainda não tem cobrança recorrente no provedor.", code="no_provider")
    return sub


def _provider_error(exc: AsaasError, what: str) -> DomainError:
    # A mensagem do Asaas para cartão recusado não traz o cartão; mesmo assim, nada do pedido é repetido aqui.
    detail = str(exc) if exc.status and exc.status < 500 else "o provedor não respondeu"
    return DomainError(f"Não conseguimos {what}: {detail}. Nada foi cobrado.", code="provider_error", status_code=502)


def _sync_open_payments(sub: Subscription, billing_type: str) -> int:
    """Passa as cobranças em aberto da assinatura para o meio novo (no Asaas e aqui)."""
    from apps.payments.services import _fill_pix

    client = get_client()
    changed = 0
    for payment in sub.payments.filter(status__in=OPEN_PAYMENT).exclude(billing_type=billing_type):
        try:
            client.update_payment(payment.external_id, billingType=billing_type)
        except AsaasError as exc:
            logger.warning("Cobrança %s não mudou para %s: %s", payment.external_id, billing_type, exc)
            raise_alert(OperationalAlert.Kind.PAYMENT, f"Cobrança {payment.external_id} não mudou de meio",
                        detail=f"A assinatura {sub.number} passou para {billing_type}, mas o Asaas não aceitou mudar "
                               f"esta cobrança em aberto ({exc}). Confira no Asaas.",
                        obj=sub, dedupe_key=f"billing-switch:{payment.external_id}:{billing_type}")
            continue
        payment.billing_type = billing_type
        payment.pix_payload = ""
        payment.pix_qr_image = ""
        payment.save(update_fields=["billing_type", "pix_payload", "pix_qr_image", "updated_at"])
        _fill_pix(payment)
        changed += 1
    return changed


def _revert_switch(sub: Subscription, old: str, payment_ids: list[str]) -> None:
    """Cartão recusado na mudança de Pix para cartão: volta a assinatura e as cobranças em aberto no Asaas.

    Roda fora da transação: o banco local já voltou sozinho e o alerta, se houver, precisa ficar gravado."""
    client = get_client()
    try:
        client.update_subscription(sub.asaas_subscription_id, billingType=old, updatePendingPayments=True)
        for external_id in payment_ids:
            client.update_payment(external_id, billingType=old)
    except AsaasError:
        raise_alert(OperationalAlert.Kind.PAYMENT, f"Assinatura {sub.number} ficou sem cartão no Asaas",
                    detail=f"O cliente tentou mudar de {old} para cartão, o cartão foi recusado e o Asaas não aceitou "
                           f"voltar para {old}. Confira a assinatura e as cobranças em aberto no Asaas.",
                    obj=sub, dedupe_key=f"billing-revert:{sub.pk}")


def change_to_pix(sub: Subscription, *, actor) -> dict:
    from apps.payments import methods

    from .services import log_event

    methods.check("recurring", Subscription.BillingType.PIX)
    with transaction.atomic():
        sub = _lock_open(sub)
        if sub.billing_type == Subscription.BillingType.PIX:
            return {"message": "Esta assinatura já é paga por Pix."}
        old = sub.billing_type
        try:
            get_client().update_subscription(sub.asaas_subscription_id, billingType="PIX", updatePendingPayments=True)
        except AsaasError as exc:
            raise _provider_error(exc, "mudar para Pix") from exc
        sub.billing_type = Subscription.BillingType.PIX
        sub.pix_auto_status = Subscription.PixAuto.NONE
        sub.pix_auto_authorization_id = ""
        sub.card_refused_at = None
        sub.save(update_fields=["billing_type", "pix_auto_status", "pix_auto_authorization_id", "card_refused_at",
                                "updated_at"])
        changed = _sync_open_payments(sub, "PIX")
        log_event(sub, "billing_changed", actor=actor, to="PIX", open_payments=changed, **{"from": old})
    audit(actor, "subscription_billing_changed", sub, changes={"from": old, "to": "PIX"})
    return {"message": "Pronto: a assinatura passa a ser paga por Pix. Você recebe o Pix de cada mensalidade por "
                       "e-mail e, ao pagar, o app do banco pode oferecer o débito automático (Pix Automático)."}


class _CardRefused(Exception):
    def __init__(self, exc: AsaasError, old: str, payment_ids: list[str]):
        super().__init__(str(exc))
        self.exc, self.old, self.payment_ids = exc, old, payment_ids


def change_card(sub: Subscription, *, actor, card: dict, holder: dict, ip: str) -> dict:
    """Troca o cartão (ou muda de Pix para cartão) sem cobrar agora."""
    try:
        return _change_card(sub, actor=actor, card=card, holder=holder, ip=ip)
    except _CardRefused as refused:
        if refused.payment_ids is not None:
            _revert_switch(sub, refused.old, refused.payment_ids)
        raise _provider_error(refused.exc, "cadastrar este cartão") from refused.exc


def _change_card(sub: Subscription, *, actor, card: dict, holder: dict, ip: str) -> dict:
    from apps.payments import methods

    from .services import log_event

    methods.check("recurring", Subscription.BillingType.CREDIT_CARD)
    if not ip:
        raise DomainError("Não conseguimos identificar sua conexão. Recarregue a página e tente de novo.",
                          code="card_invalid")
    with transaction.atomic():
        sub = _lock_open(sub)
        card_data = clean_card(card)
        holder_data = holder_info(sub.user, sub.shipping_address, {**(holder or {}), "name": (holder or {}).get("name") or (card or {}).get("holder_name")})
        old = sub.billing_type
        client = get_client()
        switching = old != Subscription.BillingType.CREDIT_CARD
        changed, switched_ids = 0, None
        if switching:
            try:
                client.update_subscription(sub.asaas_subscription_id, billingType="CREDIT_CARD",
                                           updatePendingPayments=True)
            except AsaasError as exc:
                raise _provider_error(exc, "mudar para cartão") from exc
            switched_ids = list(sub.payments.filter(status__in=OPEN_PAYMENT).exclude(billing_type="CREDIT_CARD")
                                .values_list("external_id", flat=True))
            changed = _sync_open_payments(sub, "CREDIT_CARD")  # antes do cartão: ele vale para as pendentes
        try:
            result = client.update_subscription_card(sub.asaas_subscription_id, card=card_data, holder=holder_data,
                                                     remote_ip=ip)
        except AsaasError as exc:
            raise _CardRefused(exc, old, switched_ids) from exc  # desfaz o banco; o Asaas volta fora da transação
        sub.billing_type = Subscription.BillingType.CREDIT_CARD
        sub.card_last4 = result.get("last4", "")[:4]
        sub.card_brand = result.get("brand", "")[:20]
        sub.card_refused_at = None
        fields = ["billing_type", "card_last4", "card_brand", "card_refused_at", "updated_at"]
        if old == Subscription.BillingType.PIX:
            sub.pix_auto_status = Subscription.PixAuto.NONE
            sub.pix_auto_authorization_id = ""
            fields += ["pix_auto_status", "pix_auto_authorization_id"]
        sub.save(update_fields=fields)
        log_event(sub, "card_changed" if old == Subscription.BillingType.CREDIT_CARD else "billing_changed",
                  actor=actor, to="CREDIT_CARD", last4=sub.card_last4, open_payments=changed, **{"from": old})
    audit(actor, "subscription_card_changed", sub, changes={"from": old, "to": "CREDIT_CARD", "last4": sub.card_last4})
    final = f" final {sub.card_last4}" if sub.card_last4 else ""
    if old == Subscription.BillingType.CREDIT_CARD:
        message = f"Cartão{final} cadastrado. As próximas mensalidades e as que estão em aberto usam este cartão."
    else:
        message = f"Pronto: a assinatura passa a ser paga no cartão{final}. Nada foi cobrado agora."
    return {"message": message}
