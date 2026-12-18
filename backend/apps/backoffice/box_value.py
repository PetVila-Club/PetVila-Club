"""Valor do box na loja (Felipe, 17/12/2026).

Regra: se o assinante procurar na loja os produtos que recebeu no box, a soma dos preços tem que ficar claramente
acima do que ele paga pelo box. "Claramente" é a meta configurável `box_value_premium_bp` (padrão 30%): a soma na
loja precisa ser pelo menos o preço do box + 30%.

Como a conta é feita, sem cadastro paralelo:
- produtos de cada vaga: os mesmos que o custo do box usa (escolhidos com estoque > em estoque > cadastro);
- preço de cada produto: o que o assinante vê na loja, sem promoção (preço de membro, ou o público se não houver);
- valor da vaga: média desses preços × quantidade da vaga. Exclusivo do box não tem preço na loja e fica fora;
- preço do box: escolhido no /admin (setting `box_value_basis`, Felipe, 18/12/2026). Padrão "cheapest": o mais barato
  por mês entre as modalidades à venda na loja, que é o que paga o assinante que mais economiza (se a regra vale nele,
  vale em todas). Também dá para fixar uma modalidade ("1", "3", "6", "12") ou desligar a regra ("off"): desligada, a
  soma na loja continua aparecendo para consulta, mas nada é marcado como abaixo da meta.

Quando a soma não chega na meta, a sugestão é subir todos os produtos do box na mesma proporção, o que mantém a
relação de preço entre eles. Só calcula: nenhum preço muda sozinho (o preço muda pela proposta de preço).
"""

from __future__ import annotations

import math

from apps.core.services import get_setting

DEFAULT_PREMIUM_BP = 3000
DEFAULT_BASIS = "cheapest"
BASIS_CHOICES = ("cheapest", "1", "3", "6", "12", "off")


def premium_bp() -> int:
    try:
        return int(get_setting("box_value_premium_bp", DEFAULT_PREMIUM_BP))
    except (TypeError, ValueError):
        return DEFAULT_PREMIUM_BP


def basis_mode() -> str:
    value = str(get_setting("box_value_basis", DEFAULT_BASIS) or DEFAULT_BASIS)
    return value if value in BASIS_CHOICES else DEFAULT_BASIS


def round_up_10(cents: float) -> int:
    """Arredonda para cima nos 10 centavos (R$ 12,34 → R$ 12,40)."""
    return int(math.ceil(cents / 10.0) * 10)


def store_price(row: dict) -> int | None:
    """Preço que o assinante vê na loja, sem promoção. None para exclusivo do box ou produto sem preço."""
    from apps.catalog.models import STORE_PURPOSES

    if row.get("purpose") not in STORE_PURPOSES or not row.get("price_cents"):
        return None
    member = row.get("member_price_cents")
    if member and get_setting("subscriber_price_enabled"):
        return min(member, row["price_cents"])
    return row["price_cents"]


COMMITMENT_LABELS = {1: "Mensal", 3: "Trimestral", 6: "Semestral", 12: "Anual"}


def box_price_basis(plan, *, price_cents: int | None = None, commitment_months: int | None = None,
                    mode: str | None = None) -> dict | None:
    """Preço do box usado na comparação, conforme a escolha no /admin.

    "cheapest" (ou "off", que só informa): o menor preço por mês entre as modalidades ligadas para a loja (todas as
    da oferta se nenhuma estiver ligada). "1"/"3"/"6"/"12": aquela modalidade. `price_cents` com `commitment_months`
    troca o preço daquela modalidade (simulação na tela de preço do box).
    """
    mode = mode or basis_mode()
    offer = plan.current_offer()
    prices: dict[int, int] = {}
    if offer:
        if mode.isdigit():
            months = int(mode)
            prices = {months: offer.price_for(months)} if offer.price_for(months) else {}
        else:
            table = plan.store_price_table(offer) or offer.price_table() or [
                {"commitment_months": 1, "price_cents": offer.price_cents}]
            prices = {r["commitment_months"]: r["price_cents"] for r in table if r["price_cents"]}
    if price_cents and commitment_months and (not mode.isdigit() or int(mode) == commitment_months):
        prices[commitment_months] = price_cents
    if not prices:
        return None
    months = min(prices, key=lambda m: (prices[m], -m))
    return {"commitment_months": months, "label": COMMITMENT_LABELS.get(months, f"{months} meses"),
            "price_cents": prices[months]}


def box_price(plan) -> int | None:
    basis = box_price_basis(plan)
    return basis["price_cents"] if basis else None


