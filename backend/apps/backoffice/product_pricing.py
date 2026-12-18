"""Precificação de produtos da loja (Financeiro, etapa 4).

Lê preços e custos que já estão no SKU e os custos da Estrutura de custos (operação Loja ou Todas). Só calcula.
Preço muda por dois caminhos, ambos auditados: o cadastro do produto (como sempre) ou uma proposta de preço
publicada pelo gestor. Nenhum preço muda sozinho.
"""

from __future__ import annotations

from datetime import timedelta

from django.db import transaction
from django.db.models import Count, Sum
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from apps.core.exceptions import DomainError
from apps.core.services import Roles, audit, get_setting, has_role, require_role

from . import fincalc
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


def validate_prices(values: dict, cost_cents: int) -> list[str]:
    """Regras que bloqueiam publicar um preço."""
    errors = []
    price, member, promo, floor = (values.get(k) for k in PRICE_KEYS)
    if not price:
        errors.append("Informe o preço público.")
        return errors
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


def _alerts(sku, points: list[dict], targets: dict, breakdowns: dict[str, dict], promo_active: bool) -> list[dict]:
    alerts = []
    if not sku.cost_cents:
        alerts.append({"level": "info", "text": "Produto sem custo cadastrado: a margem fica superestimada."})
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


def _box_alert(sku, rule: dict | None) -> dict | None:
    """Regra do valor do box (17/12/2026): produto de um box que, somado na loja, não fica acima do box pela meta."""
    if not rule or rule["ok"] or not rule.get("raise_pct"):
        return None
    failing = [p for p in rule["plans"] if not p["ok"]]
    field = "preço de membro" if sku.member_price_cents and sku.member_price_cents < (sku.price_cents or 0) else "preço público"
    pct = f"{rule['raise_pct'] * 100:.0f}%"
    premium = rule["premium_bp"]
    boxes = " e no ".join(f"{p['name']} ({p['box_price_label']}, {_brl(p['box_price_cents'])})" for p in failing)
    goal = "acima do box" if not premium else f"{premium / 100:.0f}% acima do box"
    return {"level": "warn", "kind": "box_value",
            "text": f"Está no {boxes}: a soma na loja dos produtos do box não fica {goal}. Subindo todos os produtos "
                    f"do box em {pct}, o {field} deste iria para {_brl(rule['min_store_cents'])}"
                    + (f"; subindo só este, ele precisaria ir para {_brl(rule['solo_store_cents'])}."
                       if rule.get("solo_store_cents") else ".")}


