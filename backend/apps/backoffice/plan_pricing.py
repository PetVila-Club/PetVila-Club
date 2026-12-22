"""Precificação das assinaturas (boxes do Club) por modalidade.

Lê os boxes, ofertas e composições que já existem (nada de cadastro paralelo) e os custos da Estrutura de custos.
Só calcula: nunca altera preço publicado. "Usar este preço" na tela cria uma oferta em rascunho pelo fluxo normal.

Hoje toda modalidade é cobrada mês a mês no Asaas (fidelidade de 1, 3, 6 ou 12 meses), então cada mês tem
1 cobrança, 1 nota, 1 notificação e 1 envio, em qualquer modalidade.
"""

from __future__ import annotations

from collections import defaultdict

from django.utils import timezone

from apps.core.exceptions import DomainError
from apps.core.services import get_setting

from . import fincalc
from .models import CostItem, month_start

COMMITMENTS = (1, 3, 6, 12)
DEFAULT_TARGET_BP = 3000  # margem após custos variáveis alvo, editável em Precificação de assinaturas
SUBS_OPS = ("all", "subscriptions")


def target_margin_bp() -> int:
    return int(get_setting("plan_margin_target_bp", DEFAULT_TARGET_BP) or DEFAULT_TARGET_BP)


# ---------------------------------------------------------------- composição


def composition_costs(plan) -> dict:
    """Custo dos produtos do box: kits reais montados e estimativa pela composição publicada, a partir do estoque."""
    from apps.curation.models import KitLine
    from apps.plans.box_stock import composition_stock, fill_ranges

    rows = (KitLine.objects.filter(kit__status="closed", status="active", kit__cycle__plan_id=plan.pk)
            .values("kit_id", "unit_cost_cents", "quantity"))
    per_kit: dict[int, int] = defaultdict(int)
    for r in rows:
        per_kit[r["kit_id"]] += r["unit_cost_cents"] * r["quantity"]
    real = None
    if per_kit:
        values = sorted(per_kit.values())
        real = {"kits": len(values), "min_cents": values[0], "max_cents": values[-1],
                "avg_cents": fincalc.round_cents(sum(values) / len(values))}

    comp = plan.current_composition()
    lines, cmin, cavg, cmax, missing = [], 0, 0, 0, []
    stock_view = None
    if comp:
        stock_view = composition_stock(comp)
        fill = stock_view["fill"]
        per_box = {}
        if fill:
            unit_costs = {r["sku_id"]: r["cost_cents"] for ls in stock_view["lines"] for r in ls["products"]}
            box_cost, per_box, _ = fill_ranges(fill, unit_costs.get)
        for ls in stock_view["lines"]:
            qty = ls["quantity"]
            # Base do custo: escolhidos com estoque > produtos em estoque > cadastro (sem estoque).
            if fill:
                pool = [r for r in ls["products"] if r["sku_id"] in ls["basis_sku_ids"]] if qty else []
            elif ls["cost_basis"] == "chosen":
                pool = [r for r in ls["products"] if r["chosen"] and r["available"] > 0]
            elif ls["cost_basis"] == "stock":
                pool = [r for r in ls["products"] if r["available"] > 0]
            else:
                pool = [r for r in ls["products"] if r["cost_cents"]]
            costs = sorted(r["cost_cents"] for r in pool)
            row = {"label": ls["label"], "quantity": qty, "skus": len(costs), "in_stock": ls["in_stock"],
                   "chosen": len(ls["chosen"]), "cost_basis": ls["cost_basis"],
                   "min_cents": costs[0] * qty if costs else None,
                   "avg_cents": ls["cost_cents"] if costs else None,
                   "max_cents": costs[-1] * qty if costs else None,
                   "options": [{"sku_id": r["sku_id"], "code": r["code"], "name": r["name"], "cost_cents": r["cost_cents"],
                                "available": r["available"], "chosen": r["chosen"]}
                               for r in sorted(ls["products"], key=lambda r: (r["available"] <= 0, r["cost_cents"]))][:40]}
            if fill:
                rng = per_box.get(ls["line_id"]) or {}
                row.update({f"{k}_cents": rng.get(k) for k in ("min", "avg", "max")})
                if qty and not rng:
                    missing.append(ls["label"])
            elif costs:
                cmin += row["min_cents"]
                cavg += row["avg_cents"]
                cmax += row["max_cents"]
            elif qty:
                missing.append(ls["label"])
            lines.append(row)
        if fill:
            cmin, cavg, cmax = (box_cost[k] if box_cost else 0 for k in ("min", "avg", "max"))
            missing += fill["empty_slots"]
    estimate = {"version": comp.version if comp else None, "lines": lines, "min_cents": cmin, "avg_cents": cavg,
                "max_cents": cmax, "lines_without_cost": missing,
                "boxes_possible": stock_view["boxes_possible"] if stock_view else 0,
                "from_stock": stock_view["from_stock"] if stock_view else False} if comp else None
    return {"real": real, "composition": estimate, "budget_cents": plan.max_cost_cents}


