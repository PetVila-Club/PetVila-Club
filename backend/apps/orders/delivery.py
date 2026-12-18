"""Frete de uma entrega (loja, ração todo mês, checagem de CEP dos boxes): uma regra só.

1. Melhor Envio ligado e respondendo: opções das transportadoras, com as regras de frete grátis.
2. Melhor Envio desligado ou fora do ar: frete de reserva (valor e prazo únicos dos Parâmetros), também com as
   regras de frete grátis. A falha vira alerta de integração.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from apps.core.services import get_setting

NOT_SERVED = "Ainda não entregamos neste CEP. Estamos ampliando as regiões atendidas."


@dataclass
class Delivery:
    provider: str = ""  # "melhorenvio" | "reserve" | "" (sem CEP)
    options: list = field(default_factory=list)
    chosen: object | None = None
    price_cents: int = 0
    quoted_cents: int = 0
    eta_days: int | None = None
    free_rule: str = ""
    problem: str = ""

    @property
    def service_id(self):
        return self.chosen.id if self.chosen is not None and self.provider == "melhorenvio" else None

    @property
    def label(self) -> str:
        if self.provider == "melhorenvio" and self.chosen is not None:
            return self.chosen.label
        return "Entrega padrão" if self.provider == "reserve" else ""


def cep_digits(cep: str | None) -> str:
    return "".join(ch for ch in (cep or "") if ch.isdigit())


def _me_options(cep: str, items: list[tuple], *, context: str) -> list | None:
    """Opções do Melhor Envio, ou None se ele estiver desligado ou falhar (aí vale o frete de reserva)."""
    from apps.logistics import shipping as me_shipping
    from apps.logistics.melhorenvio import MelhorEnvioError

    if not me_shipping.enabled():
        return None
    try:
        return me_shipping.quote(cep, items)
    except MelhorEnvioError as exc:
        from apps.core.models import OperationalAlert
        from apps.core.services import raise_alert

        raise_alert(OperationalAlert.Kind.INTEGRATION, f"Cotação do Melhor Envio falhou ({context})",
                    detail=f"{exc.message} Usamos o frete de reserva de Configurações › Parâmetros.",
                    dedupe_key=f"me-quote-failed:{exc.status or 'x'}")
        return None


def quote_delivery(cep: str | None, items: list[tuple], *, merchandise_cents: int, member: bool,
                   service_id=None, cheapest: bool = False, context: str = "checkout") -> Delivery:
    """items: (sku, quantidade, preço unitário em centavos). cheapest=True escolhe a opção de menor preço final
    (já com frete grátis), usado na ração todo mês; senão vale a escolhida pelo cliente ou a mais barata."""
    from apps.logistics.shipping import pick

    from .free_shipping import active_rules, apply_to_options, matching_rule

    digits = cep_digits(cep)
    if not digits:
        return Delivery()
    if len(digits) != 8:
        return Delivery(problem="CEP inválido.")
    options = _me_options(digits, items, context=context) if items else None
    if options is not None:
        if not options:
            return Delivery(provider="melhorenvio", problem=NOT_SERVED)
        apply_to_options(options, merchandise_cents=merchandise_cents, cep=digits, member=member)
        chosen = min(options, key=lambda o: (o.price_cents, o.eta_days or 99)) if cheapest else pick(options, service_id)
        return Delivery(provider="melhorenvio", options=options, chosen=chosen, price_cents=chosen.price_cents,
                        quoted_cents=chosen.full_price_cents, eta_days=chosen.eta_days, free_rule=chosen.free_rule)
    price = int(get_setting("shipping_reserve_price_cents") or 0)
    eta = int(get_setting("shipping_reserve_eta_days") or 0) or None
    rule = matching_rule(active_rules(), quote_cents=price, cheapest=True, merchandise_cents=merchandise_cents,
                         cep=digits, member=member)
    return Delivery(provider="reserve", price_cents=0 if rule else price, quoted_cents=price, eta_days=eta,
                    free_rule=rule.name if rule else "")


def price_for(delivery: Delivery, *, cep: str | None, merchandise_cents: int, member: bool) -> int | None:
    """Quanto a mesma entrega (mesma opção escolhida) custaria para um membro do Club ou para quem não é.

    Reaplica as regras de frete grátis sobre a cotação já feita, sem chamar o Melhor Envio de novo. Serve para
    mostrar no carrinho/checkout o frete que o Club deixa de cobrar. None quando ainda não há frete calculado.
    """
    from .free_shipping import active_rules, matching_rule

    digits = cep_digits(cep)
    if not delivery.provider or delivery.problem or len(digits) != 8:
        return None
    if delivery.provider == "melhorenvio":
        if delivery.chosen is None:
            return None
        full = delivery.chosen.full_price_cents
        cheapest = full == min(o.full_price_cents for o in delivery.options)
    else:
        full, cheapest = delivery.quoted_cents, True
    rule = matching_rule(active_rules(), quote_cents=full, cheapest=cheapest, merchandise_cents=merchandise_cents,
                         cep=digits, member=member)
    return 0 if rule else full


def check_served(cep: str | None) -> str:
    """Mensagem de problema se não há como entregar no CEP (boxes e ração), ou "" se atende."""
    from apps.logistics import shipping as me_shipping

    digits = cep_digits(cep)
    if len(digits) != 8:
        return "CEP inválido."

    if not me_shipping.enabled():
        return ""
    generic = _GenericBox()
    options = _me_options(digits, [(generic, 1, 10000)], context="CEP do box")
    if options is not None and not options:
        return NOT_SERVED
    return ""


class _GenericBox:
    """Pacote padrão para saber se há transportadora até o CEP (box do Club)."""

    code = "BOX-CLUB"
    weight_g = 1500
    length_cm = 30
    width_cm = 22
    height_cm = 12
