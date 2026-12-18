"""Chaves do /admin para escolher os meios de pagamento da loja e da recorrência (18/12/2026)."""

import uuid

from apps.plans.models import Plan

from .test_store_checkout import checkout, quote, sku


def toggle(client, key, value):
    return client.patch(f"/api/v1/admin/settings/{key}/", {"value": value}, format="json")


def test_store_pix_can_be_turned_off(auth, api, tutor, staff):
    gestor = auth(staff["gestor"])
    assert toggle(gestor, "payment_store_pix_enabled", False).status_code == 200
    assert api.get("/api/health/").json()["billing"]["store"] == ["CREDIT_CARD"]
    client = auth(tutor)
    s = sku("bolinha-vila")
    q = quote(client, [{"sku_id": s.pk, "quantity": 1}])
    res = checkout(client, tutor, [{"sku_id": s.pk, "quantity": 1}], q["total_cents"])
    assert res.status_code == 400 and res.json()["code"] == "billing_not_allowed"
    assert "cartão de crédito" in res.json()["detail"]


def test_last_method_of_a_group_cannot_be_turned_off(auth, staff):
    gestor = auth(staff["gestor"])
    assert toggle(gestor, "payment_recurring_card_enabled", False).status_code == 200
    res = toggle(gestor, "payment_recurring_pix_enabled", False)
    assert res.status_code == 400 and res.json()["code"] == "last_payment_method"
    # a loja é um grupo separado
    assert toggle(gestor, "payment_store_card_enabled", False).status_code == 200


def test_recurring_card_off_only_pix_for_plans(auth, api, tutor, staff):
    toggle(auth(staff["gestor"]), "payment_recurring_card_enabled", False)
    assert api.get("/api/health/").json()["billing"]["recurring"] == ["PIX"]
    offer = Plan.objects.get(code="care").current_offer()
    body = {"plan": "care", "dog_ids": [tutor.dogs.get(name="Thor").pk], "address_id": tutor.addresses.first().pk,
            "commitment_months": 3, "offer_id": offer.pk, "accept_terms": True}
    client = auth(tutor)
    card = client.post("/api/v1/checkout/subscription/", {**body, "billing_type": "CREDIT_CARD"}, format="json",
                       HTTP_IDEMPOTENCY_KEY=uuid.uuid4().hex)
    assert card.status_code == 400 and card.json()["code"] == "billing_not_allowed"
    pix = client.post("/api/v1/checkout/subscription/", {**body, "billing_type": "PIX"}, format="json",
                      HTTP_IDEMPOTENCY_KEY=uuid.uuid4().hex)
    assert pix.status_code == 201
