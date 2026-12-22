"""Valor do box na loja: só informação, sem meta (Felipe, 21/12/2026).

Antes (17 a 21/12/2026) havia uma regra: a soma na loja dos produtos do box tinha que ficar 30% acima do box, e os
produtos que não batiam ganhavam alerta "box abaixo da regra" na Precificação de produtos. Felipe decidiu tirar a
regra: o box tem serviço embutido (curadoria, surpresa, entrega) e quem compra avulso ainda paga frete, então o preço
de cada produto passa a ser guiado só pela margem da categoria. Os settings antigos `box_value_premium_bp` e
`box_value_basis` deixaram de ser lidos.

O que fica é uma conta justa, para consulta na tela Preço dos boxes:
- produtos de cada vaga: os mesmos que o custo do box usa (escolhidos com estoque > em estoque > cadastro);
- valor da vaga: média dos preços desses produtos × quantidade. Exclusivo do box não tem preço na loja e fica fora;
- avulso: preço público (sem promoção) + o frete médio que um pedido da loja paga;
- membro: preço de membro (sem promoção), sem frete. É esta soma que a calculadora de Vantagem do Club usa;
- box: o preço do Mensal, que é o que paga quem assina sem compromisso.
"""

from __future__ import annotations

from apps.core.services import get_setting

COMMITMENT_LABELS = {1: "Mensal", 3: "Trimestral", 6: "Semestral", 12: "Anual"}


def public_price(row: dict) -> int | None:
    """Preço público na loja, sem promoção. None para exclusivo do box ou produto sem preço."""
    from apps.catalog.models import STORE_PURPOSES

    if row.get("purpose") not in STORE_PURPOSES or not row.get("price_cents"):
        return None
    return row["price_cents"]


def store_price(row: dict) -> int | None:
    """Preço que o assinante vê na loja, sem promoção. None para exclusivo do box ou produto sem preço."""
    price = public_price(row)
    if price is None:
        return None
    member = row.get("member_price_cents")
    if member and get_setting("subscriber_price_enabled"):
        return min(member, price)
    return price


def avulso_shipping() -> dict:
    """Frete que um pedido avulso paga: média cotada dos pedidos pagos (90 dias, com amostra mínima) ou o de reserva."""
    from .club_advantage import MIN_ORDERS_FOR_AVERAGE, average_shipping

    orders = average_shipping()
    if orders["avg_cents"] and orders["orders"] >= MIN_ORDERS_FOR_AVERAGE:
        return {"cents": orders["avg_cents"], "source": "orders", "orders": orders["orders"]}
    return {"cents": int(get_setting("shipping_reserve_price_cents") or 0), "source": "reserve",
            "orders": orders["orders"]}


def box_price_basis(plan, *, price_cents: int | None = None, commitment_months: int | None = None) -> dict | None:
    """Preço do box na comparação: o Mensal (ou a menor modalidade oferecida, se não houver Mensal).

    `price_cents` com `commitment_months` simula o preço daquela modalidade (tela de preço do box); só muda a
    comparação se for a modalidade usada.
    """
    offer = plan.current_offer()
    prices: dict[int, int] = {}
    if offer:
        prices = {m: offer.price_for(m) for m in COMMITMENT_LABELS if offer.price_for(m)}
    if price_cents and commitment_months:
        prices[commitment_months] = price_cents
    if not prices:
        return None
    months = min(prices)
    return {"commitment_months": months, "label": COMMITMENT_LABELS.get(months, f"{months} meses"),
            "price_cents": prices[months]}


def _pct(value: int | None, base: int | None) -> float | None:
    return ((value - base) / base) if (value and base) else None