def _brl(cents: int) -> str:
    return "R$ " + f"{cents / 100:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def sku_row(sku, *, items, units: float, defaults: dict, payment_method: str = "CREDIT_CARD", box_rule: dict | None = None) -> dict:
    targets = targets_for(sku, defaults)
    points = price_points(sku)
    breakdowns = {p["key"]: unit_breakdown(price_cents=p["price_cents"], cost_cents=sku.cost_cents, items=items,
                                           payment_method=payment_method, per_order_units=units) for p in points}
    probe = breakdowns.get("price") or unit_breakdown(price_cents=10000, cost_cents=sku.cost_cents, items=items,
                                                     payment_method=payment_method, per_order_units=units)
    promo_active = sku.promo_active()
    alerts = _alerts(sku, points, targets, breakdowns, promo_active)
    box_alert = _box_alert(sku, box_rule)
    if box_alert:
        alerts.append(box_alert)
    level = "danger" if any(a["level"] == "danger" for a in alerts) else "warn" if any(
        a["level"] == "warn" for a in alerts) else "ok"
    product = sku.product
    return {
        "id": sku.pk, "code": sku.code, "name": sku.display_name, "product_id": product.pk,
        "category": product.category.path, "category_id": product.category_id, "brand": product.brand,
        "supplier": product.supplier, "is_active": sku.is_active and product.is_active,
        "cost_cents": sku.cost_cents, "price_cents": sku.price_cents, "member_price_cents": sku.member_price_cents,
        "promo_price_cents": sku.promo_price_cents, "promo_starts_at": sku.promo_starts_at, "promo_ends_at": sku.promo_ends_at,
        "promo_active": promo_active, "min_price_cents": sku.min_price_cents,
        "margins": {k: {"gross": b["gross_margin"], "contribution": b["contribution_margin"],
                        "contribution_cents": b["contribution_cents"]} for k, b in breakdowns.items()},
        "target_bp": targets["target_bp"], "min_bp": targets["min_bp"], "target_source": targets["source"],
        "suggested_price_cents": price_for(probe, targets["target_bp"]),
        "floor_price_cents": price_for(probe, targets["min_bp"]),
        "alerts": alerts, "level": level,
        "purpose": sku.purpose, "exclusive": sku.exclusive,
        "box": ({"plans": [p["name"] for p in box_rule["plans"]], "ok": box_rule["ok"],
                 "min_store_cents": box_rule["min_store_cents"], "raise_pct": box_rule["raise_pct"]} if box_rule else None),
        "pending_proposal": next(({"id": p.pk, "status": p.status} for p in sku.price_proposals.all()
                                  if p.status in (PriceProposal.Status.DRAFT, PriceProposal.Status.IN_REVIEW,
                                                  PriceProposal.Status.APPROVED)), None),
    }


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
    defaults = store_targets()
    method = params.get("payment_method") or "CREDIT_CARD"
    from .box_value import basis_mode, premium_bp, sku_box_rules

    rules = sku_box_rules()
    rows = [sku_row(s, items=items, units=units, defaults=defaults, payment_method=method, box_rule=rules.get(s.pk))
            for s in qs.order_by("product__category__parent__sort", "product__category__sort", "product__name", "code")]
    if params.get("box") == "1":
        rows = [r for r in rows if r["box"]]
    elif params.get("box") == "below":
        rows = [r for r in rows if r["box"] and not r["box"]["ok"]]
    if params.get("level") in ("danger", "warn"):
        rows = [r for r in rows if r["level"] == params["level"] or (params["level"] == "warn" and r["level"] == "danger")]
    from apps.catalog.models import Category, Product, category_options

    by_id = {c.pk: c for c in Category.objects.select_related("parent").prefetch_related("children")}

    counts = dict(Category.objects.annotate(n=Count("products__skus")).values_list("pk", "n"))
    cats = [{"id": o["id"], "name": o["name"], "parent": o["parent"],
             "margin_target_bp": c.margin_target_bp, "margin_min_bp": c.margin_min_bp,
             "inherited_target_bp": c.parent.margin_target_bp if c.parent_id else None,
             "inherited_min_bp": c.parent.margin_min_bp if c.parent_id else None,
             "skus": counts.get(o["id"], 0) + sum(counts.get(k.pk, 0) for k in c.children.all() if not c.parent_id)}
            for o in category_options() for c in [by_id[o["id"]]]]
    brands = sorted({b for b in Product.objects.exclude(brand="").values_list("brand", flat=True)})
    suppliers = sorted({s for s in Product.objects.exclude(supplier="").values_list("supplier", flat=True)})
    summary = {"skus": len(rows), "danger": sum(r["level"] == "danger" for r in rows),
               "warn": sum(r["level"] == "warn" for r in rows),
               "promo": sum(bool(r["promo_active"]) for r in rows),
               "without_cost": sum(not r["cost_cents"] for r in rows),
               "pending": PriceProposal.objects.filter(status__in=["draft", "in_review", "approved"]).count(),
               "in_boxes": sum(bool(r["box"]) for r in rows),
               "box_below": sum(bool(r["box"] and not r["box"]["ok"]) for r in rows)}
    return {"targets": {k: v for k, v in defaults.items() if k != "originals_target_bp"}, "items_per_order": units,
            "box_premium_bp": premium_bp(), "box_value_basis": basis_mode(),
            "items_per_order_note": units_note, "categories": cats, "brands": brands, "suppliers": suppliers,
            "summary": summary, "rows": rows}


def _clean_values(sku, data: dict) -> dict:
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
    return values


def simulate(sku, data: dict) -> dict:
    """Simula preços novos de um SKU (nada é salvo)."""
    values = _clean_values(sku, data)
    cost = int(data.get("cost_cents") or sku.cost_cents)
    units = float(data.get("items_per_order") or items_per_order()[0])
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
    current = {p["key"]: p["price_cents"] for p in price_points(sku)}
    return {"sku": {"id": sku.pk, "code": sku.code, "name": sku.display_name, "cost_cents": sku.cost_cents},
            "values": _jsonable(values), "current": current, "cost_cents": cost, "items_per_order": units,
            "boxes": simulate_boxes(sku, values),
            "targets": targets, "points": out, "errors": validate_prices(values, cost),
            "suggested_price_cents": price_for(probe, targets["target_bp"]),
            "floor_price_cents": price_for(probe, targets["min_bp"])}


