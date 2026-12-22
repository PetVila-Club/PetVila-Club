"""
Pagamentos (PAG-01/02/03).

- Webhooks são deduplicados pelo ID do evento e o estado nunca regride (evento atrasado é registrado e ignorado).
- A liberação (pedido pago, ciclo pago) acontece uma única vez, protegida por SELECT FOR UPDATE.
- Estornos são idempotentes e limitados ao valor efetivamente capturado.
"""

from __future__ import annotations

import logging
from datetime import date, timedelta

from django.db import IntegrityError, models, transaction
from django.utils import timezone

from apps.core.exceptions import DomainError
from apps.core.models import OperationalAlert
from apps.core.services import Roles, audit, get_setting, has_role, raise_alert, require_role

from .asaas import AsaasError, get_client, value_to_cents
from .models import PAID_STATUSES, STATUS_RANK, Payment, PaymentEvent, Refund

logger = logging.getLogger(__name__)


def ensure_customer(user) -> str:
    if user.asaas_customer_id:
        return user.asaas_customer_id
    if not user.cpf:
        raise DomainError("Informe seu CPF em Minha Vila > Meus dados para concluir o pagamento.", code="cpf_required")
    try:
        data = get_client().create_customer(name=user.full_name, cpf_cnpj=user.cpf, email=user.email,
                                            phone=user.phone, external_reference=f"user:{user.pk}")
    except AsaasError as exc:
        raise DomainError(f"Não foi possível registrar o cliente no provedor de pagamento: {exc}", code="provider_error",
                          status_code=502) from exc
    user.asaas_customer_id = data["id"]
    user.save(update_fields=["asaas_customer_id"])
    return user.asaas_customer_id


def _fill_pix(payment: Payment) -> None:
    if payment.billing_type != "PIX" or payment.pix_payload:
        return
    try:
        qr = get_client().get_pix_qr_code(payment.external_id)
    except AsaasError:
        logger.info("QR Pix ainda indisponível para %s", payment.external_id)
        return
    payment.pix_payload = qr.get("payload", "")
    payment.pix_qr_image = qr.get("encodedImage", "")
    payment.save(update_fields=["pix_payload", "pix_qr_image", "updated_at"])


def register_provider_payment(data: dict, *, user, purpose: str, order=None, subscription=None) -> Payment:
    """Cria (ou recupera) o registro local de uma cobrança devolvida pelo Asaas."""
    payment, _ = Payment.objects.get_or_create(
        external_id=data["id"],
        defaults=dict(
            purpose=purpose,
            user=user,
            order=order,
            subscription=subscription,
            external_subscription_id=data.get("subscription") or "",
            billing_type=data.get("billingType", ""),
            status=data.get("status", "PENDING"),
            value_cents=value_to_cents(data.get("value", 0)),
            net_value_cents=value_to_cents(data["netValue"]) if data.get("netValue") is not None else None,
            due_date=date.fromisoformat(data["dueDate"]) if data.get("dueDate") else None,
            invoice_url=data.get("invoiceUrl") or "",
            bank_slip_url=data.get("bankSlipUrl") or "",
        ),
    )
    if subscription is not None and payment.cycle_id is None:
        from apps.subscriptions.services import get_or_create_cycle_for_payment

        get_or_create_cycle_for_payment(payment)
    _fill_pix(payment)
    return payment


def return_url(ref: str) -> str:
    """Página da loja para onde o Asaas devolve o cliente depois do pagamento (sem confirmar nada sozinha)."""
    from django.conf import settings

    if not getattr(settings, "ASAAS_RETURN_REDIRECT", True):
        return ""
    return settings.FRONTEND_URL.rstrip("/") + f"/pagamento/concluido?ref={ref}"


def call_with_return(create, *, callback_url: str, **kwargs) -> dict:
    """Cria a cobrança pedindo ao Asaas para devolver o cliente à loja depois de pagar.

    O Asaas só aceita a volta para o domínio cadastrado em Minha Conta > Informações. Se recusar, cria de novo
    sem a volta (o cliente fica na página do Asaas, como antes) e avisa a equipe uma vez."""
    if not callback_url:
        return create(**kwargs)
    try:
        return create(callback_url=callback_url, **kwargs)
    except AsaasError as exc:
        if exc.status != 400:
            raise
        logger.warning("Asaas recusou a volta automática (%s); criando sem ela", exc)
        raise_alert(OperationalAlert.Kind.INTEGRATION, "O Asaas recusou a volta automática para a loja",
                    detail=f"Erro do Asaas: {exc}. Confira se o site da loja (petvilaclub.com.br) está em Asaas › "
                           "Minha Conta › Informações. Enquanto isso, as cobranças saem sem a volta automática.",
                    dedupe_key="asaas-callback-refused")
        return create(**kwargs)


