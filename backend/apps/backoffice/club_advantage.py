"""Vantagem de ser membro do Club (Felipe, 18/12/2026).

Calculadora pública ("quanto você economiza sendo da Vila") e o resumo da vantagem no carrinho/checkout. Nada é
número de marketing: tudo sai da precificação real da loja e do que está configurado no /admin.

De onde vem cada parte da conta:
- preço de membro: para cada departamento da loja, quanto o preço de membro fica abaixo do preço da loja na soma
  dos produtos à venda (produtos sem preço de membro entram com desconto zero, o que deixa a média honesta);
- frete: só conta se existir regra de frete grátis ativa "só membros do Club" (Configurações › Frete). O valor por
  pedido é a média do frete cotado dos pedidos pagos dos últimos 90 dias, ou um valor fixo escolhido no /admin;
  o limite "frete cotado até" da regra corta esse valor;
- box: a soma na loja dos produtos que vêm no box (a mesma conta de Financeiro › Preço dos boxes › Valor na loja)
  comparada com a mensalidade da modalidade escolhida. Só entra se a soma for maior.

Configuração em um parâmetro só (`club_advantage`), editado em /admin › Campanhas e cupons › Vantagem do Club.
"""
from __future__ import annotations

from datetime import timedelta

from django.core.cache import cache
from django.db.models import Avg, Count
from django.utils import timezone
from rest_framework import permissions
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.response import Response

from apps.core.exceptions import DomainError
from apps.core.models import OperationalSetting
from apps.core.services import Roles, audit, get_setting, has_role, require_role

SETTING_KEY = "club_advantage"
CACHE_KEY = "club-advantage:v1"
CACHE_SECONDS = 300
ORDERS_WINDOW_DAYS = 90
MIN_ORDERS_FOR_AVERAGE = 5
SHIPPING_BASES = ("orders", "fixed", "off")

DEFAULTS: dict = {
    "enabled": True,
    "title": "Quanto você economiza sendo da Vila",
    "subtitle": ("Conte o que você costuma comprar para o seu cão. A conta usa os preços de hoje da loja, "
                 "o preço de membro de cada produto e o frete grátis do Club."),
    "shipping_basis": "orders",
    "shipping_fixed_cents": None,  # vazio = frete de reserva de Configurações › Frete
    "orders_per_month_default": 1,
    "spend_defaults": {},  # slug do departamento → gasto mensal sugerido (centavos)
    "spend_default_cents": 10000,
    "spend_max_cents": 60000,
    "include_box_value": True,
    "show_in_cart": True,
    "show_in_product": True,
    "highlight_count": 6,
}


def config() -> dict:
    stored = get_setting(SETTING_KEY) or {}
    out = dict(DEFAULTS)
    if isinstance(stored, dict):
        out.update({k: v for k, v in stored.items() if k in DEFAULTS})
    return out


# ----------------------------------------------------------------------------------------------- contas

def _store_skus():
    from apps.catalog.models import SKU, STORE_PURPOSES, Category

    return (SKU.objects.select_related("product", "product__category__parent", "stock")
            .filter(Category.store_visible_q("product__category__"), is_active=True, product__is_active=True,
                    sellable_in_store=True, purpose__in=STORE_PURPOSES, price_cents__isnull=False, price_cents__gt=0))


def _member_price(sku) -> int:
    """Preço de membro sem promoção: a vantagem do Club não pode depender de uma promoção que acaba."""
    if get_setting("subscriber_price_enabled") and sku.member_price_cents and sku.member_price_cents < sku.price_cents:
        return sku.member_price_cents
    return sku.price_cents


