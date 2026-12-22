"""Frete no checkout da assinatura: o box é grátis, com a cotação real mais barata para aparecer riscada, e o prazo."""

from apps.catalog.models import SKU
from apps.core.models import OperationalSetting
from apps.orders.models import FreeShippingRule
from apps.plans.models import Plan
from apps.subscriptions import box_shipping, delivery_day

from .test_melhorenvio import fake_me  # noqa: F401  (fixture)

URL = "/api/v1/checkout/subscription/shipping/"


def _setting(key, value):
    OperationalSetting.objects.update_or_create(key=key, defaults={"value": value})


def _food():
    return SKU.objects.filter(product__is_recurring_food=True, is_active=True, price_cents__gt=0).first()


def test_box_shows_cheapest_real_quote_and_first_delivery_time(api, tutor, fake_me):  # noqa: F811
    _setting("delivery_prep_days_kit", 2)
    plan = Plan.objects.get(code="care")
    plan.box_weight_g = 350
    plan.save()
    cep = tutor.addresses.first().cep
    res = api.post(URL, {"plan": "care", "cep": cep}, format="json")
    assert res.status_code == 200, res.json()
    # PAC, a mais barata: 6 da transportadora + 1 de separação + 2 de montagem do box
    assert res.json() == {"box": {"quoted_cents": 1990, "service": "Correios PAC", "eta_days": 9}, "food": None}
    # cotado com a caixa cheia, e não com a caixa vazia
    product = [c[1] for c in fake_me.calls if c[0] == "calculate"][-1]["products"][0]
    assert product["weight"] == (350 + box_shipping.estimated_items_weight_g(plan)) / 1000
    assert box_shipping.estimated_items_weight_g(plan) > 0
    # o prazo mostrado é o mesmo que calcula as datas do dia de receber
    assert delivery_day.transit_days(cep, plan=plan) == 7


def test_without_quote_there_is_no_value_to_strike(api, tutor, fake_me):  # noqa: F811
    fake_me.quote_error = "fora do ar"
    box = api.post(URL, {"plan": "care", "cep": tutor.addresses.first().cep}, format="json").json()["box"]
    assert box["quoted_cents"] is None and box["service"] == ""
    assert box["eta_days"] == delivery_day.prep_days("kit") + delivery_day.reserve_transit_days()


def test_food_with_box_shows_the_freight_that_is_charged(auth, api, tutor, fake_me):  # noqa: F811
    sku, address = _food(), tutor.addresses.first()
    body = {"plan": "care", "cep": address.cep, "food": {"sku_id": sku.pk, "quantity": 2}}
    food = api.post(URL, body, format="json").json()["food"]
    assert (food["quoted_cents"], food["shipping_cents"]) == (1990, 1990)

    from apps.orders.pricing import recurring_unit_price

    client = auth(tutor)
    offer = Plan.objects.get(code="care").current_offer()
    res = client.post("/api/v1/checkout/subscription/", {
        "plan": "care", "dog_ids": [tutor.dogs.first().pk], "address_id": address.pk, "billing_type": "CREDIT_CARD",
        "commitment_months": (offer.commitment_options or [None])[0], "offer_id": offer.pk, "accept_terms": True,
        "food": {"sku_id": sku.pk, "quantity": 2, "expected_price_cents": recurring_unit_price(sku, True) * 2},
    }, format="json", HTTP_IDEMPOTENCY_KEY="frete-racao-1")
    assert res.status_code == 201, res.json()
    assert tutor.subscriptions.get(kind="food").shipping_cents == food["shipping_cents"]

    FreeShippingRule.objects.create(name="Frete até R$ 25", max_quote_cents=2500)
    food = api.post(URL, body, format="json").json()["food"]
    assert (food["quoted_cents"], food["shipping_cents"]) == (1990, 0)


def test_bad_input(api, tutor, fake_me):  # noqa: F811
    assert api.post(URL, {"plan": "care", "cep": "123"}, format="json").status_code == 400
    assert api.post(URL, {"plan": "nao-existe", "cep": "01310100"}, format="json").status_code == 400
    # ração inválida não derruba o frete do box
    res = api.post(URL, {"plan": "care", "cep": "01310100", "food": {"sku_id": 999999}}, format="json").json()
    assert res["food"] is None and res["box"]["quoted_cents"] == 1990


def test_recurring_food_quote_has_first_delivery_time(api, tutor, fake_me):  # noqa: F811
    _setting("delivery_prep_days_food", 1)
    sku = _food()
    body = {"items": [{"sku_id": sku.pk, "quantity": 1}], "cep": tutor.addresses.first().cep}
    group = api.post("/api/v1/checkout/food/quote/", body, format="json").json()["groups"][0]
    assert group["eta_days"] == 7
    assert group["first_eta_days"] == 7 + 1 + delivery_day.first_extra_days([sku])
