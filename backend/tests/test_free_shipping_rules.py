"""Regras de frete grátis da loja (ex.: frete cotado até R$ 15 sai grátis), no checkout, no pedido e no DRE."""

from datetime import date, timedelta

from django.core.cache import cache
from django.utils import timezone

from apps.orders.models import FreeShippingRule, Order

from .conftest import webhook
from .test_backoffice import checkout, sku
from .test_melhorenvio import _quote, fake_me  # noqa: F401  (fixture)


def _rule(**kw):
    data = {"name": "Frete até R$ 15 grátis", "max_quote_cents": 1500}
    data.update(kw)
    return FreeShippingRule.objects.create(**data)


def test_rule_up_to_15_makes_only_cheap_options_free(auth, tutor, fake_me):  # noqa: F811
    fake_me.with_jadlog = True  # Jadlog 15,00 · PAC 19,90 · SEDEX 31,50
    _rule()
    quote = _quote(auth(tutor), sku("bolinha-vila"))
    by_id = {o["id"]: o for o in quote["shipping_options"]}
    assert by_id[3]["free"] and by_id[3]["price_cents"] == 0 and by_id[3]["full_price_cents"] == 1500
    assert not by_id[1]["free"] and by_id[1]["price_cents"] == 1990
    assert not by_id[2]["free"]
    assert quote["shipping_service_id"] == 3 and quote["shipping_cents"] == 0
    assert quote["shipping_quoted_cents"] == 1500 and quote["free_shipping_rule"] == "Frete até R$ 15 grátis"

    # cliente escolhe o PAC: paga o frete normal
    pac = _quote(auth(tutor), sku("bolinha-vila"), service=1)
    assert pac["shipping_cents"] == 1990 and pac["free_shipping_rule"] == ""


def test_rule_above_quote_does_nothing_and_paused_rule_is_ignored(auth, tutor, fake_me):  # noqa: F811
    _rule(max_quote_cents=1000)
    _rule(name="Pausada", max_quote_cents=5000, is_active=False)
    _rule(name="Vencida", max_quote_cents=5000, ends_on=timezone.localdate() - timedelta(days=1))
    quote = _quote(auth(tutor), sku("bolinha-vila"))
    assert quote["shipping_cents"] == 1990 and not any(o["free"] for o in quote["shipping_options"])


def test_cheapest_only_and_min_order(auth, tutor, fake_me):  # noqa: F811
    _rule(name="Grátis acima de R$ 1", max_quote_cents=None, min_merchandise_cents=100, options="cheapest")
    quote = _quote(auth(tutor), sku("bolinha-vila"))
    assert [o["free"] for o in quote["shipping_options"]] == [True, False]


def test_order_records_quote_and_dre_counts_absorbed_freight(auth, api, tutor, staff, fake_me):  # noqa: F811
    _rule(max_quote_cents=2000)  # PAC 19,90 grátis
    client = auth(tutor)
    product = sku("bolinha-vila")
    quote = _quote(client, product)
    assert quote["shipping_cents"] == 0
    response = checkout(client, tutor, [{"sku_id": product.pk, "quantity": 2}], quote["total_cents"],
                        shipping_service_id=quote["shipping_service_id"])
    assert response.status_code == 201, response.json()
    order = Order.objects.get(pk=response.json()["id"])
    assert (order.shipping_cents, order.shipping_quoted_cents, order.free_shipping_rule) == (0, 1990, "Frete até R$ 15 grátis")
    webhook(api, "PAYMENT_CONFIRMED", response.json()["payment"]["external_id"], "CONFIRMED")

    from apps.backoffice.finance import month_result

    r = month_result(timezone.localdate())
    assert r["store_freight"]["absorbed_cents"] == 1990 and r["store_freight"]["free_orders"] == 1
    variable = next(line for line in r["lines"] if line["key"] == "variable")
    assert any(i["name"].startswith("Frete das entregas da loja") and i["value_cents"] == 1990 for i in variable["items"])

    listed = auth(staff["gestor"]).get("/api/v1/admin/free-shipping-rules/").json()
    assert listed["rules"][0]["orders_30d"] == 1 and listed["rules"][0]["absorbed_30d_cents"] == 1990


