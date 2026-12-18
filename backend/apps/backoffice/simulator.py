"""Simulador financeiro (Financeiro, etapa 5): projeção mês a mês calculada no servidor.

Antes a conta rodava no navegador (admin/projection.ts). Agora a fórmula mora aqui, junto das outras do domínio,
e a tela só mostra o resultado. Os cenários salvos continuam com as mesmas premissas (ScenarioViewSet).
Nada aqui mexe em preço, custo ou assinatura de verdade.

Valores em centavos; taxas em fração (0,05 = 5%). Os números de assinantes são fracionários dentro da conta
(médias esperadas) e saem arredondados só na exibição.
"""

from __future__ import annotations

from copy import deepcopy

from apps.core.exceptions import DomainError

COMMITMENTS = (1, 3, 6, 12)
MAX_HORIZON = 60


def churn_for(inputs: dict, c: int) -> float:
    custom = (inputs.get("churn_by_commitment") or {}).get(str(c))
    if custom is not None:
        return float(custom)
    base = float(inputs.get("monthly_churn") or 0)
    # Quem tem fidelidade só pode sair na renovação: churn mensal efetivo menor.
    return {1: base, 3: base * 0.6, 6: base * 0.45}.get(c, base * 0.3)


def _price(plan: dict, c: int) -> float:
    prices = plan.get("prices") or {}
    v = prices.get(str(c))
    if v in (None, ""):
        v = prices.get("1")
    return float(v or 0)


def _num(inputs: dict, key: str, default: float = 0.0) -> float:
    try:
        return float(inputs.get(key) if inputs.get(key) not in (None, "") else default)
    except (TypeError, ValueError) as exc:
        raise DomainError(f"Premissa inválida: {key}.") from exc


# ---------------------------------------------------------------- loja avulsa

# Premissas da loja (inputs["store"]). Quem compra na loja além do box cresce junto com a base de assinantes;
# clientes sem assinatura crescem com o "crescimento dos novos ao mês".
STORE_KEYS = {
    "member_buyer_rate": "% dos assinantes que compram na loja no mês",
    "member_orders_per_buyer": "pedidos por mês de cada assinante que compra",
    "member_ticket_cents": "ticket médio do assinante na loja",
    "food_rate": "% dos assinantes com ração todo mês",
    "food_ticket_cents": "valor mensal da ração recorrente",
    "food_margin": "margem bruta da ração",
    "guest_orders": "pedidos por mês de quem não é assinante",
    "guest_ticket_cents": "ticket médio de quem não é assinante",
    "margin": "margem bruta da loja a preço cheio",
    "member_discount": "desconto médio do preço de membro",
    "cost_per_order_cents": "custo por pedido (frete pago pela loja + embalagem)",
}
LEGACY_TICKET = 10_000


def store_inputs(inputs: dict) -> dict:
    """Premissas da loja. Cenários salvos antes do detalhamento só tinham "venda da loja por mês" e "margem":
    viram pedidos de quem não é assinante com ticket de R$ 100, o que dá exatamente a mesma conta de antes."""
    raw = inputs.get("store")
    if isinstance(raw, dict):
        return {k: _num(raw, k) for k in STORE_KEYS}
    out = {k: 0.0 for k in STORE_KEYS}
    out.update(guest_orders=_num(inputs, "store_revenue_cents") / LEGACY_TICKET, guest_ticket_cents=LEGACY_TICKET,
               margin=_num(inputs, "store_margin"), food_margin=_num(inputs, "store_margin"))
    return out


def member_margin(store: dict) -> float:
    """Margem bruta da venda a preço de membro: o custo é o mesmo, o preço é menor."""
    discount = min(store["member_discount"], 0.99)
    return 1 - (1 - store["margin"]) / (1 - discount)