def department_discounts() -> list[dict]:
    """Desconto médio de membro por departamento, sobre a soma dos preços da loja dos produtos à venda."""
    from apps.catalog.models import Category
    from apps.catalog.originals import hide_categories

    depts = {d.pk: d for d in hide_categories(Category.objects.filter(parent__isnull=True, show_in_store=True,
                                                                         is_archived=False))}
    acc: dict[int, dict] = {}
    for sku in _store_skus():
        if sku.exclusive == "box" or sku.missing_sale_data():
            continue
        dept = sku.product.category.department
        if dept.pk not in depts:
            continue
        row = acc.setdefault(dept.pk, {"list": 0, "member": 0, "skus": 0, "with_member": 0, "best_pct": 0.0})
        member = _member_price(sku)
        row["list"] += sku.price_cents
        row["member"] += member
        row["skus"] += 1
        if member < sku.price_cents:
            row["with_member"] += 1
            row["best_pct"] = max(row["best_pct"], (sku.price_cents - member) / sku.price_cents)
    out = []
    for dept in sorted(depts.values(), key=lambda d: (d.sort, d.name)):
        row = acc.get(dept.pk)
        if not row:
            continue
        pct = (row["list"] - row["member"]) / row["list"] if row["list"] else 0.0
        out.append({"slug": dept.slug, "name": dept.name, "discount_pct": round(pct, 4),
                    "best_pct": round(row["best_pct"], 4), "skus": row["skus"], "skus_with_member_price": row["with_member"]})
    return out


def member_shipping_rules():
    from apps.orders.free_shipping import active_rules
    from apps.orders.models import FreeShippingRule

    return [r for r in active_rules() if r.audience == FreeShippingRule.Audience.MEMBERS]


def average_shipping() -> dict:
    """Frete cotado médio por pedido pago da loja nos últimos 90 dias."""
    from apps.orders.models import Order

    since = timezone.now() - timedelta(days=ORDERS_WINDOW_DAYS)
    agg = (Order.objects.filter(paid_at__gte=since, shipping_quoted_cents__gt=0)
           .aggregate(avg=Avg("shipping_quoted_cents"), n=Count("id")))
    return {"avg_cents": round(agg["avg"]) if agg["avg"] else None, "orders": agg["n"] or 0}


def _customer_condition(rule) -> str:
    """Condição da regra em linguagem de cliente (a frase do /admin fala com a equipe)."""
    from apps.notifications.services import money

    parts = []
    if rule.max_quote_cents is not None:
        parts.append(f"fretes de até {money(rule.max_quote_cents)}")
    if rule.min_merchandise_cents:
        parts.append(f"pedidos a partir de {money(rule.min_merchandise_cents)}")
    if rule.options == rule.Options.CHEAPEST:
        parts.append("na opção de entrega mais barata")
    if rule.cep_start and rule.cep_end:
        parts.append("em regiões selecionadas")
    return "vale para " + ", ".join(parts) if parts else "vale em todos os pedidos da loja"


def shipping_saving(cfg: dict) -> dict:
    """Quanto o membro deixa de pagar de frete por pedido, e de onde saiu o número."""
    rules = member_shipping_rules()
    fixed = cfg.get("shipping_fixed_cents") or int(get_setting("shipping_reserve_price_cents") or 0)
    orders = average_shipping()
    basis = cfg.get("shipping_basis") or "orders"
    if basis == "orders" and orders["avg_cents"] and orders["orders"] >= MIN_ORDERS_FOR_AVERAGE:
        per_order, source = orders["avg_cents"], "orders"
    else:
        per_order, source = fixed, ("fixed" if basis != "orders" else "fixed_fallback")
    conditions: list[str] = []
    best = 0
    for rule in rules:
        value = per_order if rule.max_quote_cents is None else min(per_order, rule.max_quote_cents)
        if value > best:
            best = value
            conditions = [_customer_condition(rule)]
    if basis == "off" or not rules:
        best = 0
    return {"per_order_cents": best, "estimate_cents": per_order, "source": source, "basis": basis,
            "members_rule": bool(rules), "conditions": conditions, "orders_sample": orders["orders"],
            "orders_avg_cents": orders["avg_cents"], "fixed_cents": fixed,
            "rules": [{"id": r.pk, "name": r.name, "describe": r.describe()} for r in rules]}


def plans_value() -> list[dict]:
    from apps.backoffice.box_advantage import composition_values
    from apps.plans.models import Plan

    out = []
    for plan in Plan.objects.filter(is_active=True).order_by("sort"):
        offer = plan.current_offer()
        if offer is None or not offer.price_cents:
            continue
        prices = [{"months": row["commitment_months"], "price_cents": row["price_cents"]}
                  for row in plan.store_price_table(offer) if row["price_cents"]]
        if not prices:
            continue
        # Mesma conta da Vantagem comercial do box no /admin (decisão D5, 21/12/2026): preço público regular dos
        # produtos do box, sem frete. Comparação parcial (exclusivo ou vaga sem preço) não vira economia anunciada.
        try:
            value = composition_values(plan)
        except Exception:  # noqa: BLE001 — sem composição ou estoque, o box só fica sem o valor na loja
            value = {"public": None, "partial": {"public": ["?"]}}
        pub = value.get("public")
        store = pub["avg"] if pub and not value["partial"].get("public") else None
        out.append({"code": plan.code, "name": plan.name, "tagline": plan.tagline, "highlight": plan.highlight,
                    "prices": prices, "store_value_cents": store or None})
    return out


