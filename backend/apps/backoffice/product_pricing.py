"""Precificação de produtos da loja (Financeiro, etapa 4).

Lê preços e custos que já estão no SKU e os custos da Estrutura de custos (operação Loja ou Todas). Só calcula.
Preço muda por dois caminhos, ambos auditados: o cadastro do produto (como sempre) ou uma proposta de preço
publicada pelo gestor. Exceção: com o desconto fixo de membro ligado (apps/catalog/member_pricing.py), o preço de membro acompanha
o público sozinho.

Proteção contra prejuízo (PDR Precificação estratégica, fase 1, 21/12/2026): nenhum preço (público, de membro,
promocional ou o recorrente da ração) entra abaixo do custo de aquisição. A única exceção é uma proposta marcada
como "venda abaixo do custo", com justificativa, aprovada e publicada pelo gestor, e registrada na auditoria. Abaixo
do preço mínimo sustentável (margem mínima da categoria) o preço passa, mas com alerta. Produto sem custo não tem
margem: aparece como informação insuficiente.
"""

from __future__ import annotations

from datetime import timedelta

from django.db import transaction
from django.db.models import Count, Sum
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from apps.catalog import member_pricing
from apps.catalog.models import STORE_PURPOSES
from apps.core.exceptions import DomainError
from apps.core.services import Roles, audit, get_setting, has_role, require_role

from . import fincalc, member_shipping
from .models import CostItem, PriceProposal, month_start

STORE_OPS = ("all", "store")
DEFAULT_STORE_TARGET_BP = 3500
DEFAULT_STORE_MIN_BP = 1500
DEFAULT_ORIGINALS_TARGET_BP = 5000  # cadastrada e oculta enquanto os Originals estão suspensos
PRICE_KEYS = ("price_cents", "member_price_cents", "promo_price_cents", "min_price_cents")
DATE_KEYS = ("promo_starts_at", "promo_ends_at")


def _bp(key: str, default: int) -> int:
    try:
        return int(get_setting(key, default))
    except (TypeError, ValueError):
        return default


def store_targets() -> dict:
    return {"target_bp": _bp("store_margin_target_bp", DEFAULT_STORE_TARGET_BP),
            "min_bp": _bp("store_margin_min_bp", DEFAULT_STORE_MIN_BP),
            "originals_target_bp": _bp("originals_margin_target_bp", DEFAULT_ORIGINALS_TARGET_BP)}


def targets_for(sku, defaults: dict | None = None) -> dict:
    d = defaults or store_targets()
    cat = sku.product.category
    # Regra da categoria; vazia, a do departamento (categoria única, 14/12/2026); vazia também, a padrão da loja.
    target, minimum = cat.effective("margin_target_bp"), cat.effective("margin_min_bp")
    if sku.product.is_originals:
        return {"target_bp": d["originals_target_bp"], "min_bp": minimum or d["min_bp"], "source": "originals"}
    if target is not None:
        return {"target_bp": target, "min_bp": minimum if minimum is not None else d["min_bp"], "source": "category"}
    return {"target_bp": d["target_bp"], "min_bp": minimum if minimum is not None else d["min_bp"], "source": "default"}


def items_per_order() -> tuple[float, str]:
    """Média de unidades por pedido da loja nos últimos 90 dias (divide os custos por pedido)."""
    from apps.orders.models import Order

    since = timezone.now() - timedelta(days=90)
    paid = Order.objects.filter(paid_at__gte=since).exclude(status__in=["canceled", "pending_payment"])
    agg = paid.aggregate(n=Count("id", distinct=True), units=Sum("lines__quantity"))
    if agg["n"] and agg["units"]:
        return round(agg["units"] / agg["n"], 2), f"média de {agg['n']} pedidos dos últimos 90 dias"
    return 1.0, "sem pedidos recentes: considera 1 produto por pedido"


def _items():
    from .finance import cost_items_for

    return [i for i in cost_items_for(month_start(timezone.localdate())) if i.operation in STORE_OPS]


