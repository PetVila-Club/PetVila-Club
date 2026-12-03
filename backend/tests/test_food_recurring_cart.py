"""Ração como opção do pedido: "receber todo mês" no carrinho, com desconto de recorrência do /admin."""

import uuid

import pytest

from apps.catalog.models import SKU
from apps.core.models import OperationalSetting
from apps.orders.models import ShippingZone
from apps.subscriptions.models import Subscription


@pytest.fixture
def foods(seeded):
    return list(SKU.objects.filter(product__is_recurring_food=True, is_active=True).order_by("pk")[:2])


def _set(key, value):
    OperationalSetting.objects.update_or_create(key=key, defaults={"value": value})


def test_quote_applies_recurring_discount_and_single_shipping(auth, tutor, foods):
    _set("food_recurring_discount_rate", 0.10)
    a, b = foods
    cep = tutor.addresses.first().cep
    res = auth(tutor).post("/api/v1/checkout/food/quote/", {
        "items": [{"sku_id": a.pk, "quantity": 2}, {"sku_id": b.pk, "quantity": 1}], "cep": cep}, format="json")
    assert res.status_code == 200, res.json()
    data = res.json()
    assert data["discount_rate"] == 0.10
    first = data["lines"][0]
    assert first["unit_price_cents"] == a.price_cents - round(a.price_cents * 0.10)
    assert first["total_cents"] == 2 * first["unit_price_cents"]
    zone = ShippingZone.for_cep(cep.replace("-", ""))
    merch = sum(line["total_cents"] for line in data["lines"])
    expected_ship = 0 if zone.free_above_cents and merch >= zone.free_above_cents else zone.price_cents
    assert data["shipping_cents"] == expected_ship
    assert data["total_per_delivery_cents"] == merch + expected_ship
    assert data["can_checkout"]


def test_cart_recurring_items_become_monthly_subscriptions(auth, tutor, foods):
    _set("food_recurring_discount_rate", 0.15)
    client = auth(tutor)
    a, b = foods
    address = tutor.addresses.first()
    items = [{"sku_id": a.pk, "quantity": 1}, {"sku_id": b.pk, "quantity": 3}]
    quote = client.post("/api/v1/checkout/food/quote/", {"items": items, "cep": address.cep}, format="json").json()
    key = uuid.uuid4().hex
    body = {"items": items, "address_id": address.pk, "billing_type": "CREDIT_CARD",
            "expected_total_cents": quote["total_per_delivery_cents"], "accept_terms": True}
    res = client.post("/api/v1/checkout/food/", body, format="json", HTTP_IDEMPOTENCY_KEY=key)
    assert res.status_code == 201, res.json()
    subs = Subscription.objects.filter(user=tutor, kind="food").order_by("pk")
    assert subs.count() == 2
    assert all(s.frequency_days == 30 for s in subs)
    assert [s.price_cents for s in subs] == [line["total_cents"] for line in quote["lines"]]
    # frete do grupo cobrado uma vez só
    assert [s.shipping_cents for s in subs] == [quote["shipping_cents"], 0]
    assert subs[0].accepted_terms["recurring_discount_rate"] == 0.15
    # repetir a mesma compra não duplica
    again = client.post("/api/v1/checkout/food/", body, format="json", HTTP_IDEMPOTENCY_KEY=key)
    assert again.status_code == 201
    assert Subscription.objects.filter(user=tutor, kind="food").count() == 2


def test_cart_recurring_rejects_pix_and_stale_total(auth, tutor, foods):
    client = auth(tutor)
    address = tutor.addresses.first()
    items = [{"sku_id": foods[0].pk, "quantity": 1}]
    base = {"items": items, "address_id": address.pk, "expected_total_cents": 1, "accept_terms": True}
    pix = client.post("/api/v1/checkout/food/", {**base, "billing_type": "PIX"}, format="json", HTTP_IDEMPOTENCY_KEY="k1")
    assert pix.json()["code"] == "billing_not_allowed"
    stale = client.post("/api/v1/checkout/food/", {**base, "billing_type": "CREDIT_CARD"}, format="json", HTTP_IDEMPOTENCY_KEY="k2")
    assert stale.status_code == 409 and stale.json()["code"] == "total_changed"
    assert not Subscription.objects.filter(user=tutor).exists()