def create_order_payment(order) -> Payment:
    existing = order.payments.exclude(status="DELETED").first()
    if existing:
        return existing
    customer = ensure_customer(order.user)
    due = date.today() + timedelta(days=3 if order.billing_type == "BOLETO" else 1)
    data = call_with_return(
        get_client().create_payment, callback_url=return_url(f"order-{order.pk}"),
        customer=customer, billing_type=order.billing_type, value_cents=order.total_cents - order.credit_cents, due_date=due,
        description=f"PetVila Club · pedido {order.number}", external_reference=f"order:{order.pk}",
    )
    return register_provider_payment(data, user=order.user, purpose=Payment.Purpose.ORDER, order=order)


def change_order_billing(order, billing_type: str, *, actor) -> Payment:
    """Troca cartão ↔ Pix de um pedido ainda não pago: cancela a cobrança antiga no Asaas e gera outra.

    Antes de cancelar, confere no Asaas se a cobrança antiga já foi paga (aí não troca). A cobrança antiga
    fica Cancelada aqui antes do aviso do Asaas chegar, para o aviso não cancelar o pedido."""
    from apps.orders.models import Order
    from apps.orders.services import BILLING_TYPES

    if billing_type not in BILLING_TYPES:
        raise DomainError("Na loja, o pagamento é por cartão de crédito ou Pix.", code="billing_not_allowed")
    from . import methods

    methods.check("store", billing_type)
    with transaction.atomic():
        order = Order.objects.select_for_update().get(pk=order.pk)
        if order.status != Order.Status.PENDING_PAYMENT:
            raise DomainError("Este pedido não está mais aguardando pagamento.", code="order_not_pending")
        if order.expires_at and order.expires_at < timezone.now():
            raise DomainError("O prazo para pagar este pedido acabou. Faça um novo pedido.", code="order_expired")
        current = order.payments.exclude(status="DELETED").order_by("-created_at").first()
        if current and current.billing_type == billing_type:
            return current
        if current:
            if current.is_paid:
                raise DomainError("Este pedido já foi pago.", code="already_paid")
            try:
                remote = get_client().get_payment(current.external_id)
            except AsaasError as exc:
                raise DomainError("Não conseguimos falar com o provedor de pagamento agora. Tente de novo em instantes.",
                                  status_code=502) from exc
            if _provider_status(remote) in PAID_STATUSES or _provider_status(remote) == "AWAITING_RISK_ANALYSIS":
                apply_status(current, _provider_status(remote), remote)
                return current  # já pago (ou em análise): grava a novidade e não troca
            try:
                get_client().delete_payment(current.external_id)
            except AsaasError as exc:
                if exc.status != 404:
                    raise DomainError(f"O provedor não deixou cancelar a cobrança anterior: {exc}", status_code=502) from exc
            current.status = "DELETED"
            current.save(update_fields=["status", "updated_at"])
        old = order.billing_type
        order.billing_type = billing_type
        order.save(update_fields=["billing_type", "updated_at"])
        # Ainda com o pedido travado: dois cliques seguidos não geram duas cobranças.
        try:
            payment, failure = create_order_payment(order), None
        except (AsaasError, DomainError) as exc:
            payment, failure = None, exc  # a cobrança antiga já saiu; o pedido fica sem cobrança até tentar de novo
    audit(actor, "order_billing_changed", order, changes={"from": old, "to": billing_type, "ok": payment is not None})
    if failure is not None:
        message = failure.message if isinstance(failure, DomainError) else str(failure)
        raise DomainError(f"Não conseguimos gerar a nova cobrança agora: {message}. Tente de novo em instantes; "
                          "nenhum valor foi cobrado.", code="payment_creation_failed", status_code=502) from failure
    return payment


# ---------------- Webhook ----------------


def _event_id(payload: dict) -> str:
    if payload.get("id"):
        return str(payload["id"])
    pay = payload.get("payment") or {}
    return f"{payload.get('event')}:{pay.get('id')}:{pay.get('status')}"