def unit_breakdown(*, price_cents: int, cost_cents: int, payment_method: str = "CREDIT_CARD", items=None,
                   per_order_units: float = 1.0) -> dict:
    """Decomposição de uma unidade vendida na loja ao preço informado."""
    items = items if items is not None else _items()
    per_order_units = max(per_order_units or 1.0, 1.0)
    var: dict[str, int] = {}
    missing: list[str] = []
    estimated: set[str] = set()
    fixed_unit = 0
    rate_bp = 0

    taxes = [i for i in items if i.kind == CostItem.Kind.PERCENT_REVENUE]
    var["Tributação"] = sum(fincalc.apply_rate(price_cents, i.rate_bp) for i in taxes)
    rate_bp += sum(i.rate_bp for i in taxes)
    if not taxes:
        missing.append("imposto sobre a receita")

    gateway = next((i for i in items if i.kind == CostItem.Kind.PER_CHARGE and i.payment_method == payment_method), None)
    if gateway:
        share = fincalc.round_cents(gateway.amount_cents / per_order_units)
        var["Taxa de pagamento"] = fincalc.apply_rate(price_cents, gateway.rate_bp) + share
        rate_bp += gateway.rate_bp
        fixed_unit += share
    else:
        from .finance import fee_rate

        var["Taxa de pagamento"] = fincalc.round_cents(price_cents * fee_rate())
        rate_bp += int(fee_rate() * 10000)
        estimated.add("Taxa de pagamento")
        missing.append("tarifa do meio de pagamento escolhido")

    per_item = [i for i in items if i.kind == CostItem.Kind.PER_ITEM]
    if per_item:
        var["Custos por produto"] = sum(i.amount_cents for i in per_item)
        fixed_unit += var["Custos por produto"]
    shared = [i for i in items if i.kind in (CostItem.Kind.PER_ORDER, CostItem.Kind.PER_INVOICE)
              or (i.kind == CostItem.Kind.PER_CHARGE and not i.payment_method)]
    if shared:
        total = sum(i.amount_cents for i in shared)
        var["Custos por pedido (rateados)"] = fincalc.round_cents(total / per_order_units)
        fixed_unit += var["Custos por pedido (rateados)"]
        if per_order_units != 1:
            estimated.add("Custos por pedido (rateados)")

    b = fincalc.PriceBreakdown(price_cents=price_cents, product_cost_cents=cost_cents, variable_costs=var)
    out = b.as_dict()
    out.update({"estimated": sorted(estimated), "missing": missing, "fixed_unit_cents": fixed_unit + cost_cents,
                "rate_bp": rate_bp})
    return out


def price_for(breakdown: dict, margin_bp: int) -> int | None:
    return fincalc.price_for_margin(fixed_costs_cents=breakdown["fixed_unit_cents"], rate_bp=breakdown["rate_bp"],
                                    target_margin_bp=margin_bp)


def price_points(sku, values: dict | None = None) -> list[dict]:
    """Preços que a loja pode cobrar deste SKU: tabela, membro e promoção."""
    v = values or {k: getattr(sku, k) for k in PRICE_KEYS + DATE_KEYS}
    out = [{"key": "price", "label": "Preço público", "price_cents": v.get("price_cents")}]
    if v.get("member_price_cents"):
        out.append({"key": "member", "label": "Preço de membro", "price_cents": v["member_price_cents"]})
    if v.get("promo_price_cents"):
        out.append({"key": "promo", "label": "Preço promocional", "price_cents": v["promo_price_cents"]})
    return [p for p in out if p["price_cents"]]


POINT_LABELS = {"price_cents": "público", "member_price_cents": "de membro", "promo_price_cents": "promocional"}
LOSS_HINT = " Venda abaixo do custo só por proposta de preço marcada como campanha e aprovada pelo gestor."


def _brl(cents: int) -> str:
    return f"R$ {cents / 100:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def below_cost(values: dict, cost_cents: int | None, *, changed=None, recurring: bool = False) -> list[dict]:
    """Preços abaixo do custo de aquisição. `changed` limita aos preços que estão mudando (um custo que subiu não trava
    a edição de outros campos); `recurring` inclui o menor preço da ração recorrente."""
    if not cost_cents:
        return []
    keys = set(POINT_LABELS) if changed is None else set(changed)
    out = [{"key": k, "label": f"O preço {label}", "price_cents": values[k]}
           for k, label in POINT_LABELS.items() if k in keys and values.get(k) and values[k] < cost_cents]
    if recurring and keys & {"price_cents", "member_price_cents"}:
        from apps.orders.pricing import lowest_recurring_price

        low = lowest_recurring_price(values.get("price_cents"), values.get("member_price_cents"))
        if low is not None and low < cost_cents:
            out.append({"key": "recurring", "label": "O preço da ração recorrente", "price_cents": low})
    return out


def validate_prices(values: dict, cost_cents: int | None, *, changed=None, allow_loss: bool = False,
                    recurring: bool = False) -> list[str]:
    """Regras que bloqueiam publicar um preço.

    Abaixo do custo bloqueia, salvo `allow_loss` (proposta de campanha aprovada pelo gestor). `changed` são as chaves
    de preço que estão mudando; vazio, confere todos.
    """
    errors = []
    price, member, promo, floor = (values.get(k) for k in PRICE_KEYS)
    if not price:
        errors.append("Informe o preço público.")
        return errors
    if not allow_loss:
        for b in below_cost(values, cost_cents, changed=changed, recurring=recurring):
            errors.append(f"{b['label']} ({_brl(b['price_cents'])}) fica abaixo do custo do produto "
                          f"({_brl(cost_cents)}).{LOSS_HINT}")
    if member and member > price:
        errors.append("O preço de membro não pode ser maior que o preço público.")
    if promo and promo >= price:
        errors.append("O preço promocional precisa ser menor que o preço público.")
    starts, ends = values.get("promo_starts_at"), values.get("promo_ends_at")
    if promo and starts and ends and ends <= starts:
        errors.append("O fim da promoção precisa ser depois do início.")
    if floor:
        for label, v in (("público", price), ("de membro", member), ("promocional", promo)):
            if v and v < floor:
                errors.append(f"O preço {label} fica abaixo do preço mínimo ({fincalc.round_cents(floor) / 100:.2f}).".replace(".", ",", 1))
    return errors


