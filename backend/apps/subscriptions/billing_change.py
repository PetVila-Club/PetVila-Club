"""Forma de pagamento da assinatura: cartão pela página do Asaas, cartão ↔ Pix e aviso de cartão recusado.

- Cartão (decisão do Felipe em 19/12/2026): o cartão nunca passa pela PetVila. Para assinar no cartão, trocar o
  cartão ou sair do Pix para o cartão, o cliente vai para o checkout de assinatura do Asaas (Checkout RECURRENT).
  Lá ele digita o cartão, o Asaas guarda o cartão e cria uma assinatura nova. Quando chega a 1ª cobrança dela
  pelo webhook, ligamos a assinatura nova à nossa (adopt_provider_subscription) e cancelamos a antiga no Asaas.
  Se havia mensalidade vencida ou recusada, o checkout cobra na hora e essa cobrança assume o ciclo em aberto;
  senão, a 1ª cobrança do cartão novo fica para a data da próxima mensalidade.
- Cartão recusado (PAYMENT_CREDIT_CARD_CAPTURE_REFUSED): o Asaas ainda tenta de novo nos dias seguintes, então a
  assinatura continua ativa. Já na primeira recusa o cliente recebe um e-mail para trocar o cartão ou mudar para
  Pix, a equipe recebe um alerta e a Minha Vila mostra o aviso. Se a cobrança vencer sem pagamento, segue o fluxo
  de inadimplência de sempre (on_cycle_overdue).
- Mudar para Pix: a assinatura e as cobranças pendentes dela passam a Pix no Asaas. O Asaas pode oferecer o Pix
  Automático na próxima cobrança (a rotina do Pix Automático acompanha).
"""

from __future__ import annotations

import logging

from django.db import transaction
from django.utils import timezone

from apps.core.exceptions import DomainError
from apps.core.models import OperationalAlert
from apps.core.services import audit, raise_alert
from apps.payments.asaas import AsaasError, get_client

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


def _lock_open(sub: Subscription, *, need_provider: bool = True) -> Subscription:
    sub = Subscription.objects.select_for_update().get(pk=sub.pk)
    if sub.status not in OPEN or sub.cancel_effective_date:
        raise DomainError("Esta assinatura não está mais ativa.", code="subscription_closed")
    if need_provider and not sub.asaas_subscription_id:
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


def change_to_pix(sub: Subscription, *, actor) -> dict:
    from apps.payments import methods

    from .services import log_event

    methods.check("recurring", Subscription.BillingType.PIX)
    if not sub.asaas_subscription_id:
        return _first_payment_by_pix(sub, actor=actor)
    drop_checkout(sub)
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


def _first_payment_by_pix(sub: Subscription, *, actor) -> dict:
    """Assinatura que ainda espera o 1º pagamento no cartão (checkout não pago): passa a Pix e gera o QR Code."""
    from .services import _retry_with_billing, _start_provider_subscription, asaas_cycle, provider_description

    with transaction.atomic():
        sub = _lock_open(sub, need_provider=False)
        if sub.asaas_subscription_id:
            raise DomainError("O pagamento desta assinatura acabou de ser registrado. Recarregue a página.",
                              code="subscription_changed")
        if sub.billing_type != Subscription.BillingType.PIX:
            _retry_with_billing(sub, Subscription.BillingType.PIX)
    _start_provider_subscription(sub, provider_description(sub), asaas_cycle(sub))
    audit(actor, "subscription_billing_changed", sub, changes={"to": "PIX", "first_payment": True})
    return {"message": "Pronto: o 1º pagamento passa a ser por Pix. O QR Code está logo abaixo."}


# ---------------- Cartão pela página do Asaas ----------------

CHECKOUT_MINUTES = 60


def _checkout_urls(sub: Subscription) -> dict:
    from django.conf import settings

    from apps.payments.services import return_url

    back = settings.FRONTEND_URL.rstrip("/") + "/minha-vila/assinaturas"
    return {"success_url": return_url(f"subscription-{sub.pk}") or back, "cancel_url": back, "expired_url": back}


