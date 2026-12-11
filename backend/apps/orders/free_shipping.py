"""Frete grátis da loja avulsa: aplica as regras cadastradas no /admin › Configurações › Frete.

A PetVila absorve o valor cotado. O pedido guarda a cotação cheia e o nome da regra para o resultado do mês.
"""

from __future__ import annotations

from django.utils import timezone

from .models import FreeShippingRule


def active_rules() -> list[FreeShippingRule]:
    today = timezone.localdate()
    return [r for r in FreeShippingRule.objects.filter(is_active=True) if r.in_period(today)]


def matching_rule(rules, *, quote_cents: int, cheapest: bool, merchandise_cents: int, cep: str,
                  member: bool) -> FreeShippingRule | None:
    today = timezone.localdate()
    return next((r for r in rules if r.matches(quote_cents=quote_cents, cheapest=cheapest,
                                               merchandise_cents=merchandise_cents, cep=cep, member=member,
                                               today=today)), None)


def apply_to_options(options: list, *, merchandise_cents: int, cep: str, member: bool) -> None:
    """Marca como grátis as opções do Melhor Envio que alguma regra cobre. options vem da mais barata à mais cara."""
    rules = active_rules()
    if not rules or not options:
        return
    cheapest_price = min(o.full_price_cents for o in options)
    for option in options:
        rule = matching_rule(rules, quote_cents=option.full_price_cents, cheapest=option.full_price_cents == cheapest_price,
                             merchandise_cents=merchandise_cents, cep=cep, member=member)
        if rule:
            option.price_cents = 0
            option.free = True
            option.free_rule = rule.name
