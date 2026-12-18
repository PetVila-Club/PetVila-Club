"""Ração recorrente a cada 15 dias, todo mês ou a cada 60 dias, conforme liberado por ração no /admin (18/12/2026)."""

import uuid
from datetime import date

import pytest

from apps.catalog.models import SKU
from apps.subscriptions import services
from apps.subscriptions.models import Subscription


@pytest.fixture
def foods(seeded):
    return list(SKU.objects.filter(product__is_recurring_food=True, is_active=True).order_by("pk")[:2])


def _offer(sku, freqs):
    sku.product.recurring_frequencies = freqs
    sku.product.save(update_fields=["recurring_frequencies"])


def _contract(client, tutor, items, billing="CREDIT_CARD"):
    address = tutor.addresses.first()
    quote = client.post("/api/v1/checkout/food/quote/", {"items": items, "cep": address.cep}, format="json").json()
    res = client.post("/api/v1/checkout/food/", {
        "items": items, "address_id": address.pk, "billing_type": billing,
        "expected_total_cents": quote["total_per_delivery_cents"], "accept_terms": True,
    }, format="json", HTTP_IDEMPOTENCY_KEY=uuid.uuid4().hex)
    return quote, res


def test_new_food_defaults_to_monthly_only(seeded, foods):
    assert foods[0].product.offered_frequencies == [30]


def test_product_api_lists_offered_frequencies(api, foods):
    _offer(foods[0], [14, 30])
    data = api.get(f"/api/v1/catalog/products/{foods[0].product.slug}/").json()
    assert data["recurring_frequencies"] == [14, 30]


def test_biweekly_becomes_asaas_biweekly_subscription(auth, tutor, foods):
    a = foods[0]
    _offer(a, [14, 30])
    quote, res = _contract(auth(tutor), tutor, [{"sku_id": a.pk, "quantity": 1, "frequency_days": 14}])
    assert res.status_code == 201, res.json()
    assert quote["lines"][0]["frequency_days"] == 14
    sub = Subscription.objects.get(user=tutor, kind="food")
    assert sub.frequency_days == 14 and sub.accepted_terms["frequency_days"] == 14
    from apps.payments.asaas import get_client

    created = [c for name, c in get_client().calls if name == "create_subscription" and c["id"] == sub.asaas_subscription_id]
    assert created[0]["cycle"] == "BIWEEKLY"
    # renovação: próxima cobrança 14 dias depois da paga
    assert services.next_billing_after(sub, date(2027, 1, 1)) == date(2027, 1, 15)


def test_frequency_not_released_for_this_food_is_refused(auth, tutor, foods):
    a = foods[0]  # só mensal
    quote, res = _contract(auth(tutor), tutor, [{"sku_id": a.pk, "quantity": 1, "frequency_days": 14}])
    assert not quote["can_checkout"]
    assert "quinzenal" in quote["problems"][0]
    assert res.status_code == 400
    assert not Subscription.objects.filter(user=tutor).exists()


def test_without_frequency_uses_monthly_or_the_only_option(auth, tutor, foods):
    a, b = foods
    _offer(b, [14])
    quote, res = _contract(auth(tutor), tutor, [{"sku_id": a.pk, "quantity": 1}, {"sku_id": b.pk, "quantity": 1}])
    assert res.status_code == 201, res.json()
    freqs = dict(Subscription.objects.filter(user=tutor, kind="food").values_list("sku_id", "frequency_days"))
    assert freqs == {a.pk: 30, b.pk: 14}


def test_mixed_frequencies_pay_one_shipping_per_delivery(auth, tutor, foods):
    a, b = foods
    _offer(a, [14, 30])
    _offer(b, [14, 30])
    quote, res = _contract(auth(tutor), tutor, [{"sku_id": a.pk, "quantity": 1, "frequency_days": 14},
                                               {"sku_id": b.pk, "quantity": 1, "frequency_days": 30}])
    assert res.status_code == 201, res.json()
    assert [g["frequency_days"] for g in quote["groups"]] == [14, 30]
    assert quote["shipping_cents"] == sum(g["shipping_cents"] for g in quote["groups"])
    subs = {s.sku_id: s for s in Subscription.objects.filter(user=tutor, kind="food")}
    assert subs[a.pk].shipping_cents == quote["groups"][0]["shipping_cents"]
    assert subs[b.pk].shipping_cents == quote["groups"][1]["shipping_cents"]


def test_same_frequency_shares_shipping(auth, tutor, foods):
    a, b = foods
    _offer(a, [14])
    _offer(b, [14])
    quote, res = _contract(auth(tutor), tutor, [{"sku_id": a.pk, "quantity": 1, "frequency_days": 14},
                                               {"sku_id": b.pk, "quantity": 2, "frequency_days": 14}])
    assert res.status_code == 201, res.json()
    assert len(quote["groups"]) == 1
    ships = sorted(Subscription.objects.filter(user=tutor, kind="food").values_list("shipping_cents", flat=True))
    assert ships == [0, quote["shipping_cents"]]


def test_biweekly_by_pix_has_no_pix_auto(auth, tutor, foods):
    a = foods[0]
    _offer(a, [14])
    _, res = _contract(auth(tutor), tutor, [{"sku_id": a.pk, "quantity": 1, "frequency_days": 14}], billing="PIX")
    assert res.status_code == 201, res.json()
    sub = Subscription.objects.get(user=tutor, kind="food")
    assert sub.billing_type == "PIX" and sub.pix_auto_status == ""


def test_admin_edits_frequencies(auth, staff, foods):
    product = foods[0].product
    client = auth(staff["gestor"])
    ok = client.patch(f"/api/v1/admin/products/{product.pk}/", {"recurring_frequencies": [60, 14, 14]}, format="json")
    assert ok.status_code == 200, ok.json()
    product.refresh_from_db()
    assert product.recurring_frequencies == [14, 60]
    for bad in ([], [15], ["30"]):
        res = client.patch(f"/api/v1/admin/products/{product.pk}/", {"recurring_frequencies": bad}, format="json")
        assert res.status_code == 400, bad


def test_store_quote_line_tells_the_cart_which_frequencies(auth, tutor, foods):
    _offer(foods[0], [14, 30, 60])
    res = auth(tutor).post("/api/v1/checkout/quote/", {"items": [{"sku_id": foods[0].pk, "quantity": 1}]}, format="json")
    assert res.json()["lines"][0]["recurring_frequencies"] == [14, 30, 60]