def validate(inputs: dict) -> dict:
    if not isinstance(inputs, dict) or not isinstance(inputs.get("plans"), list):
        raise DomainError("Premissas inválidas.")
    h = int(_num(inputs, "horizon_months", 12))
    if not 1 <= h <= MAX_HORIZON:
        raise DomainError(f"O horizonte vai de 1 a {MAX_HORIZON} meses.")
    for key in ("monthly_churn", "growth_rate", "fee_rate", "tax_rate"):
        if not -1 < _num(inputs, key) < 1:
            raise DomainError(f"Premissa fora do intervalo: {key}.")
    if not 0 <= _num(inputs, "store_margin") <= 1:
        raise DomainError("A margem da loja vai de 0% a 100%.")
    if inputs.get("store") is not None and not isinstance(inputs.get("store"), dict):
        raise DomainError("Premissas da loja inválidas.")
    st = store_inputs(inputs)
    for key in ("member_buyer_rate", "food_rate"):
        if not 0 <= st[key] <= 1:
            raise DomainError(f"Premissa da loja fora do intervalo (0% a 100%): {STORE_KEYS[key]}.")
    for key in ("margin", "food_margin"):
        if not -1 < st[key] <= 1:
            raise DomainError(f"Premissa da loja fora do intervalo: {STORE_KEYS[key]}.")
    if not 0 <= st["member_discount"] < 1:
        raise DomainError("O desconto médio de membro vai de 0% a 99%.")
    for key in ("member_orders_per_buyer", "member_ticket_cents", "food_ticket_cents", "guest_orders",
                "guest_ticket_cents", "cost_per_order_cents"):
        if st[key] < 0:
            raise DomainError(f"Premissa da loja não pode ser negativa: {STORE_KEYS[key]}.")
    return inputs


