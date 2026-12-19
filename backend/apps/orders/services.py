"""Checkout da loja avulsa (CHK-01/02/03, LOJ-02, EST-01)."""

from __future__ import annotations

from datetime import timedelta

from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.core.exceptions import ConflictError, DomainError
from apps.core.models import OperationalAlert
from apps.core.services import audit, get_setting, raise_alert
from apps.inventory import services as stock
from apps.payments.asaas import AsaasError

from .models import Order, OrderLine, StoreCreditEntry
from .pricing import build_quote

# Compra avulsa da loja: cartão de crédito ou Pix (regra de 13/11/2026; boleto saiu).
BILLING_TYPES = {"PIX", "CREDIT_CARD"}
MIN_PROVIDER_CHARGE_CENTS = 500  # menor cobrança aceita pelo Asaas
STORE_TERMS_VERSION = "2026-11-01"


CHARGE_FAILED_REASON = "Falha ao gerar cobrança"


def checkout_store(user, *, items: list[dict], address_id: int, billing_type: str, expected_total_cents: int,
                   accept_terms: bool, idempotency_key: str, ip: str = "", subscription_key: str = "",
                   use_credit: bool = False, coupon_code: str = "", shipping_service_id=None, card=None) -> Order:
    if not idempotency_key or len(idempotency_key) > 120:
        raise DomainError("Chave de idempotência ausente ou inválida.")
    existing = Order.objects.filter(user=user, idempotency_key=idempotency_key).first()
    if existing:
        return existing  # CHK-03: repetir a solicitação não cria nova compra
    if billing_type not in BILLING_TYPES:
        raise DomainError("Na loja, o pagamento é por cartão de crédito ou Pix.", code="billing_not_allowed")
    from apps.payments import methods

    methods.check("store", billing_type)
    if not accept_terms:
        raise DomainError("É preciso aceitar as condições da compra.")
    if not user.cpf:
        raise DomainError("Informe seu CPF em Minha Vila > Meus dados para concluir o pagamento.", code="cpf_required")
    address = user.addresses.filter(pk=address_id).first()
    if address is None:
        raise DomainError("Endereço não encontrado.")

    quote = build_quote(user, items, address.cep_digits, subscription_key=subscription_key, coupon_code=coupon_code,
                        shipping_service_id=shipping_service_id)
    if quote.coupon and quote.coupon.error:
        raise ConflictError(quote.coupon.error, code="coupon_invalid", data={"quote": quote.as_dict()})
    if quote.problems:
        raise ConflictError(" ".join(quote.problems), code="quote_problems", data={"quote": quote.as_dict()})
    if quote.total_cents != expected_total_cents:
        # LOJ-02: total mudou (ex.: perdeu elegibilidade de assinante). Exige ciência antes de cobrar.
        raise ConflictError("Os valores foram atualizados. Confira o novo total antes de confirmar.",
                            code="total_changed", data={"quote": quote.as_dict()})

    try:
        with transaction.atomic():
            order = Order.objects.create(
                user=user,
                subtotal_cents=quote.subtotal_cents,
                discount_cents=quote.discount_cents,
                shipping_cents=quote.shipping_cents,
                total_cents=quote.total_cents,
                member_pricing=quote.member_pricing,
                coupon=quote.coupon.coupon if quote.coupon else None,
                coupon_code=quote.coupon.code if quote.coupon else "",
                coupon_discount_cents=quote.coupon.total_discount_cents if quote.coupon else 0,
                shipping_address=address.snapshot(),
                eta_days=quote.eta_days,
                shipping_provider=quote.shipping_provider,
                shipping_service_id=quote.shipping_service_id,
                shipping_service=quote.shipping_service[:120],
                shipping_quoted_cents=quote.shipping_quoted_cents,
                free_shipping_rule=quote.free_shipping_rule[:80],
                billing_type=billing_type,
                accepted_terms={"version": STORE_TERMS_VERSION, "accepted_at": timezone.now().isoformat(), "ip": ip,
                                "member_via_subscription": subscription_key or None},
                idempotency_key=idempotency_key,
                expires_at=timezone.now() + timedelta(hours=int(get_setting("store_order_expiration_hours"))),
            )
            for line in quote.lines:
                ol = OrderLine.objects.create(
                    order=order, sku=line.sku, sku_code=line.sku.code, product_name=line.sku.product.name,
                    variant_name=line.sku.variant_name, quantity=line.quantity, list_price_cents=line.list_price_cents,
                    unit_price_cents=line.unit_price_cents, unit_cost_cents=line.sku.cost_cents,
                )
                if line.sku.on_demand:
                    continue  # sob demanda: sem reserva de saldo; a compra no fornecedor nasce com o pagamento
                stock.reserve(line.sku, line.quantity, key=ol.reserve_key, reference=order, reason=f"Pedido {order.number}")
            if use_credit:
                _apply_credit(order)
    except IntegrityError:
        existing = Order.objects.filter(user=user, idempotency_key=idempotency_key).first()
        if existing:
            return existing
        raise

    audit(user, "order_created", order, changes={"total_cents": order.total_cents, "credit_cents": order.credit_cents})
    if order.credit_cents and order.credit_cents >= order.total_cents:
        mark_order_paid(order.pk, None)  # pago inteiro com crédito PetVila: sem cobrança no provedor
        order.refresh_from_db()
        return order
    from apps.payments.services import create_order_payment

    try:
        create_order_payment(order, card=card)
    except (AsaasError, DomainError) as exc:
        cancel_unpaid_order(order.pk, reason=CHARGE_FAILED_REASON)
        if card is not None and isinstance(exc, AsaasError) and exc.status == 400:
            # Cartão digitado na loja e recusado: o pedido sai (estoque volta) e o cliente tenta de novo.
            raise DomainError(f"O cartão não foi aprovado: {exc} Nada foi cobrado. Confira os dados ou use outro "
                              "cartão.", code="card_refused", status_code=402) from exc
        message = exc.message if isinstance(exc, DomainError) else str(exc)
        raise DomainError(f"Não conseguimos gerar a cobrança agora: {message}. Nenhum valor foi cobrado.",
                          code="payment_creation_failed", status_code=502) from exc
    order.refresh_from_db()  # cartão cobrado na hora: o pedido já está pago
    return order