def simulated_composition_cost(items: list[dict]) -> int:
    """Custo de uma composição simulada (SKU + quantidade), sem tocar na curadoria."""
    from apps.catalog.models import SKU

    ids = {int(i["sku_id"]) for i in items if i.get("sku_id")}
    costs = dict(SKU.objects.filter(pk__in=ids).values_list("pk", "cost_cents"))
    if len(costs) != len(ids):
        raise DomainError("A composição simulada tem produto que não existe.")
    return sum(costs[int(i["sku_id"])] * max(0, int(i.get("quantity") or 0)) for i in items if i.get("sku_id"))


# ---------------------------------------------------------------- custos por box


def _items():
    month = month_start(timezone.localdate())
    from .finance import cost_items_for

    return cost_items_for(month, include_optional=True)


def _allocated_monthly(items) -> tuple[int, list[str]]:
    """Fixos que caem nas Assinaturas por mês: diretos + parte rateada dos compartilhados (critério de cada custo)."""
    from .finance import month_result

    notes = []
    total = sum(i.amount_cents for i in items if i.kind == CostItem.Kind.FIXED and i.operation == "subscriptions")
    shared = [i for i in items if i.kind == CostItem.Kind.FIXED and i.operation in CostItem.SHARED_OPERATIONS]
    proportional = [i for i in shared if i.allocation_method not in (CostItem.Allocation.MANUAL,
                                                                      CostItem.Allocation.CORPORATE)]
    bases = month_result(timezone.localdate())["allocation_bases"] if proportional else {}
    for i in shared:
        if i.allocation_method == CostItem.Allocation.MANUAL:
            total += fincalc.apply_rate(i.amount_cents, i.allocation_subscriptions_bp)
        elif i.allocation_method in bases:
            parts = fincalc.split_proportional(i.amount_cents, bases[i.allocation_method])
            if parts:
                total += parts["subscriptions"]
            else:
                notes.append(f"{i.name}: sem base de rateio no mês")
    return total, notes