def _status_from_event(event_type: str, payment_data: dict) -> str:
    if event_type == "PAYMENT_DELETED":
        return "DELETED"
    if event_type == "PAYMENT_RESTORED":
        return payment_data.get("status") or "PENDING"
    return payment_data.get("status") or "PENDING"


def _notify_pix_due(sub, payment: Payment) -> None:
    """Mensalidade por Pix sem débito automático: manda o Pix do mês ao cliente (a 1ª é paga no checkout)."""
    if (payment.billing_type != "PIX" or payment.is_paid or payment.status not in ("PENDING", "OVERDUE")
            or sub.pix_auto_active or sub.status in ("canceled", "ended")):
        return
    if not sub.cycles.filter(paid_at__isnull=False).exists():
        return
    from apps.notifications import services as emails

    emails.subscription_pix_due(sub, payment)


def _resolve_unknown_payment(payment_data: dict) -> Payment | None:
    """Webhook pode chegar antes de gravarmos a resposta da API: resolve pelo externalReference."""
    from apps.orders.models import Order
    from apps.subscriptions.models import Subscription

    ref = payment_data.get("externalReference") or ""
    sub_id = payment_data.get("subscription")
    if sub_id:
        sub = Subscription.objects.filter(asaas_subscription_id=sub_id).first()
        if sub is None:
            # Assinatura criada pelo checkout de cartão do Asaas (1º pagamento, troca de cartão ou Pix → cartão).
            from apps.subscriptions.billing_change import adopt_provider_subscription, find_checkout_subscription

            sub = find_checkout_subscription(payment_data)
            if sub is not None:
                sub = adopt_provider_subscription(sub, payment_data)
        if sub is None and ref.startswith("subscription:"):
            sub = Subscription.objects.filter(pk=ref.split(":", 1)[1]).first()
        if sub:
            payment = register_provider_payment(payment_data, user=sub.user, purpose=Payment.Purpose.SUBSCRIPTION,
                                                subscription=sub)
            _notify_pix_due(sub, payment)
            return payment
    if ref.startswith("boxchange:"):
        from apps.subscriptions.models import BoxChange

        change = BoxChange.objects.filter(pk=ref.split(":", 1)[1]).select_related("subscription").first()
        if change:
            payment = register_provider_payment(payment_data, user=change.subscription.user, purpose=Payment.Purpose.ADJUSTMENT)
            BoxChange.objects.filter(pk=change.pk, adjustment_payment__isnull=True).update(adjustment_payment=payment)
            return payment
    if ref.startswith("order:"):
        order = Order.objects.filter(pk=ref.split(":", 1)[1]).first()
        if order:
            return register_provider_payment(payment_data, user=order.user, purpose=Payment.Purpose.ORDER, order=order)
    return None


def process_event(payload: dict) -> str:
    event_type = payload.get("event", "")
    event_id = _event_id(payload)
    payment_data = payload.get("payment") or {}
    from apps.subscriptions import pix_auto

    payment_external_id = payment_data.get("id", "") or pix_auto.payment_id_of(payload)
    try:
        with transaction.atomic():
            event = PaymentEvent.objects.create(external_event_id=event_id, event_type=event_type,
                                                payment_external_id=payment_external_id, payload=payload)
    except IntegrityError:
        return "duplicate"
    try:
        result = _dispatch(event_type, payload)
        event.result = result
    except Exception as exc:  # registra e deixa para reprocessar pelo painel
        logger.exception("Falha ao processar evento %s", event_id)
        event.error = f"{exc.__class__.__name__}: {exc}"
        result = "error"
        raise_alert(OperationalAlert.Kind.INTEGRATION, f"Falha ao processar evento {event_type}",
                    detail=event.error, obj=event, dedupe_key=f"event-error:{event.pk}")
    event.processed_at = timezone.now()
    event.save(update_fields=["result", "error", "processed_at"])
    return result


def reprocess_event(event: PaymentEvent) -> str:
    result = _dispatch(event.event_type, event.payload)
    event.result = f"reprocessed:{result}"
    event.error = ""
    event.processed_at = timezone.now()
    event.save(update_fields=["result", "error", "processed_at"])
    return result


def _dispatch(event_type: str, payload: dict) -> str:
    """Eventos de cobrança (PAYMENT_*) ou do Pix Automático (PIX_AUTOMATIC_RECURRING_*), que não trazem `payment`."""
    from apps.subscriptions import pix_auto

    if pix_auto.is_pix_auto_event(event_type):
        return pix_auto.apply_event(event_type, payload)
    return _apply_event(event_type, payload.get("payment") or {})