def open_checkout_url(sub: Subscription) -> str:
    """Link do checkout de cartão ainda válido desta assinatura (vazio se não houver)."""
    if not sub.asaas_checkout_id or not sub.checkout_expires_at or sub.checkout_expires_at <= timezone.now():
        return ""
    return get_client().checkout_link(sub.asaas_checkout_id)


def start_checkout(sub: Subscription, *, description: str, cycle: str, due=None) -> str:
    """Abre o checkout de assinatura do Asaas só com cartão. Devolve o link. Levanta AsaasError."""
    from datetime import date, timedelta

    from apps.payments.services import ensure_customer

    from .services import log_event

    due = max(due or date.today(), date.today())
    customer = ensure_customer(sub.user)
    data = get_client().create_checkout(
        customer=customer, value_cents=sub.total_per_cycle_cents, name=description.replace("PetVila Club · ", ""),
        description=description, cycle=cycle, next_due_date=due, external_reference=f"subscription:{sub.pk}",
        minutes_to_expire=CHECKOUT_MINUTES, **_checkout_urls(sub),
    )
    old = sub.asaas_checkout_id
    sub.asaas_checkout_id = data["id"]
    sub.checkout_expires_at = timezone.now() + timedelta(minutes=CHECKOUT_MINUTES)
    sub.save(update_fields=["asaas_checkout_id", "checkout_expires_at", "updated_at"])
    if old and old != data["id"]:
        _cancel_checkout_quietly(old)
    log_event(sub, "card_checkout_created", checkout=data["id"], due=due.isoformat())
    return data.get("link") or get_client().checkout_link(data["id"])


def checkout_unavailable(sub: Subscription, exc: AsaasError) -> None:
    """O Asaas não abriu o checkout de assinatura: a contratação segue pela fatura (1ª cobrança na página do
    Asaas), como antes de 19/12/2026, e a equipe é avisada uma vez."""
    from .services import log_event

    logger.warning("Checkout de assinatura do Asaas indisponível: %s", exc)
    log_event(sub, "card_checkout_failed", error=str(exc))
    raise_alert(OperationalAlert.Kind.INTEGRATION, "O Asaas não abriu a página de assinatura no cartão",
                detail=f"Erro do Asaas: {exc}. As assinaturas no cartão estão saindo pela fatura do Asaas (o cliente "
                       "paga a 1ª mensalidade lá). Confira em Asaas › Integrações se o Checkout está liberado na conta "
                       "e se o site da loja está em Minha Conta › Informações.",
                dedupe_key="asaas-checkout-unavailable")


def _cancel_checkout_quietly(checkout_id: str) -> None:
    try:
        get_client().cancel_checkout(checkout_id)
    except AsaasError as exc:  # já pago, expirado ou cancelado: nada a fazer
        logger.info("Checkout %s não cancelado: %s", checkout_id, exc)


def drop_checkout(sub: Subscription) -> None:
    """Cancela o checkout de cartão em aberto (o cliente escolheu Pix ou cancelou a assinatura)."""
    if not sub.asaas_checkout_id:
        return
    _cancel_checkout_quietly(sub.asaas_checkout_id)
    Subscription.objects.filter(pk=sub.pk).update(asaas_checkout_id="", checkout_expires_at=None)
    sub.asaas_checkout_id, sub.checkout_expires_at = "", None


def _card_due_date(sub: Subscription):
    """Quando o cartão novo começa a pagar: hoje se há mensalidade vencida, recusada ou já no vencimento;
    senão, na data da próxima mensalidade em aberto (sem cobrança agora)."""
    from datetime import date

    if not sub.asaas_subscription_id or sub.card_refused_at:
        return date.today()
    open_payments = list(sub.payments.filter(status__in=OPEN_PAYMENT))
    if any(p.status == "OVERDUE" or (p.due_date and p.due_date <= date.today()) for p in open_payments):
        return date.today()
    dues = [p.due_date for p in open_payments if p.due_date]
    if dues:
        return min(dues)
    return sub.next_billing_date if sub.next_billing_date and sub.next_billing_date > date.today() else date.today()


