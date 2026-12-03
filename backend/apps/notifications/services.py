"""E-mails transacionais (avisos necessários à execução do contrato; não dependem do opt-in de marketing).

Uso: `notify(OutboundEmail.Kind.ORDER_PAID, user, dedupe_key=..., **contexto)` dentro ou fora de transação.
A linha entra na fila na hora; o envio acontece logo após o commit e, se falhar, a rotina horária tenta de novo
(até MAX_ATTEMPTS). Uma falha de envio nunca derruba o fluxo que chamou (pagamento, expedição etc.).
"""

from __future__ import annotations

import logging
from datetime import timedelta

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.db import IntegrityError, transaction
from django.template.loader import render_to_string
from django.utils import timezone

from .models import OutboundEmail

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 5

SUBJECTS = {
    OutboundEmail.Kind.WELCOME: "Bem-vindo à Vila, {first_name}!",
    OutboundEmail.Kind.PASSWORD_RESET: "Redefina sua senha da PetVila",
    OutboundEmail.Kind.ORDER_PAID: "Pedido {order_number} confirmado",
    OutboundEmail.Kind.ORDER_CANCELED: "Pedido {order_number} cancelado",
    OutboundEmail.Kind.SUBSCRIPTION_STARTED: "Sua assinatura {subscription_name} está ativa",
    OutboundEmail.Kind.CYCLE_PAID: "Pagamento da assinatura {subscription_number} confirmado",
    OutboundEmail.Kind.PAYMENT_FAILED: "Não conseguimos cobrar sua assinatura {subscription_number}",
    OutboundEmail.Kind.SHIPPED: "{what} saiu para entrega",
    OutboundEmail.Kind.SUBSCRIPTION_CANCELED: "Cancelamento da assinatura {subscription_number}",
}


def money(cents: int | None) -> str:
    value = (cents or 0) / 100
    return "R$ " + f"{value:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def site_url(path: str = "") -> str:
    return settings.FRONTEND_URL.rstrip("/") + path


def first_name(user) -> str:
    return user.get_short_name() if user else ""


def notify(kind: str, user=None, *, to: str | None = None, dedupe_key: str | None = None,
           secret_context: dict | None = None, **context) -> OutboundEmail | None:
    """Enfileira um aviso e agenda o envio para depois do commit.

    `secret_context` (ex.: link de redefinição de senha) é usado só neste envio e não fica salvo no banco;
    por isso esse e-mail não é reenviado pela rotina.
    """
    to = to or (user.email if user else "")
    if not to:
        return None
    context = {"first_name": first_name(user), **context}
    try:
        with transaction.atomic():
            email = OutboundEmail.objects.create(
                user=user, to_email=to, kind=kind, context=context, dedupe_key=dedupe_key,
                retryable=not secret_context,
                subject=SUBJECTS[kind].format_map(_Default(context)),
            )
    except IntegrityError:
        return None  # já avisado (dedupe)
    transaction.on_commit(lambda: _safe_send(email.pk, secret_context))
    return email


class _Default(dict):
    def __missing__(self, key):
        return ""


def _safe_send(pk: int, secret_context: dict | None = None) -> None:
    try:
        send(OutboundEmail.objects.get(pk=pk), secret_context)
    except Exception:  # noqa: BLE001 - nunca derruba o fluxo de origem
        logger.exception("Falha inesperada ao enviar o e-mail %s", pk)


def render(email: OutboundEmail, secret_context: dict | None = None) -> tuple[str, str]:
    ctx = {
        **email.context,
        **(secret_context or {}),
        "subject": email.subject,
        "site_url": site_url(),
        "help_url": site_url("/ajuda"),
        "support_email": settings.EMAIL_REPLY_TO,
    }
    html = render_to_string(f"emails/{email.kind}.html", ctx)
    text = render_to_string(f"emails/{email.kind}.txt", ctx)
    return html, text


def send(email: OutboundEmail, secret_context: dict | None = None) -> bool:
    if email.status == OutboundEmail.Status.SENT:
        return True
    email.attempts += 1
    try:
        html, text = render(email, secret_context)
        message = EmailMultiAlternatives(
            subject=email.subject, body=text, from_email=settings.DEFAULT_FROM_EMAIL, to=[email.to_email],
            reply_to=[settings.EMAIL_REPLY_TO] if settings.EMAIL_REPLY_TO else None,
            headers={"Idempotency-Key": f"petvila-email-{email.pk}"},
        )
        message.attach_alternative(html, "text/html")
        message.send()
    except Exception as exc:  # noqa: BLE001
        email.error = f"{exc.__class__.__name__}: {exc}"[:2000]
        if email.attempts >= MAX_ATTEMPTS or not email.retryable:
            email.status = OutboundEmail.Status.FAILED
        email.save(update_fields=["attempts", "error", "status", "updated_at"])
        logger.warning("E-mail %s (%s) não enviado: %s", email.pk, email.kind, email.error)
        return False
    email.status = OutboundEmail.Status.SENT
    email.sent_at = timezone.now()
    email.error = ""
    email.provider_message_id = getattr(message, "provider_message_id", "") or ""
    email.save(update_fields=["attempts", "status", "sent_at", "error", "provider_message_id", "updated_at"])
    return True