@transaction.atomic
def _apply_event(event_type: str, payment_data: dict) -> str:
    if not payment_data.get("id"):
        return "ignored:no_payment"
    payment = Payment.objects.select_for_update().filter(external_id=payment_data["id"]).first()
    if payment is None:
        _resolve_unknown_payment(payment_data)
        payment = Payment.objects.select_for_update().filter(external_id=payment_data["id"]).first()
    if payment is None:
        raise_alert(OperationalAlert.Kind.RECONCILIATION, f"Cobrança desconhecida {payment_data['id']}",
                    detail=f"Evento {event_type} sem pedido ou assinatura correspondente.",
                    dedupe_key=f"unknown-payment:{payment_data['id']}")
        return "unknown_payment"
    result = apply_status(payment, _status_from_event(event_type, payment_data), payment_data,
                          refund_event=event_type in REFUND_EVENTS)
    if event_type == "PAYMENT_CREDIT_CARD_CAPTURE_REFUSED" and payment.subscription_id and not payment.is_paid:
        # O Asaas ainda tenta de novo, então o status não muda; o aviso sai já na primeira recusa.
        from apps.subscriptions.billing_change import on_card_refused

        refused = on_card_refused(payment)
        result = refused if result == "noop" else f"{result}+{refused}"
    return result


def apply_status(payment: Payment, new_status: str, payment_data: dict | None = None, *, refund_event: bool = False) -> str:
    payment_data = payment_data or {}
    refund_result = sync_provider_refunds(payment, payment_data, fetch=refund_event or new_status == "REFUNDED")
    result = _apply_status(payment, new_status, payment_data)
    if not refund_result:
        return result
    if result == "noop" or result.startswith("ignored"):
        return refund_result
    return f"{result}+{refund_result}"


def _apply_status(payment: Payment, new_status: str, payment_data: dict) -> str:
    old_status = payment.status
    old_rank = STATUS_RANK.get(old_status, 0)
    new_rank = STATUS_RANK.get(new_status, 0)
    payment.last_event_at = timezone.now()

    if "value" in payment_data and not payment_data.get("refunds"):
        reported = value_to_cents(payment_data["value"])
        if reported != payment.value_cents:
            raise_alert(OperationalAlert.Kind.RECONCILIATION, f"Valor divergente na cobrança {payment.external_id}",
                        detail=f"Esperado {payment.value_cents}, provedor informou {reported}.", obj=payment,
                        dedupe_key=f"value-mismatch:{payment.external_id}:{reported}")
    if payment_data.get("netValue") is not None:
        payment.net_value_cents = value_to_cents(payment_data["netValue"])

    if new_status != old_status and new_rank < old_rank:
        payment.save(update_fields=["last_event_at", "net_value_cents", "updated_at"])
        return f"ignored:late_event({new_status}<{old_status})"
    needs_release = new_status in PAID_STATUSES and payment.confirmed_at is None
    if new_status == old_status and not needs_release:
        payment.save(update_fields=["last_event_at", "net_value_cents", "updated_at"])
        return "noop"

    payment.status = new_status
    payment.save()

    if new_status in PAID_STATUSES and payment.confirmed_at is None:
        payment.confirmed_at = timezone.now()
        payment.paid_billing_type = str(payment_data.get("billingType") or "")[:20]
        if payment_data.get("value") is not None:
            payment.paid_value_cents = value_to_cents(payment_data["value"])
        payment.save(update_fields=["confirmed_at", "paid_billing_type", "paid_value_cents"])
        _on_paid(payment)
        return "paid"
    if new_status == "OVERDUE":
        _on_overdue(payment)
        return "overdue"
    if new_status == "REFUNDED":
        missing = payment.value_cents - payment.refunded_cents - _pending_refunds_cents(payment)
        if missing > 0:
            # Estorno total sem a lista de estornos do Asaas: registra a diferença para o histórico e o DRE.
            _record_provider_refund(payment, missing, "", total_key=payment.value_cents)
        _on_refunded(payment)
        return "refunded"
    if new_status == "DELETED":
        _on_deleted(payment)
        return "deleted"
    if new_status.startswith("CHARGEBACK"):
        raise_alert(OperationalAlert.Kind.RECONCILIATION, f"Contestação na cobrança {payment.external_id}",
                    obj=payment, dedupe_key=f"chargeback:{payment.external_id}")
    return f"status:{new_status}"


