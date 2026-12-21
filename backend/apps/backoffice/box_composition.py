"""Inteligência financeira da composição do box (PDR complementar, 21/12/2026).

O box é um produto único feito de vários SKUs. Cada assinante pode receber produtos diferentes pelo mesmo preço,
então a conta olha a composição inteira, nunca a margem de cada item:

- **Orçamento**: o do box é o custo máximo interno do plano; cada vaga pode ter o seu. As vagas são referência
  para a curadoria: uma vaga pode passar se outra compensar, e o status sai do total.
- **Visões**: *estimada* (produtos elegíveis da vaga, média simples, com menor e maior possível) e *planejada*
  (média ponderada pela distribuição de unidades informada; vaga sem distribuição usa a média simples e diz isso).
  A *realizada* (kits fechados) fica no módulo de kits.
- **Faixa de preço viável**: piso = custo completo com a meta de margem (o preço sugerido do Financeiro); teto =
  valor na loja (preço público) menos a meta de economia Adequada. Piso acima do teto = alerta para rever a
  composição, os custos ou o preço.
- **Matriz**: rentabilidade (margem após custos variáveis ≥ meta) × vantagem (economia na base pública ≥ faixa
  Adequada) = Ideal, Rever valor entregue, Rever custos ou Crítico. Estar dentro do orçamento nunca basta.

Só calcula: nenhum preço, estoque, curadoria ou contrato muda.
"""

from __future__ import annotations

from . import box_advantage, fincalc

MATRIX = {
    (True, True): {"key": "ideal", "label": "Ideal", "tone": "ok",
                   "text": "Margem e economia do assinante dentro das metas."},
    (True, False): {"key": "review_value", "label": "Rever valor entregue", "tone": "warn",
                    "text": "A margem está boa, mas o assinante economiza menos que a meta: o box entrega pouco valor na loja."},
    (False, True): {"key": "review_costs", "label": "Rever custos", "tone": "warn",
                    "text": "O assinante economiza o bastante, mas a margem fica abaixo da meta: os produtos ou a operação custam caro."},
    (False, False): {"key": "critical", "label": "Crítico", "tone": "danger",
                     "text": "Margem e economia abaixo das metas. Reveja composição, custos ou preço."},
}
UNKNOWN = {"key": "unknown", "label": "Sem dados", "tone": "", "text": "Falta custo ou preço na loja para avaliar."}
METHOD_LABEL = {"weighted": "Média ponderada (distribuição planejada)", "simple": "Média simples (estimativa)"}


def matrix(margin: float | None, economy_pct: float | None, *, target_bp: int, adequate_bp: int) -> dict:
    if margin is None or economy_pct is None:
        return {**UNKNOWN, "profitability_ok": None, "advantage_ok": None}
    prof, adv = margin * 10000 >= target_bp, economy_pct * 10000 >= adequate_bp
    return {**MATRIX[(prof, adv)], "profitability_ok": prof, "advantage_ok": adv}


def reference_modality(plan, commitment_months: int | None = None) -> dict | None:
    """Modalidade de referência: a escolhida ou a de menor compromisso à venda (Mensal, quando à venda)."""
    mods = box_advantage.modality_prices(plan)
    if commitment_months:
        hit = next((m for m in mods if m["commitment_months"] == int(commitment_months)), None)
        if hit:
            return hit
    visible = [m for m in mods if not m.get("hidden")]
    return visible[0] if visible else (mods[0] if mods else None)


def evaluate(plan, *, price_cents: int | None, cost_cents: int | None, store_value_cents: int | None,
             bands: dict | None = None, target_bp: int | None = None, breakdown_kw: dict | None = None) -> dict:
    """Uma composição (custo e valor na loja) a um preço: margens, economia e a matriz."""
    from .plan_pricing import plan_breakdown, target_margin_bp

    bands = bands or box_advantage.bands_for(plan)
    target = target_bp if target_bp is not None else target_margin_bp()
    eco = box_advantage.economy(store_value_cents, price_cents)
    out = {"price_cents": price_cents, "product_cost_cents": cost_cents, "store_value_cents": store_value_cents,
           "saving_cents": eco["saving_cents"], "economy": eco["pct"], "gross_margin_cents": None,
           "gross_margin": None, "variable_costs_cents": None, "after_variable_cents": None,
           "after_variable_margin": None, "operating_cost_cents": None}
    if price_cents and cost_cents is not None:
        b = plan_breakdown(plan, price_cents=price_cents, product_cost_cents=cost_cents, **(breakdown_kw or {}))
        variable = sum(b["variable_costs"].values())
        out.update({"gross_margin_cents": price_cents - cost_cents,
                    "gross_margin": round((price_cents - cost_cents) / price_cents, 4),
                    "variable_costs_cents": variable, "after_variable_cents": b["contribution_cents"],
                    "after_variable_margin": b["contribution_margin"],
                    "operating_cost_cents": cost_cents + variable})
    out["status"] = matrix(out["after_variable_margin"], out["economy"], target_bp=target,
                           adequate_bp=bands["adequate_bp"])
    return out


