"""Cobranças, estornos, eventos do Asaas e ações de assinatura no painel de gestão.

Substitui as telas de Pagamentos, Eventos, Estornos e Assinaturas do painel técnico (/painel/).
As regras (alçada de estorno, fidelidade, corte do ciclo) continuam nos serviços de cada app.
"""
from __future__ import annotations

from django.db.models import Q
from django.shortcuts import get_object_or_404
from rest_framework import serializers
from rest_framework.decorators import api_view
from rest_framework.response import Response

from apps.core.exceptions import DomainError
from apps.core.services import Roles, has_role, require_role
from apps.payments.models import PAID_STATUSES, Payment, PaymentEvent, Refund
from apps.subscriptions.models import Cycle, Subscription

from .operations import customer

PAYMENT_READ = (Roles.GESTOR, Roles.FINANCEIRO, Roles.ATENDIMENTO)
FINANCE = (Roles.GESTOR, Roles.FINANCEIRO)
SUB_ACTIONS = (Roles.GESTOR, Roles.ATENDIMENTO)
KIT_GENERATE = (Roles.GESTOR, Roles.CURADOR, Roles.OPERACAO)

EVENT_LABELS = {
    "contracted": "Assinatura contratada", "delivery_day_changed": "Dia de receber trocado",
    "delivery_day_change_failed": "Troca do dia de receber recusada pelo Asaas", "provider_subscription_created": "Assinatura criada no Asaas",
    "provider_error": "Erro no Asaas", "cycle_paid": "Ciclo pago", "payment_overdue": "Pagamento em atraso",
    "canceled": "Cancelamento registrado", "cancellation_effective": "Cancelamento efetivado",
    "cancel_scheduled_end_of_commitment": "Cancelamento agendado para o fim da fidelidade",
    "paused": "Assinatura pausada", "resumed": "Assinatura retomada", "commitment_renewed": "Fidelidade renovada",
    "box_change_requested": "Troca de box solicitada", "box_change_applied": "Troca de box aplicada",
    "box_change_canceled": "Troca de box cancelada",
    "pix_auto_created": "Pix Automático oferecido ao cliente", "pix_auto_active": "Pix Automático autorizado pelo cliente",
    "pix_auto_cancelled": "Pix Automático cancelado", "pix_auto_expired": "Pix Automático expirado",
    "pix_auto_refused": "Pix Automático recusado", "pix_auto_debit_created": "Débito automático enviado ao banco",
    "pix_auto_debit_scheduled": "Débito automático agendado pelo banco",
    "pix_auto_debit_refused": "Débito automático recusado pelo banco",
    "pix_auto_debit_cancelled": "Débito automático cancelado",
    "card_refused": "Cartão recusado pelo banco (cliente avisado)", "card_changed": "Cliente trocou o cartão",
    "billing_changed": "Cliente mudou a forma de pagamento",
    "card_checkout_created": "Cliente abriu a página de cartão do Asaas",
    "card_checkout_failed": "O Asaas não abriu a página de cartão",
}


def _actor(user) -> str:
    return (user.full_name or user.email) if user else "Sistema"


def _reference(p: Payment) -> str:
    if p.order_id:
        return f"Pedido {p.order.number}"
    if p.subscription_id:
        return f"Assinatura {p.subscription.number}" + (f" · ciclo {p.cycle.number}" if p.cycle_id else "")
    return p.get_purpose_display()


def payment_row(p: Payment) -> dict:
    return {"id": p.pk, "external_id": p.external_id, "purpose": p.purpose, "purpose_label": p.get_purpose_display(),
            "reference": _reference(p), "customer": customer(p.user), "billing_type": p.billing_type,
            "status": p.status, "status_label": p.status_label, "is_paid": p.is_paid,
            "value_cents": p.value_cents, "net_value_cents": p.net_value_cents, "refunded_cents": p.refunded_cents,
            "due_date": p.due_date, "confirmed_at": p.confirmed_at, "created_at": p.created_at,
            "order_id": p.order_id, "subscription_id": p.subscription_id}


def _refund_row(r: Refund) -> dict:
    return {"id": r.pk, "value_cents": r.value_cents, "reason": r.reason, "status": r.status,
            "status_label": r.get_status_display(), "error": r.error, "requested_by": _actor(r.requested_by) if r.requested_by_id else "Asaas (fora da loja)",
            "created_at": r.created_at}


