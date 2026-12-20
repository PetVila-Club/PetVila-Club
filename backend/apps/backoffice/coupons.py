"""Validação e cálculo de cupons da loja avulsa e da assinatura do Club. Sempre no servidor."""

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
            "description": describe_store(self.coupon) if self.coupon else "",
            "merchandise_discount_cents": self.merchandise_discount_cents,
            "shipping_discount_cents": self.shipping_discount_cents,
        }


def _money(cents: int) -> str:
    return f"R$ {cents / 100:.2f}".replace(".", ",")


def months_text(months: int) -> str:
    if months == 0:
        return "em todas as mensalidades"
    if months == 1:
        return "só na 1ª mensalidade"
    return f"nas {months} primeiras mensalidades"


def describe_store(coupon: Coupon) -> str:
    if coupon.kind == Coupon.Kind.PERCENT:
        pct = coupon.percent_bp / 100
        return f"{pct:g}% de desconto nos produtos".replace(".", ",")
    if coupon.kind == Coupon.Kind.FIXED:
        return f"{_money(coupon.amount_cents)} de desconto"
    return "Frete grátis"


def describe_club(coupon: Coupon) -> str:
    if coupon.kind == Coupon.Kind.PERCENT:
        off = f"{coupon.percent_bp / 100:g}%".replace(".", ",")
    else:
        off = _money(coupon.amount_cents)
    return f"{off} na mensalidade do box, {months_text(coupon.club_months)}"


def describe(coupon: Coupon) -> str:
    """Resumo para o /admin: onde vale e quanto."""
    parts = []
    if coupon.valid_in_store:
        parts.append(describe_store(coupon) + (" na loja" if coupon.valid_in_club else ""))
    if coupon.valid_in_club:
        parts.append(describe_club(coupon) if not coupon.valid_in_store
                     else f"no Club, {months_text(coupon.club_months)}")
    return "; ".join(parts) or describe_store(coupon)


def club_uses_qs(coupon: Coupon, user=None):
    """Assinaturas que usaram o cupom: conta uma vez por contratação (vários cães = um uso) e só depois de paga."""
    from apps.marketing.models import SubscriptionPromo

    qs = SubscriptionPromo.objects.filter(coupon=coupon, subscription__started_at__isnull=False)
    if user is not None:
        qs = qs.filter(subscription__user=user)
    return qs


def uses_of(coupon: Coupon, user=None) -> int:
    from apps.orders.models import Order

    qs = Order.objects.filter(coupon=coupon).exclude(status=Order.Status.CANCELED)
    if user is not None:
        qs = qs.filter(user=user)
    club = club_uses_qs(coupon, user).values("subscription__checkout_key").distinct().count()
    return qs.count() + club


def _check_common(coupon: Coupon | None, user, result: CouponResult) -> bool:
    """Ativo, validade e limites de uso. Preenche result.error e devolve False quando o cupom não vale."""
    if coupon is None or not coupon.is_active:
        result.error = "Cupom não encontrado ou inativo."
        return False
    now = timezone.now()
    if coupon.valid_from and now < coupon.valid_from:
        result.error = "Este cupom ainda não está valendo."
        return False
    if coupon.valid_until and now > coupon.valid_until:
        result.error = "Este cupom expirou."
        return False
    if coupon.max_uses is not None and uses_of(coupon) >= coupon.max_uses:
        result.error = "Este cupom atingiu o limite de usos."
        return False
    if user is not None and getattr(user, "is_authenticated", False):
        if coupon.max_uses_per_customer and uses_of(coupon, user) >= coupon.max_uses_per_customer:
            result.error = "Você já usou este cupom."
            return False
    return True


def evaluate(code: str | None, user, *, merchandise_cents: int, shipping_cents: int, member_pricing: bool) -> CouponResult:
    """Cupom na loja avulsa."""
    code = (code or "").strip().upper()
    if not code:
        return CouponResult()
    result = CouponResult(code=code)
    coupon = Coupon.objects.filter(code=code).first()
    if not _check_common(coupon, user, result):
        return result
    if not coupon.valid_in_store:
        result.error = "Este cupom vale só na assinatura do Club."
        return result
    if member_pricing and not coupon.combine_with_member_price and coupon.kind != Coupon.Kind.FREE_SHIPPING:
        result.error = "Membros do Club já pagam preço de membro; este cupom não vale junto."
        return result
    if coupon.min_order_cents and merchandise_cents < coupon.min_order_cents:
        result.error = f"Cupom válido para compras a partir de R$ {coupon.min_order_cents / 100:.2f}.".replace(".", ",", 1)
        return result
    if user is not None and getattr(user, "is_authenticated", False) and coupon.first_order_only:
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


@dataclass
class ClubCouponResult:
    coupon: Coupon | None = None
    code: str = ""
    discount_cents: int = 0  # por box, por mensalidade
    error: str = ""

    @property
    def months(self) -> int:
        return self.coupon.club_months if self.coupon else 0

    def as_dict(self, full_price_cents: int) -> dict | None:
        if not self.code:
            return None
        ok = self.coupon is not None and not self.error
        return {
            "code": self.code, "valid": ok, "error": self.error or None,
            "description": describe_club(self.coupon) if ok else "",
            "months": self.months if ok else None,
            "discount_cents": self.discount_cents,
            "full_price_cents": full_price_cents,
            "price_cents": full_price_cents - self.discount_cents,
        }


def evaluate_club(code: str | None, user, *, price_cents: int, shipping_cents: int) -> ClubCouponResult:
    """Cupom na assinatura do Club: desconto na mensalidade de cada box (o frete do box não muda).

    "Só na primeira compra" aqui quer dizer: o cliente ainda não teve box do Club.
    """
    code = (code or "").strip().upper()
    if not code:
        return ClubCouponResult()
    result = ClubCouponResult(code=code)
    coupon = Coupon.objects.filter(code=code).first()
    if not _check_common(coupon, user, result):
        return result
    if not coupon.valid_in_club:
        result.error = "Este cupom vale só na loja avulsa, não na assinatura do Club."
        return result
    if coupon.min_order_cents and price_cents < coupon.min_order_cents:
        result.error = f"Cupom válido para mensalidades a partir de {_money(coupon.min_order_cents)}."
        return result
    if coupon.first_order_only and user is not None and getattr(user, "is_authenticated", False):
        from apps.subscriptions.models import Subscription

        if Subscription.objects.filter(user=user, kind=Subscription.Kind.KIT, started_at__isnull=False).exists():
            result.error = "Cupom válido só para quem ainda não assinou o Club."
            return result
    if coupon.kind == Coupon.Kind.PERCENT:
        discount = round(price_cents * coupon.percent_bp / 10000)
    else:
        discount = coupon.amount_cents
    if coupon.max_discount_cents:
        discount = min(discount, coupon.max_discount_cents)
    discount = min(discount, max(0, price_cents + shipping_cents - MIN_PROVIDER_CHARGE_CENTS), price_cents)
    result.coupon = coupon
    result.discount_cents = max(0, discount)
    return result