def plan_breakdown(plan, *, price_cents: int, product_cost_cents: int, payment_method: str = "CREDIT_CARD",
                   anticipation: bool = False, anticipation_days: int = 30, include_allocation: bool = True,
                   boxes_per_month: int | None = None, items=None) -> dict:
    """Decomposição de um box por mês ao preço informado."""
    items = items if items is not None else _items()
    subs = [i for i in items if i.operation in SUBS_OPS]
    var: dict[str, int] = {}
    estimated: set[str] = set()
    missing: list[str] = []

    pack = [i for i in subs if i.kind == CostItem.Kind.PER_BOX and i.plan_id in (None, plan.pk) and not i.is_optional]
    var["Embalagem e outros por box"] = sum(i.amount_cents for i in pack)
    freight = [i for i in subs if i.kind == CostItem.Kind.PER_SHIPMENT and i.plan_id in (None, plan.pk)]
    var["Subsídio de frete"] = sum(i.amount_cents for i in freight)
    if not freight:
        missing.append("frete do box (custo por envio de box)")
    else:
        estimated.add("Subsídio de frete")
    taxes = [i for i in subs if i.kind == CostItem.Kind.PERCENT_REVENUE and not i.is_optional]
    var["Tributação"] = sum(fincalc.apply_rate(price_cents, i.rate_bp) for i in taxes)
    if not taxes:
        missing.append("imposto sobre a receita")
    gateway = next((i for i in items if i.kind == CostItem.Kind.PER_CHARGE and i.payment_method == payment_method
                    and not i.is_optional), None)
    if gateway:
        var["Taxa de pagamento"] = gateway.rule().charge_cents(1, price_cents)
    else:
        var["Taxa de pagamento"] = fincalc.round_cents(price_cents * _fallback_fee())
        estimated.add("Taxa de pagamento")
        missing.append("tarifa do meio de pagamento escolhido")
    notif = [i for i in items if i.kind == CostItem.Kind.PER_CHARGE and not i.payment_method and not i.is_optional
             and i.operation in SUBS_OPS]
    var["Notificações"] = sum(i.rule().charge_cents(1, price_cents) for i in notif)
    invoice = [i for i in items if i.kind == CostItem.Kind.PER_INVOICE and i.operation in SUBS_OPS]
    var["Emissão fiscal"] = sum(i.amount_cents for i in invoice)  # nota além da franquia (custo marginal)
    if anticipation:
        ant = next((i for i in items if i.kind == CostItem.Kind.PER_CHARGE and i.is_optional and i.rate_bp
                    and i.payment_method in ("", payment_method)), None)
        if ant:
            var["Antecipação"] = fincalc.anticipation_cost(price_cents, ant.rate_bp, anticipation_days)
            estimated.add("Antecipação")
        else:
            missing.append("taxa de antecipação")
    allocated = 0
    allocation_note = None
    if include_allocation:
        monthly, notes = _allocated_monthly(items)
        basis = boxes_per_month
        if basis is None:
            from apps.subscriptions.models import Subscription

            basis = Subscription.objects.filter(kind="kit", status="active").count()
        if monthly and basis:
            allocated = fincalc.round_cents(monthly / basis)
            allocation_note = f"{fincalc.round_cents(monthly) / 100:.2f} por mês ÷ {basis} boxes".replace(".", ",")
        elif monthly:
            allocation_note = "sem assinantes ativos: informe quantos boxes por mês para ratear"
        missing.extend(notes)

    b = fincalc.PriceBreakdown(price_cents=price_cents, product_cost_cents=product_cost_cents, variable_costs=var,
                               allocated_fixed_cents=allocated)
    out = b.as_dict()
    out["estimated"] = sorted(estimated)
    out["missing"] = missing
    out["allocation_note"] = allocation_note
    out["fixed_unit_cents"] = product_cost_cents + sum(
        v for k, v in var.items() if k not in ("Tributação", "Taxa de pagamento", "Antecipação"))
    if gateway:
        out["fixed_unit_cents"] += gateway.amount_cents
    out["rate_bp"] = sum(i.rate_bp for i in taxes) + (gateway.rate_bp if gateway else int(_fallback_fee() * 10000))
    if anticipation and "Antecipação" in var:
        ant_rate = next(i.rate_bp for i in items if i.kind == CostItem.Kind.PER_CHARGE and i.is_optional and i.rate_bp
                        and i.payment_method in ("", payment_method))
        out["rate_bp"] += fincalc.round_cents(ant_rate * anticipation_days / 30)
    return out


def _fallback_fee() -> float:
    from .finance import fee_rate

    return fee_rate()