def _event_row(e: PaymentEvent) -> dict:
    return {"id": e.pk, "external_event_id": e.external_event_id, "event_type": e.event_type,
            "payment_external_id": e.payment_external_id, "received_at": e.received_at, "processed_at": e.processed_at,
            "result": e.result, "error": e.error}


def _refundable_cents(p: Payment) -> int:
    pending = sum(r.value_cents for r in p.refunds.all() if r.status == Refund.Status.REQUESTED)
    return max(0, p.value_cents - p.refunded_cents - pending)


# ---------------------------------------------------------------- cobranças


@api_view(["GET"])
def payments_list(request):
    require_role(request.user, *PAYMENT_READ)
    qs = Payment.objects.select_related("user", "order", "subscription", "cycle").order_by("-created_at")
    status = request.query_params.get("status")
    if status == "paid":
        qs = qs.filter(status__in=PAID_STATUSES)
    elif status == "open":
        qs = qs.filter(status__in=("PENDING", "OVERDUE", "AWAITING_RISK_ANALYSIS"))
    elif status == "refunded":
        qs = qs.filter(Q(refunded_cents__gt=0) | Q(status__startswith="REFUND"))
    elif status == "problem":
        qs = qs.filter(Q(status="OVERDUE") | Q(status__startswith="CHARGEBACK"))
    elif status:
        qs = qs.filter(status=status)
    if request.query_params.get("purpose"):
        qs = qs.filter(purpose=request.query_params["purpose"])
    if request.query_params.get("subscription"):
        qs = qs.filter(subscription_id=request.query_params["subscription"])
    q = (request.query_params.get("q") or "").strip()
    if q:
        cond = Q(external_id__icontains=q) | Q(user__email__icontains=q) | Q(user__full_name__icontains=q)
        digits = q.upper().removeprefix("PV-").removeprefix("AS-")
        if digits.isdigit():  # número do pedido (PV-000123) ou da assinatura (AS-000045)
            cond |= Q(order_id=int(digits)) | Q(subscription_id=int(digits))
        qs = qs.filter(cond)
    return Response([payment_row(p) for p in qs[:300]])


@api_view(["GET"])
def payment_detail(request, pk: int):
    require_role(request.user, *PAYMENT_READ)
    p = get_object_or_404(Payment.objects.select_related("user", "order", "subscription", "cycle"), pk=pk)
    events = PaymentEvent.objects.filter(payment_external_id=p.external_id).order_by("-received_at")[:50]
    can_refund = has_role(request.user, *FINANCE) and (p.is_paid or p.status == "REFUNDED")
    return Response({**payment_row(p), "invoice_url": p.invoice_url, "external_subscription_id": p.external_subscription_id,
                     "refunds": [_refund_row(r) for r in p.refunds.select_related("requested_by").order_by("-created_at")],
                     "events": [_event_row(e) for e in events],
                     "refundable_cents": _refundable_cents(p) if can_refund else 0,
                     "can_refund": can_refund and _refundable_cents(p) > 0,
                     "can_reprocess": has_role(request.user, *FINANCE)})


class RefundInput(serializers.Serializer):
    value_cents = serializers.IntegerField(min_value=1)
    reason = serializers.CharField(max_length=500)
    key = serializers.CharField(max_length=60)


@api_view(["POST"])
def payment_refund(request, pk: int):
    from apps.payments.services import request_refund

    require_role(request.user, *FINANCE)
    p = get_object_or_404(Payment, pk=pk)
    data = RefundInput(data=request.data)
    data.is_valid(raise_exception=True)
    v = data.validated_data
    # A chave vem da tela: clicar duas vezes ou repetir o envio não duplica o estorno.
    refund = request_refund(p, v["value_cents"], actor=request.user, reason=v["reason"], key=f"admin:{p.pk}:{v['key']}")
    return Response(_refund_row(refund))


@api_view(["POST"])
def payment_sync(request, pk: int):
    """Consulta a cobrança no Asaas agora: traz situação e estornos feitos direto no painel do Asaas."""
    from apps.core.services import audit
    from apps.payments.services import sync_payment

    require_role(request.user, *FINANCE)
    p = get_object_or_404(Payment, pk=pk)
    result = sync_payment(p, refund_check=True)
    if result == "error":
        raise DomainError("O Asaas não respondeu agora. Tente de novo em alguns minutos.", status_code=502)
    audit(request.user, "payment_synced", p, changes={"result": result})
    return Response({"result": result})


