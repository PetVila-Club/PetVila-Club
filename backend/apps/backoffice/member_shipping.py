"""Margem do assinante na loja avulsa com frete grátis (Felipe, 21/12/2026).

A margem do preço de membro não contava o frete que a PetVila paga quando uma regra de Configurações › Frete dá frete
grátis ao assinante. Aqui sai essa conta, por unidade, para Financeiro › Preço dos produtos. Só calcula.

O frete é do pedido e a margem é do produto, então o frete é dividido pelos produtos do pedido, em dois cenários:
- pedido médio: pela média de produtos por pedido (a mesma que já divide os outros custos por pedido);
- menor pedido: o menor que ganha o frete grátis. Sem valor mínimo na regra, é o produto sozinho no pedido.
Se a regra pede um valor mínimo de pedido, o produto nunca carrega mais que a parte dele nesse valor mínimo.

Quanto custa o frete: média cotada dos pedidos pagos dos últimos 90 dias que cabem no limite "frete cotado até" da
regra (mínimo de 5 pedidos); sem amostra, o frete de reserva, cortado pelo limite.

Quais regras: as ativas que valem para o assinante. Sem nenhuma ativa, a conta usa a regra de membros cadastrada e
desligada, com aviso, para dar para ver a margem antes de ligar. A tela também deixa escolher uma regra.
"""

from __future__ import annotations

from datetime import timedelta

from django.db.models import Avg, Count
from django.utils import timezone

from apps.core.services import get_setting

from . import fincalc


def _estimate(max_quote_cents: int | None) -> dict:
    """Frete médio de um pedido que cabe no limite da regra, e de onde saiu o número."""
    from apps.orders.models import Order

    from .club_advantage import MIN_ORDERS_FOR_AVERAGE, ORDERS_WINDOW_DAYS

    qs = Order.objects.filter(paid_at__gte=timezone.now() - timedelta(days=ORDERS_WINDOW_DAYS), shipping_quoted_cents__gt=0)
    if max_quote_cents is not None:
        qs = qs.filter(shipping_quoted_cents__lte=max_quote_cents)
    agg = qs.aggregate(avg=Avg("shipping_quoted_cents"), n=Count("id"))
    if agg["n"] >= MIN_ORDERS_FOR_AVERAGE:
        return {"cents": fincalc.round_cents(agg["avg"]), "source": "orders", "orders": agg["n"]}
    reserve = int(get_setting("shipping_reserve_price_cents") or 0)
    if max_quote_cents is not None and max_quote_cents < reserve:
        return {"cents": max_quote_cents, "source": "limit", "orders": agg["n"]}
    return {"cents": reserve, "source": "reserve", "orders": agg["n"]}


def _registered_freight(items) -> int:
    """Frete por pedido já lançado em Custos: já está nos custos por pedido, não pode ser somado de novo."""
    from .models import CostItem

    return sum(i.amount_cents for i in items
               if i.kind == CostItem.Kind.PER_ORDER and i.category == CostItem.Category.LOGISTICS)


def _pick_rules(rule_id: int | None) -> tuple[list, list]:
    """(regras da conta, todas as cadastradas)."""
    from apps.orders.free_shipping import active_rules
    from apps.orders.models import FreeShippingRule

    registered = list(FreeShippingRule.objects.all())
    if rule_id:
        chosen = [r for r in registered if r.pk == rule_id]
        if chosen:
            return chosen, registered
    live = active_rules()
    if live:
        return live, registered
    # nada ligado: mostra a margem com a regra que o assinante teria
    members = [r for r in registered if r.audience == FreeShippingRule.Audience.MEMBERS]
    return members[:1], registered