def price_range(plan, *, cost_cents: int | None, store_value_cents: int | None, bands: dict | None = None,
                target_bp: int | None = None, breakdown_kw: dict | None = None) -> dict:
    """Piso (custo completo + meta de margem) e teto comercial (valor na loja − meta de economia Adequada)."""
    from .plan_pricing import plan_breakdown, suggested_price, target_margin_bp

    bands = bands or box_advantage.bands_for(plan)
    target = target_bp if target_bp is not None else target_margin_bp()
    floor = None
    if cost_cents is not None:
        probe = plan_breakdown(plan, price_cents=10000, product_cost_cents=cost_cents, **(breakdown_kw or {}))
        floor = suggested_price(probe, target, "contribution")
    ceiling = (fincalc.round_cents(store_value_cents * (10000 - bands["adequate_bp"]) / 10000)
               if store_value_cents else None)
    compatible = None if floor is None or ceiling is None else floor <= ceiling
    return {"floor_cents": floor, "ceiling_cents": ceiling, "compatible": compatible,
            "target_margin_bp": target, "adequate_bp": bands["adequate_bp"]}


def suggest_budgets(stock: dict, total_cents: int | None) -> dict[str, int]:
    """Divide o orçamento do box entre as vagas na proporção do custo médio de hoje (só sugestão, nada é salvo).
    Arredonda em R$ 0,50 e acerta a diferença na vaga mais cara, para a soma bater com o orçamento."""
    lines = [ls for ls in stock.get("lines", []) if ls["quantity"]]
    if not total_cents or not lines:
        return {}
    weights = {ls["line_id"]: (ls["cost_cents"] or 0) for ls in lines}
    base = sum(weights.values())
    if not base:
        weights = {k: 1 for k in weights}
        base = len(weights)
    out = {k: int(round(total_cents * w / base / 50)) * 50 for k, w in weights.items()}
    top = max(weights, key=lambda k: weights[k])
    out[top] += total_cents - sum(out.values())
    return {str(k): v for k, v in out.items()}


def _planned_line_values(ls: dict, live: dict, member_on: bool) -> dict | None:
    """Custo e valor (por base) de uma unidade da vaga, ponderados pela distribuição planejada."""
    plan_units = {int(k): v for k, v in (ls.get("planned") or {}).items()}
    total = sum(plan_units.values())
    if not total:
        return None
    out = {"cost": ls.get("planned_unit_cost_cents")}
    for base in ("public", "member", "promo"):
        acc, ok = 0, True
        for sku, units in plan_units.items():
            info = live.get(sku)
            price = box_advantage.product_prices(info, promo_active=info.get("promo_active"),
                                                 member_on=member_on)[base] if info else None
            if not price:
                ok = False
                break
            acc += price * units
        out[base] = fincalc.round_cents(acc / total) if ok else None
    return out


