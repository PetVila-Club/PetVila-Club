"""Ração recorrente no /admin: desconto de recorrência e o efeito dele em cada ração.

A ração vira pedido recorrente mensal no carrinho da loja. O desconto é um parâmetro operacional
(`food_recurring_discount_rate`); as recorrências já contratadas mantêm o valor aceito.
"""
from __future__ import annotations

from dataclasses import replace

from rest_framework.decorators import api_view
from rest_framework.response import Response

from apps.catalog.member_pricing import apply_to, for_sku, load_rule
from apps.catalog.models import SKU
from apps.core.exceptions import DomainError
from apps.core.models import OperationalSetting
from apps.core.services import DEFAULT_SETTINGS, Roles, audit, get_setting, has_role, require_role
from apps.orders.pricing import recurring_discount_rate, recurring_unit_price, unit_price

RATE_KEY = "food_recurring_discount_rate"
STACK_KEY = "food_recurring_discount_with_member_price"
MAX_RATE = 0.5


def _margin(price: int, cost: int) -> float | None:
    return round((price - cost) / price, 4) if price and cost else None


def _payload(request) -> dict:
    from apps.subscriptions.models import Subscription

    skus = (SKU.objects.select_related("product", "product__category__parent")
            .filter(is_active=True, product__is_active=True, product__is_recurring_food=True, price_cents__isnull=False)
            .order_by("product__name", "variant_name"))
    rows = []
    for sku in skus:
        recurring = recurring_unit_price(sku, False)
        recurring_member = recurring_unit_price(sku, True)
        rows.append({
            "sku_id": sku.pk, "code": sku.code, "name": sku.display_name, "product_id": sku.product_id,
            "section": sku.product.category.name,
            "list_price_cents": sku.price_cents, "member_price_cents": unit_price(sku, True),
            "recurring_price_cents": recurring, "recurring_member_price_cents": recurring_member,
            "cost_cents": sku.cost_cents, "recurring_margin": _margin(recurring, sku.cost_cents),
            "below_cost": bool(sku.cost_cents and min(recurring, recurring_member) < sku.cost_cents),
            "recurring_member_margin": _margin(recurring_member, sku.cost_cents),
            "frequencies": sku.product.offered_frequencies,
        })
    live = Subscription.objects.filter(kind=Subscription.Kind.FOOD,
                                       status__in=[Subscription.Status.ACTIVE, Subscription.Status.PAST_DUE,
                                                   Subscription.Status.PAUSED, Subscription.Status.PENDING])
    active = list(live.filter(status=Subscription.Status.ACTIVE).values_list("price_cents", "frequency_days"))
    # Receita por mês: quinzenal conta ~2,1 entregas por mês; a cada 60 dias, meia.
    totals = {"n": len(active), "mrr": int(sum(p * 30 / (f or 30) for p, f in active))}
    return {
        "discount_rate": recurring_discount_rate(),
        "with_member_price": bool(get_setting(STACK_KEY)),
        "max_rate": MAX_RATE,
        "can_edit": has_role(request.user, Roles.GESTOR),
        "skus": rows,
        "subscriptions": {"open": live.count(), "active": totals["n"] or 0, "active_monthly_cents": totals["mrr"] or 0},
    }


def below_cost_rows(rate: float, stack: bool) -> list[dict]:
    """Rações cujo menor preço recorrente ficaria abaixo do custo com este desconto (decisão D6, 21/12/2026)."""
    from apps.orders.pricing import lowest_recurring_price

    out = []
    rule = replace(load_rule(), recurring_rate=rate, recurring_stack=stack)
    for sku in (SKU.objects.select_related("product__category__parent")
                .filter(is_active=True, product__is_active=True, product__is_recurring_food=True,
                        price_cents__isnull=False, cost_cents__gt=0)):
        # Preço de membro automático encolhe junto para não furar o custo; o digitado à mão, não.
        member = for_sku(sku, rule)[0] if rule.enabled and sku.member_price_auto else sku.member_price_cents
        low = lowest_recurring_price(sku.price_cents, member, rate=rate, stack=stack)
        if low is not None and low < sku.cost_cents:
            out.append({"sku_id": sku.pk, "name": sku.display_name, "recurring_cents": low, "cost_cents": sku.cost_cents})
    return out


def _check_below_cost(data) -> None:
    """Recusa um desconto de recorrência que leve alguma ração abaixo do custo, dizendo quais."""
    rate = data.get("discount_rate", recurring_discount_rate())
    stack = data.get("with_member_price", bool(get_setting(STACK_KEY)))
    if isinstance(rate, bool) or not isinstance(rate, (int, float)) or not isinstance(stack, bool):
        return  # o formato inválido é recusado logo abaixo, com a mensagem certa
    rows = below_cost_rows(float(rate), stack)
    if rows:
        names = ", ".join(f"{r['name']} ({r['recurring_cents'] / 100:.2f} < custo {r['cost_cents'] / 100:.2f})"
                          for r in rows[:5]).replace(".", ",")
        more = f" e mais {len(rows) - 5}" if len(rows) > 5 else ""
        raise DomainError(f"Com esse desconto, {len(rows)} ração(ões) ficariam abaixo do custo na recorrência: "
                          f"{names}{more}. Ajuste o preço dessas rações ou use um desconto menor.")


def _save(key: str, value) -> OperationalSetting:
    obj, _ = OperationalSetting.objects.update_or_create(key=key, defaults={"value": value, "description": DEFAULT_SETTINGS[key][1]})
    return obj


@api_view(["GET", "PATCH"])
def recurring_food(request):
    require_role(request.user, *Roles.ALL)
    if request.method == "PATCH":
        require_role(request.user, Roles.GESTOR)
        _check_below_cost(request.data)
        changes = {}
        if "discount_rate" in request.data:
            rate = request.data["discount_rate"]
            if isinstance(rate, bool) or not isinstance(rate, (int, float)) or not 0 <= rate <= MAX_RATE:
                raise DomainError(f"O desconto de recorrência vai de 0% a {int(MAX_RATE * 100)}%.")
            rate = round(float(rate), 4)
            changes["discount_rate"] = rate
            audit(request.user, "setting_changed", _save(RATE_KEY, rate), changes={"value": rate})
        if "with_member_price" in request.data:
            stack = request.data["with_member_price"]
            if not isinstance(stack, bool):
                raise DomainError("Valor inválido.")
            changes["with_member_price"] = stack
            audit(request.user, "setting_changed", _save(STACK_KEY, stack), changes={"value": stack})
        if not changes:
            raise DomainError("Nada para salvar.")
        apply_to(SKU.objects.filter(product__is_recurring_food=True), request.user, "Desconto de recorrência mudou")
    return Response(_payload(request))