def run(inputs: dict) -> dict:
    """Projeção mês a mês com o mesmo modelo da calculadora (agora no servidor)."""
    validate(inputs)
    mix_raw = {c: float((inputs.get("commitment_mix") or {}).get(str(c)) or 0) for c in COMMITMENTS}
    mix_total = sum(mix_raw.values()) or 1
    mix = {c: mix_raw[c] / mix_total for c in COMMITMENTS}
    plans = inputs["plans"]
    state = {p["code"]: {c: float(p.get("current_subscribers") or 0) * mix[c] for c in COMMITMENTS} for p in plans}
    horizon = int(_num(inputs, "horizon_months", 12))
    growth_rate = _num(inputs, "growth_rate")
    fee_rate, tax_rate = _num(inputs, "fee_rate"), _num(inputs, "tax_rate")
    per_box = _num(inputs, "per_box_cost_cents")
    fixed, marketing, cac = _num(inputs, "fixed_costs_cents"), _num(inputs, "marketing_cents"), _num(inputs, "cac_cents")
    st = store_inputs(inputs)
    m_margin = member_margin(st)
    cumulative = _num(inputs, "initial_cash_cents")
    churn = {c: churn_for(inputs, c) for c in COMMITMENTS}

    months = []
    for t in range(1, horizon + 1):
        growth = (1 + growth_rate) ** (t - 1)
        club = product_cost = new_subs = churned = total_subs = 0.0
        subscribers = {}
        for p in plans:
            cur = state[p["code"]]
            adds = float(p.get("new_per_month") or 0) * growth
            new_subs += adds
            plan_total = 0.0
            for c in COMMITMENTS:
                leaving = cur[c] * churn[c]
                churned += leaving
                cur[c] = cur[c] - leaving + adds * mix[c]
                plan_total += cur[c]
                club += cur[c] * _price(p, c)
            product_cost += plan_total * float(p.get("product_cost_cents") or 0)
            subscribers[p["code"]] = plan_total
            total_subs += plan_total
        # Loja avulsa: assinantes (preço de membro), ração recorrente e clientes sem assinatura.
        member_orders = total_subs * st["member_buyer_rate"] * st["member_orders_per_buyer"]
        member_rev = member_orders * st["member_ticket_cents"]
        food_subs = total_subs * st["food_rate"]
        food_rev = food_subs * st["food_ticket_cents"]
        guest_orders = st["guest_orders"] * growth
        guest_rev = guest_orders * st["guest_ticket_cents"]
        store_rev = member_rev + food_rev + guest_rev
        store_orders = member_orders + food_subs + guest_orders
        store_cost = (member_rev * (1 - m_margin) + food_rev * (1 - st["food_margin"])
                      + guest_rev * (1 - st["margin"]))
        store_order_cost = store_orders * st["cost_per_order_cents"]
        revenue = club + store_rev
        per_box_cost = total_subs * per_box
        fees, taxes = revenue * fee_rate, revenue * tax_rate
        contribution = revenue - product_cost - per_box_cost - store_cost - store_order_cost - fees - taxes
        store_contribution = store_rev * (1 - fee_rate - tax_rate) - store_cost - store_order_cost
        acquisition = new_subs * cac
        result = contribution - fixed - marketing - acquisition
        cumulative += result
        months.append({
            "month": t, "subscribers": subscribers, "totalSubscribers": total_subs, "newSubscribers": new_subs,
            "churned": churned, "clubRevenue": club, "storeRevenue": store_rev, "revenue": revenue,
            "storeMemberRevenue": member_rev, "storeFoodRevenue": food_rev, "storeGuestRevenue": guest_rev,
            "storeOrders": store_orders, "storeOrderCost": store_order_cost, "storeContribution": store_contribution,
            "productCost": product_cost, "perBoxCost": per_box_cost, "storeCost": store_cost, "fees": fees,
            "taxes": taxes, "contribution": contribution, "fixed": fixed, "marketing": marketing,
            "acquisition": acquisition, "result": result, "cumulative": cumulative,
        })

    last = months[-1] if months else None
    boxes = last["totalSubscribers"] if last else 0
    avg_ticket = last["clubRevenue"] / boxes if boxes else 0
    avg_cost = (last["productCost"] + last["perBoxCost"]) / boxes if boxes else 0
    contribution_per_box = avg_ticket * (1 - fee_rate - tax_rate) - avg_cost
    blended = sum(mix[c] * churn[c] for c in COMMITMENTS)
    ltv = contribution_per_box / blended if blended > 0 else None
    # O que cada assinante deixa a mais na loja (compras avulsas a preço de membro + ração recorrente).
    store_per_sub = ((last["storeMemberRevenue"] + last["storeFoodRevenue"]) / boxes) if boxes else 0
    store_contrib_per_sub = 0.0
    if boxes:
        member_part = last["storeMemberRevenue"] / boxes
        food_part = last["storeFoodRevenue"] / boxes
        orders_per_sub = st["member_buyer_rate"] * st["member_orders_per_buyer"] + st["food_rate"]
        store_contrib_per_sub = (member_part * (1 - fee_rate - tax_rate - (1 - m_margin))
                                 + food_part * (1 - fee_rate - tax_rate - (1 - st["food_margin"]))
                                 - orders_per_sub * st["cost_per_order_cents"])
    contribution_per_sub = contribution_per_box + store_contrib_per_sub
    ltv_store = contribution_per_sub / blended if blended > 0 else None
    total_rev = sum(m["revenue"] for m in months)
    total_store = sum(m["storeRevenue"] for m in months)
    break_even = next((m["month"] for i, m in enumerate(months) if all(x["result"] >= 0 for x in months[i:])), None)
    return {
        "months": [_round_month(m) for m in months],
        "endSubscribers": boxes, "endMrr": round(last["clubRevenue"]) if last else 0,
        "totalRevenue": round(sum(m["revenue"] for m in months)), "totalResult": round(sum(m["result"] for m in months)),
        "breakEvenMonth": break_even, "cashNeed": round(min([0.0] + [m["cumulative"] for m in months])),
        "contributionPerBox": round(contribution_per_box), "avgTicket": round(avg_ticket),
        "ltv": round(ltv) if ltv is not None else None,
        "ltvCac": (ltv / cac) if ltv is not None and cac > 0 else None,
        "paybackMonths": (cac / contribution_per_box) if cac > 0 and contribution_per_box > 0 else None,
        "blendedChurn": blended,
        "endStoreRevenue": round(last["storeRevenue"]) if last else 0,
        "totalStoreRevenue": round(total_store),
        "storeShare": (total_store / total_rev) if total_rev else 0,
        "totalStoreContribution": round(sum(m["storeContribution"] for m in months)),
        "storeRevenuePerSubscriber": round(store_per_sub),
        "storeContributionPerSubscriber": round(store_contrib_per_sub),
        "contributionPerSubscriber": round(contribution_per_sub),
        "ltvWithStore": round(ltv_store) if ltv_store is not None else None,
        "ltvCacWithStore": (ltv_store / cac) if ltv_store is not None and cac > 0 else None,
        "memberStoreMargin": m_margin,
    }