def pay_with_card(sub: Subscription, *, actor) -> dict:
    """Pagar com cartão, trocar o cartão ou sair do Pix para o cartão: tudo pela página do Asaas."""
    from apps.payments import methods

    from .services import asaas_cycle, log_event, provider_description

    methods.check("recurring", Subscription.BillingType.CREDIT_CARD)
    with transaction.atomic():
        sub = _lock_open(sub, need_provider=False)
        if not sub.asaas_subscription_id and sub.billing_type != Subscription.BillingType.CREDIT_CARD:
            sub.billing_type = Subscription.BillingType.CREDIT_CARD
            sub.save(update_fields=["billing_type", "updated_at"])
        due = _card_due_date(sub)
        reuse = open_checkout_url(sub) if not sub.asaas_subscription_id else ""
    if reuse:
        return {"checkout_url": reuse, "message": "Abrindo a página segura do Asaas para o pagamento no cartão."}
    try:
        url = start_checkout(sub, description=provider_description(sub), cycle=asaas_cycle(sub), due=due)
    except AsaasError as exc:
        log_event(sub, "card_checkout_failed", error=str(exc))
        raise _provider_error(exc, "abrir a página de pagamento do Asaas") from exc
    audit(actor, "subscription_card_checkout", sub, changes={"from": sub.billing_type, "due": due.isoformat()})
    from datetime import date

    if due > date.today():
        message = (f"Abrindo a página segura do Asaas. Lá você cadastra o cartão; nada é cobrado agora e a próxima "
                   f"mensalidade sai nele em {due:%d/%m/%Y}.")
    else:
        message = "Abrindo a página segura do Asaas. Lá você paga a mensalidade em aberto com o cartão novo."
    return {"checkout_url": url, "message": message}


# ---------------- Ligação da assinatura criada pelo checkout ----------------


def find_checkout_subscription(payment_data: dict) -> Subscription | None:
    """Acha a nossa assinatura de uma cobrança que veio de uma assinatura do Asaas que ainda não conhecemos.

    O checkout do Asaas cria a assinatura sozinho e a documentação não garante que ela leve o nosso
    externalReference. Tentamos, nesta ordem: externalReference da cobrança, id do checkout na cobrança,
    a assinatura do Asaas consultada na hora e, por fim, cliente + valor entre os checkouts abertos."""
    from datetime import timedelta

    candidates = Subscription.objects.exclude(asaas_checkout_id="").filter(status__in=OPEN)
    ref = payment_data.get("externalReference") or ""
    if ref.startswith("subscription:"):
        found = candidates.filter(pk=ref.split(":", 1)[1]).first()
        if found:
            return found
    for key in ("checkoutSession", "checkout"):
        if payment_data.get(key):
            found = candidates.filter(asaas_checkout_id=payment_data[key]).first()
            if found:
                return found
    sub_id = payment_data.get("subscription")
    if sub_id:
        try:
            remote = get_client().get_subscription(sub_id)
        except AsaasError:
            remote = {}
        ref = remote.get("externalReference") or ""
        if ref.startswith("subscription:"):
            found = candidates.filter(pk=ref.split(":", 1)[1]).first()
            if found:
                return found
        if remote.get("checkoutSession"):
            found = candidates.filter(asaas_checkout_id=remote["checkoutSession"]).first()
            if found:
                return found
    customer = payment_data.get("customer")
    if not customer or payment_data.get("billingType") not in (None, "", "CREDIT_CARD"):
        return None
    from apps.payments.asaas import value_to_cents

    value = value_to_cents(payment_data.get("value") or 0)
    recent = candidates.filter(user__asaas_customer_id=customer,
                               checkout_expires_at__gte=timezone.now() - timedelta(days=2)).order_by("checkout_expires_at")
    for sub in recent:
        if sub.total_per_cycle_cents == value:
            return sub
    return None