def highlights(count: int) -> list[dict]:
    """Produtos com a maior diferença em reais entre o preço da loja e o de membro (para "o que você deixa na mesa")."""
    if count <= 0:
        return []
    rows = []
    for sku in _store_skus().prefetch_related("product__images"):
        if sku.exclusive == "box" or not sku.is_sellable():
            continue
        member = _member_price(sku)
        if member >= sku.price_cents:
            continue
        rows.append((sku.price_cents - member, sku, member))
    rows.sort(key=lambda r: -r[0])
    out, seen = [], set()
    for diff, sku, member in rows:
        if sku.product_id in seen:
            continue
        seen.add(sku.product_id)
        gallery = sku.product.gallery
        out.append({"sku_id": sku.pk, "product_slug": sku.product.slug, "name": sku.display_name,
                    "image": gallery[0] if gallery else None, "list_price_cents": sku.price_cents,
                    "member_price_cents": member, "saving_cents": diff})
        if len(out) >= count:
            break
    return out


def public_payload(cfg: dict | None = None) -> dict:
    cfg = cfg or config()
    from apps.orders.pricing import recurring_discount_rate

    depts = department_discounts()
    defaults = cfg.get("spend_defaults") or {}
    for d in depts:
        d["default_spend_cents"] = int(defaults.get(d["slug"], 0) or 0)
    if depts and not any(d["default_spend_cents"] for d in depts):
        # sem sugestão cadastrada: começa com um gasto no departamento de maior desconto
        top = max(depts, key=lambda d: d["discount_pct"])
        top["default_spend_cents"] = int(cfg.get("spend_default_cents") or 0)
    ship = shipping_saving(cfg)
    return {
        "enabled": bool(cfg["enabled"]),
        "title": cfg["title"], "subtitle": cfg["subtitle"],
        "departments": depts,
        "shipping": {k: ship[k] for k in ("per_order_cents", "members_rule", "conditions")},
        "plans": [p if cfg["include_box_value"] else {**p, "store_value_cents": None} for p in plans_value()],
        "include_box_value": bool(cfg["include_box_value"]),
        "recurring_discount_rate": recurring_discount_rate(),
        "member_price_enabled": bool(get_setting("subscriber_price_enabled")),
        "orders_per_month_default": int(cfg["orders_per_month_default"] or 1),
        "spend_max_cents": int(cfg["spend_max_cents"] or 60000),
        "show_in_cart": bool(cfg["show_in_cart"]),
        "show_in_product": bool(cfg["show_in_product"]),
        "highlights": highlights(int(cfg["highlight_count"] or 0)),
    }


def _cache_key(member_price: bool) -> str:
    return f"{CACHE_KEY}:{int(member_price)}"


def cached_public_payload() -> dict:
    # A chave do preço de membro entra na chave do cache: ligar ou desligar vale na hora, em todos os processos.
    member_price = bool(get_setting("subscriber_price_enabled"))
    key = _cache_key(member_price)
    data = cache.get(key)
    if data is None:
        data = public_payload()
        if data["member_price_enabled"] != member_price:
            return data  # trocaram a chave durante a conta: não guarda a resposta no estado errado
        cache.set(key, data, CACHE_SECONDS)
    return data


@api_view(["GET"])
@authentication_classes([])
@permission_classes([permissions.AllowAny])
def public_club_advantage(request):
    data = cached_public_payload()
    if not data["enabled"]:
        # a loja usa este aviso mesmo sem a calculadora, para não anunciar preço de membro desligado
        return Response({"enabled": False, "member_price_enabled": data["member_price_enabled"]})
    return Response(data)


# ----------------------------------------------------------------------------------------------- /admin