def test_reserve_fallback_uses_rules(auth, tutor, fake_me):  # noqa: F811
    fake_me.quote_error = "fora do ar"
    cache.clear()
    client = auth(tutor)
    zone_quote = _quote(client, sku("bolinha-vila"))
    assert zone_quote["shipping_provider"] == "reserve"
    price = zone_quote["shipping_cents"]
    assert price > 0
    _rule(max_quote_cents=price)
    free = _quote(client, sku("bolinha-vila"))
    assert free["shipping_cents"] == 0 and free["shipping_quoted_cents"] == price and free["free_shipping_rule"]


def test_rule_conditions_unit():
    today = date(2026, 12, 11)
    rule = FreeShippingRule(name="x", max_quote_cents=1500, audience="members", cep_start="01000000",
                            cep_end="09999999", starts_on=date(2026, 12, 1), ends_on=date(2026, 12, 31))
    ok = dict(quote_cents=1500, cheapest=False, merchandise_cents=0, cep="04538-133", member=True, today=today)
    assert rule.matches(**ok)
    assert not rule.matches(**{**ok, "quote_cents": 1501})
    assert not rule.matches(**{**ok, "member": False})
    assert not rule.matches(**{**ok, "cep": "20000000"})
    assert not rule.matches(**{**ok, "today": date(2027, 1, 1)})
    assert "frete cotado até R$ 15,00" in rule.describe()


def test_admin_crud_and_validation(auth, staff, seeded):
    gestor = auth(staff["gestor"])
    base = "/api/v1/admin/free-shipping-rules/"
    bad = gestor.post(base, {"name": "Tudo grátis"}, format="json")
    assert bad.status_code == 400 and "condição" in str(bad.json())
    created = gestor.post(base, {"name": "Frete até R$ 15", "max_quote_cents": 1500}, format="json")
    assert created.status_code == 200, created.json()
    rule = created.json()["rules"][0]
    assert rule["in_effect"] and rule["options"] == "all"
    paused = gestor.patch(f"{base}{rule['id']}/", {"is_active": False}, format="json").json()["rules"][0]
    assert not paused["in_effect"]
    assert auth(staff["atendimento"]).post(base, {"name": "x", "max_quote_cents": 1}, format="json").status_code == 403
    assert gestor.delete(f"{base}{rule['id']}/").json()["rules"] == []


def test_no_carrier_means_cep_not_served(auth, tutor, fake_me):  # noqa: F811
    fake_me.calculate = lambda body: []
    cache.clear()
    quote = _quote(auth(tutor), sku("bolinha-vila"))
    assert not quote["can_checkout"] and "Ainda não entregamos" in quote["problems"][0]


def test_food_recurring_uses_melhorenvio_and_rules(auth, tutor, fake_me):  # noqa: F811
    from apps.catalog.models import SKU

    food = SKU.objects.filter(product__is_recurring_food=True, is_active=True).order_by("pk").first()
    assert food is not None
    client = auth(tutor)
    cep = tutor.addresses.first().cep
    paid = client.post("/api/v1/checkout/food/quote/", {"items": [{"sku_id": food.pk, "quantity": 1}], "cep": cep},
                       format="json").json()
    assert paid["shipping_cents"] == 1990 and paid["zone"] == "Correios PAC"  # mais barata do Melhor Envio
    _rule(max_quote_cents=2000)
    cache.clear()
    free = client.post("/api/v1/checkout/food/quote/", {"items": [{"sku_id": food.pk, "quantity": 1}], "cep": cep},
                       format="json").json()
    assert free["shipping_cents"] == 0 and free["free_shipping_rule"]