def adopt_provider_subscription(sub: Subscription, payment_data: dict) -> Subscription:
    """Liga a assinatura que o checkout criou no Asaas à nossa e cancela a antiga lá, se houver.

    A cobrança nova assume o ciclo ainda não pago da cobrança antiga em aberto (mensalidade vencida, recusada ou a
    próxima já gerada). As cobranças antigas em aberto saem daqui como canceladas e o Asaas as apaga ao cancelar a
    assinatura antiga."""
    from .models import Cycle
    from .services import log_event

    new_id = payment_data["subscription"]
    with transaction.atomic():
        sub = Subscription.objects.select_for_update().get(pk=sub.pk)
        if sub.asaas_subscription_id == new_id:
            return sub
        old_id = sub.asaas_subscription_id or ""
        old_billing = sub.billing_type
        takeover = None
        if old_id:
            old_open = list(sub.payments.filter(status__in=OPEN_PAYMENT).exclude(external_subscription_id=new_id)
                            .order_by("due_date", "pk"))
            unpaid = [p.cycle_id for p in old_open if p.cycle_id]
            cycles = list(Cycle.objects.filter(pk__in=unpaid, paid_at__isnull=True).order_by("billing_date", "number"))
            if cycles:
                takeover = cycles[0]
                Cycle.objects.filter(pk__in=[c.pk for c in cycles[1:]]).update(status=Cycle.Status.CANCELED)
            for payment in old_open:
                payment.status = "DELETED"
                payment.cycle = None
                payment.save(update_fields=["status", "cycle", "updated_at"])
            if takeover:
                takeover.external_payment_id = payment_data["id"]
                if takeover.status == Cycle.Status.PAYMENT_FAILED:
                    takeover.status = Cycle.Status.AWAITING_PAYMENT
                takeover.save(update_fields=["external_payment_id", "status", "updated_at"])
        info = payment_data.get("creditCard") or {}
        sub.asaas_subscription_id = new_id
        sub.billing_type = Subscription.BillingType.CREDIT_CARD
        sub.card_last4 = str(info.get("creditCardNumber") or "")[-4:]
        sub.card_brand = str(info.get("creditCardBrand") or "")[:20]
        sub.card_refused_at = None
        sub.asaas_checkout_id = ""
        sub.checkout_expires_at = None
        sub.pix_auto_status = Subscription.PixAuto.NONE
        sub.pix_auto_authorization_id = ""
        if not old_id:
            from datetime import date

            due = payment_data.get("dueDate")
            sub.next_billing_date = date.fromisoformat(due[:10]) if due else date.today()
        sub.save(update_fields=["asaas_subscription_id", "billing_type", "card_last4", "card_brand", "card_refused_at",
                                "asaas_checkout_id", "checkout_expires_at", "pix_auto_status",
                                "pix_auto_authorization_id", "next_billing_date", "updated_at"])
        kind = "provider_subscription_created" if not old_id else (
            "card_changed" if old_billing == Subscription.BillingType.CREDIT_CARD else "billing_changed")
        log_event(sub, kind, provider_id=new_id, previous=old_id, to="CREDIT_CARD", last4=sub.card_last4,
                  via="asaas_checkout", **{"from": old_billing})
    if old_id:
        try:
            get_client().cancel_subscription(old_id)
        except AsaasError as exc:
            if exc.status != 404:
                raise_alert(OperationalAlert.Kind.PAYMENT, f"Cancele a assinatura antiga {old_id} no Asaas",
                            detail=f"O cliente da assinatura {sub.number} cadastrou um cartão novo na página do Asaas, "
                                   f"que criou a assinatura {new_id}. A antiga ({old_id}) não foi cancelada ({exc}) e "
                                   "pode cobrar em dobro. Cancele a antiga no painel do Asaas.",
                            obj=sub, dedupe_key=f"old-subscription:{old_id}")
    audit(None, "subscription_card_changed", sub, changes={"from": old_billing, "to": "CREDIT_CARD",
                                                           "last4": sub.card_last4, "provider": new_id})
    return sub
