"""Vantagem de ser membro do Club (Felipe, 18/12/2026): calculadora pública e economia no carrinho/checkout.

Tudo vem da precificação real: desconto de membro por departamento, regra de frete grátis "só membros" e valor
do box na loja. A configuração fica em /admin › Campanhas e cupons › Vantagem do Club.
"""

from django.core.cache import cache

from apps.backoffice import club_advantage
from apps.catalog.models import SKU
from apps.orders.models import FreeShippingRule

from .test_backoffice import sku
from .test_box_value_exclusivos import _make_member
from .test_melhorenvio import _quote, fake_me  # noqa: F401  (fixture)


def _members_rule(**kw):
    data = {"name": "Frete grátis no Club", "audience": "members", "max_quote_cents": None, "min_merchandise_cents": 0}
    data.update(kw)
    return FreeShippingRule.objects.create(**data)


def _public(api):
    cache.clear()
    return api.get("/api/v1/club/advantage/").json()


def test_department_discount_is_weighted_by_store_price(seeded, api):
    data = _public(api)
    assert data["enabled"] and data["departments"]
    skus = [s for s in club_advantage._store_skus() if s.exclusive != "box" and not s.missing_sale_data()]
    for dept in data["departments"]:
        mine = [s for s in skus if s.product.category.department.slug == dept["slug"]]
        total = sum(s.price_cents for s in mine)
        member = sum(club_advantage._member_price(s) for s in mine)
        assert dept["skus"] == len(mine)
        assert abs(dept["discount_pct"] - round((total - member) / total, 4)) < 0.0001
    # sem sugestão cadastrada, o departamento de maior desconto começa com o gasto padrão
    assert sum(1 for d in data["departments"] if d["default_spend_cents"]) == 1


def test_member_price_off_zeroes_store_savings(seeded, api):
    from apps.core.models import OperationalSetting

    OperationalSetting.objects.update_or_create(key="subscriber_price_enabled", defaults={"value": False})
    data = _public(api)
    assert all(d["discount_pct"] == 0 for d in data["departments"])
    assert data["highlights"] == []


def test_shipping_counts_only_with_members_rule(seeded, api):
    assert _public(api)["shipping"]["per_order_cents"] == 0
    FreeShippingRule.objects.create(name="Todos", max_quote_cents=1500)  # regra para todos não é vantagem do Club
    assert _public(api)["shipping"]["per_order_cents"] == 0
    from apps.core.services import get_setting

    reserve = int(get_setting("shipping_reserve_price_cents"))
    _members_rule(max_quote_cents=reserve - 100)
    ship = _public(api)["shipping"]
    # poucos pedidos: vale o frete de reserva, cortado pelo limite da regra
    assert ship["members_rule"] and ship["per_order_cents"] == reserve - 100 and ship["conditions"]


def test_box_value_and_highlights(seeded, api):
    data = _public(api)
    assert {p["code"] for p in data["plans"]} >= {"care"}
    care = next(p for p in data["plans"] if p["code"] == "care")
    assert care["prices"] and all(p["price_cents"] for p in care["prices"])
    from apps.backoffice.box_advantage import composition_values
    from apps.plans.models import Plan

    # Decisão D5 (21/12/2026): a calculadora usa a mesma conta da Vantagem comercial do box: preço público, sem frete,
    # e nada quando a comparação é parcial.
    v = composition_values(Plan.objects.get(code="care"))
    assert care["store_value_cents"] == (v["public"]["avg"] if not v["partial"]["public"] else None)
    for h in data["highlights"]:
        assert h["member_price_cents"] < h["list_price_cents"]
        assert h["saving_cents"] == h["list_price_cents"] - h["member_price_cents"]
    savings = [h["saving_cents"] for h in data["highlights"]]
    assert savings == sorted(savings, reverse=True)


def test_admin_edits_config_and_disables(seeded, api, auth, staff):
    gestor = auth(staff["gestor"])
    got = gestor.get("/api/v1/admin/club-advantage/").json()
    assert got["can_edit"] and "warnings" in got and got["preview"]["departments"]
    assert any("frete grátis" in w for w in got["warnings"])
    slug = got["preview"]["departments"][0]["slug"]
    res = gestor.patch("/api/v1/admin/club-advantage/", {"title": "Sua economia na Vila", "shipping_basis": "fixed",
                                                         "shipping_fixed_cents": 2500, "spend_defaults": {slug: 15000},
                                                         "highlight_count": 2}, format="json")
    assert res.status_code == 200, res.json()
    assert res.json()["config"]["title"] == "Sua economia na Vila"
    _members_rule()
    data = _public(api)
    assert data["title"] == "Sua economia na Vila" and data["shipping"]["per_order_cents"] == 2500
    assert next(d for d in data["departments"] if d["slug"] == slug)["default_spend_cents"] == 15000
    assert len(data["highlights"]) <= 2

    bad = gestor.patch("/api/v1/admin/club-advantage/", {"shipping_basis": "x"}, format="json")
    assert bad.status_code == 400
    curador = auth(staff["curador"]).patch("/api/v1/admin/club-advantage/", {"enabled": False}, format="json")
    assert curador.status_code == 403
    gestor.patch("/api/v1/admin/club-advantage/", {"enabled": False}, format="json")
    assert _public(api) == {"enabled": False, "member_price_enabled": True}


def test_cart_shows_member_shipping_and_price_savings(auth, tutor, fake_me):  # noqa: F811
    product = sku("bolinha-vila")
    client = auth(tutor)
    before = _quote(client, product)
    assert before["club_advantage"]["shipping_cents"] == 0 and before["club_advantage"]["shipping_known"]
    _members_rule()
    quote = _quote(client, product)
    adv = quote["club_advantage"]
    assert not adv["member"] and quote["shipping_cents"] > 0
    assert adv["shipping_cents"] == quote["shipping_cents"]
    assert adv["price_cents"] == quote["club_savings_cents"]
    assert adv["total_cents"] == adv["price_cents"] + adv["shipping_cents"]

    _make_member(tutor)
    member_quote = _quote(client, product)
    madv = member_quote["club_advantage"]
    assert madv["member"] and member_quote["shipping_cents"] == 0
    assert madv["shipping_cents"] == member_quote["shipping_quoted_cents"]
    s = SKU.objects.get(pk=product.pk)
    if s.member_price_cents and s.member_price_cents < s.price_cents:
        assert madv["price_cents"] > 0


def test_quote_without_cep_has_no_shipping_saving(auth, tutor):
    client = auth(tutor)
    product = sku("bolinha-vila")
    _members_rule()
    quote = client.post("/api/v1/checkout/quote/", {"items": [{"sku_id": product.pk, "quantity": 1}]}, format="json").json()
    assert quote["club_advantage"]["shipping_cents"] == 0 and not quote["club_advantage"]["shipping_known"]