def price_warnings(values: dict, floor_cents: int | None) -> list[str]:
    """Avisos que não bloqueiam: preço abaixo do mínimo sustentável (margem mínima da categoria)."""
    if not floor_cents:
        return []
    return [f"O preço {label} ({_brl(values[k])}) fica abaixo do preço mínimo sustentável ({_brl(floor_cents)}), "
            "calculado pela margem mínima da categoria." for k, label in POINT_LABELS.items()
            if values.get(k) and values[k] < floor_cents]


def changed_keys(before: dict, after: dict) -> set[str]:
    return {k for k in PRICE_KEYS if before.get(k) != after.get(k)}


NO_COST = "Informação insuficiente: produto sem custo cadastrado. Cadastre o custo para ver a margem e o preço sugerido."


def _alerts(sku, points: list[dict], targets: dict, breakdowns: dict[str, dict], promo_active: bool) -> list[dict]:
    alerts = []
    if not sku.cost_cents:
        return [{"level": "warn", "text": NO_COST}]
    for p in points:
        b = breakdowns[p["key"]]
        m = b["contribution_margin"]
        if b["price_cents"] <= sku.cost_cents:
            alerts.append({"level": "danger", "text": f"{p['label']} abaixo do custo do produto."})
        elif m is not None and m < 0:
            alerts.append({"level": "danger", "text": f"{p['label']} não cobre os custos variáveis."})
        elif m is not None and m * 10000 < targets["min_bp"]:
            alerts.append({"level": "danger", "text": f"{p['label']} abaixo da margem mínima."})
        elif m is not None and m * 10000 < targets["target_bp"] and p["key"] == "price":
            alerts.append({"level": "warn", "text": "Preço público abaixo da meta da categoria."})
    if sku.min_price_cents:
        for p in points:
            if p["price_cents"] < sku.min_price_cents:
                alerts.append({"level": "danger", "text": f"{p['label']} abaixo do preço mínimo."})
    if sku.promo_price_cents and not promo_active and sku.promo_ends_at and sku.promo_ends_at <= timezone.now():
        alerts.append({"level": "info", "text": "Promoção encerrada: o preço promocional não vale mais."})
    return alerts



def sku_row(sku, *, items, units: float, defaults: dict, payment_method: str = "CREDIT_CARD",
            box_plans: list[str] | None = None, rule: member_pricing.Rule | None = None,
            shipping_ctx: dict | None = None) -> dict:
    rule = rule or member_pricing.load_rule()
    targets = targets_for(sku, defaults)
    points = price_points(sku)
    breakdowns = {p["key"]: unit_breakdown(price_cents=p["price_cents"], cost_cents=sku.cost_cents, items=items,
                                           payment_method=payment_method, per_order_units=units) for p in points}
    probe = breakdowns.get("price") or unit_breakdown(price_cents=10000, cost_cents=sku.cost_cents, items=items,
                                                     payment_method=payment_method, per_order_units=units)
    promo_active = sku.promo_active()
    alerts = _alerts(sku, points, targets, breakdowns, promo_active)
    level = "danger" if any(a["level"] == "danger" for a in alerts) else "warn" if any(
        a["level"] == "warn" for a in alerts) else "ok"
    has_cost = bool(sku.cost_cents)
    if not has_cost:
        level = "nodata"
    product = sku.product
    member_free = None
    if shipping_ctx and sku.price_cents and sku.purpose in STORE_PURPOSES:
        from apps.orders.pricing import unit_price

        member_free = member_shipping.margin(price_cents=unit_price(sku, True), cost_cents=sku.cost_cents, ctx=shipping_ctx,
                                             items=items, units=units, min_bp=targets["min_bp"], payment_method=payment_method)
    return {
        "id": sku.pk, "code": sku.code, "name": sku.display_name, "product_id": product.pk,
        "category": product.category.path, "category_id": product.category_id, "brand": product.brand,
        "supplier": product.supplier, "is_active": sku.is_active and product.is_active,
        "cost_cents": sku.cost_cents, "price_cents": sku.price_cents, "member_price_cents": sku.member_price_cents,
        "promo_price_cents": sku.promo_price_cents, "promo_starts_at": sku.promo_starts_at, "promo_ends_at": sku.promo_ends_at,
        "promo_active": promo_active, "min_price_cents": sku.min_price_cents,
        "member_price_auto": sku.member_price_auto,
        "member_discount_bp": member_pricing.discount_bp(product.category, rule),
        "member_limited_by": member_pricing.for_sku(sku, rule)[1] if rule.enabled and sku.member_price_auto else "",
        # Sem custo não há margem: nada de margem artificialmente alta.
        "margins": {k: ({"gross": b["gross_margin"], "contribution": b["contribution_margin"],
                         "contribution_cents": b["contribution_cents"]} if has_cost else
                        {"gross": None, "contribution": None, "contribution_cents": None}) for k, b in breakdowns.items()},
        # Assinante comprando avulso com o frete grátis das regras de Configurações › Frete.
        "member_shipping": member_free,
        "target_bp": targets["target_bp"], "min_bp": targets["min_bp"], "target_source": targets["source"],
        "suggested_price_cents": price_for(probe, targets["target_bp"]) if has_cost else None,
        "floor_price_cents": price_for(probe, targets["min_bp"]) if has_cost else None,
        "below_cost": [b["key"] for b in below_cost({k: getattr(sku, k) for k in PRICE_KEYS}, sku.cost_cents,
                                                    recurring=product.is_recurring_food)],
        "alerts": alerts, "level": level,
        "purpose": sku.purpose, "exclusive": sku.exclusive,
        # Em quais boxes o produto entra: só informação (a regra do valor do box saiu em 21/12/2026).
        "box": {"plans": box_plans} if box_plans else None,
        "pending_proposal": next(({"id": p.pk, "status": p.status} for p in sku.price_proposals.all()
                                  if p.status in (PriceProposal.Status.DRAFT, PriceProposal.Status.IN_REVIEW,
                                                  PriceProposal.Status.APPROVED)), None),
    }


