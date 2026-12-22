"""Margem do assinante na loja avulsa contando o frete grátis que a PetVila paga (Preço dos produtos)."""

from datetime import date

import pytest

from apps.backoffice import member_shipping, product_pricing
from apps.backoffice.models import CostItem
from apps.catalog.models import SKU
from apps.core.models import OperationalSetting
from apps.orders.models import FreeShippingRule

URL = "/api/v1/admin/pricing/products/"


@pytest.fixture
def store(seeded):
    FreeShippingRule.objects.all().delete()
    CostItem.objects.all().delete()
    CostItem.objects.create(name="Imposto", category="taxes", kind="percent_revenue", rate_bp=400,
                            starts_on=date.today().replace(day=1))
    OperationalSetting.objects.update_or_create(key="shipping_reserve_price_cents", defaults={"value": 2000})
    OperationalSetting.objects.update_or_create(key="subscriber_price_enabled", defaults={"value": True})


def _margin(price=10000, cost=5000, units=2.0, **kw):
    items = product_pricing._items()
    return member_shipping.margin(price_cents=price, cost_cents=cost, ctx=member_shipping.context(items, **kw),
                                  items=items, units=units, min_bp=1500)


def _plain(price, cost, units):
    return product_pricing.unit_breakdown(price_cents=price, cost_cents=cost, per_order_units=units)["contribution_cents"]


def test_no_rule_means_no_scenario(store):
    assert _margin() is None
    FreeShippingRule.objects.create(name="Para todos, desligada", max_quote_cents=1500, is_active=False)
    assert _margin() is None


def test_paused_members_rule_is_shown_as_not_live(store):
    paused = FreeShippingRule.objects.create(name="Membros", audience="members", is_active=False)
    items = product_pricing._items()
    ctx = member_shipping.context(items)
    assert ctx["live"] is False and [r["id"] for r in ctx["rules"]] == [paused.pk]
    assert _margin()["smallest"]["shipping_cents"] == 2000
    # com uma regra ligada, a desligada sai da conta; escolher uma regra na tela vence as duas
    on = FreeShippingRule.objects.create(name="Todos até 15", max_quote_cents=1500)
    ctx = member_shipping.context(items)
    assert ctx["live"] is True and [r["id"] for r in ctx["rules"]] == [on.pk]
    assert [r["id"] for r in member_shipping.context(items, rule_id=paused.pk)["rules"]] == [paused.pk]


def test_freight_split_between_average_and_smallest_order(store):
    FreeShippingRule.objects.create(name="Membros até 15", audience="members", max_quote_cents=1500)
    m = _margin()
    # sem pedidos: frete de reserva (R$ 20) cortado pelo limite da regra (R$ 15)
    assert m["order_shipping_cents"] == 1500
    assert m["average"]["shipping_cents"] == 750 and m["smallest"]["shipping_cents"] == 1500
    assert m["average"]["contribution_cents"] == _plain(10000, 5000, 2) - 750
    assert m["smallest"]["contribution_cents"] == _plain(10000, 5000, 1) - 1500


def test_minimum_order_limits_how_much_freight_a_product_carries(store):
    FreeShippingRule.objects.create(name="Membros acima de 200", audience="members", min_merchandise_cents=20000)
    m = _margin(price=2000, cost=1000)
    # R$ 20 de frete em um pedido de R$ 200: 10% do preço, mesmo que a média seja 2 produtos por pedido
    assert m["average"]["shipping_cents"] == m["smallest"]["shipping_cents"] == 200
    assert m["smallest"]["order_units"] == 10


def test_min_price_reaches_min_margin(store):
    for minimum in (None, 20000):
        FreeShippingRule.objects.all().delete()
        FreeShippingRule.objects.create(name="R", audience="members", min_merchandise_cents=minimum)
        price = _margin(price=3000, cost=1000)["min_price_cents"]
        assert abs(_margin(price=price, cost=1000)["average"]["contribution"] - 0.15) < 0.002


def test_registered_freight_is_not_counted_twice(store):
    FreeShippingRule.objects.create(name="Membros", audience="members", options="cheapest")
    CostItem.objects.create(name="Frete médio", category="logistics", kind="per_order", amount_cents=1200, operation="store",
                            starts_on=date.today().replace(day=1))
    assert _margin()["smallest"]["shipping_cents"] == 2000 - 1200


def test_list_and_simulation(store, auth, staff):
    sku = SKU.objects.filter(price_cents__gt=2000, cost_cents__gt=0, purpose="store_box", is_active=True,
                             product__is_active=True, product__is_originals=False).first()
    SKU.objects.filter(pk=sku.pk).update(cost_cents=1500, price_cents=2000, member_price_cents=1800, promo_price_cents=None)
    client = auth(staff["financeiro"])
    data = client.get(URL).json()
    assert data["member_shipping"]["live"] is False
    assert next(r for r in data["rows"] if r["id"] == sku.pk)["member_shipping"] is None

    FreeShippingRule.objects.create(name="Membros", audience="members", max_quote_cents=1500)
    data = client.get(URL).json()
    row = next(r for r in data["rows"] if r["id"] == sku.pk)
    assert row["member_shipping"]["price_cents"] == 1800
    assert row["member_shipping"]["average"]["contribution_cents"] < 0 < row["margins"]["member"]["contribution_cents"]
    assert data["summary"]["member_shipping_loss"] >= 1
    only = client.get(URL, {"level": "member_shipping_loss"}).json()["rows"]
    assert sku.pk in {r["id"] for r in only} and all(r["member_shipping"]["average"]["contribution_cents"] < 0 for r in only)

    three = client.get(URL, {"items_per_order": "3"}).json()
    assert next(r for r in three["rows"] if r["id"] == sku.pk)["member_shipping"]["average"]["shipping_cents"] == 500
    assert client.get(URL, {"items_per_order": "0"}).status_code == 400

    sim_url = f"{URL}{sku.pk}/simulate/"
    sim = client.post(sim_url, {"items_per_order": 3, "shipping_cents": 900}, format="json").json()
    [p] = sim["member_shipping_points"]
    assert p["average"]["shipping_cents"] == 300 and p["smallest"]["shipping_cents"] == 900
    assert client.post(sim_url, {"shipping_cents": -1}, format="json").status_code == 400

    FreeShippingRule.objects.all().delete()  # sem regra, ainda dá para simular um frete
    assert client.post(sim_url, {}, format="json").json()["member_shipping_points"] == []
    assert client.post(sim_url, {"shipping_cents": 900}, format="json").json()["member_shipping_points"]