# ---------------- Conciliação com o Asaas (webhook perdido) ----------------

OPEN_STATUSES = ("PENDING", "OVERDUE", "AWAITING_RISK_ANALYSIS")


def _provider_status(data: dict) -> str:
    if data.get("deleted"):
        return "DELETED"
    return data.get("status") or "PENDING"


def sync_payment(payment: Payment, *, refund_check: bool = False) -> str:
    """Consulta a cobrança no Asaas e aplica a situação, como se o webhook tivesse chegado.

    Retorna o resultado de apply_status, ou "error" se o Asaas não respondeu (nada muda)."""
    try:
        data = get_client().get_payment(payment.external_id)
    except AsaasError as exc:
        logger.warning("Conciliação: não consultou %s (%s)", payment.external_id, exc)
        return "error"
    with transaction.atomic():
        locked = Payment.objects.select_for_update().get(pk=payment.pk)
        result = apply_status(locked, _provider_status(data), data, refund_event=refund_check)
    if result == "paid":
        raise_alert(OperationalAlert.Kind.RECONCILIATION, f"Pagamento confirmado pela conciliação: {payment.external_id}",
                    detail="O aviso (webhook) do Asaas não chegou; a loja consultou o Asaas e confirmou o pagamento. "
                           "Confira em Asaas › Integrações › Webhooks se a fila está ativa.",
                    obj=payment, dedupe_key=f"reconciled-paid:{payment.external_id}")
    return result


def reconcile_open_payments(*, limit: int = 100, max_age_days: int = 45) -> dict:
    """Rotina horária: consulta no Asaas as cobranças ainda em aberto aqui.

    Só as que já deviam ter notícia: criadas há mais de 30 min e com vencimento até amanhã."""
    now = timezone.now()
    qs = (Payment.objects.filter(status__in=OPEN_STATUSES, created_at__lte=now - timezone.timedelta(minutes=30),
                                 created_at__gte=now - timezone.timedelta(days=max_age_days))
          .exclude(due_date__gt=timezone.localdate() + timezone.timedelta(days=1))
          .order_by("last_event_at", "created_at")[:limit])
    summary = {"checked": 0, "paid": 0, "changed": 0, "failed": 0}
    for payment in qs:
        summary["checked"] += 1
        result = sync_payment(payment)
        if result == "error":
            summary["failed"] += 1
        elif result == "paid":
            summary["paid"] += 1
        elif result not in ("noop",) and not result.startswith("ignored"):
            summary["changed"] += 1
    return summary


# ---------------- Estornos feitos direto no Asaas ----------------

REFUND_EVENTS = {"PAYMENT_REFUNDED", "PAYMENT_PARTIALLY_REFUNDED", "PAYMENT_REFUND_IN_PROGRESS"}
# Estornos do Asaas que não devolveram dinheiro (o resto conta: DONE e os ainda em processamento).
_REFUND_NOT_COUNTED = {"CANCELLED", "CANCELED", "DENIED", "REFUSED", "FAILED"}


def _provider_refunds(payment: Payment, payment_data: dict, fetch: bool) -> list[dict] | None:
    refunds = payment_data.get("refunds")
    if refunds is None and fetch:
        try:
            refunds = get_client().get_payment(payment.external_id).get("refunds")
        except AsaasError as exc:
            logger.warning("Estorno: não consultou %s (%s)", payment.external_id, exc)
            return None
    if refunds is None:
        return None
    return [r for r in refunds if isinstance(r, dict) and (r.get("status") or "").upper() not in _REFUND_NOT_COUNTED]


def _pending_refunds_cents(payment: Payment) -> int:
    """Estornos pedidos pelo /admin que o Asaas já pode estar avisando, mas ainda não foram somados aqui."""
    return sum(r.value_cents for r in payment.refunds.filter(status=Refund.Status.REQUESTED))


def _record_provider_refund(payment: Payment, value_cents: int, description: str, *, total_key: int) -> Refund:
    refund, created = Refund.objects.get_or_create(
        idempotency_key=f"asaas:{payment.external_id}:{total_key}",
        defaults=dict(payment=payment, value_cents=value_cents, status=Refund.Status.DONE, requested_by=None,
                      reason=("Estorno feito direto no Asaas" + (f": {description}" if description else ""))[:500]),
    )
    if created:
        payment.refunded_cents = min(payment.value_cents, payment.refunded_cents + value_cents)
        payment.save(update_fields=["refunded_cents", "updated_at"])
        audit(None, "refund_from_provider", refund, reason=refund.reason, changes={"value_cents": value_cents})
        _alert_refunded_box(payment)
    return refund


