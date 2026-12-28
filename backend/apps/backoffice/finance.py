"""Números de gestão: faturamento, custos, margem, resultado do mês (DRE) e séries para os gráficos.

Regime de caixa: receita = cobranças confirmadas no mês. Custo dos produtos = custo gravado no fechamento
(pedidos e kits); kit ainda não montado usa o custo médio real do box ou, sem histórico, o teto de custo.
Todos os valores em centavos.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from datetime import date, timedelta

from django.db.models import Q, Sum
from django.utils import timezone

from apps.core.services import get_setting, low_stock_threshold

from .fincalc import apply_rate, ratio, round_cents, split_proportional
from .models import Campaign, CostItem, month_start

logger = logging.getLogger(__name__)

DEFAULT_FEE_RATE = 0.035  # usado só sem histórico de valor líquido do Asaas


# ---------------------------------------------------------------- datas


def add_months(d: date, n: int) -> date:
    y, m = divmod(d.month - 1 + n, 12)
    return date(d.year + y, m + 1, 1)


def month_end(d: date) -> date:
    return add_months(month_start(d), 1) - timedelta(days=1)


def last_months(n: int, until: date | None = None) -> list[date]:
    last = month_start(until or timezone.localdate())
    return [add_months(last, -i) for i in range(n - 1, -1, -1)]


def parse_month(value: str | None) -> date:
    if value:
        try:
            y, m = value.split("-")[:2]
            return date(int(y), int(m), 1)
        except (ValueError, TypeError):
            pass
    return month_start(timezone.localdate())


# ---------------------------------------------------------------- assinaturas


def _subscription_end(sub) -> date | None:
    if sub.status not in ("canceled", "ended"):
        return None
    if sub.cancel_effective_date:
        return sub.cancel_effective_date
    return timezone.localdate(sub.updated_at)


def _monthly_value(sub) -> int:
    if sub.kind == "kit":
        return sub.price_cents
    return int(sub.price_cents * 30 / (sub.frequency_days or 30))


def subscriptions_at(day: date, subs=None) -> list:
    """Assinaturas vigentes num dia (iniciadas e não encerradas)."""
    from apps.subscriptions.models import Subscription

    if subs is None:
        subs = list(Subscription.objects.filter(started_at__isnull=False).select_related("plan"))
    out = []
    for sub in subs:
        if sub.started_at is None or timezone.localdate(sub.started_at) > day:
            continue
        end = _subscription_end(sub)
        if end is not None and end <= day:
            continue
        if sub.status == "pending":
            continue
        out.append(sub)
    return out


# ---------------------------------------------------------------- custos e taxas


def fee_rate() -> float:
    """Taxa média real do provedor (1 - líquido/bruto) nos pagamentos com valor líquido conhecido."""
    from apps.payments.models import PAID_STATUSES, Payment

    agg = Payment.objects.filter(status__in=PAID_STATUSES, net_value_cents__isnull=False).aggregate(
        g=Sum("value_cents"), n=Sum("net_value_cents"))
    if agg["g"]:
        return max(0.0, 1 - (agg["n"] or 0) / agg["g"])
    return float(get_setting("payment_fee_rate", DEFAULT_FEE_RATE) or DEFAULT_FEE_RATE)


BOX_UNIT_KINDS = (CostItem.Kind.PER_BOX, CostItem.Kind.PER_SHIPMENT)


def cost_items_for(month: date, include_optional: bool = False) -> list[CostItem]:
    return [c for c in CostItem.objects.select_related("plan") if c.active_in(month)
            and (include_optional or not c.is_optional)]


def campaign_spend_for(month: date) -> int:
    total = 0
    for camp in Campaign.objects.filter(spent_cents__gt=0):
        months = camp.months()
        if month_start(month) in months:
            total += camp.spent_cents // len(months)
    return total


def average_kit_cost(plan_id: int) -> int | None:
    from apps.curation.models import KitLine

    rows = (KitLine.objects.filter(kit__status="closed", status="active", kit__cycle__plan_id=plan_id)
            .values("kit_id", "unit_cost_cents", "quantity"))
    per_kit: dict[int, int] = defaultdict(int)
    for r in rows:
        per_kit[r["kit_id"]] += r["unit_cost_cents"] * r["quantity"]
    if not per_kit:
        return None
    return sum(per_kit.values()) // len(per_kit)


def _kit_cost(cycle) -> tuple[int, bool]:
    """(custo, estimado?) do box de um ciclo pago."""
    kit = getattr(cycle, "kit", None)
    if kit is not None:
        lines = [line for line in kit.lines.all() if line.status == "active"]
        if lines:
            closed = kit.status == "closed"
            return sum((line.unit_cost_cents if closed and line.unit_cost_cents else line.sku.cost_cents) * line.quantity
                       for line in lines), not closed
    plan = cycle.plan or cycle.subscription.plan
    if plan is None:
        return 0, True
    avg = average_kit_cost(plan.pk)
    return (avg if avg is not None else (plan.max_cost_cents or 0)), True


# ---------------------------------------------------------------- resultado do mês


OPERATIONS = ("subscriptions", "store")
OPERATION_LABELS = {"subscriptions": "01 · Assinaturas", "store": "02 · Loja", "corporate": "03 · Corporativo"}


def _new_bucket() -> dict:
    return {"revenue": 0, "refunds": 0, "taxes": 0, "cogs": 0, "fees": 0, "variable": [], "fixed": []}


def _split_by_op(item: CostItem, compute) -> dict[str, tuple[int, int]]:
    """Custo variável por operação: a da operação escolhida ou, em Todas/Corporativo, cada operação com a sua base."""
    ops = OPERATIONS if item.operation in CostItem.SHARED_OPERATIONS else (item.operation,)
    return {op: compute(op) for op in ops}


def month_result(month: date) -> dict:
    """Resultado do mês (DRE gerencial) por centro de resultado e consolidado, com quebra por box.

    Cada valor nasce numa operação (Assinaturas ou Loja) ou no Corporativo; o consolidado é a soma. O rateio só
    move despesas fixas do Corporativo para as operações, então nada é contado duas vezes nem some.
    """
    from apps.orders.models import Order, OrderLine
    from apps.payments.models import PAID_STATUSES, Payment, Refund
    from apps.subscriptions.models import Cycle

    first, last = month_start(month), month_end(month)
    paid_statuses = set(PAID_STATUSES) | {"REFUNDED", "REFUND_REQUESTED", "REFUND_IN_PROGRESS", "CHARGEBACK_REQUESTED",
                                          "CHARGEBACK_DISPUTE"}
    payments = list(Payment.objects.filter(confirmed_at__date__gte=first, confirmed_at__date__lte=last,
                                           status__in=paid_statuses).select_related("subscription"))
    ops = {op: _new_bucket() for op in OPERATIONS}
    revenue = {"club": 0, "food": 0, "store": 0, "adjustment": 0}
    no_net: list = []  # cobranças sem valor líquido do provedor: taxa vem das tarifas cadastradas
    for p in payments:
        if p.purpose == "order":
            revenue["store"] += p.value_cents
        elif p.purpose == "adjustment":
            revenue["adjustment"] += p.value_cents
        elif p.subscription and p.subscription.kind == "food":
            revenue["food"] += p.value_cents
        else:
            revenue["club"] += p.value_cents
        op = _operation_of_payment(p)
        ops[op]["revenue"] += p.value_cents
        if p.net_value_cents is not None:
            ops[op]["fees"] += max(0, p.value_cents - p.net_value_cents)
        else:
            no_net.append(p)
    # Pedido pago todo com crédito PetVila não passa pelo provedor, mas é venda do mês.
    credit_only = Order.objects.filter(paid_at__date__gte=first, paid_at__date__lte=last, payments__isnull=True)
    credit_total = sum(o.total_cents for o in credit_only)
    revenue["store"] += credit_total
    ops["store"]["revenue"] += credit_total
    gross = sum(revenue.values())
    for refund in Refund.objects.filter(status="done", updated_at__date__gte=first,
                                        updated_at__date__lte=last).select_related("payment__subscription"):
        ops[_operation_of_payment(refund.payment)]["refunds"] += refund.value_cents

    # Custo dos produtos
    store_orders = Order.objects.filter(paid_at__date__gte=first, paid_at__date__lte=last)
    store_cogs = sum(line.unit_cost_cents * line.quantity for line in OrderLine.objects.filter(order__in=store_orders))
    orders_count = store_orders.count()

    cycles = list(Cycle.objects.filter(paid_at__date__gte=first, paid_at__date__lte=last)
                  .select_related("subscription", "subscription__sku", "subscription__plan", "plan", "kit")
                  .prefetch_related("kit__lines__sku"))
    by_box: dict[int, dict] = {}
    food_cogs = 0
    food_cycles = 0
    club_cogs = 0
    estimated_cogs = 0
    for cycle in cycles:
        sub = cycle.subscription
        if sub.kind == "food":
            food_cogs += (sub.sku.cost_cents if sub.sku else 0) * sub.quantity
            food_cycles += 1
            continue
        plan = cycle.plan or sub.plan
        cost, estimated = _kit_cost(cycle)
        club_cogs += cost
        if estimated:
            estimated_cogs += cost
        row = by_box.setdefault(plan.pk if plan else 0, {
            "plan_id": plan.pk if plan else None, "plan": plan.name if plan else "Sem box", "boxes": 0,
            "revenue_cents": 0, "cogs_cents": 0, "estimated_cogs_cents": 0})
        row["boxes"] += 1
        row["revenue_cents"] += cycle.price_cents + cycle.shipping_cents
        row["cogs_cents"] += cost
        if estimated:
            row["estimated_cogs_cents"] += cost
    boxes_count = sum(r["boxes"] for r in by_box.values())
    ops["subscriptions"]["cogs"] = club_cogs
    ops["store"]["cogs"] = store_cogs + food_cogs

    # Custos cadastrados (fonte única: Financeiro › Estrutura de custos)
    items = [i for i in cost_items_for(first) if not i.is_optional]
    gateway = [i for i in items if i.kind == CostItem.Kind.PER_CHARGE and i.payment_method]
    for p in no_net:
        ops[_operation_of_payment(p)]["fees"] += gateway_fees([p], gateway)
    counts = _month_counts(first, last, payments, cycles, store_orders)
    corporate_fixed: list[dict] = []
    per_box_by_plan: dict[int | None, int] = defaultdict(int)

    def add_variable(op: str, item: CostItem, value: int, estimated: int = 0):
        row = {"name": item.name, "category": item.category, "value_cents": value}
        if estimated:
            row["estimated_cents"] = estimated
        ops[op]["variable"].append(row)

    # Compras (D7): com a receita de embalagem ligada, a embalagem entra pelo consumo real do estoque de insumos e
    # os custos de embalagem por box/pedido cadastrados deixam de somar (senão a embalagem contaria duas vezes).
    packaging_by_stock = bool(get_setting("packaging_consumption_enabled", False))
    # Com a baixa de insumos ligada, o custo da embalagem vem só do estoque.
    packaging = {"cost_cents": 0, "orders": 0} if packaging_by_stock else store_packaging(store_orders)
    for item in items:
        kind = item.kind
        if packaging_by_stock and item.category == CostItem.Category.PACKAGING and kind in (
                CostItem.Kind.PER_BOX, CostItem.Kind.PER_ORDER):
            continue
        if kind == CostItem.Kind.PERCENT_REVENUE:
            for op, (value, _) in _split_by_op(item, lambda o: (apply_rate(ops[o]["revenue"], item.rate_bp), 0)).items():
                if item.category == CostItem.Category.TAXES:
                    ops[op]["taxes"] += value
                else:
                    add_variable(op, item, value)
        elif kind == CostItem.Kind.PER_BOX:
            count = by_box.get(item.plan_id, {}).get("boxes", 0) if item.plan_id else boxes_count
            per_box_by_plan[item.plan_id] += item.amount_cents
            add_variable("subscriptions", item, item.amount_cents * count)
        elif kind == CostItem.Kind.PER_ORDER:
            # Embalagem: o custo médio só vale para os pedidos sem embalagem real conferida na expedição.
            count = orders_count - (packaging["orders"] if item.category == CostItem.Category.PACKAGING else 0)
            add_variable("store", item, item.amount_cents * count)
        elif kind in (CostItem.Kind.PER_ITEM, CostItem.Kind.PER_SHIPMENT):
            value, estimated = _counted_cost(item, counts)
            add_variable("store" if kind == CostItem.Kind.PER_ITEM else "subscriptions", item, value, estimated)
        elif kind == CostItem.Kind.PER_CHARGE and not item.payment_method:
            rule = item.rule()
            for op, (value, _) in _split_by_op(item, lambda o: (rule.charge_cents(
                    counts["charges"].get(o, {"count": 0})["count"],
                    counts["charges"].get(o, {"value": 0})["value"]), 0)).items():
                add_variable(op, item, value)
        elif kind == CostItem.Kind.PER_INVOICE:
            total = item.rule().charge_cents(counts["invoices"])
            if item.operation in OPERATIONS:
                add_variable(item.operation, item, total)
            else:
                parts = split_proportional(total, counts["invoices_by_op"]) or {"subscriptions": 0, "store": 0}
                for op in OPERATIONS:
                    add_variable(op, item, parts.get(op, 0))
        elif kind == CostItem.Kind.PER_CHARGE:
            continue  # tarifa do meio de pagamento: já entrou em "Taxas de pagamento"
        else:
            row = {"id": item.pk, "name": item.name, "category": item.category, "value_cents": item.amount_cents,
                   "kind": item.kind}
            if item.operation in OPERATIONS:
                ops[item.operation]["fixed"].append(row)
            else:
                corporate_fixed.append({**row, "allocation_method": item.allocation_method,
                                        "allocation_subscriptions_bp": item.allocation_subscriptions_bp})
    freight = store_freight(store_orders)
    # Quem já lança um "frete médio por pedido" em Custos continua com ele: somar o frete real contaria duas vezes.
    freight["manual_per_order"] = any(i.kind == CostItem.Kind.PER_ORDER and i.category == CostItem.Category.LOGISTICS
                                      for i in items)
    if freight["cost_cents"] and not freight["manual_per_order"]:
        ops["store"]["variable"].append({"name": "Frete das entregas da loja (etiquetas)",
                                         "category": CostItem.Category.LOGISTICS, "value_cents": freight["cost_cents"]})
    if packaging["cost_cents"]:
        ops["store"]["variable"].append({"name": "Embalagens usadas nos pedidos da loja",
                                         "category": CostItem.Category.PACKAGING, "value_cents": packaging["cost_cents"]})
    for op, row in stock_consumption(first, last, {o: ops[o]["revenue"] for o in OPERATIONS}):
        ops[op]["variable"].append(row)
    campaigns = campaign_spend_for(first)

    # Rateio gerencial das despesas fixas compartilhadas
    from apps.subscriptions.models import Subscription

    active_kits = len([s for s in subscriptions_at(min(last, timezone.localdate()),
                                                   list(Subscription.objects.filter(started_at__isnull=False,
                                                                                    kind="kit")))])
    bases = {
        "orders": {"subscriptions": boxes_count, "store": orders_count + food_cycles},
        "revenue": {op: ops[op]["revenue"] for op in OPERATIONS},
        "units": {"subscriptions": active_kits, "store": orders_count + food_cycles},
    }
    allocated = {op: [] for op in OPERATIONS}
    for row in corporate_fixed:
        method = row["allocation_method"]
        if method == CostItem.Allocation.MANUAL:
            parts = {"subscriptions": apply_rate(row["value_cents"], row["allocation_subscriptions_bp"])}
            parts["store"] = row["value_cents"] - parts["subscriptions"]
        elif method in bases:
            parts = split_proportional(row["value_cents"], bases[method])
        else:
            parts = None
        if parts is None:  # sem base no mês (ex.: operação sem vendas): o custo fica no Corporativo
            row["allocated_cents"] = 0
            row["kept_reason"] = "sem base de rateio no mês" if method in bases else ""
            continue
        row["allocated_cents"] = sum(parts.values())
        row["parts"] = parts
        for op in OPERATIONS:
            if parts.get(op):
                allocated[op].append({"name": row["name"], "value_cents": parts[op], "method": method})

    # Consolidado = soma das operações + Corporativo
    def total(key):
        return sum(ops[op][key] for op in OPERATIONS)

    refunds, taxes, fees = total("refunds"), total("taxes"), total("fees")
    cogs = store_cogs + club_cogs + food_cogs
    variable = [v for op in OPERATIONS for v in ops[op]["variable"]]
    fixed = [f for op in OPERATIONS for f in ops[op]["fixed"]] + [
        {k: v for k, v in f.items() if k in ("name", "category", "value_cents", "kind")} for f in corporate_fixed]
    variable_total = sum(v["value_cents"] for v in variable)
    fixed_total = sum(f["value_cents"] for f in fixed)
    net_revenue = gross - refunds - taxes
    gross_profit = net_revenue - cogs
    contribution = gross_profit - fees - variable_total
    result = contribution - fixed_total - campaigns

    centers = []
    for op in OPERATIONS:
        b = ops[op]
        var_total = sum(v["value_cents"] for v in b["variable"])
        direct_fixed = sum(f["value_cents"] for f in b["fixed"])
        alloc = sum(a["value_cents"] for a in allocated[op])
        c_net = b["revenue"] - b["refunds"] - b["taxes"]
        c_gross = c_net - b["cogs"]
        c_contrib = c_gross - b["fees"] - var_total
        c_direct = c_contrib - direct_fixed
        centers.append({
            "key": op, "label": OPERATION_LABELS[op], "revenue_cents": b["revenue"], "refunds_cents": b["refunds"],
            "taxes_cents": b["taxes"], "net_revenue_cents": c_net, "cogs_cents": b["cogs"],
            "gross_margin_cents": c_gross, "fees_cents": b["fees"], "variable_cents": var_total,
            "variable_items": b["variable"], "contribution_cents": c_contrib, "direct_fixed_cents": direct_fixed,
            "direct_fixed_items": b["fixed"], "result_before_allocation_cents": c_direct,
            "allocated_cents": alloc, "allocated_items": allocated[op],
            "result_after_allocation_cents": c_direct - alloc,
            "gross_margin": ratio(c_gross, b["revenue"]), "contribution_margin": ratio(c_contrib, b["revenue"]),
            "after_allocation_margin": ratio(c_direct - alloc, b["revenue"]),
        })
    corp_total = sum(f["value_cents"] for f in corporate_fixed)
    corp_alloc = sum(f.get("allocated_cents", 0) for f in corporate_fixed)
    corporate = {
        "key": "corporate", "label": OPERATION_LABELS["corporate"], "fixed_cents": corp_total,
        "fixed_items": corporate_fixed, "allocated_out_cents": corp_alloc, "campaigns_cents": campaigns,
        "result_cents": -(corp_total - corp_alloc) - campaigns,
    }
    # Garantia: a soma dos centros é o resultado consolidado (nada duplicado, nada perdido).
    corporate["reconciles"] = sum(c["result_after_allocation_cents"] for c in centers) + corporate["result_cents"] == result
    if not corporate["reconciles"]:
        logger.error("Centros de resultado não fecham com o consolidado em %s", first)

    # Margem por box: rateia taxa e imposto proporcionalmente à receita do box
    club_rev = ops["subscriptions"]["revenue"]
    rate_fee = (ops["subscriptions"]["fees"] / club_rev) if club_rev else fee_rate()
    rate_tax = (ops["subscriptions"]["taxes"] / club_rev) if club_rev else 0
    boxes = []
    for row in by_box.values():
        rev = row["revenue_cents"]
        per_box = per_box_by_plan.get(None, 0) + per_box_by_plan.get(row["plan_id"], 0)
        contrib = rev - row["cogs_cents"] - int(rev * rate_fee) - int(rev * rate_tax) - per_box * row["boxes"]
        boxes.append({**row, "fees_cents": int(rev * rate_fee), "taxes_cents": int(rev * rate_tax),
                      "per_box_costs_cents": per_box * row["boxes"], "contribution_cents": contrib,
                      "margin": round(contrib / rev, 4) if rev else None,
                      "avg_ticket_cents": rev // row["boxes"] if row["boxes"] else None,
                      "avg_cost_cents": row["cogs_cents"] // row["boxes"] if row["boxes"] else None})

    def pct(v):
        return round(v / gross, 4) if gross else None

    return {
        "month": first.isoformat()[:7],
        "revenue": {**revenue, "total": gross},
        "counts": {"boxes": boxes_count, "orders": orders_count, "payments": len(payments),
                   "food_cycles": food_cycles, "active_subscriptions": active_kits},
        "lines": [
            {"key": "gross", "label": "Receita bruta", "value_cents": gross, "pct": pct(gross), "level": 0},
            {"key": "refunds", "label": "(−) Estornos", "value_cents": -refunds, "pct": pct(-refunds), "level": 1},
            {"key": "taxes", "label": "(−) Impostos sobre a receita", "value_cents": -taxes, "pct": pct(-taxes), "level": 1},
            {"key": "net_revenue", "label": "Receita líquida", "value_cents": net_revenue, "pct": pct(net_revenue), "level": 0},
            {"key": "cogs", "label": "(−) Custo dos produtos", "value_cents": -cogs, "pct": pct(-cogs), "level": 1,
             "detail": {"club": club_cogs, "food": food_cogs, "store": store_cogs, "estimated": estimated_cogs}},
            {"key": "gross_profit", "label": "Lucro bruto", "value_cents": gross_profit, "pct": pct(gross_profit), "level": 0},
            {"key": "fees", "label": "(−) Taxas de pagamento", "value_cents": -fees, "pct": pct(-fees), "level": 1},
            {"key": "variable", "label": "(−) Custos variáveis (embalagem, frete…)", "value_cents": -variable_total,
             "pct": pct(-variable_total), "level": 1, "items": variable},
            {"key": "contribution", "label": "Margem de contribuição", "value_cents": contribution, "pct": pct(contribution),
             "level": 0},
            {"key": "fixed", "label": "(−) Custos fixos", "value_cents": -fixed_total, "pct": pct(-fixed_total), "level": 1,
             "items": fixed},
            {"key": "campaigns", "label": "(−) Campanhas", "value_cents": -campaigns, "pct": pct(-campaigns), "level": 1},
            {"key": "result", "label": "Resultado do mês", "value_cents": result, "pct": pct(result), "level": 0},
        ],
        "centers": centers,
        "corporate": corporate,
        "allocation_bases": bases,
        "boxes": sorted(boxes, key=lambda b: b["plan"]),
        "estimated_cogs_cents": estimated_cogs,
        "store_freight": freight, "store_packaging": packaging,
    }


def gateway_fees(payments, rules: list[CostItem]) -> int:
    """Taxa das cobranças sem valor líquido do provedor.

    Usa a tarifa cadastrada do meio de pagamento (ex.: Pix R$ 0,79; cartão 2,49% + R$ 0,49). Sem tarifa cadastrada
    para o meio, usa a taxa média histórica (fee_rate). Quando o Asaas informa o líquido, vale o valor efetivo.
    """
    total = 0
    fallback = None
    for p in payments:
        rule = next((r for r in rules if r.payment_method == p.billing_type), None)
        if rule is not None:
            total += rule.rule().charge_cents(1, p.value_cents)
        else:
            if fallback is None:
                fallback = fee_rate()
            total += round_cents(p.value_cents * fallback)
    return total


def _operation_of_payment(p) -> str:
    if p.purpose == "order" or (p.subscription and p.subscription.kind == "food"):
        return "store"
    return "subscriptions"


def _month_counts(first: date, last: date, payments, cycles, store_orders) -> dict:
    """Quantidades do mês que os custos por cobrança, envio, nota e item usam."""
    from apps.fiscal.models import FiscalDocument
    from apps.logistics.models import Shipment
    from apps.orders.models import OrderLine

    charges = defaultdict(lambda: {"count": 0, "value": 0})
    for p in payments:
        op = _operation_of_payment(p)
        for key in (op, "all"):
            charges[key]["count"] += 1
            charges[key]["value"] += p.value_cents
    kit_cycles = [c for c in cycles if c.subscription.kind != "food"]
    shipments = list(Shipment.objects.filter(cycle_id__in=[c.pk for c in kit_cycles], resend_of__isnull=True)
                     .exclude(status="canceled").values("cycle_id", "label_cost_cents"))
    cycle_plan = {c.pk: (c.plan_id or c.subscription.plan_id) for c in kit_cycles}
    shipped = {s["cycle_id"]: s["label_cost_cents"] for s in shipments}
    box_shipments = [{"plan_id": cycle_plan[c.pk], "label_cost_cents": shipped.get(c.pk)} for c in kit_cycles]
    docs = FiscalDocument.objects.filter(procedure="provider", issued_at__date__gte=first, issued_at__date__lte=last,
                                         status__in=["authorized", "canceled"]).exclude(provider_environment="homologacao")
    invoices_by_op = {"subscriptions": docs.filter(shipment__kind="kit").count()}
    invoices = docs.count()
    invoices_by_op["store"] = invoices - invoices_by_op["subscriptions"]
    lines = OrderLine.objects.filter(order__in=store_orders)
    items_count = sum(line.quantity for line in lines)
    items_value = sum(line.unit_price_cents * line.quantity for line in lines)
    return {"charges": charges, "box_shipments": box_shipments, "invoices": invoices, "invoices_by_op": invoices_by_op,
            "items": {"count": items_count, "value": items_value}}


def _counted_cost(item: CostItem, counts: dict) -> tuple[int, int]:
    """(valor, parte estimada) de um custo por item, envio, nota ou cobrança (sem meio de pagamento)."""
    rule = item.rule()
    if item.kind == CostItem.Kind.PER_ITEM:
        return rule.charge_cents(counts["items"]["count"], counts["items"]["value"]), 0
    if item.kind == CostItem.Kind.PER_INVOICE:
        return rule.charge_cents(counts["invoices"]), 0
    if item.kind == CostItem.Kind.PER_CHARGE:
        c = counts["charges"].get(item.operation if item.operation != "corporate" else "all", {"count": 0, "value": 0})
        return rule.charge_cents(c["count"], c["value"]), 0
    # Envio de box: custo real da etiqueta; sem etiqueta ainda, o valor cadastrado (estimativa).
    total = estimated = 0
    for s in counts["box_shipments"]:
        if item.plan_id and s["plan_id"] != item.plan_id:
            continue
        if s["label_cost_cents"] is not None:
            total += s["label_cost_cents"]
        else:
            total += item.amount_cents
            estimated += item.amount_cents
    return total, estimated


CONSUMPTION_LINES = {
    "packaging": ("Embalagem consumida (estoque de insumos)", CostItem.Category.PACKAGING),
    "promo": ("Brindes e material promocional consumidos", CostItem.Category.MARKETING),
    "internal": ("Uso interno de mercadorias", CostItem.Category.OTHER),
    "loss": ("Perdas: avaria, vencimento e descarte", CostItem.Category.LOSSES),
}


def stock_consumption(first: date, last: date, revenue_by_op: dict) -> list[tuple[str, dict]]:
    """Baixas de consumo e perdas do mês (Compras), pelo custo médio do momento da baixa.

    A compra em si nunca entra aqui: ela vira estoque. O custo aparece quando a mercadoria é consumida ou perdida.
    Baixa sem centro definido é dividida entre as operações pela receita do mês (Loja, se não houver receita).
    """
    from apps.inventory.models import StockMovement

    totals: dict[tuple[str, str], int] = defaultdict(int)
    for m in StockMovement.objects.filter(kind="consume", created_at__date__gte=first, created_at__date__lte=last):
        value = -m.quantity * (m.unit_cost_cents or 0)
        cat = m.cost_category if m.cost_category in CONSUMPTION_LINES else "packaging"
        if m.operation in OPERATIONS:
            totals[(m.operation, cat)] += value
        else:
            parts = split_proportional(value, revenue_by_op) or {"store": value}
            for op, v in parts.items():
                totals[(op, cat)] += v
    out = []
    for (op, cat), value in sorted(totals.items()):
        if value:
            name, category = CONSUMPTION_LINES[cat]
            out.append((op, {"name": name, "category": category, "value_cents": value, "source": "stock"}))
    return out


def store_freight(orders) -> dict:
    """Frete das entregas da loja: custo da etiqueta comprada ou, antes dela, a cotação cheia do checkout.

    absorbed = parte do frete que a PetVila pagou sozinha por causa do frete grátis (cotação − frete cobrado).
    lost = etiquetas canceladas que o Melhor Envio não devolveu. Reembolso pendente fica fora do custo.
    """
    from apps.logistics.models import Shipment, ShipmentLabel

    orders = list(orders.only("id", "shipping_cents", "shipping_quoted_cents", "free_shipping_rule"))
    labels = dict(Shipment.objects.filter(order_id__in=[o.pk for o in orders], resend_of__isnull=True,
                                          label_cost_cents__isnull=False).values_list("order_id", "label_cost_cents"))
    cost = estimated = absorbed = free_orders = 0
    for o in orders:
        quoted = o.shipping_quoted_cents or o.shipping_cents
        if o.pk in labels:
            cost += labels[o.pk]
        else:
            cost += quoted
            estimated += quoted
        if o.free_shipping_rule:
            free_orders += 1
            absorbed += max(0, labels.get(o.pk, quoted) - o.shipping_cents)
    canceled = list(ShipmentLabel.objects.filter(shipment__order_id__in=[o.pk for o in orders], canceled_at__isnull=False,
                                                 shipment__resend_of__isnull=True))
    lost = sum(label.lost_cents for label in canceled)
    pending = sum(label.refund_cents for label in canceled if label.refund_status == ShipmentLabel.Refund.PENDING)
    return {"cost_cents": cost + lost, "estimated_cents": estimated, "absorbed_cents": absorbed,
            "free_orders": free_orders, "lost_cents": lost, "refund_pending_cents": pending}


def store_packaging(orders) -> dict:
    """Embalagem e proteção confirmadas na Conferência de expedição. orders = pedidos que têm esse custo real."""
    from apps.logistics.models import ShipmentVolume

    by_order: dict[int, int] = defaultdict(int)
    for order_id, package, protection in ShipmentVolume.objects.filter(
            shipment__order__in=orders, shipment__resend_of__isnull=True, shipment__packing_confirmed_at__isnull=False,
    ).values_list("shipment__order_id", "package_cost_cents", "protection_cost_cents"):
        by_order[order_id] += package + protection
    real = [value for value in by_order.values() if value]
    return {"cost_cents": sum(real), "orders": len(real)}


def results_series(months: list[date]) -> list[dict]:
    out = []
    for m in months:
        r = month_result(m)
        lines = {line["key"]: line["value_cents"] for line in r["lines"]}
        out.append({"month": r["month"], "revenue": r["revenue"], "gross_profit": lines["gross_profit"],
                    "contribution": lines["contribution"], "result": lines["result"], "cogs": -lines["cogs"],
                    "fixed": -lines["fixed"], "campaigns": -lines["campaigns"]})
    return out


# ---------------------------------------------------------------- preços e margem teórica


def plan_economics() -> list[dict]:
    """Por box e modalidade: preço vigente, custo de referência e margem de contribuição teórica por box."""
    from apps.plans.box_stock import estimated_box_cost
    from apps.plans.models import COMMITMENT_LABELS, Plan

    from .plan_pricing import target_margin_bp

    target_bp = target_margin_bp()

    rate_fee = fee_rate()
    month = month_start(timezone.localdate())
    items = cost_items_for(month)
    tax_bp = sum(i.rate_bp for i in items if i.kind == CostItem.Kind.PERCENT_REVENUE
                 and i.operation in ("all", "subscriptions"))
    out = []
    for plan in Plan.objects.filter(is_active=True).order_by("sort"):
        offer = plan.current_offer()
        avg = average_kit_cost(plan.pk)
        if avg is not None:
            ref_cost, ref_basis = avg, "real"
        else:
            # Sem kits fechados: custo estimado pelo estoque (produtos escolhidos para o box); por último, o teto.
            stock_cost = estimated_box_cost(plan)
            ref_cost, ref_basis = (stock_cost, "stock") if stock_cost else ((plan.max_cost_cents or 0), "budget")
        per_box = sum(i.amount_cents for i in items if i.kind in BOX_UNIT_KINDS and i.plan_id in (None, plan.pk))
        rows = []
        if offer:
            for row in offer.price_table():
                price = row["price_cents"] or 0
                contrib = price - ref_cost - per_box - int(price * rate_fee) - price * tax_bp // 10000
                rows.append({"commitment_months": row["commitment_months"],
                             "label": COMMITMENT_LABELS.get(row["commitment_months"], f"{row['commitment_months']} meses"),
                             "price_cents": price, "contribution_cents": contrib,
                             "margin": round(contrib / price, 4) if price else None})
        out.append({"plan_id": plan.pk, "code": plan.code, "name": plan.name, "tagline": plan.tagline,
                    "max_cost_cents": plan.max_cost_cents, "avg_real_cost_cents": avg, "reference_cost_cents": ref_cost,
                    "reference_cost_basis": ref_basis,
                    "per_box_costs_cents": per_box, "fee_rate": round(rate_fee, 4), "tax_rate": tax_bp / 10000,
                    "target_margin_bp": target_bp,
                    "offer_version": offer.version if offer else None, "prices": rows})
    return out


# ---------------------------------------------------------------- dashboard


def dashboard(months: int = 12) -> dict:
    from apps.core.ops import compute_metrics
    from apps.orders.models import Order, OrderLine
    from apps.payments.models import PAID_STATUSES, Payment
    from apps.plans.models import COMMITMENT_LABELS, Plan
    from apps.subscriptions.models import Subscription

    today = timezone.localdate()
    metrics = compute_metrics()
    all_subs = list(Subscription.objects.filter(started_at__isnull=False).select_related("plan"))
    month_list = last_months(months, today)

    series = []
    prev_active: list = []
    for i, m in enumerate(month_list):
        end = min(month_end(m), today)
        active = subscriptions_at(end, all_subs)
        kit_active = [s for s in active if s.kind == "kit"]
        start_active = subscriptions_at(m - timedelta(days=1), all_subs) if i == 0 else prev_active
        start_kit = [s for s in start_active if s.kind == "kit"]
        new = [s for s in all_subs if s.kind == "kit" and m <= timezone.localdate(s.started_at) <= end]
        ended = [s for s in start_kit if s not in kit_active]
        by_plan: dict[str, int] = defaultdict(int)
        for s in kit_active:
            by_plan[s.plan.code if s.plan else "?"] += 1
        series.append({
            "month": m.isoformat()[:7],
            "active_kit": len(kit_active),
            "active_by_plan": dict(by_plan),
            "mrr_cents": sum(_monthly_value(s) for s in active),
            "new_subscriptions": len(new),
            "ended_subscriptions": len(ended),
            "churn_rate": round(len(ended) / len(start_kit), 4) if start_kit else None,
        })
        prev_active = active

    # Receita por mês (caixa) por origem
    paid = Payment.objects.filter(status__in=set(PAID_STATUSES) | {"REFUNDED"}, confirmed_at__date__gte=month_list[0])
    revenue_by_month: dict[str, dict[str, int]] = {m.isoformat()[:7]: {"club": 0, "food": 0, "store": 0} for m in month_list}
    daily: dict[str, int] = defaultdict(int)
    since_daily = today - timedelta(days=29)
    for p in paid.select_related("subscription"):
        key = timezone.localdate(p.confirmed_at).isoformat()[:7]
        source = "store" if p.purpose == "order" else ("food" if p.subscription and p.subscription.kind == "food" else "club")
        if key in revenue_by_month:
            revenue_by_month[key][source] += p.value_cents
        d = timezone.localdate(p.confirmed_at)
        if d >= since_daily:
            daily[d.isoformat()] += p.value_cents
    for row in series:
        row["revenue"] = revenue_by_month.get(row["month"], {"club": 0, "food": 0, "store": 0})

    # Mix atual por box e modalidade
    current_active = [s for s in subscriptions_at(today, all_subs) if s.kind == "kit"]
    plans = list(Plan.objects.filter(is_active=True).order_by("sort"))
    mix = []
    for plan in plans:
        subs = [s for s in current_active if s.plan_id == plan.pk]
        by_c: dict[int, int] = defaultdict(int)
        for s in subs:
            by_c[s.commitment_months or 1] += 1
        mix.append({"plan_id": plan.pk, "code": plan.code, "name": plan.name, "active": len(subs),
                    "mrr_cents": sum(s.price_cents for s in subs),
                    "by_commitment": [{"commitment_months": k, "label": COMMITMENT_LABELS.get(k, str(k)), "count": v}
                                      for k, v in sorted(by_c.items())]})

    # Mês atual x anterior
    cur, prev = series[-1], (series[-2] if len(series) > 1 else None)
    cur_rev = sum(cur["revenue"].values())
    prev_rev = sum(prev["revenue"].values()) if prev else 0
    # mesmo período do mês anterior (até o mesmo dia), para comparar de forma justa
    prev_same = 0
    if prev:
        p_first = month_start(add_months(today, -1))
        p_last = min(month_end(p_first), p_first + timedelta(days=today.day - 1))
        prev_same = sum(p.value_cents for p in paid.filter(confirmed_at__date__gte=p_first, confirmed_at__date__lte=p_last))

    since30 = today - timedelta(days=29)
    top = (OrderLine.objects.filter(order__paid_at__date__gte=since30).values("sku_id", "sku_code", "product_name")
           .annotate(qty=Sum("quantity")).order_by("-qty")[:8])
    top_products = [{"sku_id": t["sku_id"], "sku_code": t["sku_code"], "name": t["product_name"], "quantity": t["qty"]}
                    for t in top]

    from apps.inventory.models import StockLevel

    threshold = low_stock_threshold()
    low_stock = sorted((
        {"sku_id": lv.sku_id, "sku_code": lv.sku.code, "name": lv.sku.display_name, "available": lv.available}
        for lv in StockLevel.objects.select_related("sku__product").filter(sku__is_active=True, sku__product__is_active=True)
        if lv.available <= threshold
    ), key=lambda r: r["available"])[:8]

    recent_orders = [
        {"id": o.pk, "number": o.number, "customer": o.user.full_name or o.user.email, "status": o.status,
         "status_label": o.get_status_display(), "total_cents": o.total_cents, "created_at": o.created_at.isoformat(),
         "coupon_code": o.coupon_code}
        for o in Order.objects.select_related("user").order_by("-created_at")[:8]
    ]

    month_res = month_result(today)
    lines = {line["key"]: line for line in month_res["lines"]}

    return {
        "today": today.isoformat(),
        "kpis": {
            "mrr_cents": metrics["mrr_cents"],
            "active_subscriptions": len(current_active),
            "revenue_month_cents": cur_rev,
            "revenue_prev_month_cents": prev_rev,
            "revenue_prev_same_period_cents": prev_same,
            "new_subscriptions_month": cur["new_subscriptions"],
            "ended_subscriptions_month": cur["ended_subscriptions"],
            "churn_rate_30d": metrics["churn_rate"],
            "delinquency_rate": metrics["delinquency_rate"],
            "paused_subscriptions": metrics["paused_subscriptions"],
            "average_ticket_cents": metrics["average_ticket_cents"],
            "paid_orders_30d": metrics["paid_orders"],
            "average_rating": metrics["average_rating"],
            "contribution_month_cents": lines["contribution"]["value_cents"],
            "contribution_margin_month": lines["contribution"]["pct"],
            "result_month_cents": lines["result"]["value_cents"],
        },
        "queues": metrics["queues"],
        "series": series,
        "daily_revenue": [{"date": (since_daily + timedelta(days=i)).isoformat(),
                           "value_cents": daily.get((since_daily + timedelta(days=i)).isoformat(), 0)} for i in range(30)],
        "mix": mix,
        "top_products": top_products,
        "low_stock": low_stock,
        "recent_orders": recent_orders,
    }


# ---------------------------------------------------------------- projeção


STORE_REFERENCE = {
    # Pontos de partida quando ainda não há histórico suficiente (menos de 5 pedidos no grupo em 90 dias).
    "member_buyer_rate": 0.25, "member_orders_per_buyer": 1.0, "member_ticket_cents": 9000,
    "food_rate": 0.10, "food_ticket_cents": 18000, "food_margin": 0.25,
    "guest_orders": 20, "guest_ticket_cents": 12000, "margin": 0.40, "member_discount": 0.10,
    "cost_per_order_cents": 1500,
}
STORE_MIN_ORDERS = 5


def store_projection_defaults(current_kits: list, items: list) -> dict:
    """Premissas da loja avulsa no Simulador, dos últimos 90 dias quando há dados; "source" diz de onde veio cada uma.

    Assinante = pedido com preço de membro. Ração = assinaturas de ração vigentes (valor por mês). Margem e desconto
    de membro saem do catálogo à venda (preço cheio x custo x preço de membro). Custo por pedido = custos "por pedido
    da loja" cadastrados + frete que a loja pagou sozinha (frete grátis) por pedido.
    """
    from apps.orders.models import Order
    from apps.subscriptions.models import Subscription

    from .club_advantage import _member_price, _store_skus

    today = timezone.localdate()
    since = today - timedelta(days=90)
    out = dict(STORE_REFERENCE)
    source = {k: "reference" for k in STORE_REFERENCE}
    orders = list(Order.objects.filter(paid_at__date__gte=since, paid_at__date__lte=today)
                  .exclude(status__in=("canceled", "refunded")))
    kits = len(current_kits)
    member = [o for o in orders if o.member_pricing]
    guest = [o for o in orders if not o.member_pricing]

    def ticket(group):
        return round(sum(o.subtotal_cents - o.discount_cents for o in group) / len(group))

    if len(member) >= STORE_MIN_ORDERS:
        buyer_months = {(o.user_id, timezone.localdate(o.paid_at).strftime("%Y-%m")) for o in member}
        out["member_ticket_cents"] = ticket(member)
        out["member_orders_per_buyer"] = round(len(member) / len(buyer_months), 2)
        source["member_ticket_cents"] = source["member_orders_per_buyer"] = "real"
        if kits:
            out["member_buyer_rate"] = round(min(1.0, len(buyer_months) / 3 / kits), 4)
            source["member_buyer_rate"] = "real"
    if len(guest) >= STORE_MIN_ORDERS:
        out["guest_orders"] = round(len(guest) / 3, 1)
        out["guest_ticket_cents"] = ticket(guest)
        source["guest_orders"] = source["guest_ticket_cents"] = "real"

    foods = [s for s in subscriptions_at(today, list(Subscription.objects.filter(started_at__isnull=False, kind="food")
                                                     .select_related("sku")))]
    if foods:
        monthly = [s.price_cents * 30 / (s.frequency_days or 30) for s in foods]
        cost = [(s.sku.cost_cents or 0) * s.quantity * 30 / (s.frequency_days or 30) for s in foods if s.sku]
        out["food_ticket_cents"] = round(sum(monthly) / len(monthly))
        source["food_ticket_cents"] = "real"
        if kits:
            out["food_rate"] = round(min(1.0, len(foods) / kits), 4)
            source["food_rate"] = "real"
        if cost and sum(cost) and sum(monthly):
            out["food_margin"] = round(1 - sum(cost) / sum(monthly), 4)
            source["food_margin"] = "real"

    list_sum = member_sum = cost_sum = 0
    for sku in _store_skus():
        if sku.exclusive == "box" or not sku.cost_cents:
            continue
        list_sum += sku.price_cents
        member_sum += _member_price(sku)
        cost_sum += sku.cost_cents
    if list_sum:
        out["margin"] = round(1 - cost_sum / list_sum, 4)
        out["member_discount"] = round(1 - member_sum / list_sum, 4)
        source["margin"] = source["member_discount"] = "catalog"

    per_order = sum(i.amount_cents for i in items if i.kind == CostItem.Kind.PER_ORDER and not i.is_optional)
    if len(orders) >= STORE_MIN_ORDERS:
        freight = store_freight(Order.objects.filter(pk__in=[o.pk for o in orders]))
        out["cost_per_order_cents"] = round(per_order + freight["absorbed_cents"] / len(orders))
        source["cost_per_order_cents"] = "real"
    elif per_order:
        out["cost_per_order_cents"] = per_order
        source["cost_per_order_cents"] = "costs"
    out["source"] = source
    return out


def projection_defaults() -> dict:
    """Premissas iniciais da calculadora, tiradas dos dados reais quando existem."""
    from apps.subscriptions.models import Subscription

    today = timezone.localdate()
    month = month_start(today)
    items = cost_items_for(month)
    econ = plan_economics()
    current = [s for s in subscriptions_at(today) if s.kind == "kit"]
    total = len(current) or 0
    mix_c: dict[int, int] = defaultdict(int)
    for s in current:
        mix_c[s.commitment_months or 1] += 1
    commitment_mix = {str(m): round(mix_c.get(m, 0) / total if total else d, 2) for m, d in
                      ((1, 0.4), (3, 0.3), (6, 0.2), (12, 0.1))}
    # novos por mês por box: média dos últimos 3 meses (ou 10 sem histórico)
    since = add_months(month, -3)
    recent = [s for s in Subscription.objects.filter(kind="kit", started_at__isnull=False) if since <= timezone.localdate(s.started_at) < month]
    new_by_plan: dict[int, float] = defaultdict(float)
    for s in recent:
        new_by_plan[s.plan_id] += 1 / 3

    # churn mensal médio dos últimos 3 meses (só kits)
    all_subs = list(Subscription.objects.filter(started_at__isnull=False, kind="kit"))
    rates = []
    for m in last_months(3, today):
        start = subscriptions_at(m - timedelta(days=1), all_subs)
        end = subscriptions_at(min(month_end(m), today), all_subs)
        if start:
            rates.append(len([s for s in start if s not in end]) / len(start))
    churn = sum(rates) / len(rates) if rates else 0.06

    last3 = [month_result(m) for m in last_months(3, today)]
    store_rev = sum(r["revenue"]["store"] for r in last3) / 3
    store_cogs = sum(next(line for line in r["lines"] if line["key"] == "cogs")["detail"]["store"] for r in last3) / 3

    return {
        "horizon_months": 24,
        "plans": [
            {"code": e["code"], "name": e["name"],
             "current_subscribers": len([s for s in current if s.plan_id == e["plan_id"]]),
             "new_per_month": round(new_by_plan[e["plan_id"]]) if recent else 10,
             "prices": {str(p["commitment_months"]): p["price_cents"] for p in e["prices"]},
             "product_cost_cents": e["reference_cost_cents"],
             "max_cost_cents": e["max_cost_cents"]}
            for e in econ
        ],
        "commitment_mix": commitment_mix,
        "monthly_churn": round(churn, 4),
        "growth_rate": 0.05,
        "fee_rate": round(fee_rate(), 4),
        "tax_rate": sum(i.rate_bp for i in items if i.kind == CostItem.Kind.PERCENT_REVENUE) / 10000,
        "per_box_cost_cents": sum(i.amount_cents for i in items if i.kind in BOX_UNIT_KINDS and not i.plan_id),
        "fixed_costs_cents": sum(i.amount_cents for i in items if i.kind == CostItem.Kind.FIXED),
        "marketing_cents": campaign_spend_for(month),
        "cac_cents": 0,
        "store_revenue_cents": int(store_rev),
        "store_margin": round(1 - store_cogs / store_rev, 4) if store_rev else 0.45,
        "store": store_projection_defaults(current, items),
        "initial_cash_cents": 0,
        "notes": "Premissas tiradas dos dados atuais quando existem; o resto é ponto de partida para editar.",
    }