def box_value(plan, *, price_cents: int | None = None, commitment_months: int | None = None,
              overrides: dict[int, int] | None = None, stock=None) -> dict:
    """Soma na loja dos produtos do box comparada ao preço do box.

    O box entra pelo preço escolhido em `box_value_basis` (padrão: a modalidade mais barata à venda na loja).
    `price_cents` + `commitment_months` simula o preço de uma modalidade (a base continua a escolhida);
    `price_cents` sozinho compara com esse preço direto.
    `overrides` troca o preço de loja de SKUs (simulação de preço de um produto); `stock` reaproveita um retrato
    do estoque já calculado.
    """
    from apps.plans.box_stock import composition_stock

    overrides = overrides or {}
    premium = premium_bp()
    mode = basis_mode()
    enabled = mode != "off"
    if price_cents and not commitment_months:
        base = {"commitment_months": None, "label": "preço simulado", "price_cents": price_cents}
    else:
        base = box_price_basis(plan, price_cents=price_cents, commitment_months=commitment_months, mode=mode)
    price = base["price_cents"] if base else None
    comp = plan.current_composition()
    data = stock if stock is not None else (composition_stock(comp) if comp else None)
    lines, total, missing, skus, weights = [], 0, [], {}, {}
    for ls in (data or {}).get("lines", []):
        qty = ls["quantity"]
        basis = set(ls.get("basis_sku_ids") or [])
        priced = []
        for r in ls["products"]:
            if r["sku_id"] not in basis:
                continue
            v = overrides.get(r["sku_id"], store_price(r))
            if v:
                priced.append((r, v))
        unit = round(sum(v for _, v in priced) / len(priced)) if priced else None
        if qty and unit is None:
            missing.append(ls["label"])
        line_total = unit * qty if unit is not None else 0
        total += line_total
        for r, v in priced:
            skus[r["sku_id"]] = {"name": r["name"], "store_cents": v}
            # Quanto a soma do box sobe a cada R$ 1 neste produto: a vaga vale a média × quantidade.
            weights[r["sku_id"]] = weights.get(r["sku_id"], 0) + qty / len(priced)
        lines.append({"label": ls["label"], "quantity": qty, "products": len(priced), "unit_store_cents": unit,
                      "store_cents": line_total if unit is not None else None, "cost_basis": ls["cost_basis"]})
    required = round_up_10(price * (10000 + premium) / 10000) if (price and enabled) else None
    ok = (not enabled) or bool(price and total and total >= required and not missing)
    uplift = (required / total) if (required and total and total < required) else None
    # Folga de 1 centavo por unidade do box: a média de cada vaga é arredondada para centavos.
    gap = (required - total + sum(line["quantity"] or 0 for line in lines)) if uplift else 0
    for sku_id, info in skus.items():
        info["weight"] = weights.get(sku_id, 0)
        # Preço que este produto sozinho precisa para o box chegar na meta, sem mexer nos outros.
        info["solo_store_cents"] = (round_up_10(info["store_cents"] + gap / info["weight"])
                                    if gap and info["weight"] and not missing else None)
    return {
        "plan": {"id": plan.pk, "code": plan.code, "name": plan.name},
        "box_price_cents": price, "box_price_label": base["label"] if base else None,
        "box_price_months": base["commitment_months"] if base else None, "basis_mode": mode,
        "enabled": enabled, "premium_bp": premium,
        "store_total_cents": total or None, "required_cents": required,
        "value_pct": ((total - price) / price) if (price and total) else None,
        "ok": ok, "raise_pct": (uplift - 1) if uplift else None,
        "lines": lines, "lines_without_price": missing, "skus": skus,
    }


def sku_box_rules(plans=None) -> dict[int, dict]:
    """Para cada SKU que entra em algum box: em quais boxes e o preço mínimo de loja para a regra valer.

    O mínimo é o preço de hoje × a alta proporcional que o box precisa (ex.: o Care precisa subir 18%). Produto em
    mais de um box fica com o maior mínimo.
    """
    from apps.plans.models import Plan

    plans = plans if plans is not None else Plan.objects.filter(is_active=True).order_by("sort")
    out: dict[int, dict] = {}
    for plan in plans:
        v = box_value(plan)
        if not v["box_price_cents"]:
            continue
        for sku_id, info in v["skus"].items():
            rule = out.setdefault(sku_id, {"plans": [], "min_store_cents": None, "ok": True, "raise_pct": None,
                                           "premium_bp": v["premium_bp"], "solo_store_cents": None})
            if info.get("solo_store_cents"):
                rule["solo_store_cents"] = max(rule["solo_store_cents"] or 0, info["solo_store_cents"])
            rule["plans"].append({"id": plan.pk, "name": plan.name, "ok": v["ok"], "value_pct": v["value_pct"],
                                  "box_price_cents": v["box_price_cents"], "box_price_label": v["box_price_label"]})
            if v["raise_pct"]:
                need = round_up_10(info["store_cents"] * (1 + v["raise_pct"]))
                rule["min_store_cents"] = max(rule["min_store_cents"] or 0, need)
                rule["raise_pct"] = max(rule["raise_pct"] or 0, v["raise_pct"])
            if not v["ok"]:
                rule["ok"] = False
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