def send_pending(limit: int = 200) -> dict:
    """Rotina: reenvia o que ficou na fila (provedor fora do ar, chave ausente etc.).

    Só tenta e-mails dos últimos 3 dias; aviso mais velho que isso não faz mais sentido.
    """
    since = timezone.now() - timedelta(days=3)
    qs = OutboundEmail.objects.filter(status=OutboundEmail.Status.PENDING, retryable=True, created_at__gte=since)
    sent = failed = 0
    for email in qs.order_by("created_at")[:limit]:
        if send(email):
            sent += 1
        else:
            failed += 1
    stale = OutboundEmail.objects.filter(status=OutboundEmail.Status.PENDING, created_at__lt=since).update(
        status=OutboundEmail.Status.FAILED, error="Expirado na fila sem envio.")
    return {"sent": sent, "failed": failed, "expired": stale}


# ---------------- Avisos de negócio ----------------


def _address_line(addr: dict | None) -> str:
    if not addr:
        return ""
    parts = [f"{addr.get('street', '')}, {addr.get('number', '')}".strip(", "), addr.get("complement", ""),
             addr.get("district", ""), f"{addr.get('city', '')}/{addr.get('state', '')}".strip("/"), addr.get("cep", "")]
    return " · ".join(p for p in parts if p)


def order_paid(order) -> None:
    lines = [{"name": line.product_name, "quantity": line.quantity, "total": money(line.total_cents)}
             for line in order.lines.all()]
    notify(OutboundEmail.Kind.ORDER_PAID, order.user, dedupe_key=f"order_paid:{order.pk}",
           order_number=order.number, lines=lines, subtotal=money(order.subtotal_cents),
           discount=money(order.discount_cents) if order.discount_cents else "",
           credit=money(order.credit_cents) if order.credit_cents else "",
           shipping=money(order.shipping_cents) if order.shipping_cents else "Grátis",
           total=money(order.total_cents - order.credit_cents), eta_days=order.eta_days,
           address=_address_line(order.shipping_address), url=site_url("/minha-vila/pedidos"))


def order_canceled(order, reason: str) -> None:
    notify(OutboundEmail.Kind.ORDER_CANCELED, order.user, dedupe_key=f"order_canceled:{order.pk}",
           order_number=order.number, reason=reason, url=site_url("/loja"))


def _subscription_name(sub) -> str:
    if sub.kind == "food" and sub.sku_id:
        return f"de ração {sub.sku.display_name}"
    plan = sub.plan.name if sub.plan_id else "Club"
    return f"{plan} do {sub.dog.name}" if sub.dog_id else plan


def cycle_paid(cycle, payment) -> None:
    sub = cycle.subscription
    first = not sub.cycles.filter(paid_at__isnull=False).exclude(pk=cycle.pk).exists()
    kind = OutboundEmail.Kind.SUBSCRIPTION_STARTED if first else OutboundEmail.Kind.CYCLE_PAID
    notify(kind, sub.user, dedupe_key=f"cycle_paid:{cycle.pk}",
           subscription_number=sub.number, subscription_name=_subscription_name(sub), is_food=sub.kind == "food",
           dog_name=sub.dog.name if sub.dog_id else "", value=money(payment.value_cents),
           next_billing=sub.next_billing_date.strftime("%d/%m/%Y") if sub.next_billing_date else "",
           commitment_months=sub.commitment_months or 0, url=site_url("/minha-vila/assinaturas"))


def payment_failed(sub, payment) -> None:
    notify(OutboundEmail.Kind.PAYMENT_FAILED, sub.user, dedupe_key=f"payment_failed:{payment.external_id}",
           subscription_number=sub.number, subscription_name=_subscription_name(sub), value=money(payment.value_cents),
           invoice_url=payment.invoice_url or "", url=site_url("/minha-vila/pagamentos"))


def shipped(shipment) -> None:
    if shipment.order_id:
        what, ref = f"Seu pedido {shipment.order.number}", shipment.order.number
    elif shipment.cycle_id:
        sub = shipment.cycle.subscription
        what = f"O box do {sub.dog.name}" if sub.dog_id and sub.kind == "kit" else "Sua entrega da assinatura"
        ref = shipment.cycle.code
    else:
        what, ref = "Sua entrega", shipment.number
    notify(OutboundEmail.Kind.SHIPPED, shipment.user, dedupe_key=f"shipped:{shipment.pk}",
           what=what, reference=ref, carrier=shipment.carrier, tracking_code=shipment.tracking_code,
           tracking_url=shipment.tracking_url or "", is_resend=bool(shipment.resend_of_id),
           address=_address_line(shipment.shipping_address), url=site_url("/minha-vila/entregas"))


def subscription_canceled(sub, message: str) -> None:
    effective = sub.cancel_effective_date
    notify(OutboundEmail.Kind.SUBSCRIPTION_CANCELED, sub.user,
           dedupe_key=f"subscription_canceled:{sub.pk}:{effective or ''}",
           subscription_number=sub.number, subscription_name=_subscription_name(sub), message=message,
           effective=effective.strftime("%d/%m/%Y") if effective else "", url=site_url("/minha-vila/assinaturas"))