def context(items, shipping_cents: int | None = None, rule_id: int | None = None) -> dict:
    """Regras de frete grátis da conta do assinante e o frete que cada uma custa. `shipping_cents` simula outro frete."""
    from apps.orders.models import FreeShippingRule

    today = timezone.localdate()

    def is_live(r) -> bool:
        return r.is_active and r.in_period(today)

    picked, registered = _pick_rules(rule_id)
    rules = []
    for r in picked:
        est = _estimate(r.max_quote_cents)
        rules.append({"id": r.pk, "name": r.name, "describe": r.describe(), "live": is_live(r),
                      "members_only": r.audience == FreeShippingRule.Audience.MEMBERS,
                      "min_merchandise_cents": r.min_merchandise_cents or 0, "max_quote_cents": r.max_quote_cents,
                      "shipping_cents": est["cents"] if shipping_cents is None else shipping_cents,
                      "source": est["source"] if shipping_cents is None else "simulated", "orders": est["orders"]})
    if not rules and shipping_cents is not None:  # sem regra cadastrada ainda dá para simular quanto custaria
        rules.append({"id": None, "name": "", "describe": "", "live": False, "members_only": True, "min_merchandise_cents": 0,
                      "max_quote_cents": None, "shipping_cents": shipping_cents, "source": "simulated", "orders": 0})
    return {"live": any(r["live"] for r in rules), "rules": rules, "registered_cents": _registered_freight(items),
            "options": [{"id": r.pk, "name": r.name, "live": is_live(r)} for r in registered]}


def _scenario(*, price_cents: int, cost_cents: int, rule: dict, registered_cents: int, items, payment_method: str,
              units: float, smallest: bool) -> dict:
    from .product_pricing import unit_breakdown

    qualifying = max(1.0, rule["min_merchandise_cents"] / price_cents)  # unidades até o pedido ganhar frete grátis
    order_units = min(units, qualifying) if smallest else units
    freight_units = qualifying if smallest else max(units, qualifying)
    b = unit_breakdown(price_cents=price_cents, cost_cents=cost_cents, items=items, payment_method=payment_method,
                       per_order_units=order_units)
    freight = fincalc.round_cents(max(0, rule["shipping_cents"] - registered_cents) / freight_units)
    cents = b["contribution_cents"] - freight
    return {"shipping_cents": freight, "contribution_cents": cents, "contribution": fincalc.ratio(cents, price_cents),
            "order_units": round(freight_units, 2), "fixed_unit_cents": b["fixed_unit_cents"], "rate_bp": b["rate_bp"]}


def _min_price(rule: dict, avg: dict, registered_cents: int, units: float, min_bp: int) -> int | None:
    """Menor preço para o assinante que ainda deixa a margem mínima no pedido médio, já com o frete grátis."""
    freight = max(0, rule["shipping_cents"] - registered_cents)
    options = [fincalc.price_for_margin(fixed_costs_cents=avg["fixed_unit_cents"] + fincalc.round_cents(freight / units),
                                        rate_bp=avg["rate_bp"], target_margin_bp=min_bp)]
    if rule["min_merchandise_cents"]:  # abaixo do pedido mínimo, o frete pesa como um percentual do preço
        extra = fincalc.round_cents(freight * 10000 / rule["min_merchandise_cents"])
        options.append(fincalc.price_for_margin(fixed_costs_cents=avg["fixed_unit_cents"], rate_bp=avg["rate_bp"] + extra,
                                                target_margin_bp=min_bp))
    return min((o for o in options if o is not None), default=None)


def margin(*, price_cents: int | None, cost_cents: int | None, ctx: dict, items, units: float, min_bp: int,
           payment_method: str = "CREDIT_CARD") -> dict | None:
    """Margem de uma unidade comprada por um assinante com frete grátis. None sem regra, sem preço ou sem custo.

    Com mais de uma regra valendo, usa a que mais pesa no produto.
    """
    if not ctx["rules"] or not price_cents or not cost_cents:
        return None
    units = max(units or 1.0, 1.0)
    results = []
    for rule in ctx["rules"]:
        kw = {"price_cents": price_cents, "cost_cents": cost_cents, "rule": rule, "items": items, "units": units,
              "registered_cents": ctx["registered_cents"], "payment_method": payment_method}
        avg, smallest = _scenario(**kw, smallest=False), _scenario(**kw, smallest=True)
        results.append((avg["contribution_cents"], smallest["contribution_cents"], rule, avg, smallest))
    _, _, rule, avg, smallest = min(results, key=lambda r: r[:2])
    keys = ("shipping_cents", "contribution_cents", "contribution", "order_units")
    return {"price_cents": price_cents, "rule": rule["name"], "order_shipping_cents": rule["shipping_cents"],
            "average": {k: avg[k] for k in keys}, "smallest": {k: smallest[k] for k in keys},
            "min_price_cents": _min_price(rule, avg, ctx["registered_cents"], units, min_bp)}
