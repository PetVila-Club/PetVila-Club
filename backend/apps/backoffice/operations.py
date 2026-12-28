"""Detalhes operacionais compartilhados pelos kanbans de pedidos e expedição."""
from django.shortcuts import get_object_or_404
from rest_framework.decorators import api_view
from rest_framework.response import Response

from apps.core.models import AuditLog
from apps.core.services import Roles, has_role, require_role
from apps.logistics.models import Shipment
from apps.logistics.services import BOX_REFUNDED, box_cancel_check, fiscal_ok
from apps.orders.models import Order
from apps.orders.views import OrderSerializer

from .fulfillment import incident_row
from . import board_cleanup

READ_ROLES = (Roles.GESTOR, Roles.OPERACAO, Roles.CURADOR, Roles.ATENDIMENTO, Roles.FINANCEIRO)


def customer(user):
    return {"name": user.full_name or user.email, "email": user.email, "phone": user.phone}


def history(obj):
    labels = {"picking_started": "Separação iniciada", "shipment_checked": "Conferência registrada",
              "label_registered": "Etiqueta registrada", "shipment_shipped": "Enviado",
              "shipment_delivered": "Entregue", "shipment_canceled": "Expedição cancelada", "incident_opened": "Ocorrência registrada",
              "packing_confirmed": "Embalagem, peso e frete conferidos", "packing_reopened": "Conferência reaberta",
              "label_cart": "Etiqueta no carrinho do Melhor Envio", "label_canceled": "Etiqueta cancelada",
              "label_cancel_requested": "Cancelamento da etiqueta pedido", "label_adjusted": "Custo da etiqueta ajustado",
              "label_refund_confirmed": "Reembolso confirmado", "label_refund_denied": "Etiqueta não reembolsada",
              "label_print_queued": "Enviado para a impressora", "label_printed": "Impresso"}
    return [{"action": row.action, "label": labels.get(row.action, row.action), "at": row.created_at,
             "actor": row.actor.full_name or row.actor.email if row.actor else "Sistema", "reason": row.reason}
            for row in AuditLog.objects.filter(object_type=obj._meta.label, object_id=str(obj.pk))
            .select_related("actor").order_by("created_at")]


