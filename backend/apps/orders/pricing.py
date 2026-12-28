"""
LOJ-02 / CHK-01: preço e total são sempre calculados no servidor.
Nada enviado pelo navegador (preço, desconto, elegibilidade) é aceito como verdade.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace

from apps.catalog.models import ON_DEMAND_MAX_PER_ORDER, SKU
from apps.core.exceptions import DomainError
from apps.core.services import get_setting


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


def unit_price(sku: SKU, member: bool, promo: bool = True) -> int:
    """Preço cobrado: o menor entre tabela, promoção vigente (loja avulsa) e preço de membro."""
    if sku.price_cents is None:
        raise DomainError(f"{sku.display_name} está sem preço e não pode ser vendido.")
    price = sku.price_cents
    if promo and sku.promo_active():
        price = min(price, sku.promo_price_cents)
    if member and get_setting("subscriber_price_enabled") and sku.member_price_cents:
        price = min(sku.member_price_cents, price)
    return price


def promo_applied(sku: SKU, member: bool) -> bool:
    """A promoção é o que está valendo para esta pessoa (e não o preço de membro, quando ele é menor)."""
    if sku.price_cents is None or not sku.promo_active():
        return False
    return unit_price(sku, member) == sku.promo_price_cents


def promo_off_pct(list_cents: int, price_cents: int) -> int:
    """Desconto em % arredondado para baixo: nunca anuncia mais do que dá."""
    if not list_cents or price_cents >= list_cents:
        return 0
    return (list_cents - price_cents) * 100 // list_cents


def recurring_discount_rate() -> float:
    """Desconto de recorrência da ração, configurado no /admin (Campanhas e cupons > Recorrência)."""
    try:
        rate = float(get_setting("food_recurring_discount_rate") or 0)
    except (TypeError, ValueError):
        rate = 0.0
    return min(max(rate, 0.0), 0.9)


def recurring_eligible(sku: SKU) -> bool:
    return bool(sku.product.is_recurring_food and sku.price_cents)


def recurring_price_from(full: int, base: int, *, rate: float | None = None, stack: bool | None = None) -> int:
    """Preço recorrente a partir do preço cheio (`full`) e do preço que a pessoa pagaria hoje (`base`).

    `rate` e `stack` simulam outro desconto de recorrência (tela de Rações); vazios, valem os de Configurações.
    """
    rate = recurring_discount_rate() if rate is None else rate
    stack = bool(get_setting("food_recurring_discount_with_member_price")) if stack is None else stack
    if base < full and not stack:
        return min(base, full - round(full * rate))
    return base - round(base * rate)


def lowest_recurring_price(price_cents: int | None, member_price_cents: int | None, *, rate: float | None = None,
                           stack: bool | None = None) -> int | None:
    """O menor preço recorrente que alguém pode pagar por esta ração (visitante ou membro)."""
    if not price_cents:
        return None
    options = [recurring_price_from(price_cents, price_cents, rate=rate, stack=stack)]
    if member_price_cents and get_setting("subscriber_price_enabled"):
        options.append(recurring_price_from(price_cents, min(member_price_cents, price_cents), rate=rate, stack=stack))
    return min(options)


def recurring_unit_price(sku: SKU, member: bool) -> int:
    """Preço unitário da ração quando vira pedido recorrente mensal.

    Parte do preço que a pessoa pagaria hoje (preço de membro para assinante do Club) e aplica o desconto
    de recorrência. Se o desconto não somar com o preço de membro, o membro paga o menor dos dois.
    """
    base = unit_price(sku, member, promo=False)  # promoção é da compra avulsa, não fica presa à recorrência
    return recurring_price_from(sku.price_cents or 0, base)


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
            "promo_active": self.sku.promo_active(),
            "promo_applied": self.sku.promo_active() and self.unit_price_cents == self.sku.promo_price_cents,
            "promo_ends_at": self.sku.promo_ends_at.isoformat() if self.sku.promo_active() and self.sku.promo_ends_at else None,
            "available": self.sku.available_quantity(),
            # Ração que pode virar pedido recorrente mensal: preço por unidade com o desconto de recorrência.
            "recurring_unit_price_cents": recurring_unit_price(self.sku, self.member) if recurring_eligible(self.sku) else None,
            # Frequências que esta ração oferece na recorrência (dias: 14, 30, 60), escolhidas no /admin.
            "recurring_frequencies": self.sku.product.offered_frequencies if recurring_eligible(self.sku) else [],
        }


@dataclass
class Quote:
    lines: list[QuoteLine]
    member_pricing: bool
    shipping_cents: int
    eta_days: int | None
    problems: list[str] = field(default_factory=list)
    coupon: "CouponResult | None" = None
    subscriber: bool = False
    shipping_provider: str = ""
    shipping_options: list = field(default_factory=list)
    shipping_service_id: int | None = None
    shipping_service: str = ""
    shipping_quoted_cents: int = 0
    free_shipping_rule: str = ""
    packing: object | None = None
    shipping_quoted_at: str = ""
    # Frete da mesma entrega para o "outro lado": quanto um membro pagaria (para quem não é) ou quanto quem não é
    # membro pagaria (para o membro). None sem CEP/frete calculado.
    other_side_shipping_cents: int | None = None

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

    @property
    def club_shipping_savings_cents(self) -> int:
        """Frete que o Club deixa de cobrar nesta entrega (regra de frete grátis só para membros)."""
        if self.other_side_shipping_cents is None:
            return 0
        if self.member_pricing:
            return max(0, self.other_side_shipping_cents - self.shipping_cents_before_coupon)
        return max(0, self.shipping_cents_before_coupon - self.other_side_shipping_cents)

    @property
    def shipping_cents_before_coupon(self) -> int:
        return self.shipping_cents + (self.coupon.shipping_discount_cents if self.coupon else 0)

    @property
    def member_price_savings_cents(self) -> int:
        """Para o membro: quanto o preço de membro tirou deste pedido (fora o que a promoção já tirava)."""
        if not self.member_pricing:
            return 0
        return max(0, sum((unit_price(line.sku, False) - line.unit_price_cents) * line.quantity for line in self.lines))

    def club_advantage(self) -> dict:
        """Vantagem do Club neste pedido: o que o membro economiza (ou economizaria) em preço e em frete."""
        price = self.member_price_savings_cents if self.member_pricing else self.club_savings_cents
        ship = self.club_shipping_savings_cents
        return {"member": self.member_pricing, "price_cents": price, "shipping_cents": ship,
                "total_cents": price + ship, "shipping_known": self.other_side_shipping_cents is not None}

    def packing_snapshot(self) -> dict | None:
        """Composição logística que fica guardada no pedido, com a cotação que o cliente aceitou."""
        if self.packing is None:
            return None
        from django.utils import timezone

        return {**self.packing.as_dict(), "provider": self.shipping_provider, "service_id": self.shipping_service_id,
                "service": self.shipping_service, "eta_days": self.eta_days, "quoted_cents": self.shipping_quoted_cents,
                "charged_cents": self.shipping_cents, "free_shipping_rule": self.free_shipping_rule,
                "quoted_at": self.shipping_quoted_at or timezone.now().isoformat()}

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
            "club_advantage": self.club_advantage(),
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
            "zone": self.shipping_service or None,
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

    skus = {s.pk: s for s in SKU.objects.select_related("product", "stock", "product__category__parent")
            .prefetch_related("supplier_links").filter(pk__in=merged)}
    lines: list[QuoteLine] = []
    for sku_id, qty in merged.items():
        sku = skus.get(sku_id)
        if sku is None:
            problems.append(f"Produto {sku_id} não encontrado.")
            continue
        if not sku.is_sellable():
            problems.append(f"{sku.display_name} não está disponível para venda no momento.")
            continue
        if sku.exclusive == "members" and not member:
            problems.append(f"{sku.display_name} é exclusivo para membros do Club. Assine o Club para levar.")
            continue
        if sku.on_demand and qty > ON_DEMAND_MAX_PER_ORDER:
            problems.append(f"{sku.display_name}: limite de {ON_DEMAND_MAX_PER_ORDER} unidade(s) por pedido.")
        if not sku.on_demand and sku.available_quantity() < qty:
            problems.append(f"{sku.display_name}: só {sku.available_quantity()} unidade(s) disponível(is).")
        lines.append(QuoteLine(sku=sku, quantity=qty, list_price_cents=sku.price_cents,
                               unit_price_cents=unit_price(sku, member), member=member))

    merchandise = sum(line.total_cents for line in lines)
    from .delivery import quote_delivery

    delivery = quote_delivery(cep if lines else None, [(line.sku, line.quantity, line.unit_price_cents) for line in lines],
                              merchandise_cents=merchandise, member=member, service_id=shipping_service_id,
                              pack=True)
    if delivery.problem:
        problems.append(delivery.problem)
    from .delivery import price_for

    other_merch = sum(unit_price(line.sku, not member) * line.quantity for line in lines)
    other_side = price_for(delivery, cep=cep, merchandise_cents=other_merch, member=not member)
    shipping = delivery.price_cents
    coupon = None
    if coupon_code:
        from apps.backoffice.coupons import evaluate

        coupon = evaluate(coupon_code, user, merchandise_cents=sum(line.total_cents for line in lines),
                          shipping_cents=shipping, member_pricing=member)
        shipping -= coupon.shipping_discount_cents
    # Itens comprados no fornecedor depois da venda: o prazo do fornecedor e a preparação entram no prazo total (sem
    # selo de "encomenda" para o cliente, decisão do Felipe em 18/12/2026). Envio conjunto: vale o maior prazo.
    from apps.purchasing.on_demand import extra_days_for

    supply_days = extra_days_for([line.sku for line in lines])
    eta = delivery.eta_days + supply_days if delivery.eta_days is not None else None
    shipping_options = (
        [replace(opt, eta_days=opt.eta_days + supply_days) if opt.eta_days is not None else opt
         for opt in delivery.options] if supply_days else delivery.options
    )
    return Quote(lines=lines, member_pricing=member, shipping_cents=shipping, eta_days=eta,
                 problems=problems, coupon=coupon, subscriber=member or has_kit_subscription(user),
                 shipping_provider=delivery.provider, shipping_options=shipping_options,
                 shipping_service_id=delivery.service_id, shipping_service=delivery.label,
                 shipping_quoted_cents=delivery.quoted_cents, free_shipping_rule=delivery.free_rule,
                 other_side_shipping_cents=other_side, packing=delivery.packing,
                 shipping_quoted_at=getattr(delivery.chosen, "quoted_at", ""))

