"""Regra de preço dos boxes (Felipe, 21/12/2026): o preço do box sai dos preços dos itens no site.

    preço do box na modalidade = soma dos preços públicos dos itens do box × (1 − desconto da modalidade)

- **Desconto por modalidade, direto sobre a soma dos itens** (sem acumular): Mensal 0% (pode empatar com o site,
  porque não tem fidelidade), Trimestral 5%, Semestral 10% e Anual 15%. O desconto de cada modalidade é também a
  meta de economia do assinante nela.
- **Trava por caixa**: margem após custos variáveis de pelo menos R$ 10 em cada modalidade. Se a conta não fecha,
  a tela diz quanto de valor na loja a mais (ou de custo a menos) o box precisa.
- **Teto de compra**: custo de cada produto do box até 50% do preço público dele.

Preços terminam em ,90 (o maior que não passa da conta). Tudo editável no /admin (Financeiro › Preço dos boxes ›
Regra de preço), por gestor e financeiro, com auditoria. Nada muda sozinho: preço novo só como oferta em rascunho.
"""

from __future__ import annotations

from apps.core.exceptions import DomainError
from apps.core.services import audit, get_setting

from . import box_advantage, fincalc

KEY = "box_price_rule"
MODALITIES = ("1", "3", "6", "12")
LABELS = {"1": "Mensal", "3": "Trimestral", "6": "Semestral", "12": "Anual"}
DEFAULT = {"discount_bp": {"1": 0, "3": 500, "6": 1000, "12": 1500}, "excellent_extra_bp": 500,
           "min_contribution_cents": 1000, "max_purchase_bp": 5000}


def sold_months(plan) -> list[int]:
    """Modalidades à venda deste box (as desligadas em Boxes e preços › Na loja ficam de fora da conta)."""
    sold = [int(m) for m in MODALITIES if plan.sells_commitment(int(m))]
    return sold or [1]


def default_months(plan, rule: dict | None = None) -> int:
    """A modalidade à venda com mais desconto: a de menor sobra, onde a trava precisa fechar."""
    rule = rule or config()
    return max(sold_months(plan), key=lambda m: (rule["discount_bp"][str(m)], m))


def config() -> dict:
    raw = get_setting(KEY, None) or {}
    out = {"discount_bp": dict(DEFAULT["discount_bp"]), "excellent_extra_bp": DEFAULT["excellent_extra_bp"],
           "min_contribution_cents": DEFAULT["min_contribution_cents"], "max_purchase_bp": DEFAULT["max_purchase_bp"]}
    for m, v in (raw.get("discount_bp") or {}).items():
        if str(m) in out["discount_bp"]:
            try:
                out["discount_bp"][str(m)] = int(v)
            except (TypeError, ValueError):
                pass
    for k in ("excellent_extra_bp", "min_contribution_cents", "max_purchase_bp"):
        try:
            if raw.get(k) is not None:
                out[k] = int(raw[k])
        except (TypeError, ValueError):
            pass
    return out


def discount_for(months: int | str, rule: dict | None = None) -> int:
    """Desconto (e meta de economia) da modalidade. Modalidade fora da regra usa a mais próxima abaixo."""
    rule = rule or config()
    m = int(months or 1)
    keys = [int(k) for k in MODALITIES if int(k) <= m] or [1]
    return rule["discount_bp"][str(max(keys))]


def save(data: dict, user) -> dict:
    from apps.core.models import OperationalSetting
    from apps.core.services import Roles, require_role

    require_role(user, Roles.GESTOR, Roles.FINANCEIRO)
    before = config()
    after = {"discount_bp": dict(before["discount_bp"]), "excellent_extra_bp": before["excellent_extra_bp"],
             "min_contribution_cents": before["min_contribution_cents"], "max_purchase_bp": before["max_purchase_bp"]}
    try:
        for m, v in (data.get("discount_bp") or {}).items():
            if str(m) not in after["discount_bp"]:
                raise DomainError("Modalidade inválida (use 1, 3, 6 ou 12 meses).")
            after["discount_bp"][str(m)] = int(v)
        for k in ("excellent_extra_bp", "min_contribution_cents", "max_purchase_bp"):
            if k in data:
                after[k] = int(data[k])
    except (TypeError, ValueError) as exc:
        raise DomainError("Valores inválidos na regra de preço.") from exc
    steps = [after["discount_bp"][m] for m in MODALITIES]
    if any(not 0 <= s < 9000 for s in steps):
        raise DomainError("Os descontos precisam ficar entre 0% e 90%.")
    if steps != sorted(steps):
        raise DomainError("O desconto não pode diminuir com o prazo (Mensal ≤ 3 ≤ 6 ≤ 12 meses).")
    if not 0 <= after["excellent_extra_bp"] < 5000:
        raise DomainError("A faixa Excelente precisa ficar entre 0 e 50 pontos acima da meta.")
    if after["min_contribution_cents"] < 0:
        raise DomainError("A trava por caixa não pode ser negativa.")
    if not 0 < after["max_purchase_bp"] <= 10000:
        raise DomainError("O teto de compra precisa ficar entre 0,01% e 100% do preço público.")
    obj, _ = OperationalSetting.objects.update_or_create(
        key=KEY, defaults={"value": after, "description": "Regra de preço dos boxes: desconto por modalidade sobre a "
                                                          "loja, trava por caixa e teto de compra."})
    audit(user, "box_price_rule_changed", obj, reason=str(data.get("reason", ""))[:500],
          changes={"de": before, "para": after})
    return after