# ---------------------------------------------------------------- eventos do Asaas


@api_view(["GET"])
def payment_events(request):
    require_role(request.user, *FINANCE)
    qs = PaymentEvent.objects.order_by("-received_at")
    if request.query_params.get("errors") == "1":
        qs = qs.exclude(error="")
    q = (request.query_params.get("q") or "").strip()
    if q:
        qs = qs.filter(Q(payment_external_id__icontains=q) | Q(event_type__icontains=q) | Q(external_event_id__icontains=q))
    return Response({"errors": PaymentEvent.objects.exclude(error="").count(),
                     "events": [_event_row(e) for e in qs[:300]]})


@api_view(["POST"])
def payment_event_reprocess(request, pk: int):
    from apps.core.services import audit
    from apps.payments.services import reprocess_event

    require_role(request.user, *FINANCE)
    event = get_object_or_404(PaymentEvent, pk=pk)
    try:
        result = reprocess_event(event)
    except DomainError:
        raise
    except Exception as exc:  # o erro volta para a tela em vez de virar 500
        event.error = str(exc)
        event.save(update_fields=["error"])
        raise DomainError(f"Não foi possível reprocessar: {exc}") from exc
    audit(request.user, "payment_event_reprocessed", event, changes={"result": result})
    return Response(_event_row(event))


# ---------------------------------------------------------------- assinaturas


def _allowed_subscription_actions(sub: Subscription, user) -> list[str]:
    from apps.subscriptions.services import in_commitment

    actions = []
    if not has_role(user, *SUB_ACTIONS):
        return actions
    open_status = sub.status not in (Subscription.Status.CANCELED, Subscription.Status.ENDED)
    if open_status and not sub.cancel_effective_date:
        actions.append("cancel")
    if open_status and has_role(user, Roles.GESTOR) and in_commitment(sub):
        actions.append("release")
    if sub.status == Subscription.Status.ACTIVE:
        actions.append("pause")
    if sub.status == Subscription.Status.PAUSED:
        actions.append("resume")
    return actions


@api_view(["GET"])
def subscription_detail(request, pk: int):
    from apps.subscriptions.services import in_commitment, in_regret_window

    require_role(request.user, *Roles.ALL)
    sub = get_object_or_404(Subscription.objects.select_related("user", "dog", "plan", "sku__product", "offer"), pk=pk)
    cycles = sub.cycles.select_related("plan").order_by("-number")
    from apps.curation.models import CycleKit

    kit_by_cycle = {k.cycle_id: k for k in CycleKit.objects.filter(cycle__subscription=sub)}
    can_generate = has_role(request.user, *KIT_GENERATE) and sub.kind == Subscription.Kind.KIT
    payments = sub.payments.select_related("user", "order", "subscription", "cycle").order_by("-created_at")[:50]
    show_payments = has_role(request.user, *PAYMENT_READ)
    return Response({
        "id": sub.pk, "number": sub.number, "kind": sub.kind, "kind_label": sub.get_kind_display(),
        "status": sub.status, "status_label": sub.get_status_display(), "customer": customer(sub.user),
        "dog": sub.dog.name if sub.dog else None,
        "plan": sub.plan.name if sub.plan else (sub.sku.display_name if sub.sku else ""),
        "quantity": sub.quantity, "frequency_days": sub.frequency_days,
        "commitment_months": sub.commitment_months, "commitment_ends_on": sub.commitment_ends_on,
        "in_commitment": in_commitment(sub), "in_regret_window": in_regret_window(sub),
        "price_cents": sub.price_cents, "shipping_cents": sub.shipping_cents, "billing_type": sub.billing_type,
        "shipping_address": sub.shipping_address, "started_at": sub.started_at, "created_at": sub.created_at,
        "next_billing_date": sub.next_billing_date, "cancel_requested_at": sub.cancel_requested_at,
        "cancel_effective_date": sub.cancel_effective_date, "paused_at": sub.paused_at,
        "asaas_subscription_id": sub.asaas_subscription_id,
        "pix_auto_status": sub.pix_auto_status, "pix_auto_label": sub.get_pix_auto_status_display() if sub.pix_auto_status else "",
        "pix_auto_updated_at": sub.pix_auto_updated_at,
        "card_last4": sub.card_last4, "card_refused_at": sub.card_refused_at,
        "delivery_day": sub.delivery_day, "delivery_transit_days": sub.delivery_transit_days,
        "delivery_day_options": _delivery_options(sub, request.user),
        "allowed_actions": _allowed_subscription_actions(sub, request.user),
        "cycles": [{"id": c.pk, "number": c.number, "code": c.code, "status": c.status, "status_label": c.get_status_display(),
                    "plan": c.plan.name if c.plan else None, "billing_date": c.billing_date, "cutoff_date": c.cutoff_date,
                    "price_cents": c.price_cents, "paid_at": c.paid_at,
                    "ship_on": c.ship_on, "expected_delivery_on": c.expected_delivery_on,
                    "kit": ({"id": kit_by_cycle[c.pk].pk, "status_label": kit_by_cycle[c.pk].get_status_display()}
                            if c.pk in kit_by_cycle else None),
                    "can_generate_kit": can_generate and c.pk not in kit_by_cycle and c.status == Cycle.Status.PAID}
                   for c in cycles],
        "events": [{"kind": e.kind, "label": EVENT_LABELS.get(e.kind, e.kind.replace("_", " ")), "at": e.created_at,
                    "actor": _actor(e.actor), "detail": e.detail}
                   for e in sub.events.select_related("actor").order_by("-created_at")[:100]],
        "box_changes": [{"id": b.pk, "status_label": b.get_status_display(), "from_plan": b.from_plan.name,
                         "to_plan": b.to_plan.name, "effective_on": b.effective_on,
                         "effective_cycle_number": b.effective_cycle_number, "from_price_cents": b.from_price_cents,
                         "to_price_cents": b.to_price_cents, "adjustment_label": b.get_adjustment_display(),
                         "adjustment_cents": b.adjustment_cents}
                        for b in sub.box_changes.select_related("from_plan", "to_plan").order_by("-created_at")],
        "payments": [payment_row(p) for p in payments] if show_payments else None,
    })


