"""Validação e cálculo de cupons da loja avulsa. Sempre no servidor."""

from __future__ import annotations

from dataclasses import dataclass

from django.utils import timezone

from .models import Coupon

MIN_PROVIDER_CHARGE_CENTS = 500  # menor cobrança aceita pelo Asaas: o cupom nunca derruba o total abaixo disso


@dataclass
class CouponResult:
    coupon: Coupon | None = None
    code: str = ""
    merchandise_discount_cents: int = 0
    shipping_discount_cents: int = 0
    error: str = ""

    @property
    def total_discount_cents(self) -> int:
        return self.merchandise_discount_cents + self.shipping_discount_cents

    def as_dict(self) -> dict | None:
        if not self.code:
            return None
        return {
            "code": self.code,
            "valid": self.coupon is not None and not self.error,
            "error": self.error or None,
            "kind": self.coupon.kind if self.coupon else None,
            "description": describe(self.coupon) if self.coupon else "",
            "merchandise_discount_cents": self.merchandise_discount_cents,
            "shipping_discount_cents": self.shipping_discount_cents,
        }


def describe(coupon: Coupon) -> str:
    if coupon.kind == Coupon.Kind.PERCENT:
        pct = coupon.percent_bp / 100
        return f"{pct:g}% de desconto nos produtos".replace(".", ",")
    if coupon.kind == Coupon.Kind.FIXED:
        return f"R$ {coupon.amount_cents / 100:.2f} de desconto".replace(".", ",")
    return "Frete grátis"


def uses_of(coupon: Coupon, user=None) -> int:
    from apps.orders.models import Order

    qs = Order.objects.filter(coupon=coupon).exclude(status=Order.Status.CANCELED)
    if user is not None:
        qs = qs.filter(user=user)
    return qs.count()


def evaluate(code: str | None, user, *, merchandise_cents: int, shipping_cents: int, member_pricing: bool) -> CouponResult:
    code = (code or "").strip().upper()
    if not code:
        return CouponResult()
    result = CouponResult(code=code)
    coupon = Coupon.objects.filter(code=code).first()
    if coupon is None or not coupon.is_active:
        result.error = "Cupom não encontrado ou inativo."
        return result
    now = timezone.now()
    if coupon.valid_from and now < coupon.valid_from:
        result.error = "Este cupom ainda não está valendo."
        return result
    if coupon.valid_until and now > coupon.valid_until:
        result.error = "Este cupom expirou."
        return result
    if member_pricing and not coupon.combine_with_member_price and coupon.kind != Coupon.Kind.FREE_SHIPPING:
        result.error = "Membros do Club já pagam preço de membro; este cupom não vale junto."
        return result
    if coupon.min_order_cents and merchandise_cents < coupon.min_order_cents:
        result.error = f"Cupom válido para compras a partir de R$ {coupon.min_order_cents / 100:.2f}.".replace(".", ",", 1)
        return result
    if coupon.max_uses is not None and uses_of(coupon) >= coupon.max_uses:
        result.error = "Este cupom atingiu o limite de usos."
        return result
    if user is not None and getattr(user, "is_authenticated", False):
        if coupon.max_uses_per_customer and uses_of(coupon, user) >= coupon.max_uses_per_customer:
            result.error = "Você já usou este cupom."
            return result
        if coupon.first_order_only:
            from apps.orders.models import Order

            if Order.objects.filter(user=user, paid_at__isnull=False).exists():
                result.error = "Cupom válido só na primeira compra."
                return result

    result.coupon = coupon
    if coupon.kind == Coupon.Kind.FREE_SHIPPING:
        result.shipping_discount_cents = shipping_cents
        return result
    if coupon.kind == Coupon.Kind.PERCENT:
        discount = merchandise_cents * coupon.percent_bp // 10000
    else:
        discount = coupon.amount_cents
    if coupon.max_discount_cents:
        discount = min(discount, coupon.max_discount_cents)
    discount = min(discount, max(0, merchandise_cents + shipping_cents - MIN_PROVIDER_CHARGE_CENTS))
    result.merchandise_discount_cents = max(0, discount)
    return result
