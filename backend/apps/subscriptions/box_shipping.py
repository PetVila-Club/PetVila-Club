"""Frete do box no checkout da assinatura (22/12/2026): o box sai grátis, mas o cliente vê quanto o envio custaria.

O valor riscado é a cotação real do Melhor Envio para o CEP, na opção mais barata (a mesma que a etiqueta usa quando
cumpre o prazo). Na contratação ainda não existe kit, então a caixa é cotada com o peso médio dos itens da composição
vigente. Sem cotação (Melhor Envio desligado, fora do ar ou CEP incompleto) não há valor a riscar: fica só "Grátis".
"""

from __future__ import annotations

from dataclasses import dataclass

from django.core.cache import cache

from .models import Subscription

DEFAULT_ITEMS_WEIGHT_G = 1500  # composição sem produto pesado: o mesmo pacote padrão da checagem de CEP
WEIGHT_CACHE_SECONDS = 600


@dataclass
class _EstimatedItems:
    """Os itens do box como um volume só, no formato que a cotação espera de um SKU."""

    weight_g: int
    display_name: str = "Itens do box"


def estimated_items_weight_g(plan) -> int:
    """Peso médio dos itens pela composição vigente; vaga sem peso cadastrado conta o peso padrão."""
    from apps.logistics.melhorenvio import FALLBACK_WEIGHT_G
    from apps.plans.box_stock import composition_stock

    composition = plan.current_composition()
    if composition is None:
        return DEFAULT_ITEMS_WEIGHT_G
    key = f"box-items-weight:{composition.pk}"
    weight = cache.get(key)
    if weight is None:
        data = composition_stock(composition)
        weight = data["items_weight_g"] or 0
        if weight:
            weight += FALLBACK_WEIGHT_G * len(data["lines_without_weight"])
        weight = weight or DEFAULT_ITEMS_WEIGHT_G
        cache.set(key, weight, WEIGHT_CACHE_SECONDS)
    return weight


def cheapest_option(cep: str | None, plan):
    """Opção mais barata do Melhor Envio para o box neste CEP, ou None sem cotação."""
    from apps.logistics import shipping as me_shipping
    from apps.logistics.melhorenvio import MelhorEnvioError

    digits = "".join(ch for ch in (cep or "") if ch.isdigit())
    if len(digits) != 8 or not me_shipping.enabled():
        return None
    offer = plan.current_offer()
    declared = (offer.price_cents if offer else None) or 0
    try:
        options = me_shipping.quote(digits, [(_EstimatedItems(estimated_items_weight_g(plan)), 1, declared)], box=plan)
    except MelhorEnvioError:
        return None
    return options[0] if options else None


def box_shipping(cep: str | None, plan) -> dict:
    """Frete cotado e prazo da 1ª entrega do box (dias úteis: montagem + transportadora)."""
    from . import delivery_day as dd

    option = cheapest_option(cep, plan)
    transit = option.eta_days if option is not None and option.eta_days else dd.reserve_transit_days()
    return {"quoted_cents": option.full_price_cents if option is not None else None,
            "service": option.label if option is not None else "",
            "eta_days": dd.prep_days(Subscription.Kind.KIT) + transit}


def food_shipping(cep: str | None, sku, quantity: int) -> dict:
    """Frete da ração contratada junto do box: a mesma conta de `contract_food` (preço de assinante, mais barata)."""
    from apps.orders.delivery import quote_delivery
    from apps.orders.pricing import recurring_unit_price

    unit = recurring_unit_price(sku, True)
    delivery = quote_delivery(cep, [(sku, quantity, unit)], merchandise_cents=unit * quantity, member=True,
                              cheapest=True, context="ração todo mês")
    return {"quoted_cents": delivery.quoted_cents, "shipping_cents": delivery.price_cents, "service": delivery.label,
            "eta_days": first_food_eta_days(delivery.eta_days, [sku]), "problem": delivery.problem}


def first_food_eta_days(transit: int | None, skus) -> int | None:
    """Prazo da 1ª entrega da ração em dias úteis: separação + fornecedor (sob demanda) + transportadora."""
    from . import delivery_day as dd

    if transit is None:
        return None
    return dd.prep_days(Subscription.Kind.FOOD) + dd.first_extra_days(skus) + transit