def box_value(plan, *, price_cents: int | None = None, commitment_months: int | None = None,
              overrides: dict[int, int] | None = None, stock=None, shipping: dict | None = None) -> dict:
    """Quanto os produtos do box custariam na loja, avulso e para o membro, ao lado do preço do box.

    `price_cents` + `commitment_months` simula o preço de uma modalidade; `price_cents` sozinho compara com esse preço
    direto. `overrides` troca o preço de SKUs ({sku_id: {"price_cents", "member_price_cents"}}) para simular o preço
    de um produto. `stock` reaproveita um retrato do estoque; `shipping` reaproveita o frete do avulso.
    """
    from apps.plans.box_stock import composition_stock, fill_ranges

    overrides = overrides or {}
    if price_cents and not commitment_months:
        base = {"commitment_months": None, "label": "preço simulado", "price_cents": price_cents}
    else:
        base = box_price_basis(plan, price_cents=price_cents, commitment_months=commitment_months)
    price = base["price_cents"] if base else None
    comp = plan.current_composition()
    data = stock if stock is not None else (composition_stock(comp) if comp else None)
    fill = (data or {}).get("fill")
    lines, member_total, public_total, missing, skus = [], 0, 0, [], {}
    for ls in (data or {}).get("lines", []):
        qty = ls["quantity"]
        if fill:
            break
        basis = set(ls.get("basis_sku_ids") or [])
        priced = []
        for r in ls["products"]:
            if r["sku_id"] not in basis:
                continue
            row = {**r, **overrides.get(r["sku_id"], {})}
            member, public = store_price(row), public_price(row)
            if member and public:
                priced.append((r, member, public))
        unit_member = round(sum(m for _, m, _ in priced) / len(priced)) if priced else None
        unit_public = round(sum(p for _, _, p in priced) / len(priced)) if priced else None
        if qty and unit_member is None:
            missing.append(ls["label"])
        member_total += (unit_member or 0) * qty
        public_total += (unit_public or 0) * qty
        for r, m, p in priced:
            skus[r["sku_id"]] = {"name": r["name"], "store_cents": m, "public_cents": p}
        lines.append({"label": ls["label"], "quantity": qty, "products": len(priced),
                      "unit_store_cents": unit_member, "unit_public_cents": unit_public,
                      "store_cents": unit_member * qty if unit_member is not None else None,
                      "public_cents": unit_public * qty if unit_public is not None else None,
                      "cost_basis": ls["cost_basis"]})
    if fill:
        # Box montado pelo valor: média das caixas que o estoque monta, vaga a vaga (já com todos os itens dela).
        rows = {r["sku_id"]: {**r, **overrides.get(r["sku_id"], {})} for ls in data["lines"] for r in ls["products"]}
        comparable = {k: (store_price(r), public_price(r)) for k, r in rows.items()}
        comparable = {k: v if all(v) else (None, None) for k, v in comparable.items()}
        members, by_member, _ = fill_ranges(fill, lambda k: comparable[k][0])
        publics, by_public, _ = fill_ranges(fill, lambda k: comparable[k][1])
        member_total, public_total = (members or {}).get("avg", 0), (publics or {}).get("avg", 0)
        for ls in (x for x in data["lines"] if x["quantity"]):
            m, p = (by_member.get(ls["line_id"]) or {}).get("avg"), (by_public.get(ls["line_id"]) or {}).get("avg")
            if m is None:
                missing.append(ls["label"])
            lines.append({"label": ls["label"], "quantity": 1, "products": len(ls["basis_sku_ids"]),
                          "unit_store_cents": m, "unit_public_cents": p, "store_cents": m, "public_cents": p,
                          "cost_basis": ls["cost_basis"]})
            for k in ls["basis_sku_ids"]:
                if comparable[k][0]:
                    skus[k] = {"name": rows[k]["name"], "store_cents": comparable[k][0], "public_cents": comparable[k][1]}
        missing += fill["empty_slots"]
    ship = shipping if shipping is not None else avulso_shipping()
    avulso = (public_total + ship["cents"]) if public_total else None
    return {
        "plan": {"id": plan.pk, "code": plan.code, "name": plan.name},
        "box_price_cents": price, "box_price_label": base["label"] if base else None,
        "box_price_months": base["commitment_months"] if base else None,
        "store_total_cents": member_total or None, "member_value_pct": _pct(member_total, price),
        "public_total_cents": public_total or None, "shipping_cents": ship["cents"], "shipping_source": ship["source"],
        "avulso_total_cents": avulso, "value_pct": _pct(avulso, price),
        "lines": lines, "lines_without_price": missing, "skus": skus,
    }


def sku_box_plans(plans=None) -> dict[int, list[str]]:
    """Para cada SKU que entra em algum box ativo: os nomes dos boxes (só informação na Precificação de produtos)."""
    from apps.plans.box_stock import composition_stock
    from apps.plans.models import Plan

    plans = plans if plans is not None else Plan.objects.filter(is_active=True).order_by("sort")
    out: dict[int, list[str]] = {}
    for plan in plans:
        comp = plan.current_composition()
        if not comp:
            continue
        for ls in composition_stock(comp)["lines"]:
            for sku_id in ls.get("basis_sku_ids") or []:
                names = out.setdefault(sku_id, [])
                if plan.name not in names:
                    names.append(plan.name)
    return out


def plans_with_sku(sku_id: int):
    """Boxes ativos cujos produtos de referência incluem o SKU (para a simulação de preço do produto)."""
    from apps.plans.box_stock import composition_stock
    from apps.plans.models import Plan

    out = []
    for plan in Plan.objects.filter(is_active=True).order_by("sort"):
        comp = plan.current_composition()
        if not comp:
            continue
        stock = composition_stock(comp)
        if any(sku_id in (ls.get("basis_sku_ids") or []) for ls in stock["lines"]):
            out.append((plan, stock))
    return out