def sync_provider_refunds(payment: Payment, payment_data: dict, *, fetch: bool = False) -> str:
    """Registra aqui os estornos que o Asaas informa e a loja ainda não conhece (feitos no painel do Asaas).

    Compara o total devolvido no Asaas com o que já está registrado (inclusive estornos do /admin ainda em
    andamento) e grava só a diferença. Chamar com a cobrança travada (select_for_update)."""
    refunds = _provider_refunds(payment, payment_data, fetch)
    if refunds is None:
        return ""
    provider_total = min(payment.value_cents, sum(value_to_cents(r.get("value") or 0) for r in refunds))
    missing = provider_total - payment.refunded_cents - _pending_refunds_cents(payment)
    if missing <= 0:
        return ""
    descriptions = "; ".join(sorted({(r.get("description") or "").strip() for r in refunds} - {""}))
    _record_provider_refund(payment, missing, descriptions, total_key=provider_total)
    if payment.refunded_cents < payment.value_cents:
        raise_alert(OperationalAlert.Kind.RECONCILIATION, f"Estorno parcial feito no Asaas: {payment.external_id}",
                    detail=f"Devolvidos {missing / 100:.2f} direto no Asaas. O estorno foi registrado na cobrança; "
                           "confira se o pedido precisa de ajuste (itens, estoque, envio).",
                    obj=payment, dedupe_key=f"provider-refund:{payment.external_id}:{provider_total}")
    return "refund_registered"


def reconcile_refunds(*, limit: int = 60, max_age_days: int = 120) -> dict:
    """Rotina horária: confere no Asaas se cobranças pagas ganharam estorno feito fora da loja.

    Cada cobrança paga é consultada no máximo uma vez por dia. Cobranças com aviso de estorno ainda sem
    estorno registrado (webhook que chegou antes desta correção) entram na frente."""
    now = timezone.now()
    flagged = set(PaymentEvent.objects.filter(event_type__in=REFUND_EVENTS).values_list("payment_external_id", flat=True))
    base = Payment.objects.filter(confirmed_at__gte=now - timezone.timedelta(days=max_age_days),
                                  refunded_cents__lt=models.F("value_cents"))
    urgent = list(base.filter(external_id__in=flagged, refunded_cents=0)
                  .filter(models.Q(last_event_at__isnull=True) | models.Q(last_event_at__lte=now - timezone.timedelta(minutes=50)))[:limit])
    routine = list(base.exclude(pk__in=[p.pk for p in urgent])
                   .filter(models.Q(last_event_at__isnull=True) | models.Q(last_event_at__lte=now - timezone.timedelta(days=1)))
                   .order_by("last_event_at")[: max(0, limit - len(urgent))])
    summary = {"checked": 0, "refunds": 0, "failed": 0}
    for payment in urgent + routine:
        summary["checked"] += 1
        result = sync_payment(payment, refund_check=True)
        if result == "error":
            summary["failed"] += 1
        elif "refund" in result:
            summary["refunds"] += 1
    return summary


def _on_paid(payment: Payment) -> None:
    if payment.order_id:
        from apps.orders.services import mark_order_paid

        mark_order_paid(payment.order_id, payment)
    elif payment.subscription_id:
        from apps.subscriptions.services import on_cycle_paid

        on_cycle_paid(payment)
    elif payment.purpose == Payment.Purpose.ADJUSTMENT:
        from apps.subscriptions.box_change import on_adjustment_paid

        on_adjustment_paid(payment)


def _on_overdue(payment: Payment) -> None:
    if payment.subscription_id:
        from apps.subscriptions.services import on_cycle_overdue

        on_cycle_overdue(payment)