def _delivery_options(sub, user) -> dict | None:
    """Dia de receber no /admin: o atendimento pode trocar para qualquer dia de 1 a 28 (o cliente, só os liberados)."""
    from apps.subscriptions import delivery_day as dd

    if not dd.supports(sub.kind, sub.frequency_days):
        return None
    can = (has_role(user, *SUB_ACTIONS) and dd.enabled()
           and sub.status in (Subscription.Status.ACTIVE, Subscription.Status.PAUSED) and not sub.cancel_requested_at)
    open_cycle = (sub.cycles.filter(expected_delivery_on__isnull=False)
                  .exclude(status__in=["shipped", "delivered", "canceled"]).order_by("expected_delivery_on").first())
    nxt = open_cycle.expected_delivery_on if open_cycle else (
        dd.delivery_for_billing(sub, sub.next_billing_date) if sub.next_billing_date else None)
    return {"can_change": can, "allowed": dd.allowed_days(), "max_day": dd.MAX_DAY, "next_delivery_on": nxt}


class ReasonInput(serializers.Serializer):
    reason = serializers.CharField(max_length=500, required=False, allow_blank=True, default="")


@api_view(["POST"])
def subscription_action(request, pk: int, verb: str):
    from apps.subscriptions import services

    require_role(request.user, *SUB_ACTIONS)
    sub = get_object_or_404(Subscription, pk=pk)
    data = ReasonInput(data=request.data)
    data.is_valid(raise_exception=True)
    reason = data.validated_data["reason"].strip()
    if verb in ("cancel", "release", "pause") and not reason:
        raise DomainError("Informe o motivo. Ele fica registrado no histórico da assinatura.")
    if verb == "cancel":
        result = services.cancel_subscription(sub, actor=request.user, reason=reason)
    elif verb == "release":
        result = services.cancel_subscription(sub, actor=request.user, reason=reason, override=True)
    elif verb == "pause":
        result = services.pause_subscription(sub, actor=request.user, reason=reason)
    elif verb == "resume":
        result = services.resume_subscription(sub, actor=request.user)
    elif verb == "delivery_day":
        from apps.subscriptions import delivery_day as dd

        result = dd.change_day(sub, request.data.get("day"), actor=request.user, admin=True)
    else:
        raise DomainError("Ação desconhecida.")
    return Response({"message": result.get("message", "Feito.")})


@api_view(["POST"])
def cycle_generate_kit(request, pk: int):
    from apps.curation.services import generate_kit

    require_role(request.user, *KIT_GENERATE)
    cycle = get_object_or_404(Cycle, pk=pk)
    generate_kit(cycle, actor=request.user)
    return Response({"ok": True})