def _positive(raw, label: str) -> float:
    try:
        value = float(str(raw).replace(",", "."))
    except ValueError as exc:
        raise DomainError(f"{label}: valor inválido.") from exc
    if not 1 <= value <= 100:
        raise DomainError(f"{label}: use um número de 1 a 100.")
    return value


def _rule_id(params) -> int | None:
    raw = str(params.get("shipping_rule") or "")
    return int(raw) if raw.isdigit() else None


def _shipping_loss(row: dict) -> bool:
    """O assinante com frete grátis, no pedido médio, dá prejuízo neste produto."""
    m = row["member_shipping"]
    return bool(m and m["average"]["contribution_cents"] < 0)


def list_rows(params) -> dict:
    from apps.catalog.models import SKU

    qs = SKU.objects.select_related("product__category__parent").prefetch_related("price_proposals")
    if params.get("include_originals") not in ("1", "true"):
        qs = qs.filter(product__is_originals=False)
    if params.get("inactive") not in ("1", "true"):
        qs = qs.filter(is_active=True, product__is_active=True)
    if params.get("category"):
        from apps.catalog.models import Category as Cat

        qs = qs.filter(product__category_id__in=Cat.expand_ids([int(params["category"])]))
    if params.get("brand"):
        qs = qs.filter(product__brand__iexact=params["brand"])
    if params.get("supplier"):
        qs = qs.filter(product__supplier__iexact=params["supplier"])
    if params.get("q"):
        from django.db.models import Q

        qs = qs.filter(Q(product__name__icontains=params["q"]) | Q(code__icontains=params["q"]))
    items = _items()
    units, units_note = items_per_order()
    if params.get("items_per_order"):  # "e se cada pedido levar N produtos?"
        units, units_note = _positive(params["items_per_order"], "Produtos por pedido"), "simulação"
    defaults = store_targets()
    method = params.get("payment_method") or "CREDIT_CARD"
    from .box_value import sku_box_plans

    in_boxes = sku_box_plans()
    shipping_ctx = member_shipping.context(items, rule_id=_rule_id(params))
    rule = member_pricing.load_rule()
    rows = [sku_row(s, items=items, units=units, defaults=defaults, payment_method=method, box_plans=in_boxes.get(s.pk),
                    rule=rule, shipping_ctx=shipping_ctx)
            for s in qs.order_by("product__category__parent__sort", "product__category__sort", "product__name", "code")]
    if params.get("box") == "1":
        rows = [r for r in rows if r["box"]]
    if params.get("level") in ("danger", "warn"):
        rows = [r for r in rows if r["level"] == params["level"] or (params["level"] == "warn" and r["level"] in ("danger", "nodata"))]
    elif params.get("level") == "nodata":
        rows = [r for r in rows if r["level"] == "nodata"]
    elif params.get("level") == "below_cost":
        rows = [r for r in rows if r["below_cost"]]
    elif params.get("level") == "member_shipping_loss":
        rows = [r for r in rows if _shipping_loss(r)]
    from apps.catalog.models import Category, Product, category_options

    by_id = {c.pk: c for c in Category.objects.select_related("parent").prefetch_related("children")}

    counts = dict(Category.objects.annotate(n=Count("products__skus")).values_list("pk", "n"))
    cats = [{"id": o["id"], "name": o["name"], "parent": o["parent"],
             "margin_target_bp": c.margin_target_bp, "margin_min_bp": c.margin_min_bp,
             "member_discount_bp": c.member_discount_bp,
             "inherited_target_bp": c.parent.margin_target_bp if c.parent_id else None,
             "inherited_min_bp": c.parent.margin_min_bp if c.parent_id else None,
             "inherited_member_discount_bp": c.parent.member_discount_bp if c.parent_id else None,
             "skus": counts.get(o["id"], 0) + sum(counts.get(k.pk, 0) for k in c.children.all() if not c.parent_id)}
            for o in category_options() for c in [by_id[o["id"]]]]
    brands = sorted({b for b in Product.objects.exclude(brand="").values_list("brand", flat=True)})
    suppliers = sorted({s for s in Product.objects.exclude(supplier="").values_list("supplier", flat=True)})
    summary = {"skus": len(rows), "danger": sum(r["level"] == "danger" for r in rows),
               "warn": sum(r["level"] == "warn" for r in rows),
               "promo": sum(bool(r["promo_active"]) for r in rows),
               "without_cost": sum(not r["cost_cents"] for r in rows),
               "below_cost": sum(bool(r["below_cost"]) for r in rows),
               "pending": PriceProposal.objects.filter(status__in=["draft", "in_review", "approved"]).count(),
               "in_boxes": sum(bool(r["box"]) for r in rows),
               "member_shipping_loss": sum(_shipping_loss(r) for r in rows)}
    return {"targets": {k: v for k, v in defaults.items() if k != "originals_target_bp"}, "items_per_order": units,
            "items_per_order_note": units_note, "categories": cats, "brands": brands, "suppliers": suppliers,
            "member_discount_bp": rule.bp, "summary": summary, "rows": rows,
            "member_shipping": shipping_ctx}