def suggested_price(breakdown: dict, target_bp: int, level: str = "contribution") -> int | None:
    """Preço que entrega a margem alvo (após variáveis ou após rateio)."""
    fixed = breakdown["fixed_unit_cents"] + (breakdown["allocated_fixed_cents"] if level == "after_allocation" else 0)
    return fincalc.price_for_margin(fixed_costs_cents=fixed, rate_bp=breakdown["rate_bp"], target_margin_bp=target_bp)


# ---------------------------------------------------------------- tela


def modalities(plan, offer, product_cost_cents: int, **kw) -> list[dict]:
    from apps.plans.models import COMMITMENT_LABELS

    mensal = offer.price_for(1) if offer else None
    out = []
    for months in COMMITMENTS:
        price = offer.price_for(months) if offer else None
        if not price:
            continue
        b = plan_breakdown(plan, price_cents=price, product_cost_cents=product_cost_cents, **kw)
        out.append({
            "commitment_months": months, "label": COMMITMENT_LABELS.get(months, f"{months} meses"),
            "billing": "Mensal recorrente (Asaas)", "charges": months, "installments": months, "boxes": months,
            "invoices": months, "notifications": months, "monthly_price_cents": price,
            "contract_total_cents": price * months,
            "discount_vs_monthly": fincalc.ratio(mensal - price, mensal) if mensal else None,
            "financing_cost_cents": 0,
            "contribution_cents": b["contribution_cents"], "contribution_margin": b["contribution_margin"],
            "after_allocation_cents": b["after_allocation_cents"], "after_allocation_margin": b["after_allocation_margin"],
            "contract_contribution_cents": b["contribution_cents"] * months,
        })
    return out