def price_90(cents: float) -> int:
    """Maior preço terminado em ,90 que não passa do valor (o desconto nunca fica menor que o prometido)."""
    import math

    return int(math.floor((cents - 90) / 100 + 1e-9) * 100 + 90)


def plan_rule(plan, *, rule: dict | None = None, breakdown_kw: dict | None = None, values: dict | None = None) -> dict:
    """A regra aplicada a este box: soma dos itens na loja, preço sugerido por modalidade, o que sobra por caixa e,
    se a trava não fecha, quanto falta de valor na loja (ou sobra de custo)."""
    from .plan_pricing import plan_breakdown

    rule = rule or config()
    offer = plan.current_offer()
    values = values or box_advantage.composition_values(plan)
    cost = (values.get("cost") or {}).get("avg")
    public = (values.get("public") or {}).get("avg")
    out = {"rule": rule, "store_value_cents": public, "product_cost_cents": cost,
           "store_value_range": values.get("public"), "cost_range": values.get("cost"),
           "partial": bool(values["partial"].get("public")), "lines": values["lines"],
           "exclusive_box_products": values["exclusive_box_products"], "modalities": [],
           "mensal_cents": None, "budget_cents": plan.max_cost_cents, "store_value_needed_cents": None,
           "cost_reduction_needed_cents": None, "closes": None, "alerts": []}
    if public is None or cost is None:
        out["alerts"].append({"level": "warn", "text": "Sem itens com preço e custo na composição: a regra precisa "
                                                       "dos produtos do box escolhidos no estoque."})
        return out
    for key in MODALITIES:
        months, disc = int(key), rule["discount_bp"][key]
        suggested = price_90(public * (10000 - disc) / 10000)
        b = plan_breakdown(plan, price_cents=suggested, product_cost_cents=cost, **(breakdown_kw or {}))
        current = offer.price_for(months) if offer else None
        out["modalities"].append({
            "commitment_months": months, "label": LABELS[key], "discount_bp": disc, "suggested_cents": suggested,
            "current_cents": current, "store_discount": round(1 - suggested / public, 4),
            "after_variable_cents": b["contribution_cents"], "after_variable_margin": b["contribution_margin"],
            "below_floor": b["contribution_cents"] < rule["min_contribution_cents"],
            "on_sale": plan.sells_commitment(months)})
    out["mensal_cents"] = out["modalities"][0]["suggested_cents"]
    # O pior caso é a modalidade à venda com mais desconto: é nela que a trava precisa fechar.
    worst = min([m for m in out["modalities"] if m["on_sale"]] or out["modalities"],
                key=lambda m: m["after_variable_cents"])
    out["closes"] = not worst["below_floor"]
    if not out["closes"]:
        # Quanto o box precisa a mais de valor na loja (mesmo custo) para a pior modalidade chegar na trava:
        # cada R$ 1 de valor na loja vira (1 − desconto da modalidade) de preço, menos o % sobre o preço.
        probe = plan_breakdown(plan, price_cents=10000, product_cost_cents=cost, **(breakdown_kw or {}))
        rate = probe["rate_bp"] / 10000
        factor = (1 - worst["discount_bp"] / 10000) * (1 - rate)
        gap = rule["min_contribution_cents"] - worst["after_variable_cents"]
        out["cost_reduction_needed_cents"] = gap
        if factor > 0:
            out["store_value_needed_cents"] = fincalc.round_cents(public + gap / factor)
        out["alerts"].append({"level": "warn", "text": f"Com estes itens a conta não fecha no {worst['label']}: sobra "
                                                       f"{_brl(worst['after_variable_cents'])} por caixa, abaixo da trava de "
                                                       f"{_brl(rule['min_contribution_cents'])}. Escolha itens que valham mais "
                                                       "na loja pelo mesmo custo, ou custem menos."})
    if out["partial"]:
        out["alerts"].append({"level": "info", "text": "Há item sem preço na loja (exclusivo do box): ele não entra "
                                                       "na soma, então o preço sugerido sai menor."})
    if offer and any(m["current_cents"] and m["current_cents"] != m["suggested_cents"] for m in out["modalities"]):
        out["alerts"].append({"level": "info", "text": "Os preços publicados são diferentes dos sugeridos pela regra. "
                                                       "Use “Criar oferta com estes preços” (nada muda até publicar)."})
    return out


def expensive_products(stock: dict, rule: dict | None = None) -> list[dict]:
    """Produtos da composição com custo acima do teto de compra (% do preço público)."""
    rule = rule or config()
    out, seen = [], set()
    for ls in stock.get("lines", []):
        for r in ls["products"]:
            if r["sku_id"] in seen or not r["cost_cents"] or not r["price_cents"]:
                continue
            seen.add(r["sku_id"])
            if r["purpose"] not in ("store", "store_box"):
                continue
            if r["cost_cents"] * 10000 > r["price_cents"] * rule["max_purchase_bp"]:
                out.append({"sku_id": r["sku_id"], "name": r["name"], "line": ls["label"], "cost_cents": r["cost_cents"],
                            "price_cents": r["price_cents"], "ratio": round(r["cost_cents"] / r["price_cents"], 4)})
    return out


def _brl(cents: int) -> str:
    return f"R$ {cents / 100:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