def _clean_values(sku, data: dict, cost_cents: int | None = None) -> dict:
    """Preços pedidos para o SKU. Com o desconto fixo de membro ligado, o de membro sai da conta e não do pedido."""
    values = {k: getattr(sku, k) for k in PRICE_KEYS + DATE_KEYS}
    for k in PRICE_KEYS:
        if k in data:
            v = data[k]
            if v in (None, ""):
                values[k] = None
            else:
                try:
                    values[k] = int(v)
                except (TypeError, ValueError) as exc:
                    raise DomainError("Preço inválido.") from exc
                if values[k] < 0:
                    raise DomainError("Preço não pode ser negativo.")
    for k in DATE_KEYS:
        if k in data:
            v = data[k]
            values[k] = (v if hasattr(v, "isoformat") else parse_datetime(v)) if v else None
            if v and values[k] is None:
                raise DomainError("Data da promoção inválida.")
    rule = member_pricing.load_rule()
    if rule.enabled and sku.member_price_auto:
        values["member_price_cents"], _ = member_pricing.for_sku(
            sku, rule, price_cents=values["price_cents"], min_price_cents=values["min_price_cents"],
            cost_cents=sku.cost_cents if cost_cents is None else cost_cents)
    return values


def simulate(sku, data: dict) -> dict:
    """Simula preços novos de um SKU (nada é salvo)."""
    cost = int(data.get("cost_cents") or sku.cost_cents)
    values = _clean_values(sku, data, cost)
    units = _positive(data["items_per_order"], "Produtos por pedido") if data.get("items_per_order") else items_per_order()[0]
    method = data.get("payment_method") or "CREDIT_CARD"
    items = _items()
    targets = targets_for(sku)
    points = price_points(sku, values)
    out = []
    for p in points:
        b = unit_breakdown(price_cents=p["price_cents"], cost_cents=cost, items=items, payment_method=method,
                           per_order_units=units)
        out.append({**p, "breakdown": b})
    probe = out[0]["breakdown"] if out else unit_breakdown(price_cents=10000, cost_cents=cost, items=items,
                                                            payment_method=method, per_order_units=units)
    shipping_ctx, member_free = _simulate_member_shipping(values, data, cost=cost, units=units, items=items, method=method,
                                                          min_bp=targets["min_bp"], purpose=sku.purpose)
    current = {p["key"]: p["price_cents"] for p in price_points(sku)}
    live = {k: getattr(sku, k) for k in PRICE_KEYS + DATE_KEYS}
    changed = changed_keys(live, values)
    recurring = sku.product.is_recurring_food
    allow_loss = bool(data.get("allow_loss"))
    if not cost:
        for p in out:  # sem custo não há margem
            for k in ("gross_margin", "gross_margin_cents", "contribution_margin", "contribution_cents",
                      "after_allocation_margin", "after_allocation_cents"):
                if k in p["breakdown"]:
                    p["breakdown"][k] = None
    floor = price_for(probe, targets["min_bp"]) if cost else None
    loss = below_cost(values, cost, changed=changed, recurring=recurring)
    return {"sku": {"id": sku.pk, "code": sku.code, "name": sku.display_name, "cost_cents": sku.cost_cents},
            "values": _jsonable(values), "current": current, "cost_cents": cost, "items_per_order": units,
            "boxes": simulate_boxes(sku, values), "member_shipping": shipping_ctx, "member_shipping_points": member_free,
            "targets": targets, "points": out,
            "errors": validate_prices(values, cost, changed=changed, allow_loss=allow_loss, recurring=recurring),
            "warnings": ([NO_COST] if not cost else []) + price_warnings(values, floor),
            "below_cost": [{"key": b["key"], "label": b["label"], "price_cents": b["price_cents"]} for b in loss],
            "allow_loss": allow_loss and bool(loss),
            "suggested_price_cents": price_for(probe, targets["target_bp"]) if cost else None,
            "floor_price_cents": floor}