def plan_pricing(plan, params: dict) -> dict:
    """Tudo que a tela de um box precisa, com os parâmetros escolhidos (nada é salvo)."""
    offer = plan.current_offer()
    commitment = int(params.get("commitment_months") or 1)
    costs = composition_costs(plan)
    basis = params.get("cost_basis") or ("real" if costs["real"] else "composition")
    simulated = params.get("simulated_items")
    if simulated:
        product_cost = simulated_composition_cost(simulated)
        basis = "simulated"
    elif basis == "real" and costs["real"]:
        product_cost = costs["real"]["avg_cents"]
    elif basis in ("min", "max") and costs["composition"]:
        product_cost = costs["composition"][f"{basis}_cents"]
    elif costs["composition"] and costs["composition"]["avg_cents"]:
        product_cost = costs["composition"]["avg_cents"]
        basis = "composition"
    else:
        product_cost = plan.max_cost_cents or 0
        basis = "budget"
    kw = {"payment_method": params.get("payment_method") or "CREDIT_CARD",
          "anticipation": bool(params.get("anticipation")),
          "include_allocation": params.get("include_allocation", True) not in (False, "false", "0", 0),
          "boxes_per_month": int(params["boxes_per_month"]) if params.get("boxes_per_month") else None}
    kw["items"] = _items()
    target = int(params.get("target_margin_bp") or target_margin_bp())
    level = params.get("target_level") or "contribution"
    current_price = offer.price_for(commitment) if offer else None
    price = int(params.get("price_cents") or current_price or 0)
    breakdown = plan_breakdown(plan, price_cents=price, product_cost_cents=product_cost, **kw) if price else None
    probe = breakdown or plan_breakdown(plan, price_cents=10000, product_cost_cents=product_cost, **kw)
    suggestion = suggested_price(probe, target, level)

    alerts = []
    if breakdown:
        if breakdown["contribution_cents"] < 0:
            alerts.append({"level": "danger", "text": "O preço não cobre os custos variáveis do box."})
        margin = breakdown["contribution_margin"] if level == "contribution" else breakdown["after_allocation_margin"]
        if margin is not None and margin * 10000 < target:
            alerts.append({"level": "warn", "text": f"Margem abaixo da meta de {target / 100:.0f}%.".replace(".", ",")})
    if plan.max_cost_cents and product_cost > plan.max_cost_cents:
        alerts.append({"level": "warn", "text": "A composição passa do teto de custo do box."})
    if costs["composition"] and costs["composition"]["max_cents"] and plan.max_cost_cents and \
            costs["composition"]["max_cents"] > plan.max_cost_cents and basis != "simulated":
        alerts.append({"level": "info", "text": "A composição mais cara possível passa do teto de custo."})
    mods = modalities(plan, offer, product_cost, **kw) if offer else []
    for m in mods:
        if m["contribution_margin"] is not None and m["contribution_margin"] * 10000 < target:
            alerts.append({"level": "warn", "text": f"O desconto do {m['label']} deixa a margem em "
                                                     f"{m['contribution_margin'] * 100:.1f}%, abaixo da meta.".replace(".", ",", 1)})
    from .box_value import box_value

    store_value = box_value(plan, price_cents=price or None, commitment_months=commitment)
    store_value.pop("skus", None)
    # Valor do box na loja: só informação desde 21/12/2026 (sem meta nem alerta de preço).
    if store_value["lines_without_price"]:
        alerts.append({"level": "info", "text": "Valor na loja incompleto: sem produto com preço na loja em "
                                                 + ", ".join(store_value["lines_without_price"]) + "."})
    from . import box_advantage

    advantage = box_advantage.analyze(plan, price_cents=price if params.get("price_cents") else None,
                                      commitment_months=commitment, simulated_items=simulated or None,
                                      breakdown_kw=kw)
    advantage["history"] = box_advantage.history(plan)
    from . import box_price_rule

    price_rule = box_price_rule.plan_rule(plan, breakdown_kw=kw)
    for m in probe["missing"]:
        alerts.append({"level": "info", "text": f"Custo relevante não cadastrado: {m}."})
    if basis in ("composition", "budget", "min", "max"):
        alerts.append({"level": "info", "text": "Custo dos produtos estimado (sem kits reais montados ainda)."})
    return {
        "plan": {"id": plan.pk, "code": plan.code, "name": plan.name, "tagline": plan.tagline,
                 "max_cost_cents": plan.max_cost_cents},
        "offer": ({"id": offer.pk, "version": offer.version,
                   "prices": {str(m): offer.price_for(m) for m in COMMITMENTS if offer.price_for(m)}} if offer else None),
        "params": {"commitment_months": commitment, "price_cents": price, "current_price_cents": current_price,
                   "cost_basis": basis, "target_margin_bp": target, "target_level": level, **{
                       k: v for k, v in kw.items() if k != "items"}},
        "costs": costs, "product_cost_cents": product_cost,
        "breakdown": breakdown, "suggested_price_cents": suggestion, "modalities": mods, "alerts": alerts,
        "store_value": store_value,
        "advantage": advantage,
        "price_rule": price_rule,
    }



def overview() -> list[dict]:
    from apps.plans.models import Plan

    from . import box_advantage

    out = []
    for plan in Plan.objects.filter(is_active=True).order_by("sort"):
        data = plan_pricing(plan, {"commitment_months": 1})
        b = data["breakdown"]
        head = box_advantage.headline(data["advantage"])
        out.append({"id": plan.pk, "code": plan.code, "name": plan.name, "tagline": plan.tagline,
                    "price_cents": data["params"]["price_cents"], "product_cost_cents": data["product_cost_cents"],
                    "cost_basis": data["params"]["cost_basis"],
                    "contribution_margin": b["contribution_margin"] if b else None,
                    "after_allocation_margin": b["after_allocation_margin"] if b else None,
                    "store_value_pct": data["store_value"]["value_pct"],
                    "avulso_total_cents": data["store_value"]["avulso_total_cents"],
                    "store_total_cents": data["store_value"]["store_total_cents"],
                    "alerts": len([a for a in data["alerts"] if a["level"] in ("danger", "warn")]),
                    "advantage": head,
                    "below_margin_target": bool(b and b["contribution_margin"] is not None
                                                and b["contribution_margin"] * 10000 < data["params"]["target_margin_bp"])})
    return out