def _alert_refunded_box(payment: Payment) -> None:
    """Estorno (daqui ou do Asaas) de um box que ainda não saiu: avisa a operação antes que ele seja enviado."""
    from apps.logistics.models import Shipment
    from apps.logistics.services import UNSHIPPED, box_alert_key, box_payment
    from apps.subscriptions.models import Cycle

    if not payment.cycle_id or payment.purpose != Payment.Purpose.SUBSCRIPTION:
        return
    cycle = Cycle.objects.select_related("subscription").get(pk=payment.cycle_id)
    waiting = (Cycle.Status.PAID, Cycle.Status.CURATION, Cycle.Status.APPROVED, Cycle.Status.RESERVED, Cycle.Status.PICKING)
    if cycle.subscription.kind != "kit" or cycle.status not in waiting:
        return
    shipment = Shipment.objects.filter(cycle=cycle, resend_of=None).first()
    if shipment is not None and shipment.status not in UNSHIPPED:
        return
    full = box_payment(cycle)["full"]
    if shipment is not None:
        todo = (f"O envio está bloqueado. Abra Expedição, card {shipment.number}, e use Cancelar expedição." if full
                else f"Confira se o box ainda deve sair (Expedição, card {shipment.number}).")
    else:
        todo = "O box ainda está na Curadoria. " + ("Rejeite o kit para ele não seguir." if full else "Confira se ele deve seguir.")
    raise_alert(OperationalAlert.Kind.LOGISTICS,
                f"Box {cycle.code} {'estornado' if full else 'com estorno parcial'} e ainda não enviado",
                detail=todo + " O estorno não cancela a assinatura.", obj=shipment or cycle,
                dedupe_key=box_alert_key(cycle.pk, full))


def _on_refunded(payment: Payment) -> None:
    _alert_refunded_box(payment)
    if payment.order_id:
        from apps.orders.models import Order

        Order.objects.filter(pk=payment.order_id).update(status=Order.Status.REFUNDED)


def _on_deleted(payment: Payment) -> None:
    if payment.order_id:
        from apps.orders.services import cancel_unpaid_order

        cancel_unpaid_order(payment.order_id, reason="Cobrança cancelada no provedor")
    elif payment.cycle_id:
        from apps.subscriptions.models import Cycle

        Cycle.objects.filter(pk=payment.cycle_id, status__in=[Cycle.Status.AWAITING_PAYMENT, Cycle.Status.PAYMENT_FAILED]).update(
            status=Cycle.Status.CANCELED
        )


# ---------------- Estornos ----------------


def request_refund(payment: Payment, value_cents: int, *, actor, reason: str, key: str) -> Refund:
    require_role(actor, Roles.FINANCEIRO, Roles.GESTOR)
    if not reason.strip():
        raise DomainError("Estorno exige motivo.")
    if value_cents <= 0:
        raise DomainError("Valor de estorno inválido.")
    existing = Refund.objects.filter(idempotency_key=key).first()
    if existing:
        return existing
    if not has_role(actor, Roles.GESTOR):
        limit = int(get_setting("refund_limit_cents_financeiro"))
        if value_cents > limit:
            raise DomainError(f"Estorno acima da alçada do financeiro ({limit / 100:.2f}). Solicite a um gestor.", code="over_limit")
    with transaction.atomic():
        locked = Payment.objects.select_for_update().get(pk=payment.pk)
        if not locked.is_paid and locked.status != "REFUNDED":
            raise DomainError("Só é possível estornar cobrança paga.")
        captured = locked.value_cents
        pending = sum(r.value_cents for r in locked.refunds.filter(status=Refund.Status.REQUESTED))
        if locked.refunded_cents + pending + value_cents > captured:
            raise DomainError("O total devolvido não pode superar o valor capturado.", code="refund_exceeds_capture")
        refund = Refund.objects.create(payment=locked, value_cents=value_cents, reason=reason, idempotency_key=key,
                                       requested_by=actor)
    try:
        get_client().refund_payment(payment.external_id, value_cents, reason)
    except AsaasError as exc:
        refund.status = Refund.Status.FAILED
        refund.error = str(exc)
        refund.save(update_fields=["status", "error", "updated_at"])
        raise_alert(OperationalAlert.Kind.RECONCILIATION, f"Falha no estorno da cobrança {payment.external_id}",
                    detail=str(exc), obj=refund)
        raise DomainError(f"O provedor recusou o estorno: {exc}", status_code=502) from exc
    with transaction.atomic():
        locked = Payment.objects.select_for_update().get(pk=payment.pk)
        locked.refunded_cents += value_cents
        locked.save(update_fields=["refunded_cents", "updated_at"])
        refund.status = Refund.Status.DONE
        refund.save(update_fields=["status", "updated_at"])
        _alert_refunded_box(locked)
    audit(actor, "refund_executed", refund, reason=reason, changes={"value_cents": value_cents})
    return refund