def composition_panel(plan, stock: dict, *, commitment_months: int | None = None,
                      breakdown_kw: dict | None = None) -> dict:
    """Painel financeiro da composição: orçamento (meta × real), visões estimada e planejada, faixa de preço,
    matriz e alertas. `stock` é o retrato de box_stock.composition_stock (gravado ou simulado)."""
    from apps.core.services import get_setting

    from .plan_pricing import target_margin_bp

    bands = box_advantage.bands_for(plan)
    target = target_margin_bp()
    ref = reference_modality(plan, commitment_months)
    price = ref["price_cents"] if ref else None
    values = box_advantage.composition_values(plan, stock=stock)
    ids = [int(k) for ls in stock.get("lines", []) for k in (ls.get("planned") or {})]
    live = box_advantage._sku_rows(ids)
    member_on = bool(get_setting("subscriber_price_enabled"))
    by_label = {row["label"]: row for row in values["lines"]}

    lines, any_planned = [], False
    planned_total = {"cost": 0, "public": 0, "member": 0, "promo": 0}
    planned_missing = {k: [] for k in planned_total}
    for ls in stock.get("lines", []):
        qty = ls["quantity"]
        if not qty:
            continue
        est = by_label.get(ls["label"], {})
        pv = _planned_line_values(ls, live, member_on)
        any_planned = any_planned or pv is not None
        method = "weighted" if pv else "simple"
        unit = {
            "cost": pv["cost"] if pv else (est.get("cost") or {}).get("avg"),
            **{b: (pv[b] if pv else (est.get(b) or {}).get("avg")) for b in ("public", "member", "promo")},
        }
        for k, v in unit.items():
            if v is None:
                planned_missing[k].append(ls["label"])
            else:
                planned_total[k] += v * qty
        estimated_cost = ls["cost_cents"]
        current = unit["cost"] * qty if unit["cost"] is not None else None
        budget = ls.get("budget_cents")
        lines.append({
            "line_id": ls["line_id"], "label": ls["label"], "quantity": qty, "method": method,
            "method_label": METHOD_LABEL[method], "budget_cents": budget,
            "estimated_cost_cents": estimated_cost, "planned_cost_cents": ls.get("planned_cost_cents"),
            "cost_cents": current,
            "cost_range": {k: v * qty for k, v in est["cost"].items()} if est.get("cost") else None,
            "public_cents": unit["public"] * qty if unit["public"] is not None else None,
            "diff_cents": (current - budget) if (budget is not None and current is not None) else None,
            "over_budget": bool(budget is not None and current is not None and current > budget),
            "planned_units": ls.get("planned_units") or 0,
        })

    def view(cost, public, member, promo, method_note):
        return {"cost_cents": cost, "store_value_cents": public, "member_value_cents": member,
                "promo_value_cents": promo, "method": method_note,
                "evaluation": evaluate(plan, price_cents=price, cost_cents=cost, store_value_cents=public,
                                       bands=bands, target_bp=target, breakdown_kw=breakdown_kw),
                "price_range": price_range(plan, cost_cents=cost, store_value_cents=public, bands=bands,
                                           target_bp=target, breakdown_kw=breakdown_kw)}

    def rng(b):
        return values.get(b) or {}

    estimated = view(rng("cost").get("avg"), rng("public").get("avg"), rng("member").get("avg"),
                     rng("promo").get("avg"), METHOD_LABEL["simple"])
    estimated["ranges"] = {b: values.get(b) for b in ("cost", "public", "member", "promo")}
    estimated["worst"] = evaluate(plan, price_cents=price, cost_cents=rng("cost").get("max"),
                                  store_value_cents=rng("public").get("min"), bands=bands, target_bp=target,
                                  breakdown_kw=breakdown_kw)
    planned = None
    if any_planned:
        planned = view(*(planned_total[k] if not planned_missing[k] else None
                         for k in ("cost", "public", "member", "promo")),
                       "Média ponderada nas vagas com distribuição; média simples nas demais")
    current = planned or estimated

    total_budget = plan.max_cost_cents
    cost_now = current["cost_cents"]
    lines_budget = sum(line["budget_cents"] or 0 for line in lines)
    budget = {
        "total_cents": total_budget, "lines_total_cents": lines_budget or None,
        "used_cents": cost_now,
        "used_pct": round(cost_now / total_budget, 4) if (total_budget and cost_now is not None) else None,
        "available_cents": (total_budget - cost_now) if (total_budget and cost_now is not None) else None,
        "within": (cost_now <= total_budget) if (total_budget and cost_now is not None) else None,
        "lines_over": [line["label"] for line in lines if line["over_budget"]],
        "lines_without_budget": [line["label"] for line in lines if line["budget_cents"] is None],
        "suggested": suggest_budgets(stock, total_budget),
        "view": "planned" if planned else "estimated",
    }

    alerts = []
    if budget["within"] is False:
        alerts.append({"level": "danger", "text": "A composição passa do orçamento do box. Troque produtos ou reveja "
                                                  "o orçamento."})
    elif budget["lines_over"]:
        alerts.append({"level": "info", "text": "Acima da meta da vaga, compensado pelas outras: "
                                                + ", ".join(budget["lines_over"]) + "."})
    if lines_budget and total_budget and lines_budget > total_budget:
        alerts.append({"level": "warn", "text": "A soma das metas das vagas passa do orçamento do box."})
    pr = current["price_range"]
    if pr["compatible"] is False:
        alerts.append({"level": "danger", "text": "O preço mínimo para a meta de margem passa do preço máximo que "
                                                  "entrega a economia desejada. Reveja a composição, os custos ou o "
                                                  "preço do plano."})
    status = current["evaluation"]["status"]
    if budget["within"] and status["key"] != "ideal":
        alerts.append({"level": "info", "text": "Dentro do orçamento não basta: a composição ainda está em “"
                                                + status["label"] + "”."})
    if values["partial"].get("public"):
        alerts.append({"level": "info", "text": "Valor na loja parcial: há produto exclusivo ou sem preço na loja em "
                                                + ", ".join(values["partial"]["public"]) + "."})
    if not any_planned:
        alerts.append({"level": "info", "text": "Sem distribuição planejada: custo e valor pela média simples dos "
                                                "produtos da vaga (estimativa)."})
    return {
        "plan": {"id": plan.pk, "name": plan.name},
        "modality": ref, "bands": bands, "target_margin_bp": target,
        "budget": budget, "lines": lines, "estimated": estimated, "planned": planned,
        "current_view": "planned" if planned else "estimated", "status": status, "alerts": alerts,
        "exclusive_box_products": values["exclusive_box_products"],
    }