def _simulate_member_shipping(values: dict, data: dict, *, cost: int, units: float, items, method: str, min_bp: int,
                              purpose: str) -> tuple[dict, list[dict]]:
    """Margem do assinante com frete grátis nos preços simulados; `shipping_cents` troca o frete do pedido."""
    raw = data.get("shipping_cents")
    try:
        shipping = None if raw in (None, "") else int(raw)
    except (TypeError, ValueError) as exc:
        raise DomainError("Frete inválido.") from exc
    if shipping is not None and shipping < 0:
        raise DomainError("O frete não pode ser negativo.")
    ctx = member_shipping.context(items, shipping, _rule_id(data))
    price, member, promo = (values.get(k) for k in PRICE_KEYS[:3])
    if not price or purpose not in STORE_PURPOSES:
        return ctx, []
    has_member = bool(member and member < price and get_setting("subscriber_price_enabled"))
    base = member if has_member else price
    points = [{"key": "member", "label": "Preço de membro" if has_member else "Preço público (sem preço de membro)",
               "price_cents": base}]
    if promo and promo < base:
        points.append({"key": "promo", "label": "Preço promocional", "price_cents": promo})
    out = []
    for p in points:
        m = member_shipping.margin(price_cents=p["price_cents"], cost_cents=cost, ctx=ctx, items=items, units=units,
                                   min_bp=min_bp, payment_method=method)
        if m:
            out.append({**p, **m})
    return ctx, out


def simulate_boxes(sku, values: dict) -> list[dict]:
    """Com os preços simulados, quanto os produtos de cada box em que o produto entra custariam na loja (só informação)."""
    from .box_value import avulso_shipping, box_value, plans_with_sku

    override = {sku.pk: {"price_cents": values.get("price_cents"), "member_price_cents": values.get("member_price_cents")}}
    ship = avulso_shipping()
    out = []
    for plan, stock in plans_with_sku(sku.pk):
        sim = box_value(plan, stock=stock, shipping=ship, overrides=override if values.get("price_cents") else None)
        out.append({"plan": plan.name, "box_price_cents": sim["box_price_cents"], "box_price_label": sim["box_price_label"],
                    "store_total_cents": sim["store_total_cents"], "member_value_pct": sim["member_value_pct"],
                    "public_total_cents": sim["public_total_cents"], "shipping_cents": sim["shipping_cents"],
                    "avulso_total_cents": sim["avulso_total_cents"], "value_pct": sim["value_pct"]})
    return out


def _jsonable(values: dict) -> dict:
    return {k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in values.items()}


# ---------------------------------------------------------------- propostas

def create_proposal(sku, data: dict, user) -> PriceProposal:
    require_role(user, Roles.GESTOR, Roles.FINANCEIRO)
    cost = int(data.get("cost_cents") or sku.cost_cents or 0)
    values = _clean_values(sku, data, cost)
    current = _jsonable({k: getattr(sku, k) for k in PRICE_KEYS + DATE_KEYS})
    proposed = _jsonable(values)
    if proposed == current:
        raise DomainError("A proposta é igual aos preços atuais.")
    changed = changed_keys({k: getattr(sku, k) for k in PRICE_KEYS + DATE_KEYS}, values)
    recurring = sku.product.is_recurring_food
    loss = below_cost(values, cost, changed=changed, recurring=recurring)
    allow_loss = bool(data.get("allow_loss")) and bool(loss)
    loss_reason = (data.get("loss_reason") or "").strip()
    if allow_loss and not loss_reason:
        raise DomainError("Explique por que este produto vai ser vendido abaixo do custo (ex.: campanha de aquisição).")
    errors = validate_prices(values, cost, changed=changed, allow_loss=allow_loss, recurring=recurring)
    if errors:
        raise DomainError(" ".join(errors))
    reason = (data.get("reason") or "").strip()
    if not reason:
        raise DomainError("Escreva a justificativa da proposta.")
    analysis = simulate(sku, data)
    status = PriceProposal.Status.IN_REVIEW if data.get("submit") else PriceProposal.Status.DRAFT
    p = PriceProposal.objects.create(sku=sku, status=status, current=current, proposed=proposed, reason=reason[:2000],
                                     allows_loss=allow_loss, loss_reason=loss_reason[:2000] if allow_loss else "",
                                     created_by=user if user.is_authenticated else None,
                                     analysis={"points": [{"key": x["key"], "price_cents": x["price_cents"],
                                                           "contribution_margin": x["breakdown"]["contribution_margin"]}
                                                          for x in analysis["points"]],
                                               "targets": analysis["targets"], "cost_cents": analysis["cost_cents"]})
    changes = {"de": current, "para": proposed}
    if allow_loss:
        changes["abaixo_do_custo"] = {"custo": cost, "precos": {b["key"]: b["price_cents"] for b in loss},
                                      "justificativa": loss_reason[:500]}
    audit(user, "price_proposal_created", p, reason=reason[:500], changes=changes)
    return p


