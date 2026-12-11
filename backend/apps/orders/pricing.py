"""
LOJ-02 / CHK-01: preço e total são sempre calculados no servidor.
Nada enviado pelo navegador (preço, desconto, elegibilidade) é aceito como verdade.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from apps.catalog.models import SKU
from apps.core.exceptions import DomainError
from apps.core.services import get_setting

from .models import ShippingZone

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from apps.backoffice.coupons import CouponResult


def is_member(user) -> bool:
    """Assinante = possui assinatura de kit ativa e adimplente."""
    if not user or not user.is_authenticated:
        return False
    from apps.subscriptions.models import Subscription

    return Subscription.objects.filter(user=user, kind=Subscription.Kind.KIT, status=Subscription.Status.ACTIVE).exists()


def has_kit_subscription(user) -> bool:
    """Já é assinante do Club (kit em andamento), mesmo que o preço de membro ainda não valha.

    Inclui assinatura aguardando o 1º pagamento, inadimplente ou pausada: essas pessoas não devem
    receber a oferta "assine o Club", porque já assinaram. O preço de membro continua exigindo
    assinatura ativa (ver ``is_member``).
    """
    if not user or not user.is_authenticated:
        return False
    from apps.subscriptions.models import Subscription

    live = [Subscription.Status.PENDING, Subscription.Status.ACTIVE, Subscription.Status.PAST_DUE,
            Subscription.Status.PAUSED]
    return Subscription.objects.filter(user=user, kind=Subscription.Kind.KIT, status__in=live).exists()


def joined_subscription(user, subscription_key: str | None) -> bool:
    """Pedido da loja feito junto com uma assinatura de kit recém-contratada (mesma contratação).

    Vale o preço de membro mesmo antes da primeira cobrança do kit ser compensada, porque o cliente
    assinou no mesmo fluxo. Limitado a 2 horas depois da contratação.
    """
    if not subscription_key or not user or not user.is_authenticated:
        return False
    from datetime import timedelta

    from django.utils import timezone

    from apps.subscriptions.models import Subscription

    return Subscription.objects.filter(
        user=user, kind=Subscription.Kind.KIT, checkout_key=subscription_key,
        status__in=[Subscription.Status.PENDING, Subscription.Status.ACTIVE],
        created_at__gte=timezone.now() - timedelta(hours=2),
    ).exists()


def unit_price(sku: SKU, member: bool) -> int:
    if sku.price_cents is None:
        raise DomainError(f"{sku.display_name} está sem preço e não pode ser vendido.")
    if member and get_setting("subscriber_price_enabled") and sku.member_price_cents:
        return min(sku.member_price_cents, sku.price_cents)
    return sku.price_cents


def recurring_discount_rate() -> float:
    """Desconto de recorrência da ração, configurado no /admin (Campanhas e cupons > Recorrência)."""
    try:
        rate = float(get_setting("food_recurring_discount_rate") or 0)
    except (TypeError, ValueError):
        rate = 0.0
    return min(max(rate, 0.0), 0.9)


def recurring_eligible(sku: SKU) -> bool:
    return bool(sku.product.is_recurring_food and sku.price_cents)


def recurring_unit_price(sku: SKU, member: bool) -> int:
    """Preço unitário da ração quando vira pedido recorrente mensal.

    Parte do preço que a pessoa pagaria hoje (preço de membro para assinante do Club) e aplica o desconto
    de recorrência. Se o desconto não somar com o preço de membro, o membro paga o menor dos dois.
    """
    base = unit_price(sku, member)
    rate = recurring_discount_rate()
    full = sku.price_cents or 0
    if base < full and not get_setting("food_recurring_discount_with_member_price"):
        return min(base, full - round(full * rate))
    return base - round(base * rate)


@dataclass
class QuoteLine:
    sku: SKU
    quantity: int
    list_price_cents: int
    unit_price_cents: int
    member: bool = False

    @property
    def total_cents(self) -> int:
        return self.unit_price_cents * self.quantity

    @property
    def discount_cents(self) -> int:
        return (self.list_price_cents - self.unit_price_cents) * self.quantity

    @property
    def member_unit_price_cents(self) -> int:
        """Quanto esta linha custaria para um membro do Club (SKU a SKU)."""
        return unit_price(self.sku, True)

    def as_dict(self) -> dict:
        return {
            "sku_id": self.sku.pk,
            "sku_code": self.sku.code,
            "name": self.sku.display_name,
            "quantity": self.quantity,
            "list_price_cents": self.list_price_cents,
            "unit_price_cents": self.unit_price_cents,
            "total_cents": self.total_cents,
            "member_unit_price_cents": self.member_unit_price_cents,
            "available": self.sku.available_quantity(),
            # Ração que pode virar pedido recorrente mensal: preço por unidade com o desconto de recorrência.
            "recurring_unit_price_cents": recurring_unit_price(self.sku, self.member) if recurring_eligible(self.sku) else None,
        }


@dataclass
class Quote:
    lines: list[QuoteLine]
    member_pricing: bool
    shipping_cents: int
    eta_days: int | None
    zone: ShippingZone | None
    problems: list[str] = field(default_factory=list)
    coupon: "CouponResult | None" = None
    subscriber: bool = False
    shipping_provider: str = "zones"
    shipping_options: list = field(default_factory=list)
    shipping_service_id: int | None = None
    shipping_service: str = ""
    shipping_quoted_cents: int = 0
    free_shipping_rule: str = ""

    @property
    def subtotal_cents(self) -> int:
        return sum(line.list_price_cents * line.quantity for line in self.lines)

    @property
    def member_discount_cents(self) -> int:
        return sum(line.discount_cents for line in self.lines)

    @property
    def coupon_discount_cents(self) -> int:
        return self.coupon.merchandise_discount_cents if self.coupon else 0

    @property
    def discount_cents(self) -> int:
        return self.member_discount_cents + self.coupon_discount_cents

    @property
    def total_cents(self) -> int:
        return self.subtotal_cents - self.discount_cents + self.shipping_cents

    @property
    def member_merchandise_cents(self) -> int:
        return sum(line.member_unit_price_cents * line.quantity for line in self.lines)

    @property
    def club_savings_cents(self) -> int:
        """Quanto o cliente economizaria neste pedido se fosse membro. Zero para quem já é."""
        if self.member_pricing:
            return 0
        return max(0, sum(line.total_cents for line in self.lines) - self.member_merchandise_cents)

    def as_dict(self) -> dict:
        club_offer = None
        # A oferta do Club é só para quem ainda não assinou.
        if not self.member_pricing and not self.subscriber and self.lines:
            from apps.plans.services import recommend_plan_for_cart

            club_offer = recommend_plan_for_cart(self.lines)
        return {
            "lines": [line.as_dict() for line in self.lines],
            "member_merchandise_cents": self.member_merchandise_cents,
            "club_savings_cents": self.club_savings_cents,
            "club_offer": club_offer,
            "member_pricing": self.member_pricing,
            "subscriber": self.member_pricing or self.subscriber,
            "subtotal_cents": self.subtotal_cents,
            "discount_cents": self.discount_cents,
            "member_discount_cents": self.member_discount_cents,
            "coupon_discount_cents": self.coupon_discount_cents,
            "coupon": self.coupon.as_dict() if self.coupon else None,
            "shipping_cents": self.shipping_cents,
            "total_cents": self.total_cents,
            "eta_days": self.eta_days,
            "zone": self.zone.name if self.zone else (self.shipping_service or None),
            "shipping_provider": self.shipping_provider,
            "shipping_options": [o.as_dict() for o in self.shipping_options],
            "shipping_service_id": self.shipping_service_id,
            "shipping_service": self.shipping_service,
            "shipping_quoted_cents": self.shipping_quoted_cents,
            "free_shipping_rule": self.free_shipping_rule,
            "problems": self.problems,
            "can_checkout": not self.problems,
            "recurring_discount_rate": recurring_discount_rate(),
        }


def build_quote(user, items: list[dict], cep: str | None, subscription_key: str | None = None,
                coupon_code: str | None = None, shipping_service_id=None) -> Quote:
    member = is_member(user) or joined_subscription(user, subscription_key)
    problems: list[str] = []
    merged: dict[int, int] = {}
    for item in items:
        try:
            sku_id, qty = int(item["sku_id"]), int(item["quantity"])
        except (KeyError, TypeError, ValueError):
            raise DomainError("Item de carrinho inválido.")
        if qty <= 0 or qty > 50:
            raise DomainError("Quantidade inválida no carrinho.")
        merged[sku_id] = merged.get(sku_id, 0) + qty
    if not merged:
        raise DomainError("Carrinho vazio.")

    skus = {s.pk: s for s in SKU.objects.select_related("product", "stock", "product__category", "product__store_category__parent").filter(pk__in=merged)}
    lines: list[QuoteLine] = []
    for sku_id, qty in merged.items():
        sku = skus.get(sku_id)
        if sku is None:
            problems.append(f"Produto {sku_id} não encontrado.")
            continue
        if not sku.is_sellable():
            problems.append(f"{sku.display_name} não está disponível para venda no momento.")
            continue
        if sku.available_quantity() < qty:
            problems.append(f"{sku.display_name}: só {sku.available_quantity()} unidade(s) disponível(is).")
        lines.append(QuoteLine(sku=sku, quantity=qty, list_price_cents=sku.price_cents,
                               unit_price_cents=unit_price(sku, member), member=member))

    zone = None
    shipping = 0
    eta = None
    provider = "zones"
    options: list = []
    chosen = None
    merchandise = sum(line.total_cents for line in lines)
    quoted = 0
    free_rule = ""
    if cep and lines:
        options = _melhorenvio_options(cep, lines, merchandise, member)
        if options:
            provider = "melhorenvio"
            chosen = pick_option(options, shipping_service_id)
            shipping, eta = chosen.price_cents, chosen.eta_days
            quoted, free_rule = chosen.full_price_cents, chosen.free_rule
    if cep and chosen is None:
        zone = ShippingZone.for_cep(cep)
        if zone is None:
            problems.append("Ainda não entregamos neste CEP. Estamos ampliando as regiões atendidas.")
        else:
            quoted, eta = zone.price_cents, zone.eta_days
            if zone.free_above_cents and merchandise >= zone.free_above_cents:
                shipping, free_rule = 0, f"Região {zone.name}"
            else:
                from .free_shipping import active_rules, matching_rule

                rule = matching_rule(active_rules(), quote_cents=zone.price_cents, cheapest=True,
                                     merchandise_cents=merchandise, cep=cep, member=member)
                shipping, free_rule = (0, rule.name) if rule else (zone.price_cents, "")
    coupon = None
    if coupon_code:
        from apps.backoffice.coupons import evaluate

        coupon = evaluate(coupon_code, user, merchandise_cents=sum(line.total_cents for line in lines),
                          shipping_cents=shipping, member_pricing=member)
        shipping -= coupon.shipping_discount_cents
    return Quote(lines=lines, member_pricing=member, shipping_cents=shipping, eta_days=eta, zone=zone, problems=problems,
                 coupon=coupon, subscriber=member or has_kit_subscription(user), shipping_provider=provider,
                 shipping_options=options, shipping_service_id=chosen.id if chosen else None,
                 shipping_service=chosen.label if chosen else "", shipping_quoted_cents=quoted,
                 free_shipping_rule=free_rule)


def _melhorenvio_options(cep: str, lines: list[QuoteLine], merchandise_cents: int, member: bool = False) -> list:
    """Opções do Melhor Envio para o carrinho. Qualquer falha cai na tabela de regiões (e vira alerta)."""
    from apps.logistics import shipping as me_shipping
    from apps.logistics.melhorenvio import MelhorEnvioError

    if not me_shipping.enabled():
        return []
    try:
        options = me_shipping.quote(cep, [(line.sku, line.quantity, line.unit_price_cents) for line in lines])
    except MelhorEnvioError as exc:
        from apps.core.models import OperationalAlert
        from apps.core.services import raise_alert

        raise_alert(OperationalAlert.Kind.INTEGRATION, "Cotação do Melhor Envio falhou no checkout",
                    detail=f"{exc.message} O checkout usou a tabela de regiões por CEP.",
                    dedupe_key=f"me-quote-failed:{exc.status or 'x'}")
        return []
    from .free_shipping import apply_to_options

    apply_to_options(options, merchandise_cents=merchandise_cents, cep=cep, member=member)
    return options


def pick_option(options, service_id):
    from apps.logistics.shipping import pick

    return pick(options, service_id)