def _apply_credit(order: Order) -> None:
    """Abate o saldo de créditos PetVila (troca de box). Trava o cliente para não usar o mesmo saldo duas vezes."""
    from apps.accounts.models import User

    User.objects.select_for_update().get(pk=order.user_id)
    balance = StoreCreditEntry.balance_for(order.user)
    if balance <= 0:
        return
    if balance >= order.total_cents:
        credit = order.total_cents
    else:
        # O que sobra para o cartão ou Pix precisa respeitar a cobrança mínima do provedor.
        credit = min(balance, max(0, order.total_cents - MIN_PROVIDER_CHARGE_CENTS))
    if credit <= 0:
        return
    order.credit_cents = credit
    order.save(update_fields=["credit_cents", "updated_at"])
    StoreCreditEntry.objects.create(user=order.user, kind=StoreCreditEntry.Kind.ORDER_USE, amount_cents=-credit,
                                    order=order, note=f"Pedido {order.number}")


@transaction.atomic
def mark_order_paid(order_id: int, payment) -> None:
    order = Order.objects.select_for_update().get(pk=order_id)
    if order.paid_at is not None:
        return  # liberação única
    if order.status == Order.Status.CANCELED:
        # Pagamento tardio de pedido já cancelado/reserva liberada: decisão humana (reativar ou estornar).
        raise_alert(OperationalAlert.Kind.RECONCILIATION, f"Pagamento recebido para pedido cancelado {order.number}",
                    detail="Reativar com nova reserva ou estornar.", obj=order, dedupe_key=f"paid-canceled:{order.pk}")
        return
    order.status = Order.Status.PAID
    order.paid_at = timezone.now()
    order.save(update_fields=["status", "paid_at", "updated_at"])
    from apps.logistics.services import create_shipment_for_order

    create_shipment_for_order(order)
    from apps.purchasing import on_demand

    on_demand.create_for_order(order)  # itens sob demanda viram necessidade de compra (uma por linha, idempotente)
    from apps.notifications import services as emails

    emails.order_paid(order)


def cancel_unpaid_order(order_id: int, *, reason: str, actor=None) -> bool:
    with transaction.atomic():
        order = Order.objects.select_for_update().get(pk=order_id)
        if order.status != Order.Status.PENDING_PAYMENT:
            return False
        order.status = Order.Status.CANCELED
        order.canceled_at = timezone.now()
        order.save(update_fields=["status", "canceled_at", "updated_at"])
        for line in order.lines.all():
            stock.release(line.reserve_key, actor=actor, reason=reason)
        if order.credit_cents and not order.credit_entries.filter(kind=StoreCreditEntry.Kind.ORDER_RETURN).exists():
            StoreCreditEntry.objects.create(user=order.user, kind=StoreCreditEntry.Kind.ORDER_RETURN,
                                            amount_cents=order.credit_cents, order=order, note=f"Pedido {order.number} cancelado")
    audit(actor, "order_canceled", order, reason=reason)
    if reason != CHARGE_FAILED_REASON:  # no checkout o cliente já vê o erro na tela
        from apps.notifications import services as emails

        emails.order_canceled(order, reason)
    return True


