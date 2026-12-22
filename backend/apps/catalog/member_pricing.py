"""Desconto fixo de membro (Felipe, 21/12/2026): o admin cadastra só o preço público e o de membro sai da conta.

    preço de membro = preço público × (1 − desconto)

- O desconto é um só para a loja (setting `store_member_discount_bp`, Financeiro › Preço dos produtos › Desconto de
  membro). A categoria pode ter o próprio (`Category.member_discount_bp`, herdado do departamento); 0% = sem desconto.
- Sem setting (ou false) = regra desligada: o preço de membro volta a ser digitado produto a produto.
- `SKU.member_price_auto=False` tira o produto da regra (preço de membro definido à mão).
- Nunca abaixo do custo, do preço mínimo nem de um valor que leve a ração recorrente abaixo do custo. Quando o desconto
  não cabe, o membro recebe o que couber (sem nada a dar, fica sem preço de membro).

O valor calculado é gravado em `SKU.member_price_cents`: loja, carrinho, boxes e financeiro leem o campo de sempre.
"""

from __future__ import annotations

from dataclasses import dataclass

SETTING_KEY = "store_member_discount_bp"
MAX_BP = 9000


@dataclass(frozen=True)
class Rule:
    bp: int | None  # None = desligada
    recurring_rate: float = 0.0
    recurring_stack: bool = True

    @property
    def enabled(self) -> bool:
        return self.bp is not None


def load_rule() -> Rule:
    from apps.core.services import get_setting

    raw = get_setting(SETTING_KEY)
    if isinstance(raw, bool) or not isinstance(raw, int) or not 0 <= raw <= MAX_BP:
        return Rule(None)
    return rule_with(raw)


def rule_with(bp: int | None) -> Rule:
    """Regra com outro desconto (prévia), com a recorrência da ração em vigor."""
    from apps.core.services import get_setting
    from apps.orders.pricing import recurring_discount_rate

    if bp is None:
        return Rule(None)
    return Rule(bp, recurring_discount_rate(), bool(get_setting("food_recurring_discount_with_member_price")))


def discount_bp(category, rule: Rule) -> int | None:
    """Desconto que vale para a categoria: o dela, o do departamento ou o da loja. None com a regra desligada."""
    if not rule.enabled:
        return None
    own = category.effective("member_discount_bp") if category is not None else None
    return rule.bp if own is None else own


def member_price(*, price_cents: int | None, cost_cents: int | None, min_price_cents: int | None, bp: int,
                 recurring: bool, rule: Rule) -> tuple[int | None, str]:
    """(preço de membro, o que limitou o desconto: "", "cost", "min_price" ou "recurring")."""
    if not price_cents or not bp:
        return None, ""
    # Centavo arredondado para baixo: o membro nunca recebe menos do que a porcentagem prometida.
    price, limit = price_cents * (10000 - bp) // 10000, ""
    for floor, label in ((cost_cents, "cost"), (min_price_cents, "min_price")):
        if floor and price < floor:
            price, limit = floor, label
    if recurring and cost_cents:
        from apps.orders.pricing import recurring_price_from

        def fits(member: int) -> bool:
            return recurring_price_from(price_cents, member, rate=rule.recurring_rate,
                                        stack=rule.recurring_stack) >= cost_cents

        if price < price_cents and not fits(price):
            low, high = price, price_cents
            while high - low > 1:
                mid = (low + high) // 2
                low, high = (low, mid) if fits(mid) else (mid, high)
            price, limit = high, "recurring"
    return (price, limit) if 0 < price < price_cents else (None, limit)


def for_sku(sku, rule: Rule, **values) -> tuple[int | None, str]:
    """Preço de membro automático do SKU; `values` troca preço, custo ou mínimo (simulação)."""
    get = lambda k: values[k] if k in values else getattr(sku, k)  # noqa: E731
    return member_price(price_cents=get("price_cents"), cost_cents=get("cost_cents"),
                        min_price_cents=get("min_price_cents"), bp=discount_bp(sku.product.category, rule) or 0,
                        recurring=sku.product.is_recurring_food, rule=rule)


def apply_to(qs, user=None, reason: str = "", rule: Rule | None = None) -> int:
    """Recalcula e grava o preço de membro dos SKUs automáticos de `qs`, com auditoria. Devolve quantos mudaram."""
    from django.utils import timezone

    from apps.core.services import audit

    from .models import SKU

    rule = rule or load_rule()
    if not rule.enabled:
        return 0
    changed = 0
    for sku in qs.filter(member_price_auto=True).select_related("product__category__parent"):
        before, (after, _) = sku.member_price_cents, for_sku(sku, rule)
        if after == before:
            continue
        SKU.objects.filter(pk=sku.pk).update(member_price_cents=after, updated_at=timezone.now())
        audit(user, "sku_price_changed", sku, reason=reason or "Desconto fixo de membro",
              changes={"member_price_cents": [before, after]})
        changed += 1
    return changed
