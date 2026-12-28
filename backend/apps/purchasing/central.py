"""Central de Custos e Aquisições: leitura das mesmas fontes que o resto do sistema usa.

Fontes (nenhum número aqui é digitado ou estimado à parte):
- Aquisição: itens de notas aprovadas (custo efetivo, que fecha com a nota).
- Desembolso: contas a pagar marcadas como pagas.
- Estoque: saldo físico × custo médio vigente (SKU.cost_cents).
- CMV e custo dos boxes: o mesmo Resultado do mês do Financeiro (custo congelado no pedido e no kit).
- Consumo operacional e perdas: movimentos de consumo com o custo médio do momento.
Cada linha devolve os ids de origem (nota, SKU, recebimento) para rastrear o valor até o registro.
"""

from __future__ import annotations

import csv
import io
from collections import defaultdict
from datetime import date, timedelta

from django.db import transaction
from django.db.models import Q, Sum
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.dateparse import parse_date
from rest_framework.decorators import api_view
from rest_framework.response import Response

from apps.catalog import member_pricing
from apps.catalog.models import SKU
from apps.core.exceptions import DomainError
from apps.core.services import Roles, audit, get_setting, has_role, raise_alert, require_role
from apps.inventory import services as stock
from apps.inventory.models import Lot, StockLevel, StockMovement
from apps.logistics.models import ShippingPackage

from .models import (ConsumptionRule, GoodsReceiptLine, Payable, PurchaseInvoice, PurchaseInvoiceItem, SkuCostChange,
                     Supplier)

CENTRAL_ROLES = (Roles.GESTOR, Roles.FINANCEIRO)
CONSUME_ROLES = (Roles.GESTOR, Roles.OPERACAO)
ACQUIRED = ("approved", "partial", "received")
OPERATIONAL = ("operational", "promo", "internal")
DEST_OPERATION = {"store": "store", "box": "subscriptions", "store_box": "all", "members": "all", "operational": "all", "promo": "all",
                  "internal": "corporate"}


def _period(params) -> tuple[date, date]:
    """Período do relatório. Padrão: os últimos 12 meses, do primeiro dia do mês até hoje."""
    today = timezone.localdate()
    y, m = today.year, today.month - 11
    while m <= 0:
        y, m = y - 1, m + 12
    start = parse_date(params.get("from") or "") or date(y, m, 1)
    end = parse_date(params.get("to") or "") or today
    if end < start:
        raise DomainError("O fim do período é antes do início.")
    return start, end


def _items_qs(params, start=None, end=None):
    qs = (PurchaseInvoiceItem.objects.filter(invoice__status__in=ACQUIRED).exclude(action="ignore")
          .select_related("invoice__supplier", "sku__product__category__parent", "category__parent"))
    if start:
        qs = qs.filter(invoice__issued_at__date__gte=start)
    if end:
        qs = qs.filter(invoice__issued_at__date__lte=end)
    if params.get("supplier"):
        qs = qs.filter(invoice__supplier_id=params["supplier"])
    if params.get("category"):
        from apps.catalog.models import Category

        ids = Category.expand_ids([int(params["category"])])
        qs = qs.filter(Q(sku__product__category_id__in=ids) | Q(sku__isnull=True, category_id__in=ids))
    if params.get("brand"):
        qs = qs.filter(sku__product__brand__iexact=params["brand"])
    if params.get("destination"):
        qs = qs.filter(destination=params["destination"])
    if params.get("sku"):
        qs = qs.filter(sku_id=params["sku"])
    if params.get("invoice"):
        qs = qs.filter(invoice_id=params["invoice"])
    if params.get("operation"):
        dests = [d for d, op in DEST_OPERATION.items() if op == params["operation"]]
        qs = qs.filter(destination__in=dests)
    if params.get("plan"):
        from apps.plans.models import Plan

        plan = Plan.objects.filter(pk=params["plan"]).first()
        comp = plan.current_composition() if plan else None
        cats = {pk for line in comp.ordered_lines() for pk in line.matching_category_ids()} if comp else set()
        qs = qs.filter(destination__in=("box", "store_box", "members"), sku__product__category_id__in=cats)
    return qs