def test_non_food_cannot_be_recurring(auth, tutor, seeded):
    toy = SKU.objects.filter(product__is_recurring_food=False, price_cents__isnull=False).first()
    res = auth(tutor).post("/api/v1/checkout/food/quote/", {"items": [{"sku_id": toy.pk, "quantity": 1}]}, format="json")
    assert not res.json()["can_checkout"]
    assert "recorrência" in res.json()["problems"][0]


def test_store_quote_and_product_expose_recurring_price(api, seeded, foods):
    _set("food_recurring_discount_rate", 0.20)
    sku = foods[0]
    line = api.post("/api/v1/checkout/quote/", {"items": [{"sku_id": sku.pk, "quantity": 1}]}, format="json").json()["lines"][0]
    assert line["recurring_unit_price_cents"] == sku.price_cents - round(sku.price_cents * 0.20)
    product = api.get(f"/api/v1/catalog/products/{sku.product.slug}/").json()
    assert product["recurring_discount_rate"] == 0.20
    assert next(s for s in product["skus"] if s["id"] == sku.pk)["recurring_price_cents"] == line["recurring_unit_price_cents"]


def test_member_price_and_recurring_discount_can_stack_or_not(seeded, foods):
    from apps.orders.pricing import recurring_unit_price

    sku = next(s for s in SKU.objects.filter(product__is_recurring_food=True)
               if s.member_price_cents and s.member_price_cents < s.price_cents)
    _set("food_recurring_discount_rate", 0.10)
    _set("food_recurring_discount_with_member_price", True)
    assert recurring_unit_price(sku, True) == sku.member_price_cents - round(sku.member_price_cents * 0.10)
    _set("food_recurring_discount_with_member_price", False)
    assert recurring_unit_price(sku, True) == min(sku.member_price_cents, sku.price_cents - round(sku.price_cents * 0.10))


def test_admin_edits_recurring_discount(auth, staff, seeded):
    gestor = auth(staff["gestor"])
    res = gestor.patch("/api/v1/admin/recurring-food/", {"discount_rate": 0.12, "with_member_price": False}, format="json")
    assert res.status_code == 200, res.json()
    assert res.json()["discount_rate"] == 0.12 and res.json()["with_member_price"] is False
    assert res.json()["skus"], "lista as rações que podem virar recorrência"
    too_high = gestor.patch("/api/v1/admin/recurring-food/", {"discount_rate": 0.8}, format="json")
    assert too_high.status_code == 400
    curador = auth(staff["curador"])
    assert curador.get("/api/v1/admin/recurring-food/").status_code == 200
    assert curador.patch("/api/v1/admin/recurring-food/", {"discount_rate": 0.05}, format="json").status_code == 403


def test_new_food_product_in_admin_can_be_recurring_by_default(auth, staff, seeded):
    from apps.catalog.models import Category, Product, StoreCategory

    seca = StoreCategory.objects.get(slug="racao-seca")
    res = auth(staff["gestor"]).post("/api/v1/admin/products/", {
        "name": "Ração Nova", "category": Category.objects.first().pk, "store_category": seca.pk,
        "is_recurring_food": False}, format="json")
    assert res.status_code == 201, res.json()
    assert Product.objects.get(pk=res.json()["id"]).is_recurring_food


def test_food_quote_offers_club_with_bigger_discount(auth, tutor, foods):
    """Funil: quem leva só a ração todo mês vê que, no Club, a mesma ração sai ainda mais barata."""
    _set("food_recurring_discount_rate", 0.10)
    sku = next(s for s in SKU.objects.filter(product__is_recurring_food=True)
               if s.member_price_cents and s.member_price_cents < s.price_cents)
    data = auth(tutor).post("/api/v1/checkout/food/quote/", {"items": [{"sku_id": sku.pk, "quantity": 1}]}, format="json").json()
    assert data["subscriber"] is False
    assert data["club_offer"] and data["club_offer"]["plan_code"]
    assert data["member_merchandise_cents"] < data["merchandise_cents"]
    assert data["club_savings_cents"] == data["merchandise_cents"] - data["member_merchandise_cents"]