def shipment_data(shipment, user):
    s = shipment
    fiscal_ready, fiscal_reason = fiscal_ok(s)
    operational = has_role(user, Roles.GESTOR, Roles.OPERACAO)
    fulfillable = not (s.order_id and s.order.status in ("pending_payment", "canceled", "refunded"))
    fulfillable = fulfillable and not (s.cycle_id and s.cycle.status in ("awaiting_payment", "payment_failed", "canceled"))
    box_cancel = box_cancel_check(s)
    refunded = bool(box_cancel and box_cancel["full"])
    fulfillable = fulfillable and not refunded
    from apps.logistics.melhorenvio import is_connected

    from .fulfillment import fiscal_row
    from .packing_admin import conference_data, label_rows
    from .shipping_admin import label_data

    conference = conference_data(s, user)

    me_connected = is_connected()
    actions = []
    if operational and fulfillable:
        if s.status == "pending":
            actions.append("start")
        if s.status in ("picking", "divergent"):
            actions.append("check")
        if s.status == "checked":
            if not s.tracking_code:
                actions.append("label")
                if me_connected and (conference is None or conference["confirmed_at"] or s.label_external_id):
                    actions.append("buy_label")
            elif fiscal_ready:
                actions.append("ship")
    # Fora do bloqueio: com o box estornado, a etiqueta precisa ser cancelada antes da expedição.
    if (operational and (fulfillable or refunded) and s.label_provider == "melhorenvio" and s.label_external_id
            and s.status in ("pending", "picking", "divergent", "checked")):
        actions.append("cancel_label")
    if s.label_provider == "melhorenvio" and s.label_external_id and has_role(user, Roles.GESTOR, Roles.OPERACAO, Roles.ATENDIMENTO):
        actions.append("sync_label")
    if s.status in ("shipped", "exception") and has_role(user, Roles.GESTOR, Roles.OPERACAO, Roles.ATENDIMENTO):
        actions.append("deliver")
    if (s.label_provider == "melhorenvio" and s.label_registered_at and s.status in ("checked", "shipped")
            and has_role(user, Roles.GESTOR, Roles.OPERACAO)):
        actions.append("print_label")
    return {
        "id": s.pk, "number": s.number, "kind": s.kind, "kind_label": s.get_kind_display(),
        "status": s.status, "status_label": s.get_status_display(), "customer": customer(s.user),
        "reference": s.order.number if s.order_id else s.cycle.code if s.cycle_id else "",
        "order_id": s.order_id, "resend_of": s.resend_of_id,
        "shipping_address": s.shipping_address, "carrier": s.carrier, "service": s.service,
        "tracking_code": s.tracking_code, "tracking_url": s.tracking_url,
        "created_at": s.created_at, "shipped_at": s.shipped_at, "delivered_at": s.delivered_at,
        "checked_by": (s.checked_by.full_name or s.checked_by.email) if s.checked_by_id else None,
        "lines": [{"id": l.pk, "sku_code": l.sku_code, "product_name": l.product_name,
                   "quantity": l.quantity, "dog": l.dog.name if l.dog_id else None,
                   "lot": str(l.lot) if l.lot_id else None} for l in s.lines.select_related("dog", "lot")],
        "divergences": s.divergences, "allowed_actions": actions, "label": label_data(s),
        "conference": conference, "labels": label_rows(s),
        "blocked_reason": ("" if fulfillable or s.status == "canceled" else BOX_REFUNDED if refunded
                           else "Pedido ou ciclo sem liberação para expedição."),
        "box_cancel": box_cancel if has_role(user, Roles.GESTOR, Roles.FINANCEIRO) else None,
        "fiscal_ready": fiscal_ready, "fiscal_reason": fiscal_reason,
        "fiscal_documents": [{**fiscal_row(d), "type": d.document_type} for d in s.fiscal_documents.all().order_by("pk")],
        "history": history(s),
        "incidents": [incident_row(i) for i in s.incidents.select_related("shipment", "resend", "created_by").order_by("-created_at")],
        "can_incident": has_role(user, Roles.GESTOR, Roles.OPERACAO, Roles.ATENDIMENTO),
        "can_resend": has_role(user, Roles.GESTOR, Roles.OPERACAO),
        "can_return": s.status in ("shipped", "delivered", "exception") and has_role(user, Roles.GESTOR, Roles.OPERACAO),
        "can_fiscal": has_role(user, Roles.GESTOR, Roles.FINANCEIRO),
        "can_issue_fiscal": has_role(user, Roles.GESTOR, Roles.FINANCEIRO, Roles.OPERACAO),
        "can_print": has_role(user, Roles.GESTOR, Roles.OPERACAO),
        "archived": s.archived_at is not None, "can_archive": board_cleanup.can_archive(s),
        # Dia de receber: postar a partir deste dia para chegar na data que o assinante escolheu.
        "ship_on": s.cycle.ship_on if s.cycle_id else None,
        "expected_delivery_on": s.cycle.expected_delivery_on if s.cycle_id else None,
    }


@api_view(["GET"])
def order_detail(request, pk):
    require_role(request.user, *READ_ROLES)
    order = get_object_or_404(Order.objects.select_related("user").prefetch_related("lines", "payments", "shipments"), pk=pk)
    data = OrderSerializer(order).data
    payment = data.get("payment")
    data["payment"] = {"status_label": payment["status_label"]} if payment else None
    return Response({**data, "customer": customer(order.user),
                     "shipments": [shipment_data(s, request.user) for s in order.shipments.order_by("created_at")],
                     "can_cancel": order.status == "pending_payment" and has_role(
                         request.user, Roles.GESTOR, Roles.OPERACAO, Roles.ATENDIMENTO),
                     "paid_cancel": _paid_cancel(order, request.user),
                     "archived": order.archived_at is not None, "can_archive": board_cleanup.can_archive(order),
                     "can_delete": has_role(request.user, Roles.GESTOR)})


def _paid_cancel(order, user) -> dict | None:
    """Cancelar pedido pago que ainda não saiu (com ou sem estorno já feito). None quando não se aplica."""
    from apps.orders.services import paid_cancel_check

    if not has_role(user, Roles.GESTOR, Roles.FINANCEIRO) or order.paid_at is None or order.status == "canceled":
        return None
    return paid_cancel_check(order)


@api_view(["GET"])
def shipment_detail(request, pk):
    require_role(request.user, *READ_ROLES)
    shipment = get_object_or_404(Shipment.objects.select_related("user", "order", "cycle", "checked_by"), pk=pk)
    return Response(shipment_data(shipment, request.user))