@transaction.atomic
def act(proposal: PriceProposal, verb: str, user, note: str = "") -> PriceProposal:
    S = PriceProposal.Status
    p = PriceProposal.objects.select_for_update().get(pk=proposal.pk)
    note = (note or "").strip()[:2000]
    if verb == "review":
        require_role(user, Roles.GESTOR, Roles.FINANCEIRO)
        if p.status != S.DRAFT:
            raise DomainError("Só rascunho vai para revisão.")
        p.status = S.IN_REVIEW
    elif verb == "approve":
        require_role(user, Roles.GESTOR)
        if p.status not in (S.DRAFT, S.IN_REVIEW):
            raise DomainError("Esta proposta não está aguardando aprovação.")
        if p.allows_loss and not note:
            raise DomainError("Esta proposta vende abaixo do custo: escreva na aprovação por que ela foi aceita.")
        p.status, p.decided_by, p.decided_at, p.decision_note = S.APPROVED, user, timezone.now(), note
    elif verb == "reject":
        require_role(user, Roles.GESTOR)
        if p.status not in (S.DRAFT, S.IN_REVIEW, S.APPROVED):
            raise DomainError("Esta proposta já foi encerrada.")
        if not note:
            raise DomainError("Explique por que a proposta foi recusada.")
        p.status, p.decided_by, p.decided_at, p.decision_note = S.REJECTED, user, timezone.now(), note
    elif verb == "archive":
        if not (has_role(user, Roles.GESTOR) or p.created_by_id == user.pk):
            raise DomainError("Só quem propôs ou o gestor arquiva a proposta.")
        if p.status == S.PUBLISHED:
            raise DomainError("Proposta publicada fica no histórico.")
        p.status = S.ARCHIVED
    elif verb == "publish":
        require_role(user, Roles.GESTOR)
        if p.status != S.APPROVED:
            raise DomainError("Aprove a proposta antes de publicar.")
        _publish(p, user)
        p.status, p.published_by, p.published_at = S.PUBLISHED, user, timezone.now()
        if note:
            p.decision_note = (p.decision_note + "\n" + note).strip()
    else:
        raise DomainError("Ação desconhecida.")
    p.save()
    audit(user, f"price_proposal_{verb}", p, reason=note[:500],
          changes={"abaixo_do_custo": True, "justificativa": p.loss_reason[:500]} if p.allows_loss else None)
    return p


def _publish(p: PriceProposal, user) -> None:
    from apps.catalog.models import SKU

    sku = SKU.objects.select_for_update().get(pk=p.sku_id)
    live = _jsonable({k: getattr(sku, k) for k in PRICE_KEYS + DATE_KEYS})
    auto = sku.member_price_auto and member_pricing.load_rule().enabled
    # Preço de membro automático não conta como mudança: ele é recalculado agora, com o desconto em vigor.
    if any(live[k] != p.current.get(k) for k in live if not (auto and k == "member_price_cents")):
        raise DomainError("Os preços do produto mudaram depois da proposta. Crie uma proposta nova.")
    values = _clean_values(sku, p.proposed)
    errors = validate_prices(values, sku.cost_cents, changed=changed_keys(live, _jsonable(values)),
                             allow_loss=p.allows_loss, recurring=sku.product.is_recurring_food)
    if errors:
        raise DomainError(" ".join(errors))
    for k, v in values.items():
        setattr(sku, k, v)
    if not auto and live["member_price_cents"] != values["member_price_cents"] and not (p.analysis or {}).get(
            "purchase_invoice"):
        sku.member_price_auto = not values["member_price_cents"]  # escolhido à mão: fica fora do desconto fixo
    sku.save(update_fields=[*values.keys(), "member_price_auto", "updated_at"])
    new = _jsonable(values)
    audit(user, "sku_price_changed", sku, reason=f"Proposta de preço #{p.pk}",
          changes={**{k: [live[k], new[k]] for k in new if live[k] != new[k]},
                   **({"abaixo_do_custo": {"custo": sku.cost_cents, "justificativa": p.loss_reason[:500]}}
                      if p.allows_loss else {})})
    _activate_from_purchase(p, sku, user)