def expire_unpaid_orders() -> int:
    from apps.payments.asaas import get_client

    from apps.payments.services import OPEN_STATUSES, sync_payment

    count = 0
    for order in Order.objects.filter(status=Order.Status.PENDING_PAYMENT, expires_at__lt=timezone.now()):
        # Antes de cancelar, pergunta ao Asaas: o webhook do pagamento pode ter se perdido.
        open_payments = list(order.payments.filter(status__in=OPEN_STATUSES))
        results = [sync_payment(p) for p in open_payments]
        if "error" in results:
            continue  # Asaas sem resposta: não cancela às cegas, tenta de novo na próxima rodada
        order.refresh_from_db(fields=["status"])
        if order.status != Order.Status.PENDING_PAYMENT:
            continue  # estava pago (ou cancelado pelo próprio provedor)
        for payment in order.payments.filter(status__in=OPEN_STATUSES):
            try:
                get_client().delete_payment(payment.external_id)
            except AsaasError:
                pass
        if cancel_unpaid_order(order.pk, reason="Pedido expirado sem pagamento"):
            count += 1
    return count


# ---------------- Cancelar pedido pago que ainda não saiu ----------------

UNSHIPPED = ("pending", "picking", "divergent", "checked")


def paid_cancel_check(order: Order) -> dict:
    """Diz se o pedido pago pode ser cancelado pelo /admin e quanto ainda falta devolver ao cliente."""
    from apps.payments.models import Refund

    out = {"allowed": False, "reason": "", "refunded_cents": 0, "remaining_cents": 0}
    if order.status not in (Order.Status.PAID, Order.Status.FULFILLING, Order.Status.REFUNDED) or order.paid_at is None:
        out["reason"] = "Só pedidos pagos que ainda não foram expedidos."
        return out
    payment = order.payments.exclude(status="DELETED").order_by("-created_at").first()
    if payment is not None:
        pending = sum(r.value_cents for r in payment.refunds.filter(status=Refund.Status.REQUESTED))
        out["refunded_cents"] = payment.refunded_cents
        out["remaining_cents"] = max(0, payment.value_cents - payment.refunded_cents - pending)
    for s in order.shipments.all():
        if s.status not in UNSHIPPED and s.status != "canceled":
            out["reason"] = f"A expedição {s.number} já saiu ({s.get_status_display()}). Use devolução/ocorrência."
            return out
        if s.status != "canceled" and s.label_provider == "melhorenvio" and s.label_external_id:
            out["reason"] = f"Cancele antes a etiqueta do Melhor Envio da expedição {s.number}."
            return out
        if s.fiscal_documents.filter(status="authorized").exists():
            out["reason"] = f"A expedição {s.number} tem NF-e autorizada. Cancele a nota antes."
            return out
    out["allowed"] = True
    return out


def cancel_paid_order(order_id: int, *, actor, reason: str, refund_remaining: bool, key: str) -> Order:
    """Cancela um pedido pago antes do envio: devolve o restante pelo Asaas (se pedido), cancela a expedição,
    libera o estoque reservado e devolve créditos usados."""
    from apps.core.services import Roles, require_role
    from apps.logistics.models import Shipment

    require_role(actor, Roles.GESTOR, Roles.FINANCEIRO)
    reason = (reason or "").strip()
    if not reason:
        raise DomainError("Informe o motivo do cancelamento.")
    order = Order.objects.get(pk=order_id)
    check = paid_cancel_check(order)
    if not check["allowed"]:
        raise DomainError(check["reason"])
    if refund_remaining and check["remaining_cents"] > 0:
        from apps.payments.services import request_refund

        payment = order.payments.exclude(status="DELETED").order_by("-created_at").first()
        request_refund(payment, check["remaining_cents"], actor=actor, reason=f"Cancelamento do pedido: {reason}",
                       key=f"cancel-order:{order.pk}:{key}")
    with transaction.atomic():
        order = Order.objects.select_for_update().get(pk=order_id)
        if order.status == Order.Status.CANCELED:
            return order
        for s in order.shipments.select_for_update().filter(status__in=UNSHIPPED):
            s.status = Shipment.Status.CANCELED
            s.save(update_fields=["status", "updated_at"])
            audit(actor, "shipment_canceled", s, reason=reason)
        order.status = Order.Status.CANCELED
        order.canceled_at = timezone.now()
        order.save(update_fields=["status", "canceled_at", "updated_at"])
        if order.credit_cents and not order.credit_entries.filter(kind=StoreCreditEntry.Kind.ORDER_RETURN).exists():
            StoreCreditEntry.objects.create(user=order.user, kind=StoreCreditEntry.Kind.ORDER_RETURN,
                                            amount_cents=order.credit_cents, order=order, note=f"Pedido {order.number} cancelado")
        from apps.purchasing import on_demand

        on_demand.cancel_for_order(order, actor=actor, reason=reason)
        for line in order.lines.all():
            stock.release(line.reserve_key, actor=actor, reason=f"Pedido cancelado: {reason}")
    audit(actor, "paid_order_canceled", order, reason=reason,
          changes={"refunded_remaining_cents": check["remaining_cents"] if refund_remaining else 0})
    from apps.notifications import services as emails

    emails.order_canceled(order, reason)
    return order
