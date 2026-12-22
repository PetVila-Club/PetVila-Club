"""Inteligência financeira da composição do box (PDR complementar, 21/12/2026).

O box é um produto único feito de vários SKUs. Cada assinante pode receber produtos diferentes pelo mesmo preço,
então a conta olha a composição inteira, nunca a margem de cada item:

- **Orçamento**: o do box é o custo máximo interno do plano; cada vaga pode ter o seu. As vagas são referência
  para a curadoria: uma vaga pode passar se outra compensar, e o status sai do total.
- **Visões**: *estimada* (produtos elegíveis da vaga, média simples, com menor e maior possível) e *planejada*
  (média ponderada pela distribuição de unidades informada; vaga sem distribuição usa a média simples e diz isso).
  A *realizada* (kits fechados) fica no módulo de kits.
- **Preço**: o da Regra de preço (soma dos itens na loja − desconto da modalidade), não o publicado. A conta é
  feita na modalidade escolhida (padrão: Anual, a de maior desconto) e a tabela mostra todas.
- **Faixa de preço viável**: piso = custo completo + trava por caixa; teto = valor na loja menos a meta de
  economia da modalidade (o desconto dela). Piso acima do teto = rever composição, custos ou desconto.
- **Matriz**: rentabilidade (sobra por caixa ≥ trava) × vantagem (economia ≥ meta da modalidade) = Ideal, Rever
  valor entregue, Rever custos ou Crítico. Estar dentro do orçamento nunca basta.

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
FILL_METHOD = "Média das caixas que o estoque monta pelo valor"
METHOD_LABEL = {"weighted": "Média ponderada (distribuição planejada)", "simple": "Média simples (estimativa)"}


def matrix(after_variable_cents: int | None, economy_pct: float | None, *, floor_cents: int, adequate_bp: int) -> dict:
    """Rentabilidade = sobra por caixa (após custos variáveis) ≥ trava; vantagem = economia ≥ meta da modalidade."""
    if after_variable_cents is None or economy_pct is None:
        return {**UNKNOWN, "profitability_ok": None, "advantage_ok": None}
    prof, adv = after_variable_cents >= floor_cents, round(economy_pct * 10000) >= adequate_bp
    return {**MATRIX[(prof, adv)], "profitability_ok": prof, "advantage_ok": adv}


def rule_modality(plan, store_value_cents: int | None, commitment_months: int | None = None) -> dict:
    """Modalidade da conta (padrão: a à venda com mais desconto) com o preço pela regra e o publicado hoje."""
    from . import box_price_rule

    rule = box_price_rule.config()
    months = int(commitment_months or box_price_rule.default_months(plan, rule))
    key = str(months) if str(months) in box_price_rule.MODALITIES else "12"
    disc = rule["discount_bp"][key]
    offer = plan.current_offer()
    published = offer.price_for(int(key)) if offer else None
    price = box_price_rule.price_90(store_value_cents * (10000 - disc) / 10000) if store_value_cents else None
    if rule["fill_by_value"] and published:
        price = published  # composição pelo valor: o preço é dado e os itens o alcançam
    return {"commitment_months": int(key), "label": box_price_rule.LABELS[key], "discount_bp": disc,
            "price_cents": price, "published_cents": published}


def evaluate(plan, *, price_cents: int | None, cost_cents: int | None, store_value_cents: int | None,
             months: int | None = None, breakdown_kw: dict | None = None) -> dict:
    """Uma composição (custo e valor na loja) a um preço: margens, economia e a matriz da modalidade."""
    from . import box_price_rule
    from .plan_pricing import plan_breakdown

    bands = box_advantage.modality_bands(plan, months or 12)
    floor = box_price_rule.config()["min_contribution_cents"]
    eco = box_advantage.economy(store_value_cents, price_cents)
    out = {"price_cents": price_cents, "product_cost_cents": cost_cents, "store_value_cents": store_value_cents,
           "saving_cents": eco["saving_cents"], "economy": eco["pct"], "economy_target_bp": bands["adequate_bp"],
           "floor_cents": floor, "gross_margin_cents": None,
           "gross_margin": None, "variable_costs_cents": None, "after_variable_cents": None,
           "after_variable_margin": None, "operating_cost_cents": None, "allocated_fixed_cents": None,
           "after_allocation_cents": None, "missing_costs": []}
    if price_cents and cost_cents is not None:
        b = plan_breakdown(plan, price_cents=price_cents, product_cost_cents=cost_cents, **(breakdown_kw or {}))
        variable = sum(b["variable_costs"].values())
        out.update({"gross_margin_cents": price_cents - cost_cents,
                    "gross_margin": round((price_cents - cost_cents) / price_cents, 4),
                    "variable_costs_cents": variable, "after_variable_cents": b["contribution_cents"],
                    "after_variable_margin": b["contribution_margin"],
                    "operating_cost_cents": cost_cents + variable,
                    "allocated_fixed_cents": b["allocated_fixed_cents"],
                    "after_allocation_cents": b["after_allocation_cents"], "missing_costs": b["missing"]})
    out["status"] = matrix(out["after_variable_cents"], out["economy"], floor_cents=floor,
                           adequate_bp=bands["adequate_bp"])
    return out


def price_range(plan, *, cost_cents: int | None, store_value_cents: int | None, months: int | None = None,
                breakdown_kw: dict | None = None) -> dict:
    """Piso (custo completo + trava por caixa) e teto comercial (valor na loja − meta de economia da modalidade)."""
    from . import box_price_rule
    from .plan_pricing import plan_breakdown

    bands = box_advantage.modality_bands(plan, months or 12)
    min_contribution = box_price_rule.config()["min_contribution_cents"]
    floor = None
    if cost_cents is not None:
        probe = plan_breakdown(plan, price_cents=10000, product_cost_cents=cost_cents, **(breakdown_kw or {}))
        if probe["rate_bp"] < 10000:
            floor = fincalc.round_cents((probe["fixed_unit_cents"] + min_contribution) * 10000 / (10000 - probe["rate_bp"]))
    ceiling = (fincalc.round_cents(store_value_cents * (10000 - bands["adequate_bp"]) / 10000)
               if store_value_cents else None)
    compatible = None if floor is None or ceiling is None else floor <= ceiling
    return {"floor_cents": floor, "contribution_floor_cents": floor, "ceiling_cents": ceiling, "compatible": compatible,
            "min_contribution_cents": min_contribution, "adequate_bp": bands["adequate_bp"]}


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

    from . import box_price_rule

    months = int(commitment_months or box_price_rule.default_months(plan))
    bands = box_advantage.modality_bands(plan, months)
    values = box_advantage.composition_values(plan, stock=stock)
    ids = [int(k) for ls in stock.get("lines", []) for k in (ls.get("planned") or {})]
    live = box_advantage._sku_rows(ids)
    member_on = bool(get_setting("subscriber_price_enabled"))
    by_label = {row["label"]: row for row in values["lines"]}

    lines, any_planned = [], False
    planned_total = {"cost": 0, "public": 0, "member": 0, "promo": 0}
    planned_missing = {k: [] for k in planned_total}
    for ls in stock.get("lines", []):
        if not ls["quantity"]:
            continue
        qty = 1 if stock.get("fill") else ls["quantity"]  # pelo valor, a linha já traz o total da vaga por caixa
        est = by_label.get(ls["label"], {})
        # Sem quantidade fixa por vaga, a distribuição planejada não se aplica.
        pv = None if stock.get("fill") else _planned_line_values(ls, live, member_on)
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
            "line_id": ls["line_id"], "label": ls["label"], "quantity": ls["quantity"], "method": method,
            "method_label": METHOD_LABEL[method], "budget_cents": budget,
            "estimated_cost_cents": estimated_cost, "planned_cost_cents": ls.get("planned_cost_cents"),
            "cost_cents": current,
            "cost_range": {k: v * qty for k, v in est["cost"].items()} if est.get("cost") else None,
            "public_cents": unit["public"] * qty if unit["public"] is not None else None,
            "diff_cents": (current - budget) if (budget is not None and current is not None) else None,
            "over_budget": bool(budget is not None and current is not None and current > budget),
            "planned_units": ls.get("planned_units") or 0,
        })

    def by_modality(cost, public):
        """Uma linha por modalidade à venda, cada uma no preço pela regra e com a meta dela."""
        rows = []
        for m in box_price_rule.sold_months(plan):
            mod = rule_modality(plan, public, m)
            ev = evaluate(plan, price_cents=mod["price_cents"], cost_cents=cost, store_value_cents=public, months=m,
                          breakdown_kw=breakdown_kw)
            rows.append({**mod, "economy": ev["economy"], "saving_cents": ev["saving_cents"],
                         "economy_target_bp": ev["economy_target_bp"], "after_variable_cents": ev["after_variable_cents"],
                         "after_variable_margin": ev["after_variable_margin"], "status": ev["status"]})
        return rows

    def view(cost, public, member, promo, method_note):
        mod = rule_modality(plan, public, months)
        return {"by_modality": by_modality(cost, public), "cost_cents": cost, "store_value_cents": public, "member_value_cents": member,
                "promo_value_cents": promo, "method": method_note, "modality": mod,
                "evaluation": evaluate(plan, price_cents=mod["price_cents"], cost_cents=cost, store_value_cents=public,
                                       months=months, breakdown_kw=breakdown_kw),
                "price_range": price_range(plan, cost_cents=cost, store_value_cents=public, months=months,
                                           breakdown_kw=breakdown_kw)}

    def rng(b):
        return values.get(b) or {}

    estimated = view(rng("cost").get("avg"), rng("public").get("avg"), rng("member").get("avg"),
                     rng("promo").get("avg"), FILL_METHOD if stock.get("fill") else METHOD_LABEL["simple"])
    estimated["ranges"] = {b: values.get(b) for b in ("cost", "public", "member", "promo")}
    # Pior caso: o preço foi fixado pela composição média, e a caixa sai com os itens mais caros e de menor valor.
    estimated["worst"] = evaluate(plan, price_cents=estimated["modality"]["price_cents"], cost_cents=rng("cost").get("max"),
                                  store_value_cents=rng("public").get("min"), months=months, breakdown_kw=breakdown_kw)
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
        alerts.append({"level": "danger", "text": "O preço mínimo para a trava por caixa passa do preço máximo que "
                                                  "entrega o desconto da modalidade. Reveja a composição, os custos ou "
                                                  "o desconto."})
    status = current["evaluation"]["status"]
    if budget["within"] and status["key"] != "ideal":
        alerts.append({"level": "info", "text": "Dentro do orçamento não basta: a composição ainda está em “"
                                                + status["label"] + "”."})
    if values["partial"].get("public"):
        alerts.append({"level": "info", "text": "Valor na loja parcial: há produto exclusivo ou sem preço na loja em "
                                                + ", ".join(values["partial"]["public"]) + "."})
    rule = box_price_rule.config()
    expensive = box_price_rule.expensive_products(stock, rule)
    if expensive:
        alerts.append({"level": "info", "text": f"Custo acima de {rule['max_purchase_bp'] / 100:.0f}% do preço público "
                                                "(teto de compra da regra): " + ", ".join(e["name"] for e in expensive[:6])
                                                + (f" e mais {len(expensive) - 6}" if len(expensive) > 6 else "") + "."})
    if not any_planned and not stock.get("fill"):
        alerts.append({"level": "info", "text": "Sem distribuição planejada: custo e valor pela média simples dos "
                                                "produtos da vaga (estimativa)."})
    rule_view = box_price_rule.plan_rule(plan, rule=rule, values={
        "cost": {"avg": current["cost_cents"]} if current["cost_cents"] is not None else None,
        "public": {"avg": current["store_value_cents"]} if current["store_value_cents"] is not None else None,
        "partial": values["partial"], "lines": [], "exclusive_box_products": values["exclusive_box_products"]})
    rule_view.pop("lines", None)
    return {
        "plan": {"id": plan.pk, "name": plan.name},
        "rule_price": rule_view,
        "modality": current["modality"], "bands": bands,
        "sold_modalities": [{"commitment_months": m, "label": box_price_rule.LABELS[str(m)]}
                            for m in box_price_rule.sold_months(plan)], "min_contribution_cents": rule["min_contribution_cents"],
        "budget": budget, "lines": lines, "estimated": estimated, "planned": planned,
        "current_view": "planned" if planned else "estimated", "status": status, "alerts": alerts,
        "exclusive_box_products": values["exclusive_box_products"],
        "price_rule": rule, "expensive_products": expensive,
    }


# ---------------------------------------------------------------- composição realizada (kits fechados)


def _month_bounds(month):
    from .finance import month_end
    from .models import month_start

    first = month_start(month)
    return first, month_end(first)


def realized_kits(plan, month, *, items=None, boxes_in_month: int | None = None) -> list[dict]:
    """Cada box deste plano fechado no mês (decisão E4: mês do fechamento), com o custo e o valor na loja congelados
    no fechamento e o preço contratado pelo assinante (valor do ciclo)."""
    from apps.curation.models import CycleKit, KitLine

    from .plan_pricing import _items

    first, last = _month_bounds(month)
    kits = list(CycleKit.objects.filter(status="closed", closed_at__date__gte=first, closed_at__date__lte=last)
                .filter(models_q_plan(plan)).select_related("cycle", "cycle__subscription", "dog").order_by("closed_at"))
    if not kits:
        return []
    items = items if items is not None else _items()
    lines = (KitLine.objects.filter(kit__in=kits, status="active")
             .values("kit_id", "sku_id", "quantity", "unit_cost_cents", "unit_public_cents", "unit_member_cents",
                     "prices_frozen_at"))
    per: dict[int, dict] = {}
    unfrozen = set()
    for r in lines:
        k = per.setdefault(r["kit_id"], {"cost": 0, "public": 0, "member": 0, "partial": False, "rows": []})
        k["cost"] += r["unit_cost_cents"] * r["quantity"]
        k["rows"].append(r)
        if not r["prices_frozen_at"]:
            unfrozen.add(r["sku_id"])
    live = box_advantage._sku_rows(unfrozen)
    for k in per.values():
        k["current_prices"] = False
        for r in k["rows"]:
            if r["prices_frozen_at"]:
                pub, mem = r["unit_public_cents"], r["unit_member_cents"]
            else:
                k["current_prices"] = True
                info = live.get(r["sku_id"])
                p = box_advantage.product_prices(info, promo_active=False) if info else {}
                pub, mem = p.get("public"), p.get("member")
            if pub:
                k["public"] += pub * r["quantity"]
            else:
                k["partial"] = True
            if mem:
                k["member"] += mem * r["quantity"]
    kw = {"items": items, "include_allocation": True, "boxes_per_month": boxes_in_month or len(kits)}
    out = []
    for kit in kits:
        k = per.get(kit.pk, {"cost": 0, "public": 0, "member": 0, "partial": True, "current_prices": False})
        price = kit.cycle.price_cents
        months = getattr(kit.cycle.subscription, "commitment_months", None) or 1
        ev = evaluate(plan, price_cents=price, cost_cents=k["cost"], store_value_cents=k["public"] or None,
                      months=months, breakdown_kw=kw)
        out.append({
            "kit_id": kit.pk, "cycle": kit.cycle.code, "dog": kit.dog.name, "closed_at": kit.closed_at.isoformat(),
            "commitment_months": months,
            "price_cents": price, "product_cost_cents": k["cost"], "store_value_cents": k["public"] or None,
            "member_value_cents": k["member"] or None, "partial": k["partial"], "current_prices": k["current_prices"],
            "over_budget": bool(plan.max_cost_cents and k["cost"] > plan.max_cost_cents),
            "below_commercial_target": ev["status"]["advantage_ok"] is False,
            "evaluation": ev,
        })
    return out


def models_q_plan(plan):
    """Kit do plano: o box do ciclo ou, em ciclos antigos sem box, o da assinatura."""
    from django.db.models import Q

    return Q(cycle__plan=plan) | Q(cycle__plan__isnull=True, cycle__subscription__plan=plan)


def plan_month(plan, month, *, simulate_boxes: int | None = None) -> dict:
    """Rentabilidade consolidada do plano no mês: soma em reais (nunca média de percentuais).

    Sem kits fechados no mês, mostra a simulação com N boxes da composição atual (planejada ou estimada)."""
    from apps.curation.models import CycleKit

    from . import box_price_rule
    from .plan_pricing import _items

    first, last = _month_bounds(month)
    items = _items()
    total_month = CycleKit.objects.filter(status="closed", closed_at__date__gte=first, closed_at__date__lte=last).count()
    kits = realized_kits(plan, first, items=items, boxes_in_month=total_month or None)
    floor = box_price_rule.config()["min_contribution_cents"]
    base = {"plan": {"id": plan.pk, "name": plan.name}, "month": first.isoformat()[:7],
            "min_contribution_cents": floor, "budget_cents": plan.max_cost_cents}
    if not kits:
        comp = plan.current_composition()
        if comp is None:
            return {**base, "kind": "empty", "kits": [], "totals": None}
        from apps.plans.box_stock import composition_stock

        panel = composition_panel(plan, composition_stock(comp))
        view = panel["planned"] or panel["estimated"]
        ev = view["evaluation"]
        n = max(1, int(simulate_boxes or 30))
        totals = _totals([{"price_cents": ev["price_cents"] or 0, "product_cost_cents": view["cost_cents"] or 0,
                           "store_value_cents": view["store_value_cents"], "evaluation": ev,
                           "over_budget": bool(panel["budget"]["within"] is False),
                           "below_commercial_target": ev["status"]["advantage_ok"] is False}] * n, floor)
        return {**base, "kind": "simulation", "boxes": n, "view": panel["current_view"], "method": view["method"],
                "modality": panel["modality"], "kits": [], "totals": totals}
    return {**base, "kind": "realized", "kits": kits, "totals": _totals(kits, floor),
            "current_prices": sum(1 for k in kits if k["current_prices"])}


def _totals(rows: list[dict], floor_cents: int) -> dict:
    n = len(rows)
    revenue = sum(r["price_cents"] for r in rows)
    cost = sum(r["product_cost_cents"] for r in rows)
    variable = sum(r["evaluation"]["variable_costs_cents"] or 0 for r in rows)
    allocated = sum(r["evaluation"]["allocated_fixed_cents"] or 0 for r in rows)
    missing = sorted({m for r in rows for m in r["evaluation"]["missing_costs"]})
    valued = [r for r in rows if r["store_value_cents"]]
    value = sum(r["store_value_cents"] for r in valued)
    value_price = sum(r["price_cents"] for r in valued)
    costs = [r["product_cost_cents"] for r in rows]
    gross = revenue - cost
    after_variable = gross - variable
    economy = round((value - value_price) / value, 4) if value else None
    margin = round(after_variable / revenue, 4) if revenue else None
    target_bp = (round(sum(r["evaluation"].get("economy_target_bp", 0) * r["store_value_cents"] for r in valued) / value)
                 if value else None)
    return {
        "boxes": n, "revenue_cents": revenue, "product_cost_cents": cost,
        "avg_cost_cents": fincalc.round_cents(cost / n) if n else None,
        "min_cost_cents": min(costs) if costs else None, "max_cost_cents": max(costs) if costs else None,
        "variable_costs_cents": variable, "operating_cost_cents": cost + variable,
        "gross_margin_cents": gross, "gross_margin": round(gross / revenue, 4) if revenue else None,
        "after_variable_cents": after_variable, "after_variable_margin": margin,
        # Resultado só quando todos os custos estão lançados no Financeiro.
        "allocated_fixed_cents": allocated if not missing else None,
        "net_cents": (after_variable - allocated) if not missing else None,
        "net_margin": round((after_variable - allocated) / revenue, 4) if (revenue and not missing) else None,
        "missing_costs": missing,
        "store_value_cents": value or None, "saving_cents": (value - value_price) if value else None,
        "avg_economy": economy,
        "over_budget": sum(1 for r in rows if r["over_budget"]),
        "below_commercial_target": sum(1 for r in rows if r["below_commercial_target"]),
        # Meta de economia do conjunto: a de cada box (modalidade), ponderada pelo valor na loja.
        "economy_target_bp": target_bp,
        "status": matrix(fincalc.round_cents(after_variable / n) if n else None, economy, floor_cents=floor_cents,
                         adequate_bp=target_bp if target_bp is not None else 0),
    }