def _months(start: date, end: date) -> list[date]:
    out, d = [], date(start.year, start.month, 1)
    while d <= end and len(out) < 24:
        out.append(d)
        d = date(d.year + (d.month // 12), d.month % 12 + 1, 1)
    return out


def stock_value() -> dict:
    rows = StockLevel.objects.select_related("sku").filter(physical__gt=0)
    value = sum(r.physical * r.sku.cost_cents for r in rows)
    return {"value_cents": value, "units": sum(r.physical for r in rows), "skus": rows.count(),
            "without_cost": sum(1 for r in rows if not r.sku.cost_cents)}


def _pending_receipt() -> int:
    from .services import whole_units

    total = 0
    for i in PurchaseInvoiceItem.objects.filter(invoice__status__in=("approved", "partial")).exclude(action="ignore"):
        total += max(0, (whole_units(i) or 0) - i.received_units) * i.effective_unit_cents
    return total


def _consumption(start: date, end: date) -> dict:
    out = defaultdict(int)
    for m in StockMovement.objects.filter(kind="consume", created_at__date__gte=start, created_at__date__lte=end):
        out[m.cost_category or "packaging"] += -m.quantity * (m.unit_cost_cents or 0)
    return dict(out)


def _cogs(start: date, end: date) -> dict:
    from apps.backoffice.finance import month_result

    store = food = club = 0
    for m in _months(start, end):
        cogs = next(line for line in month_result(m)["lines"] if line["key"] == "cogs")["detail"]
        store, food, club = store + cogs["store"], food + cogs["food"], club + cogs["club"]
    return {"store_cents": store, "food_cents": food, "boxes_cents": club, "total_cents": store + food + club,
            "months": [m.isoformat()[:7] for m in _months(start, end)]}


def overview_data(params) -> dict:
    start, end = _period(params)
    items = list(_items_qs(params, start, end))
    all_items = PurchaseInvoiceItem.objects.filter(invoice__status__in=ACQUIRED).exclude(action="ignore")
    sv = stock_value()
    consumption = _consumption(start, end)
    paid = Payable.objects.filter(status="paid", paid_on__gte=start, paid_on__lte=end).aggregate(v=Sum("paid_cents"))["v"] or 0
    year_ago = timezone.localdate() - timedelta(days=365)
    series = defaultdict(int)
    for i in items:
        if i.invoice.issued_at:
            series[i.invoice.issued_at.date().isoformat()[:7]] += i.effective_total_cents
    return {
        "period": {"from": start, "to": end},
        "kpis": {
            "acquired_total_cents": all_items.aggregate(v=Sum("effective_total_cents"))["v"] or 0,
            "acquired_period_cents": sum(i.effective_total_cents for i in items),
            "stock_capital_cents": sv["value_cents"], "stock_units": sv["units"], "skus_in_stock": sv["skus"],
            "skus_total": SKU.objects.filter(is_active=True).count(),
            "cogs": _cogs(start, end),
            "supplies_consumed_cents": consumption.get("packaging", 0),
            "supplies_acquired_cents": sum(i.effective_total_cents for i in items if i.destination in OPERATIONAL),
            "promo_consumed_cents": consumption.get("promo", 0), "internal_consumed_cents": consumption.get("internal", 0),
            "losses_cents": consumption.get("loss", 0),
            "active_suppliers": Supplier.objects.filter(is_active=True, invoices__issued_at__date__gte=year_ago,
                                                        invoices__status__in=ACQUIRED).distinct().count(),
            "pending_receipt_cents": _pending_receipt(),
            "pending_payment_cents": Payable.objects.filter(status="open").aggregate(v=Sum("amount_cents"))["v"] or 0,
            "paid_period_cents": paid,
        },
        "series": [{"month": k, "acquired_cents": v} for k, v in sorted(series.items())],
        "concepts": {
            "aquisicao": "Valor das mercadorias compradas (custo efetivo das notas aprovadas).",
            "desembolso": "Valor efetivamente pago aos fornecedores (contas marcadas como pagas).",
            "estoque": "Capital em mercadorias hoje: saldo físico × custo médio.",
            "cmv": "Custo das mercadorias vendidas: o custo congelado em cada pedido e box (mesmo número do Resultado).",
            "consumo": "Insumos, brindes e uso interno baixados do estoque, pelo custo médio do momento.",
            "perdas": "Baixas por avaria, vencimento ou descarte, pelo custo médio do momento.",
        },
    }


def _cat(item):
    return item.sku.product.category if item.sku_id else item.category


DIMENSIONS = {
    "supplier": ("Fornecedor", lambda i: (i.invoice.supplier_id, str(i.invoice.supplier or "Sem fornecedor"))),
    "brand": ("Marca", lambda i: ((i.sku.product.brand if i.sku else i.brand) or "Sem marca",) * 2),
    # Categoria única (14/12/2026): "Categoria" é o departamento; "Subcategoria", a categoria do produto.
    "category": ("Categoria", lambda i: ((_cat(i).department.pk, _cat(i).department.name) if _cat(i)
                                         else (None, "Sem categoria"))),
    "subcategory": ("Subcategoria", lambda i: ((_cat(i).pk, _cat(i).path) if _cat(i) else (None, "Sem subcategoria"))),
    "sku": ("SKU", lambda i: (i.sku_id, f"{i.sku.code} · {i.sku.display_name}" if i.sku else i.description)),
    "month": ("Período", lambda i: ((i.invoice.issued_at.date().isoformat()[:7] if i.invoice.issued_at else "sem data"),) * 2),
    "invoice": ("Nota fiscal", lambda i: (i.invoice_id, f"NF-e {i.invoice.number} · {i.invoice.supplier}")),
    "destination": ("Destinação", lambda i: (i.destination, i.get_destination_display())),
    "channel": ("Canal de venda", lambda i: (
        {"store": "loja", "box": "boxes", "store_box": "loja e boxes", "members": "loja e boxes"}.get(i.destination, "não vendável"),) * 2),
    "operation": ("Centro de custo", lambda i: (DEST_OPERATION.get(i.destination, "all"),
                                               {"store": "Loja", "subscriptions": "Assinaturas", "all": "Compartilhado",
                                                "corporate": "Corporativo"}[DEST_OPERATION.get(i.destination, "all")])),
}


def breakdown_data(params) -> dict:
    dim = params.get("dim") or "supplier"
    if dim not in DIMENSIONS:
        raise DomainError("Dimensão inválida.")
    start, end = _period(params)
    from .services import whole_units

    groups: dict = {}
    total = 0
    for i in _items_qs(params, start, end):
        key, label = DIMENSIONS[dim][1](i)
        g = groups.setdefault(str(key), {"key": key, "label": label, "value_cents": 0, "units": 0, "invoices": set(),
                                         "items": 0})
        g["value_cents"] += i.effective_total_cents
        g["units"] += whole_units(i) or 0
        g["invoices"].add(i.invoice_id)
        g["items"] += 1
        total += i.effective_total_cents
    rows = []
    for g in sorted(groups.values(), key=lambda g: -g["value_cents"]):
        rows.append({**g, "invoices": sorted(g["invoices"]), "invoice_count": len(g["invoices"]),
                     "share": round(g["value_cents"] / total, 4) if total else None,
                     "avg_unit_cents": round(g["value_cents"] / g["units"]) if g["units"] else None})
    return {"dimension": dim, "label": DIMENSIONS[dim][0], "total_cents": total, "rows": rows,
            "dimensions": [{"value": k, "label": v[0]} for k, v in DIMENSIONS.items()], "period": {"from": start, "to": end}}


def sku_history_data(sku: SKU) -> dict:
    from apps.backoffice import product_pricing as pp

    changes = list(SkuCostChange.objects.filter(sku=sku).select_related("supplier", "invoice").order_by("created_at", "id"))
    purchases = [c for c in changes if c.source == "receipt"]
    costs = [c.unit_cost_cents for c in purchases]
    level = StockLevel.objects.filter(sku=sku).first()
    moves = StockMovement.objects.filter(sku=sku)
    sold = moves.filter(kind="ship", reference_type__in=("orders.Order", "subscriptions.Cycle")).aggregate(v=Sum("quantity"))["v"] or 0
    boxes = moves.filter(kind="ship", reference_type="curation.Kit").aggregate(v=Sum("quantity"))["v"] or 0
    consumed = -(moves.filter(kind="consume").aggregate(v=Sum("quantity"))["v"] or 0)
    received = sum(c.quantity for c in purchases) - sum(-c.quantity for c in changes if c.source == "reversal")
    by_supplier = defaultdict(lambda: {"units": 0, "value_cents": 0, "last_cost_cents": None, "purchases": 0})
    for c in purchases:
        row = by_supplier[str(c.supplier or "Sem fornecedor")]
        row["units"] += c.quantity
        row["value_cents"] += c.quantity * c.unit_cost_cents
        row["last_cost_cents"] = c.unit_cost_cents
        row["purchases"] += 1
    impact = None
    if sku.price_cents:
        items = pp._items()
        units, _ = pp.items_per_order()
        now = pp.unit_breakdown(price_cents=sku.price_cents, cost_cents=sku.cost_cents, items=items, per_order_units=units)
        first = pp.unit_breakdown(price_cents=sku.price_cents, cost_cents=costs[0], items=items,
                                  per_order_units=units) if costs else None
        impact = {"price_cents": sku.price_cents, "gross_margin_now": now["gross_margin"],
                  "contribution_margin_now": now["contribution_margin"],
                  "gross_margin_at_first_cost": first["gross_margin"] if first else None}
    physical = level.physical if level else 0
    return {
        "sku": {"id": sku.pk, "code": sku.code, "name": sku.display_name, "purpose": sku.purpose,
                "category": sku.product.category.name, "brand": sku.product.brand},
        "first_cost_cents": costs[0] if costs else None, "last_cost_cents": sku.last_cost_cents,
        "avg_cost_cents": sku.cost_cents, "min_cost_cents": min(costs) if costs else None,
        "max_cost_cents": max(costs) if costs else None,
        "change_since_first": round((costs[-1] - costs[0]) / costs[0], 4) if len(costs) > 1 and costs[0] else None,
        "purchased_units": received, "available_units": (physical - level.reserved) if level else 0,
        "physical_units": physical, "sold_units": sold, "box_units": boxes, "consumed_units": consumed,
        "stock_value_cents": physical * sku.cost_cents, "by_supplier": [{"supplier": k, **v} for k, v in by_supplier.items()],
        "timeline": [{"at": c.created_at, "source": c.source, "source_label": c.get_source_display(),
                      "unit_cost_cents": c.unit_cost_cents, "avg_after_cents": c.avg_after_cents,
                      "avg_before_cents": c.avg_before_cents, "quantity": c.quantity,
                      "supplier": str(c.supplier or ""), "invoice_id": c.invoice_id,
                      "invoice": c.invoice.number if c.invoice_id else ""} for c in changes],
        "impact": impact,
    }


def suppliers_data(params) -> dict:
    start, end = _period(params)
    from .services import whole_units

    total = 0
    rows: dict = {}
    for i in _items_qs(params, start, end):
        s = i.invoice.supplier
        r = rows.setdefault(s.pk if s else 0, {"supplier_id": s.pk if s else None, "supplier": str(s or "Sem fornecedor"),
                                               "payment_terms": s.payment_terms if s else "", "value_cents": 0,
                                               "units": 0, "invoices": set(), "skus": set()})
        r["value_cents"] += i.effective_total_cents
        r["units"] += whole_units(i) or 0
        r["invoices"].add(i.invoice_id)
        if i.sku_id:
            r["skus"].add(i.sku_id)
        total += i.effective_total_cents
    paid = dict(Payable.objects.filter(status="paid").values_list("supplier_id").annotate(v=Sum("paid_cents")))
    open_ = dict(Payable.objects.filter(status="open").values_list("supplier_id").annotate(v=Sum("amount_cents")))
    # Capital parado em produtos do fornecedor: saldo × custo médio dos SKUs que ele forneceu (último fornecedor).
    last_supplier = {}
    for c in SkuCostChange.objects.filter(source="receipt").order_by("created_at"):
        last_supplier[c.sku_id] = c.supplier_id
    capital = defaultdict(int)
    for lvl in StockLevel.objects.select_related("sku").filter(physical__gt=0, sku_id__in=last_supplier.keys()):
        capital[last_supplier[lvl.sku_id]] += lvl.physical * lvl.sku.cost_cents
    out = []
    for r in sorted(rows.values(), key=lambda r: -r["value_cents"]):
        sid = r["supplier_id"]
        out.append({**r, "invoices": len(r["invoices"]), "skus": len(r["skus"]),
                    "share": round(r["value_cents"] / total, 4) if total else None,
                    "avg_ticket_cents": round(r["value_cents"] / len(r["invoices"])) if r["invoices"] else None,
                    "paid_cents": paid.get(sid, 0), "open_cents": open_.get(sid, 0), "stock_capital_cents": capital.get(sid, 0)})
    return {"total_cents": total, "rows": out, "period": {"from": start, "to": end}}


def boxes_data(params) -> dict:
    """Previsto (composição pelo estoque) x realizado (kits fechados, custo congelado) por box e por lote mensal."""
    from apps.backoffice import plan_pricing
    from apps.curation.models import KitLine
    from apps.plans.models import Plan

    target_bp = plan_pricing.target_margin_bp()
    plans = []
    for plan in Plan.objects.filter(is_active=True).order_by("name"):
        costs = plan_pricing.composition_costs(plan)
        planned = costs["composition"]["avg_cents"] if costs["composition"] else None
        per_kit: dict = defaultdict(lambda: {"cost": 0, "month": None})
        for r in (KitLine.objects.filter(kit__status="closed", status="active", kit__cycle__plan_id=plan.pk)
                  .values("kit_id", "unit_cost_cents", "quantity", "kit__closed_at")):
            k = per_kit[r["kit_id"]]
            k["cost"] += r["unit_cost_cents"] * r["quantity"]
            k["month"] = r["kit__closed_at"].date().isoformat()[:7] if r["kit__closed_at"] else "sem data"
        lots: dict = defaultdict(list)
        for k in per_kit.values():
            lots[k["month"]].append(k["cost"])
        realized = [k["cost"] for k in per_kit.values()]
        avg_real = round(sum(realized) / len(realized)) if realized else None
        offer = plan.current_offer()
        price = offer.price_for(1) if offer else None
        breakdown = plan_pricing.plan_breakdown(plan, price_cents=price, product_cost_cents=avg_real or planned or 0) \
            if price else None
        alerts = []
        ref = avg_real if avg_real is not None else planned
        if plan.max_cost_cents and ref and ref > plan.max_cost_cents:
            alerts.append({"level": "danger", "text": f"Custo acima do teto de {plan.max_cost_cents / 100:.2f}."})
        if breakdown and breakdown["contribution_margin"] is not None and breakdown["contribution_margin"] * 10000 < target_bp:
            alerts.append({"level": "warn", "text": "Margem de contribuição abaixo da meta dos boxes."})
        if planned and avg_real and abs(avg_real - planned) > planned * 0.1:
            alerts.append({"level": "info", "text": "Realizado difere mais de 10% do previsto."})
        plans.append({
            "plan_id": plan.pk, "plan": plan.name, "budget_cents": plan.max_cost_cents, "planned_cents": planned,
            "planned_min_cents": costs["composition"]["min_cents"] if costs["composition"] else None,
            "planned_max_cents": costs["composition"]["max_cents"] if costs["composition"] else None,
            "realized_avg_cents": avg_real, "realized_min_cents": min(realized) if realized else None,
            "realized_max_cents": max(realized) if realized else None, "kits": len(realized),
            "difference_cents": (avg_real - planned) if avg_real is not None and planned is not None else None,
            "lots": [{"month": m, "kits": len(v), "total_cents": sum(v), "avg_cents": round(sum(v) / len(v))}
                     for m, v in sorted(lots.items())],
            "price_cents": price, "breakdown": breakdown, "target_bp": target_bp, "alerts": alerts,
        })
    return {"plans": plans}


def valuation_data() -> dict:
    """Valor do estoque por situação. Cada unidade física cai em uma única faixa (sem dupla contagem)."""
    today = timezone.localdate()
    expired = defaultdict(int)
    for lot in Lot.objects.filter(quantity_remaining__gt=0).filter(Q(expires_on__lt=today) | Q(is_blocked=True)):
        expired[lot.sku_id] += lot.quantity_remaining
    buckets = {k: {"units": 0, "value_cents": 0, "skus": 0} for k in
               ("available", "reserved", "boxes", "operational", "blocked", "expired_damaged", "in_transit")}
    labels = {"available": "Disponível para venda", "reserved": "Reservado (pedidos e boxes)",
              "boxes": "Destinado só aos boxes", "operational": "Estoque operacional (insumos, brindes, uso interno)",
              "blocked": "Bloqueado (rascunho ou inativo)", "expired_damaged": "Vencido, bloqueado ou avariado",
              "in_transit": "Em trânsito (comprado, não recebido)"}
    physical_value = 0
    rows = []

    def add(bucket, units, cost):
        if units > 0:
            buckets[bucket]["units"] += units
            buckets[bucket]["value_cents"] += units * cost
            buckets[bucket]["skus"] += 1

    for lvl in StockLevel.objects.select_related("sku__product"):
        sku, cost = lvl.sku, lvl.sku.cost_cents
        physical_value += lvl.physical * cost
        add("expired_damaged", lvl.damaged, cost)
        free = lvl.physical - lvl.reserved
        bad = min(expired.get(sku.pk, 0), free)
        free -= bad
        add("expired_damaged", bad, cost)
        add("reserved", lvl.reserved, cost)
        if not (sku.is_active and sku.product.is_active) and sku.purpose not in OPERATIONAL:
            add("blocked", free, cost)
        elif sku.purpose in OPERATIONAL:
            add("operational", free, cost)
        elif sku.purpose == "box":
            add("boxes", free, cost)
        else:
            add("available", free, cost)
        if lvl.physical or lvl.damaged:
            rows.append({"sku_id": sku.pk, "code": sku.code, "name": sku.display_name, "purpose": sku.purpose,
                         "physical": lvl.physical, "reserved": lvl.reserved, "damaged": lvl.damaged,
                         "expired": bad, "cost_cents": cost, "value_cents": lvl.physical * cost})
    from .services import whole_units

    for i in PurchaseInvoiceItem.objects.filter(invoice__status__in=("approved", "partial")).exclude(action="ignore"):
        left = max(0, (whole_units(i) or 0) - i.received_units)
        if left:
            buckets["in_transit"]["units"] += left
            buckets["in_transit"]["value_cents"] += left * i.effective_unit_cents
            buckets["in_transit"]["skus"] += 1
    on_hand = sum(buckets[k]["value_cents"] for k in ("available", "reserved", "boxes", "operational", "blocked"))
    damaged_value = sum(lvl.damaged * lvl.sku.cost_cents for lvl in StockLevel.objects.select_related("sku"))
    reconciles = on_hand + buckets["expired_damaged"]["value_cents"] - damaged_value == physical_value
    return {"buckets": [{"key": k, "label": labels[k], **v} for k, v in buckets.items()],
            "physical_value_cents": physical_value, "reconciles": reconciles,
            "rows": sorted(rows, key=lambda r: -r["value_cents"])[:500],
            "method": "Custo médio ponderado móvel (D1)"}


def supplies_data(params) -> dict:
    start, end = _period(params)
    rows = []
    rules = defaultdict(list)
    for r in ConsumptionRule.objects.filter(is_active=True).select_related("plan"):
        rules[r.sku_id].append({"per": r.get_per_display(), "quantity": r.quantity, "plan": r.plan.name if r.plan_id else "todos"})
    for sku in SKU.objects.filter(purpose__in=OPERATIONAL).select_related("product", "stock"):
        received = GoodsReceiptLine.objects.filter(sku=sku, receipt__status="posted").aggregate(v=Sum("units"))["v"] or 0
        moves = StockMovement.objects.filter(sku=sku, kind="consume")
        consumed = -(moves.aggregate(v=Sum("quantity"))["v"] or 0)
        consumed_period = -(moves.filter(created_at__date__gte=start, created_at__date__lte=end)
                            .aggregate(v=Sum("quantity"))["v"] or 0)
        value_period = sum(-m.quantity * (m.unit_cost_cents or 0) for m in
                           moves.filter(created_at__date__gte=start, created_at__date__lte=end))
        level = getattr(sku, "stock", None)
        rows.append({"sku_id": sku.pk, "code": sku.code, "name": sku.display_name, "purpose": sku.purpose,
                     "avg_cost_cents": sku.cost_cents, "last_cost_cents": sku.last_cost_cents,
                     "acquired_units": received, "consumed_units": consumed, "consumed_period_units": consumed_period,
                     "consumed_period_cents": value_period, "balance_units": level.physical if level else 0,
                     "balance_cents": (level.physical if level else 0) * sku.cost_cents,
                     "per_operation_cents": sum(r["quantity"] for r in rules[sku.pk]) * sku.cost_cents if rules[sku.pk] else None,
                     "rules": rules[sku.pk]})
    per_box = sum(r.quantity * r.sku.cost_cents for r in ConsumptionRule.objects.filter(is_active=True, per="box",
                                                                                         plan__isnull=True).select_related("sku"))
    per_order = sum(r.quantity * r.sku.cost_cents for r in ConsumptionRule.objects.filter(is_active=True, per="order")
                    .select_related("sku"))
    return {"rows": rows, "packaging_per_box_cents": per_box, "packaging_per_order_cents": per_order,
            "consumption_enabled": bool(get_setting("packaging_consumption_enabled", False)),
            "period": {"from": start, "to": end}}


def alerts_data() -> list[dict]:
    from apps.backoffice import product_pricing as pp
    from apps.catalog.models import Category

    out = []
    today = timezone.localdate()
    since = today - timedelta(days=90)
    inc = float(get_setting("purchase_alert_cost_increase", 0.10) or 0.10)
    drop = float(get_setting("purchase_alert_margin_drop", 0.05) or 0.05)
    last_by_sku: dict = {}
    for c in SkuCostChange.objects.filter(source="receipt").select_related("sku__product").order_by("created_at"):
        prev = last_by_sku.get(c.sku_id)
        if prev and c.created_at.date() >= since and prev.unit_cost_cents and \
                (c.unit_cost_cents - prev.unit_cost_cents) / prev.unit_cost_cents > inc:
            out.append({"kind": "cost_increase", "level": "warn", "sku_id": c.sku_id, "invoice_id": c.invoice_id,
                        "text": f"{c.sku.code}: custo de compra subiu {(c.unit_cost_cents - prev.unit_cost_cents) / prev.unit_cost_cents:.0%} "
                                f"({prev.unit_cost_cents / 100:.2f} → {c.unit_cost_cents / 100:.2f})."})
        last_by_sku[c.sku_id] = c
    items = pp._items()
    units, _ = pp.items_per_order()
    for sku in SKU.objects.filter(is_active=True, price_cents__isnull=False).select_related("product"):
        ch = SkuCostChange.objects.filter(sku=sku).order_by("-created_at").first()
        if ch and ch.avg_before_cents and sku.price_cents:
            before = (sku.price_cents - ch.avg_before_cents) / sku.price_cents
            after = (sku.price_cents - sku.cost_cents) / sku.price_cents
            if before - after > drop:
                out.append({"kind": "margin_drop", "level": "warn", "sku_id": sku.pk,
                            "text": f"{sku.code}: margem bruta caiu de {before:.0%} para {after:.0%} com o custo novo."})
    for p in boxes_data({})["plans"]:
        for a in p["alerts"]:
            if a["level"] in ("danger", "warn"):
                out.append({"kind": "box_budget", "level": a["level"], "plan_id": p["plan_id"], "text": f"{p['plan']}: {a['text']}"})
            elif a["level"] == "info":
                out.append({"kind": "box_divergence", "level": "info", "plan_id": p["plan_id"], "text": f"{p['plan']}: {a['text']}"})
    days = int(get_setting("purchase_alert_low_turnover_days", 90) or 90)
    cutoff = timezone.now() - timedelta(days=days)
    for lvl in StockLevel.objects.select_related("sku").filter(physical__gt=0):
        moves = StockMovement.objects.filter(sku=lvl.sku)
        if moves.filter(created_at__lt=cutoff).exists() and not moves.filter(
                kind__in=("ship", "consume"), created_at__gte=cutoff).exists():
            out.append({"kind": "low_turnover", "level": "info", "sku_id": lvl.sku_id,
                        "text": f"{lvl.sku.code}: {lvl.physical} un. sem saída há mais de {days} dias "
                                f"({lvl.physical * lvl.sku.cost_cents / 100:.2f} parados)."})
    cap = int(get_setting("purchase_alert_stock_capital_cents", 0) or 0)
    sv = stock_value()
    if cap and sv["value_cents"] > cap:
        out.append({"kind": "stock_capital", "level": "warn",
                    "text": f"Capital em estoque de {sv['value_cents'] / 100:.2f} passa do limite de {cap / 100:.2f}."})
    for lvl in StockLevel.objects.select_related("sku").filter(physical__gt=0, sku__cost_cents=0):
        out.append({"kind": "no_cost", "level": "warn", "sku_id": lvl.sku_id,
                    "text": f"{lvl.sku.code}: em estoque sem custo cadastrado."})
    no_member = [c for c in Category.objects.select_related("parent").filter(
        member_discount_bp__isnull=True, products__skus__purpose__in=("store", "store_box", "members"),
        products__skus__is_active=True).distinct() if c.effective("member_discount_bp") is None]
    if member_pricing.load_rule().enabled:  # o desconto fixo da loja cobre as categorias sem desconto próprio
        no_member = []
    for cat in no_member:
        out.append({"kind": "no_pricing_rule", "level": "info", "category_id": cat.pk,
                    "text": f"Categoria {cat.name} sem desconto de membro sugerido: preço de assinante fica pendente."})
    probe = pp.unit_breakdown(price_cents=10000, cost_cents=0, items=items, per_order_units=units)
    if "imposto sobre a receita" in probe["missing"]:
        out.append({"kind": "no_pricing_rule", "level": "warn",
                    "text": "Imposto sobre a receita da Loja não cadastrado em Financeiro › Custos: preços não são sugeridos."})
    share = float(get_setting("purchase_alert_supplier_share", 0.5) or 0.5)
    rep = suppliers_data({"from": since.isoformat(), "to": today.isoformat()})
    for r in rep["rows"]:
        if r["share"] and r["share"] > share and len(rep["rows"]) > 1:
            out.append({"kind": "supplier_concentration", "level": "info", "supplier_id": r["supplier_id"],
                        "text": f"{r['supplier']} concentra {r['share']:.0%} das compras dos últimos 90 dias."})
    return out


# ---------------------------------------------------------------- endpoints


@api_view(["GET"])
def overview(request):
    require_role(request.user, *CENTRAL_ROLES)
    return Response(overview_data(request.query_params))


@api_view(["GET"])
def breakdown(request):
    require_role(request.user, *CENTRAL_ROLES)
    return Response(breakdown_data(request.query_params))


@api_view(["GET"])
def sku_history(request, pk: int):
    require_role(request.user, *CENTRAL_ROLES, Roles.CURADOR, Roles.OPERACAO)
    return Response(sku_history_data(get_object_or_404(SKU.objects.select_related("product__category"), pk=pk)))


@api_view(["GET"])
def suppliers_report(request):
    require_role(request.user, *CENTRAL_ROLES)
    return Response(suppliers_data(request.query_params))


@api_view(["GET"])
def boxes_report(request):
    require_role(request.user, *CENTRAL_ROLES, Roles.CURADOR)
    return Response(boxes_data(request.query_params))


@api_view(["GET"])
def valuation(request):
    require_role(request.user, *CENTRAL_ROLES, Roles.OPERACAO)
    return Response(valuation_data())


@api_view(["GET"])
def supplies(request):
    require_role(request.user, *CENTRAL_ROLES, Roles.OPERACAO)
    return Response({**supplies_data(request.query_params), "can_edit": has_role(request.user, *CONSUME_ROLES)})


@api_view(["GET"])
def alerts(request):
    require_role(request.user, *CENTRAL_ROLES)
    return Response({"alerts": alerts_data()})


@api_view(["GET"])
def export(request):
    """CSV (abre no Excel): itens das notas com custo efetivo, ou o agrupamento escolhido. Separador ;, UTF-8 com BOM."""
    require_role(request.user, *CENTRAL_ROLES)
    report = request.query_params.get("report") or "items"
    buf = io.StringIO()
    buf.write("﻿")
    w = csv.writer(buf, delimiter=";")

    def money(c):
        return f"{(c or 0) / 100:.2f}".replace(".", ",")

    if report == "breakdown":
        data = breakdown_data(request.query_params)
        w.writerow([data["label"], "Valor (R$)", "Participação", "Unidades", "Custo médio unit. (R$)", "Notas"])
        for r in data["rows"]:
            w.writerow([r["label"], money(r["value_cents"]), f"{(r['share'] or 0) * 100:.1f}%".replace(".", ","),
                        r["units"], money(r["avg_unit_cents"]), r["invoice_count"]])
    elif report == "valuation":
        data = valuation_data()
        w.writerow(["SKU", "Produto", "Destinação", "Físico", "Reservado", "Avariado", "Vencido", "Custo médio (R$)",
                    "Valor (R$)"])
        for r in data["rows"]:
            w.writerow([r["code"], r["name"], r["purpose"], r["physical"], r["reserved"], r["damaged"], r["expired"],
                        money(r["cost_cents"]), money(r["value_cents"])])
    else:
        start, end = _period(request.query_params)
        w.writerow(["Emissão", "NF-e", "Chave", "Fornecedor", "Item", "Descrição", "SKU", "Destinação", "Qtd nota",
                    "Fator", "Unidades", "Valor produtos (R$)", "Rateio (R$)", "Custo efetivo total (R$)",
                    "Custo efetivo unit. (R$)", "NCM"])
        for i in _items_qs(request.query_params, start, end).order_by("invoice__issued_at", "invoice_id", "line"):
            w.writerow([i.invoice.issued_at.date().isoformat() if i.invoice.issued_at else "", i.invoice.number,
                        i.invoice.access_key, str(i.invoice.supplier or ""), i.line, i.description,
                        i.sku.code if i.sku else "", i.get_destination_display(), str(i.quantity).replace(".", ","),
                        str(i.conversion_factor).replace(".", ","), (i.quantity * i.conversion_factor),
                        money(i.total_cents), money(i.allocated_cents), money(i.effective_total_cents),
                        money(i.effective_unit_cents), i.ncm])
    audit(request.user, "purchasing_report_exported", request.user, reason=report)
    resp = HttpResponse(buf.getvalue(), content_type="text/csv; charset=utf-8")
    resp["Content-Disposition"] = f'attachment; filename="petvila-compras-{report}-{timezone.localdate():%Y%m%d}.csv"'
    return resp


# ---------------------------------------------------------------- consumo de insumos e perdas


def consume_for_shipment(shipment, actor=None) -> list:
    """Receita de embalagem (D7): baixa os insumos de cada envio. Desligado por padrão; nunca trava a expedição."""
    if not get_setting("packaging_consumption_enabled", False):
        return []
    kind = shipment.kind
    if kind == "kit":
        cycle = shipment.cycle
        plan_id = (cycle.plan_id or cycle.subscription.plan_id) if cycle else None
        rules = ConsumptionRule.objects.filter(is_active=True, per="box").filter(Q(plan__isnull=True) | Q(plan_id=plan_id))
        operation = "subscriptions"
    elif kind in ("store", "food"):
        rules = ConsumptionRule.objects.filter(is_active=True, per="order")
        if kind == "store" and shipment.packing_confirmed_at:
            # A caixa usada é a da conferência; a receita segue valendo para o resto (fita, papel, etiqueta).
            rules = rules.exclude(sku__in=ShippingPackage.objects.exclude(supply_sku=None).values("supply_sku"))
        operation = "store"
    else:
        return []
    needs = [(rule.sku, rule.quantity, f"pack:{shipment.pk}:{rule.pk}") for rule in rules.select_related("sku")]
    volumes = []
    if kind == "store" and shipment.packing_confirmed_at:
        volumes = list(shipment.volumes.exclude(package__supply_sku=None).select_related("package__supply_sku"))
        needs += [(v.package.supply_sku, 1, f"pack:{shipment.pk}:volume:{v.position}") for v in volumes]
    out = []
    for sku, quantity, key in needs:
        mv = stock.consume(sku, quantity, category="packaging", actor=actor, operation=operation,
                           reason=f"Embalagem do envio {shipment.number}", reference=shipment, allow_partial=True, key=key)
        if mv is None or -mv.quantity < quantity:
            raise_alert("packaging_short", f"Insumo em falta: {sku.code}",
                        detail=f"O envio {shipment.number} pedia {quantity} un. e o estoque não tinha.",
                        obj=sku, dedupe_key=f"packaging-short-{sku.pk}-{timezone.localdate()}")
        if mv is not None:
            out.append(mv)
    if volumes:
        shipment.volumes.filter(pk__in=[v.pk for v in volumes]).update(from_stock=True)
    return out


@api_view(["GET", "POST"])
def consumption(request):
    require_role(request.user, *CENTRAL_ROLES, *CONSUME_ROLES)
    if request.method == "POST":
        require_role(request.user, *CONSUME_ROLES)
        d = request.data
        sku = get_object_or_404(SKU, pk=d.get("sku"))
        category = d.get("category") or "packaging"
        operation = d.get("operation") or "all"
        if operation not in ("all", "subscriptions", "store", "corporate"):
            raise DomainError("Centro de resultado inválido.")
        reason = str(d.get("reason") or "").strip()
        if not reason:
            raise DomainError("Informe o motivo da baixa.")
        if category in ("packaging", "promo", "internal") and sku.purpose not in OPERATIONAL and category != "promo":
            raise DomainError("Consumo de embalagem e uso interno é só para insumos. Para perda use a classificação Perda.")
        with transaction.atomic():
            mv = stock.consume(sku, int(d.get("units") or 0), category=category, actor=request.user, operation=operation,
                               reason=reason, key=str(d.get("key") or "")[:150] or None)
        audit(request.user, "stock_consumed", sku, reason=reason[:500],
              changes={"unidades": -mv.quantity, "classificacao": category, "custo": mv.unit_cost_cents})
        return Response({"id": mv.pk, "units": -mv.quantity, "unit_cost_cents": mv.unit_cost_cents}, status=201)
    rows = [{"id": m.pk, "sku": m.sku.code, "name": m.sku.display_name, "units": -m.quantity,
             "unit_cost_cents": m.unit_cost_cents, "value_cents": -m.quantity * (m.unit_cost_cents or 0),
             "category": m.cost_category, "category_label": stock.COST_CATEGORIES.get(m.cost_category, ""),
             "operation": m.operation, "reason": m.reason, "created_at": m.created_at,
             "actor": (m.actor.full_name or m.actor.email) if m.actor_id else "Sistema"}
            for m in StockMovement.objects.filter(kind="consume").select_related("sku__product", "actor")
            .order_by("-created_at")[:300]]
    return Response({"movements": rows, "categories": [{"value": k, "label": v} for k, v in stock.COST_CATEGORIES.items()]})


@api_view(["GET", "POST"])
def consumption_rules(request):
    require_role(request.user, *CENTRAL_ROLES, *CONSUME_ROLES)
    if request.method == "POST":
        require_role(request.user, Roles.GESTOR)
        d = request.data
        sku = get_object_or_404(SKU, pk=d.get("sku"))
        if sku.purpose not in OPERATIONAL:
            raise DomainError("A receita de embalagem usa só insumos operacionais.")
        if d.get("per") not in ConsumptionRule.Per.values:
            raise DomainError("Escolha se a regra vale por box ou por pedido.")
        qty = int(d.get("quantity") or 0)
        if qty <= 0:
            raise DomainError("Quantidade inválida.")
        rule = ConsumptionRule.objects.create(per=d["per"], sku=sku, quantity=qty, plan_id=d.get("plan") or None)
        audit(request.user, "consumption_rule_created", sku, changes={"por": rule.per, "quantidade": qty})
    rules = [{"id": r.pk, "per": r.per, "per_label": r.get_per_display(), "plan_id": r.plan_id,
              "plan": r.plan.name if r.plan_id else "", "sku_id": r.sku_id, "sku": r.sku.code, "name": r.sku.display_name,
              "quantity": r.quantity, "unit_cost_cents": r.sku.cost_cents, "cost_cents": r.quantity * r.sku.cost_cents,
              "is_active": r.is_active}
             for r in ConsumptionRule.objects.select_related("sku__product", "plan")]
    return Response({"rules": rules, "enabled": bool(get_setting("packaging_consumption_enabled", False)),
                     "can_edit": has_role(request.user, Roles.GESTOR)}, status=201 if request.method == "POST" else 200)


@api_view(["PATCH", "DELETE"])
def consumption_rule(request, pk: int):
    require_role(request.user, Roles.GESTOR)
    rule = get_object_or_404(ConsumptionRule, pk=pk)
    if request.method == "DELETE":
        audit(request.user, "consumption_rule_removed", rule.sku, changes={"por": rule.per})
        rule.delete()
        return Response(status=204)
    if "quantity" in request.data:
        qty = int(request.data["quantity"] or 0)
        if qty <= 0:
            raise DomainError("Quantidade inválida.")
        rule.quantity = qty
    if "is_active" in request.data:
        rule.is_active = bool(request.data["is_active"])
    rule.save()
    return Response({"id": rule.pk, "quantity": rule.quantity, "is_active": rule.is_active})

