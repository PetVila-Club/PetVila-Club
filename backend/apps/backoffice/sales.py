"""Lista de vendas do painel (aba Vendas de Cobranças e estornos).

Uma linha por cobrança do Asaas, com o que foi vendido (itens do pedido, do kit ou da ração)
e a situação do envio. As abas com contadores (Por cobrar, Por embalar, Por enviar…) saem
do mesmo filtro, para o número da aba bater com a lista.
"""
from __future__ import annotations

from datetime import datetime, time

from django.db.models import CharField, OuterRef, Q, Subquery, Value
from django.db.models.functions import Coalesce
from django.utils import timezone
from django.utils.dateparse import parse_date
from rest_framework.decorators import api_view
from rest_framework.response import Response

from apps.core.services import require_role
from apps.logistics.models import Shipment
from apps.payments.models import PAID_STATUSES, Payment

from .billing import PAYMENT_READ, payment_row

OPEN_STATUSES = ("PENDING", "OVERDUE", "AWAITING_RISK_ANALYSIS")
PAGE_SIZE = 50
EXPORT_LIMIT = 5000

# Abas da lista: chave, rótulo e o filtro de cada uma (sobre a anotação ship_status).
TABS: list[tuple[str, str, Q | None]] = [
    ("all", "Todas", None),
    ("to_charge", "Por cobrar", Q(status__in=OPEN_STATUSES)),
    ("to_pack", "Por embalar", Q(status__in=PAID_STATUSES, ship_status__in=("pending", "picking", "divergent"))),
    ("to_ship", "Por enviar", Q(status__in=PAID_STATUSES, ship_status="checked")),
    ("shipped", "Enviadas", Q(ship_status="shipped")),
    ("delivered", "Entregues", Q(ship_status="delivered")),
    ("refunded", "Com estorno", Q(refunded_cents__gt=0) | Q(status__startswith="REFUND")),
    ("problem", "Com problema", Q(status="OVERDUE") | Q(status__startswith="CHARGEBACK") | Q(ship_status="exception")),
]
ORDERING = {
    "new": ("-created_at", "-pk"), "old": ("created_at", "pk"),
    "value_desc": ("-value_cents", "-created_at"), "value_asc": ("value_cents", "-created_at"),
}


def _first_shipment(**lookup):
    return Subquery(Shipment.objects.filter(resend_of__isnull=True, **lookup).order_by("-created_at").values("status")[:1])


def _annotated():
    qs = Payment.objects.select_related(
        "user", "order", "order__coupon", "subscription", "subscription__plan", "subscription__sku__product",
        "subscription__dog", "cycle", "cycle__plan",
    )
    return qs.annotate(ship_status=Coalesce(
        _first_shipment(order_id=OuterRef("order_id")), _first_shipment(cycle_id=OuterRef("cycle_id")),
        Value(""), output_field=CharField()))


def _filtered(params):
    qs = _annotated()
    if params.get("purpose"):
        qs = qs.filter(purpose=params["purpose"])
    if params.get("billing_type"):
        qs = qs.filter(billing_type=params["billing_type"])
    tz = timezone.get_current_timezone()
    if (d := parse_date(params.get("date_from") or "")):
        qs = qs.filter(created_at__gte=datetime.combine(d, time.min, tzinfo=tz))
    if (d := parse_date(params.get("date_to") or "")):
        qs = qs.filter(created_at__lte=datetime.combine(d, time.max, tzinfo=tz))
    q = (params.get("q") or "").strip()
    if q:
        cond = (Q(external_id__icontains=q) | Q(user__email__icontains=q) | Q(user__full_name__icontains=q)
                | Q(user__phone__icontains=q) | Q(order__lines__product_name__icontains=q))
        up = q.upper().removeprefix("#")
        digits = up.removeprefix("PV-").removeprefix("AS-")
        if digits.isdigit():  # PV-000123 só pedido, AS-000045 só assinatura, número solto procura os dois
            if not up.startswith("AS-"):
                cond |= Q(order_id=int(digits))
            if not up.startswith("PV-"):
                cond |= Q(subscription_id=int(digits))
        qs = qs.filter(cond).distinct()
    return qs


def _items(p: Payment) -> list[dict]:
    if p.order_id:
        return [{"name": ln.product_name + (f" · {ln.variant_name}" if ln.variant_name else ""), "quantity": ln.quantity,
                 "sku": ln.sku_code} for ln in p.order.lines.all()]
    sub = p.subscription
    if p.purpose == Payment.Purpose.ADJUSTMENT:
        return [{"name": "Diferença de troca de box", "quantity": 1, "sku": ""}]
    if sub and sub.kind == "food" and sub.sku_id:
        name = sub.sku.product.name + (f" · {sub.sku.variant_name}" if sub.sku.variant_name else "")
        return [{"name": name, "quantity": sub.quantity, "sku": sub.sku.code}]
    kit = getattr(p.cycle, "kit", None) if p.cycle_id else None
    if kit is not None:
        lines = [ln for ln in kit.lines.all() if ln.status == "active"]
        if lines:
            return [{"name": ln.sku.product.name + (f" · {ln.sku.variant_name}" if ln.sku.variant_name else ""),
                     "quantity": ln.quantity, "sku": ln.sku.code} for ln in lines]
    plan = (p.cycle.plan if p.cycle_id and p.cycle.plan_id else None) or (sub.plan if sub else None)
    dog = f" · {sub.dog.name}" if sub and sub.dog_id else ""
    return [{"name": f"Box {plan.name}{dog}" if plan else "Assinatura", "quantity": 1, "sku": ""}]