def _round_month(m: dict) -> dict:
    out = {}
    for k, v in m.items():
        if k in ("month", "subscribers", "totalSubscribers", "newSubscribers", "churned", "storeOrders"):
            out[k] = {code: round(x, 3) for code, x in v.items()} if k == "subscribers" else (round(v, 3) if k != "month" else v)
        else:
            out[k] = round(v)
    return out


# ---------------------------------------------------------------- sensibilidade e comparação

SENSITIVITY = (
    ("price", "Preço dos boxes"),
    ("churn", "Churn"),
    ("product_cost", "Custo dos produtos"),
    ("new_subscribers", "Novos assinantes por mês"),
    ("fixed_costs", "Custos fixos"),
    ("cac", "CAC"),
    ("store_buyers", "Assinantes que compram na loja"),
    ("store_ticket", "Ticket médio da loja"),
    ("store_guests", "Pedidos de quem não é assinante"),
)


def _vary(inputs: dict, key: str, factor: float) -> dict:
    x = deepcopy(inputs)
    if key == "price":
        for p in x["plans"]:
            p["prices"] = {k: (float(v) * factor if v not in (None, "") else v) for k, v in (p.get("prices") or {}).items()}
    elif key == "churn":
        x["monthly_churn"] = _num(x, "monthly_churn") * factor
        if x.get("churn_by_commitment"):
            x["churn_by_commitment"] = {k: float(v) * factor for k, v in x["churn_by_commitment"].items() if v is not None}
    elif key == "product_cost":
        for p in x["plans"]:
            p["product_cost_cents"] = float(p.get("product_cost_cents") or 0) * factor
    elif key == "new_subscribers":
        for p in x["plans"]:
            p["new_per_month"] = float(p.get("new_per_month") or 0) * factor
    elif key == "fixed_costs":
        x["fixed_costs_cents"] = _num(x, "fixed_costs_cents") * factor
    elif key == "cac":
        x["cac_cents"] = _num(x, "cac_cents") * factor
    elif key.startswith("store_"):
        st = store_inputs(x)
        if key == "store_buyers":
            st["member_buyer_rate"] = min(1.0, st["member_buyer_rate"] * factor)
        elif key == "store_ticket":
            for k in ("member_ticket_cents", "guest_ticket_cents"):
                st[k] *= factor
        elif key == "store_guests":
            st["guest_orders"] *= factor
        x["store"] = st
    return x


def sensitivity(inputs: dict, step: float = 0.10) -> list[dict]:
    """Quanto o resultado acumulado muda com cada premissa 10% para cima e para baixo (uma de cada vez)."""
    base = run(inputs)["totalResult"]
    out = []
    for key, label in SENSITIVITY:
        down = run(_vary(inputs, key, 1 - step))["totalResult"]
        up = run(_vary(inputs, key, 1 + step))["totalResult"]
        out.append({"key": key, "label": label, "down_cents": down - base, "up_cents": up - base,
                    "impact_cents": max(abs(down - base), abs(up - base))})
    return sorted(out, key=lambda r: -r["impact_cents"])


def summary(result: dict) -> dict:
    return {k: v for k, v in result.items() if k != "months"}


def simulate(payload: dict) -> dict:
    """Entrada da API: {inputs, sensitivity?: bool, compare?: [{name, inputs}]}"""
    inputs = payload.get("inputs") or payload
    out = {"result": run(inputs)}
    if payload.get("sensitivity"):
        out["sensitivity"] = sensitivity(inputs)
    compare = payload.get("compare") or []
    if compare:
        out["compare"] = [{"name": str(c.get("name") or "Cenário")[:80], "summary": summary(run(c["inputs"]))}
                          for c in compare[:4] if isinstance(c, dict) and c.get("inputs")]
    return out
