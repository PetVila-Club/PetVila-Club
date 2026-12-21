"""Tela do desconto fixo de membro (Financeiro › Preço dos produtos). A conta fica em apps/catalog/member_pricing.py."""

from __future__ import annotations

from django.db import transaction

from apps.catalog.member_pricing import MAX_BP, SETTING_KEY, apply_to, discount_bp, for_sku, load_rule, rule_with
from apps.catalog.models import SKU, Category
from apps.core.exceptions import DomainError
from apps.core.models import OperationalSetting
from apps.core.services import Roles, audit, has_role, require_role
from apps.plans.models import Plan

from . import box_price_rule, product_pricing

DESCRIPTION = "Desconto fixo de membro na loja (bp). false = desligado, preço de membro digitado produto a produto."


def _bp(value) -> int | None:
    if value in (None, ""):
        return None
    try:
        value = int(value)
    except (TypeError, ValueError) as exc:
        raise DomainError("Desconto inválido.") from exc
    if not 0 <= value <= MAX_BP:
        raise DomainError(f"O desconto de membro vai de 0% a {MAX_BP // 100}%.")
    return value


def _boxes() -> dict:
    """Descontos dos boxes, como referência: a média é das modalidades à venda que têm desconto."""
    plans = list(Plan.objects.filter(is_active=True))
    discounts = {m: v for m, v in box_price_rule.config()["discount_bp"].items()
                 if any(p.sells_commitment(int(m)) for p in plans)}
    given = [v for v in discounts.values() if v]
    return {"discounts": [{"label": box_price_rule.LABELS[m], "bp": v} for m, v in discounts.items()],
            "average_bp": round(sum(given) / len(given)) if given else 0}


def preview(params, user) -> dict:
    """Como ficam os preços de membro com o desconto pedido (`bp`; ausente = o em vigor ou a média dos boxes)."""
    current = load_rule()
    boxes = _boxes()
    asked = _bp(params.get("bp"))
    if asked is None:
        asked = current.bp if current.enabled else boxes["average_bp"]
    rule = rule_with(asked)
    include_manual = str(params.get("include_manual", "")).lower() in ("1", "true")
    items = product_pricing._items()
    units, _ = product_pricing.items_per_order()
    defaults = product_pricing.store_targets()
    rows, manual = [], 0
    for sku in (SKU.objects.filter(price_cents__gt=0, product__is_originals=False)
                .select_related("product__category__parent").order_by("product__name", "code")):
        manual += not sku.member_price_auto
        follows = sku.member_price_auto or include_manual
        after, limited = for_sku(sku, rule) if follows else (sku.member_price_cents, "")
        below_min = False
        if after and sku.cost_cents:
            margin = product_pricing.unit_breakdown(price_cents=after, cost_cents=sku.cost_cents, items=items,
                                                    per_order_units=units)["contribution_margin"]
            below_min = margin is not None and margin * 10000 < product_pricing.targets_for(sku, defaults)["min_bp"]
        rows.append({"id": sku.pk, "code": sku.code, "name": sku.display_name,
                     "is_active": sku.is_active and sku.product.is_active, "price_cents": sku.price_cents,
                     "before_cents": sku.member_price_cents, "after_cents": after, "manual": not follows,
                     "discount_bp": discount_bp(sku.product.category, rule), "limited_by": limited,
                     "without_cost": not sku.cost_cents, "below_min_margin": below_min,
                     "changes": after != sku.member_price_cents,
                     # Membro passa a pagar mais do que hoje.
                     "goes_up": bool(sku.member_price_cents and sku.member_price_cents < (after or sku.price_cents))})
    return {
        "current_bp": current.bp, "bp": asked, "boxes": boxes, "can_edit": has_role(user, Roles.GESTOR),
        "categories": [{"name": c.path, "bp": c.member_discount_bp} for c in Category.objects.select_related("parent")
                       .filter(member_discount_bp__isnull=False, is_archived=False)],
        "summary": {"skus": len(rows), "manual": manual, **{key: sum(bool(r[field]) for r in rows) for key, field in (
            ("changes", "changes"), ("limited", "limited_by"), ("below_min_margin", "below_min_margin"),
            ("goes_up", "goes_up"), ("without_cost", "without_cost"))}},
        "rows": rows,
    }


@transaction.atomic
def save(data: dict, user) -> int:
    """Grava o desconto e refaz os preços de membro. `bp` vazio desliga: os preços ficam como estão."""
    require_role(user, Roles.GESTOR)
    if "bp" not in data:
        raise DomainError("Informe o desconto de membro.")
    bp, before = _bp(data["bp"]), load_rule().bp
    include_manual = data.get("include_manual") is True
    setting, _ = OperationalSetting.objects.update_or_create(key=SETTING_KEY, defaults={"value": False if bp is None else bp,
                                                                                        "description": DESCRIPTION})
    released = 0
    if bp is not None and include_manual:
        released = SKU.objects.filter(member_price_auto=False).update(member_price_auto=True)
    changed = apply_to(SKU.objects.all(), user)
    audit(user, "member_discount_changed", setting, reason=str(data.get("reason") or "")[:500],
          changes={"desconto_bp": [before, bp], "precos_alterados": changed, "digitados_trocados": released})
    return changed