def _shipments_for(page: list[Payment]) -> dict[tuple[str, int], Shipment]:
    order_ids = {p.order_id for p in page if p.order_id}
    cycle_ids = {p.cycle_id for p in page if p.cycle_id}
    found: dict[tuple[str, int], Shipment] = {}
    if not order_ids and not cycle_ids:
        return found
    qs = (Shipment.objects.filter(resend_of__isnull=True)
          .filter(Q(order_id__in=order_ids) | Q(cycle_id__in=cycle_ids)).order_by("created_at"))
    for s in qs:  # o mais novo fica por último e vence
        if s.order_id:
            found[("order", s.order_id)] = s
        if s.cycle_id:
            found[("cycle", s.cycle_id)] = s
    return found


def _shipping(p: Payment, ship: Shipment | None) -> dict:
    if ship is not None:
        carrier = " · ".join(x for x in (ship.carrier, ship.service) if x)
        return {"id": ship.pk, "number": ship.number, "status": ship.status, "status_label": ship.get_status_display(),
                "carrier": carrier, "tracking_code": ship.tracking_code, "tracking_url": ship.tracking_url,
                "has_label": bool(ship.label_registered_at or ship.label_print_url), "label_print_url": ship.label_print_url}
    if p.purpose == Payment.Purpose.ADJUSTMENT:
        status, label = "none", "Sem envio"
    elif not p.is_paid:
        status, label = "waiting", "Aguardando pagamento"
    elif p.cycle_id:
        status, label = "curation", "Em curadoria"
    else:
        status, label = "waiting", "Aguardando expedição"
    return {"id": None, "number": "", "status": status, "status_label": label, "carrier": "", "tracking_code": "",
            "tracking_url": "", "has_label": False, "label_print_url": ""}


def sale_row(p: Payment, ship: Shipment | None) -> dict:
    items = _items(p)
    order = None
    if p.order_id:
        order = {"id": p.order_id, "number": p.order.number, "status": p.order.status,
                 "status_label": p.order.get_status_display(), "coupon_code": p.order.coupon.code if p.order.coupon_id else ""}
    sub = {"id": p.subscription_id, "number": p.subscription.number} if p.subscription_id else None
    return {**payment_row(p), "invoice_url": p.invoice_url, "items": items, "units": sum(i["quantity"] for i in items),
            "order": order, "subscription": sub, "cycle_number": p.cycle.number if p.cycle_id else None,
            "shipment": _shipping(p, ship)}


@api_view(["GET"])
def sales_list(request):
    """Vendas (cobranças) com busca, filtros, abas com contadores, ordenação e paginação.

    ?all=1 devolve até 5.000 linhas de uma vez (para exportar a lista).
    """
    require_role(request.user, *PAYMENT_READ)
    params = request.query_params
    base = _filtered(params)
    counts = {key: (base.filter(cond) if cond is not None else base).count() for key, _label, cond in TABS}
    tab = params.get("tab") or "all"
    cond = next((c for k, _l, c in TABS if k == tab), None)
    qs = base.filter(cond) if cond is not None else base
    qs = qs.order_by(*ORDERING.get(params.get("sort") or "new", ORDERING["new"]))
    qs = qs.prefetch_related("order__lines", "cycle__kit__lines__sku__product")
    total = counts.get(tab, counts["all"])
    if params.get("all") == "1":
        page, pages, rows = 1, 1, list(qs[:EXPORT_LIMIT])
    else:
        try:
            page = max(1, int(params.get("page") or 1))
        except ValueError:
            page = 1
        pages = max(1, -(-total // PAGE_SIZE))
        page = min(page, pages)
        rows = list(qs[(page - 1) * PAGE_SIZE: page * PAGE_SIZE])
    ships = _shipments_for(rows)

    def ship_of(p):
        return ships.get(("order", p.order_id)) if p.order_id else ships.get(("cycle", p.cycle_id)) if p.cycle_id else None

    return Response({
        "results": [sale_row(p, ship_of(p)) for p in rows],
        "total": total, "page": page, "pages": pages, "page_size": PAGE_SIZE,
        "tabs": [{"key": k, "label": label, "count": counts[k]} for k, label, _c in TABS],
    })