def _warnings(payload: dict, ship: dict) -> list[str]:
    out = []
    if not payload["member_price_enabled"]:
        out.append("O preço de membro está desligado em Configurações: a calculadora não aparece na loja.")
    without = [d["name"] for d in payload["departments"] if not d["skus_with_member_price"]]
    if without:
        out.append("Sem nenhum produto com preço de membro: " + ", ".join(without)
                   + ". Esses departamentos aparecem com 0% de economia.")
    if not ship["members_rule"]:
        out.append("Não há regra de frete grátis \"só membros do Club\" ativa (Configurações › Frete). "
                   "Sem ela, o frete não entra na conta e o carrinho não promete frete grátis.")
    if ship["source"] == "fixed_fallback":
        out.append(f"Ainda há poucos pedidos pagos nos últimos {ORDERS_WINDOW_DAYS} dias ({ship['orders_sample']}). "
                   "Até chegar a 5, o frete usa o valor fixo.")
    if payload["include_box_value"] and any(p["store_value_cents"] is None for p in payload["plans"]):
        out.append("Algum box está sem valor na loja (composição sem produtos com preço). Ele aparece sem essa parte.")
    return out


def _admin_payload(request) -> dict:
    cfg = config()
    payload = public_payload(cfg)
    ship = shipping_saving(cfg)
    return {"config": cfg, "preview": payload, "shipping": ship, "warnings": _warnings(payload, ship),
            "can_edit": has_role(request.user, Roles.GESTOR, Roles.FINANCEIRO)}


def _clean(data: dict, current: dict) -> dict:
    out = dict(current)
    for key in ("enabled", "include_box_value", "show_in_cart", "show_in_product"):
        if key in data:
            if not isinstance(data[key], bool):
                raise DomainError("Valor inválido.")
            out[key] = data[key]
    for key, limit in (("title", 90), ("subtitle", 300)):
        if key in data:
            text = str(data[key] or "").strip()
            if not text:
                raise DomainError("Título e texto da calculadora não podem ficar vazios.")
            out[key] = text[:limit]
    if "shipping_basis" in data:
        if data["shipping_basis"] not in SHIPPING_BASES:
            raise DomainError("Base do frete inválida.")
        out["shipping_basis"] = data["shipping_basis"]

    def cents(value, lo, hi, label):
        if value in (None, ""):
            return None
        if isinstance(value, bool) or not isinstance(value, int) or not lo <= value <= hi:
            raise DomainError(f"{label}: valor fora do limite.")
        return value

    if "shipping_fixed_cents" in data:
        out["shipping_fixed_cents"] = cents(data["shipping_fixed_cents"], 0, 50000, "Frete fixo")
    if "spend_default_cents" in data:
        out["spend_default_cents"] = cents(data["spend_default_cents"], 0, 500000, "Gasto sugerido") or 0
    if "spend_max_cents" in data:
        out["spend_max_cents"] = cents(data["spend_max_cents"], 5000, 500000, "Gasto máximo") or DEFAULTS["spend_max_cents"]
    if "orders_per_month_default" in data:
        out["orders_per_month_default"] = cents(data["orders_per_month_default"], 1, 8, "Pedidos por mês") or 1
    if "highlight_count" in data:
        n = cents(data["highlight_count"], 0, 12, "Produtos em destaque")
        out["highlight_count"] = n or 0
    if "spend_defaults" in data:
        raw = data["spend_defaults"]
        if not isinstance(raw, dict):
            raise DomainError("Gastos sugeridos inválidos.")
        out["spend_defaults"] = {str(k)[:60]: cents(v, 0, 500000, "Gasto sugerido") or 0 for k, v in raw.items()}
    return out


@api_view(["GET", "PATCH"])
def admin_club_advantage(request):
    require_role(request.user, *Roles.ALL)
    if request.method == "PATCH":
        require_role(request.user, Roles.GESTOR, Roles.FINANCEIRO)
        new = _clean(request.data or {}, config())
        obj, _ = OperationalSetting.objects.update_or_create(
            key=SETTING_KEY, defaults={"value": new, "description": "Calculadora e vantagem do Club na loja"})
        audit(request.user, "setting_changed", obj, changes={"value": new})
        cache.delete_many([_cache_key(True), _cache_key(False)])
    return Response(_admin_payload(request))