def simulate_boxes(sku, values: dict) -> list[dict]:
    """Com os preços simulados, como fica o valor na loja de cada box em que o produto entra."""
    from apps.core.services import get_setting

    from .box_value import box_value, plans_with_sku, round_up_10

    price, member = values.get("price_cents"), values.get("member_price_cents")
    store = None
    if price and sku.exclusive != "box":
        store = min(member, price) if member and get_setting("subscriber_price_enabled") else price
    out = []
    for plan, stock in plans_with_sku(sku.pk):
        now = box_value(plan, stock=stock)
        sim = box_value(plan, stock=stock, overrides={sku.pk: store} if store else None)
        need = None
        if now["raise_pct"] and sku.pk in now["skus"]:
            need = round_up_10(now["skus"][sku.pk]["store_cents"] * (1 + now["raise_pct"]))
        out.append({"plan": plan.name, "box_price_cents": sim["box_price_cents"], "premium_bp": sim["premium_bp"],
                    "box_price_label": sim["box_price_label"], "enabled": sim["enabled"],
                    "store_total_cents": sim["store_total_cents"], "required_cents": sim["required_cents"],
                    "value_pct": sim["value_pct"], "ok": sim["ok"], "current_value_pct": now["value_pct"],
                    "raise_pct": sim["raise_pct"], "min_store_cents": need,
                    "solo_store_cents": (sim["skus"].get(sku.pk) or {}).get("solo_store_cents")})
    return out


def _jsonable(values: dict) -> dict:
    return {k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in values.items()}


# ---------------------------------------------------------------- propostas

def create_proposal(sku, data: dict, user) -> PriceProposal:
    require_role(user, Roles.GESTOR, Roles.FINANCEIRO)
    values = _clean_values(sku, data)
    current = _jsonable({k: getattr(sku, k) for k in PRICE_KEYS + DATE_KEYS})
    proposed = _jsonable(values)
    if proposed == current:
        raise DomainError("A proposta é igual aos preços atuais.")
    errors = validate_prices(values, sku.cost_cents)
    if errors:
        raise DomainError(" ".join(errors))
    reason = (data.get("reason") or "").strip()
    if not reason:
        raise DomainError("Escreva a justificativa da proposta.")
    analysis = simulate(sku, data)
    status = PriceProposal.Status.IN_REVIEW if data.get("submit") else PriceProposal.Status.DRAFT
    p = PriceProposal.objects.create(sku=sku, status=status, current=current, proposed=proposed, reason=reason[:2000],
                                     created_by=user if user.is_authenticated else None,
                                     analysis={"points": [{"key": x["key"], "price_cents": x["price_cents"],
                                                           "contribution_margin": x["breakdown"]["contribution_margin"]}
                                                          for x in analysis["points"]],
                                               "targets": analysis["targets"], "cost_cents": analysis["cost_cents"]})
    audit(user, "price_proposal_created", p, reason=reason[:500], changes={"de": current, "para": proposed})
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
    audit(user, f"price_proposal_{verb}", p, reason=note[:500])
    return p


def _publish(p: PriceProposal, user) -> None:
    from apps.catalog.models import SKU

    sku = SKU.objects.select_for_update().get(pk=p.sku_id)
    live = _jsonable({k: getattr(sku, k) for k in PRICE_KEYS + DATE_KEYS})
    if live != p.current:
        raise DomainError("Os preços do produto mudaram depois da proposta. Crie uma proposta nova.")
    values = _clean_values(sku, p.proposed)
    errors = validate_prices(values, sku.cost_cents)
    if errors:
        raise DomainError(" ".join(errors))
    for k, v in values.items():
        setattr(sku, k, v)
    sku.save(update_fields=[*values.keys(), "updated_at"])
    audit(user, "sku_price_changed", sku, reason=f"Proposta de preço #{p.pk}",
          changes={k: [p.current.get(k), p.proposed.get(k)] for k in p.proposed if p.current.get(k) != p.proposed.get(k)})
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
        if t is not None and m is not None and m > t:
            raise DomainError(f"{cat.name}: a margem mínima não pode passar da meta.")
        if (t, m) != (cat.margin_target_bp, cat.margin_min_bp):
            changes[f"categoria {cat.name}"] = {"de": [cat.margin_target_bp, cat.margin_min_bp], "para": [t, m]}
            cat.margin_target_bp, cat.margin_min_bp = t, m
            cat.save(update_fields=["margin_target_bp", "margin_min_bp", "updated_at"])
    if changes:
        anchor, _ = OperationalSetting.objects.get_or_create(
            key="store_margin_target_bp", defaults={"value": DEFAULT_STORE_TARGET_BP, "description": "Precificação de produtos (bp)."})
        audit(user, "store_margin_targets_changed", anchor, reason=str(data.get("reason", ""))[:500], changes=changes)
    return store_targets()