def _activate_from_purchase(p: PriceProposal, sku, user) -> None:
    """Produto criado por nota de compra entra como rascunho; ao publicar o primeiro preço dele, vai para a loja
    (Felipe, 13/12/2026). Produto que já existia e foi desativado à mão não é reativado."""
    from apps.catalog.models import STORE_PURPOSES

    if not (p.analysis or {}).get("purchase_invoice") or sku.purpose not in STORE_PURPOSES:
        return
    product = sku.product
    was_draft = not product.is_active and not product.skus.exclude(pk=sku.pk).filter(is_active=True).exists()
    if not was_draft or p.current.get("price_cents"):
        return
    product.is_active = True
    product.save(update_fields=["is_active", "updated_at"])
    if not sku.is_active or not sku.sellable_in_store:
        sku.is_active, sku.sellable_in_store = True, True
        sku.save(update_fields=["is_active", "sellable_in_store", "updated_at"])
    audit(user, "product_activated_on_first_price", product, reason=f"Proposta de preço #{p.pk} (nota de compra)")


def act_many(ids: list[int], verbs: list[str], user, note: str = "") -> dict:
    """Ação em lote (ex.: aprovar e publicar todas as selecionadas). Cada proposta é independente: uma recusa não
    desfaz as outras, e o erro de cada uma volta na resposta."""
    from django.db import transaction

    done, errors = [], {}
    for pk in ids[:500]:
        try:
            with transaction.atomic():
                p = PriceProposal.objects.get(pk=pk)
                for verb in verbs:
                    if verb == "approve" and p.status == PriceProposal.Status.APPROVED:
                        continue
                    p = act(p, verb, user, note)
            done.append(pk)
        except PriceProposal.DoesNotExist:
            errors[pk] = "Proposta não encontrada."
        except DomainError as exc:
            errors[pk] = exc.message
    return {"done": done, "errors": errors}


def proposal_dict(p: PriceProposal) -> dict:
    return {"id": p.pk, "sku_id": p.sku_id, "sku_code": p.sku.code, "sku_name": p.sku.display_name,
            "status": p.status, "status_label": p.get_status_display(), "current": p.current, "proposed": p.proposed,
            "analysis": p.analysis, "reason": p.reason, "decision_note": p.decision_note,
            "allows_loss": p.allows_loss, "loss_reason": p.loss_reason,
            "created_by": p.created_by.get_full_name() or p.created_by.email if p.created_by else None,
            "decided_by": (p.decided_by.get_full_name() or p.decided_by.email) if p.decided_by else None,
            "published_by": (p.published_by.get_full_name() or p.published_by.email) if p.published_by else None,
            "created_at": p.created_at, "decided_at": p.decided_at, "published_at": p.published_at}


def save_targets(data: dict, user) -> dict:
    """Metas padrão da loja e por categoria (gestor e financeiro)."""
    from apps.catalog.models import Category
    from apps.core.models import OperationalSetting

    require_role(user, Roles.GESTOR, Roles.FINANCEIRO)

    def bp(v):
        if v in (None, ""):
            return None
        try:
            v = int(v)
        except (TypeError, ValueError) as exc:
            raise DomainError("Meta inválida.") from exc
        if not 0 <= v < 10000:
            raise DomainError("A meta precisa ficar entre 0% e 99,99%.")
        return v

    changes = {}
    for key, label in (("target_bp", "store_margin_target_bp"), ("min_bp", "store_margin_min_bp")):
        if key in data and bp(data[key]) is not None:
            OperationalSetting.objects.update_or_create(key=label, defaults={"value": bp(data[key]),
                                                                             "description": "Precificação de produtos (bp)."})
            changes[label] = bp(data[key])
    for row in data.get("categories") or []:
        cat = Category.objects.filter(pk=row.get("id")).first()
        if not cat:
            continue
        t, m = bp(row.get("margin_target_bp")), bp(row.get("margin_min_bp"))
        d = bp(row.get("member_discount_bp")) if "member_discount_bp" in row else cat.member_discount_bp
        if t is not None and m is not None and m > t:
            raise DomainError(f"{cat.name}: a margem mínima não pode passar da meta.")
        if d is not None and d > 9000:
            raise DomainError(f"{cat.name}: o desconto de membro vai até 90%.")
        if (t, m, d) != (cat.margin_target_bp, cat.margin_min_bp, cat.member_discount_bp):
            if d != cat.member_discount_bp and member_pricing.load_rule().enabled:
                require_role(user, Roles.GESTOR)  # com o desconto fixo ligado, isto muda preço na loja
            changes[f"categoria {cat.name}"] = {"de": [cat.margin_target_bp, cat.margin_min_bp, cat.member_discount_bp],
                                                "para": [t, m, d]}
            cat.margin_target_bp, cat.margin_min_bp, cat.member_discount_bp = t, m, d
            cat.save(update_fields=["margin_target_bp", "margin_min_bp", "member_discount_bp", "updated_at"])
    if changes:
        anchor, _ = OperationalSetting.objects.get_or_create(
            key="store_margin_target_bp", defaults={"value": DEFAULT_STORE_TARGET_BP, "description": "Precificação de produtos (bp)."})
        audit(user, "store_margin_targets_changed", anchor, reason=str(data.get("reason", ""))[:500], changes=changes)
    return store_targets()
