"""Dia de receber: o assinante escolhe o dia do mês e a cobrança/despacho são calculados a partir dele (18/12/2026)."""

import uuid
from datetime import date, timedelta

import pytest

from apps.catalog.models import SKU
from apps.core.models import OperationalSetting
from apps.payments.asaas import get_client
from apps.payments.models import Payment
from apps.plans.models import Plan
from apps.subscriptions import delivery_day as dd
from apps.subscriptions.models import Subscription

from .conftest import webhook


def contract_kit(client, user, *, day=15, billing="CREDIT_CARD"):
    offer = Plan.objects.get(code="care").current_offer()
    return client.post("/api/v1/checkout/subscription/", {
        "plan": "care", "dog_ids": [user.dogs.get(name="Thor").pk], "address_id": user.addresses.first().pk,
        "billing_type": billing, "commitment_months": 3, "offer_id": offer.pk, "accept_terms": True,
        "delivery_day": day,
    }, format="json", HTTP_IDEMPOTENCY_KEY=uuid.uuid4().hex)


def last_call(name):
    return [kw for call, kw in get_client().calls if call == name][-1]


def test_business_days_become_calendar_days_with_weekend_slack():
    assert [dd.calendar_days(n) for n in (0, 1, 3, 5, 6, 10)] == [0, 3, 5, 7, 10, 14]


def test_offsets_and_first_delivery(seeded):
    # frete 5 dias úteis (7 corridos) + 2 de preparo do box (7 úteis = 11 corridos) + 2 de folga = cobra 13 dias antes
    assert dd.offsets("kit", 5) == {"ship": 7, "prep": 11, "billing": 13}
    assert dd.offsets("food", 5) == {"ship": 7, "prep": 10, "billing": 12}
    today = date(2026, 12, 18)
    # dia 25: cobrança em 12/12 já passou → 25/01; dia 5: cobrança em 23/12 → 05/01
    assert dd.first_delivery(25, "kit", 5, not_before=today) == date(2027, 1, 25)
    assert dd.first_delivery(5, "kit", 5, not_before=today) == date(2027, 1, 5)
    opts = dd.options("kit", 5, today=today)
    assert [d["day"] for d in opts["days"]] == [5, 15, 25]
    assert opts["recommended"] == 5
    assert opts["days"][0]["first_billing_on"] == date(2026, 12, 23)


def test_quinzenal_food_has_no_day(seeded):
    assert dd.supports("kit") and dd.supports("food", 30) and dd.supports("food", 60)
    assert not dd.supports("food", 14)
    assert dd.check_day(15, "food", 14) is None


def test_contract_with_day_sends_aligned_due_date_to_asaas(auth, tutor):
    res = contract_kit(auth(tutor), tutor, day=15)
    assert res.status_code == 201, res.json()
    data = res.json()["subscriptions"][0]
    sub = Subscription.objects.get(pk=data["id"])
    assert sub.delivery_day == 15 and sub.delivery_transit_days == dd.reserve_transit_days()
    due = dd.first_billing(sub)
    assert sub.next_billing_date == due >= date.today()
    # a 1ª cobrança do Asaas já vence no dia alinhado ao dia 15
    payment = Payment.objects.get(subscription=sub)
    assert payment.due_date == due
    cycle = payment.cycle
    assert cycle.expected_delivery_on.day == 15
    assert cycle.ship_on == cycle.expected_delivery_on - timedelta(days=dd.calendar_days(sub.delivery_transit_days))
    assert data["delivery_day"] == 15


def test_day_not_released_is_refused(auth, tutor):
    res = contract_kit(auth(tutor), tutor, day=10)
    assert res.status_code == 400
    assert "5, 15, 25" in res.json()["detail"]


def test_without_day_keeps_billing_today(auth, tutor):
    res = contract_kit(auth(tutor), tutor, day=None)
    sub = Subscription.objects.get(pk=res.json()["subscriptions"][0]["id"])
    assert sub.delivery_day is None and sub.next_billing_date == date.today()


def test_disabled_feature_ignores_day(auth, tutor):
    OperationalSetting.objects.update_or_create(key="delivery_day_enabled", defaults={"value": False})
    res = contract_kit(auth(tutor), tutor, day=15)
    sub = Subscription.objects.get(pk=res.json()["subscriptions"][0]["id"])
    assert sub.delivery_day is None


def test_checkout_lists_days_with_first_delivery(api, tutor):
    res = api.post("/api/v1/checkout/delivery-days/", {"kind": "kit", "plan": "care", "cep": tutor.addresses.first().cep},
                   format="json")
    data = res.json()
    assert data["enabled"] and [d["day"] for d in data["days"]] == [5, 15, 25]
    assert all(d["first_delivery_on"] for d in data["days"])
    food = api.post("/api/v1/checkout/delivery-days/", {"kind": "food", "items": [{"sku_id": 1, "frequency_days": 14}]},
                    format="json").json()
    assert food["enabled"] is False


def _paid_sub(auth, api, tutor):
    res = contract_kit(auth(tutor), tutor, day=15)
    sub = Subscription.objects.get(pk=res.json()["subscriptions"][0]["id"])
    first = Payment.objects.get(subscription=sub)
    webhook(api, "PAYMENT_RECEIVED", first.external_id, "RECEIVED", subscription=sub.asaas_subscription_id)
    sub.refresh_from_db()
    return sub


def test_change_day_moves_pending_charge_and_next_due_date(auth, api, tutor):
    sub = _paid_sub(auth, api, tutor)
    assert sub.status == "active"
    # o Asaas já gerou a próxima cobrança (40 dias antes do vencimento)
    webhook(api, "PAYMENT_CREATED", "pay_next", "PENDING", subscription=sub.asaas_subscription_id,
            due_date=sub.next_billing_date.isoformat(), value=sub.total_per_cycle_cents / 100)
    pending = Payment.objects.get(external_id="pay_next")
    client = auth(tutor)
    options = client.get(f"/api/v1/me/subscriptions/{sub.pk}/delivery-day/").json()
    assert options["can_change"] and [d["day"] for d in options["days"]] == [5, 15, 25]
    res = client.post(f"/api/v1/me/subscriptions/{sub.pk}/delivery-day/", {"day": 25}, format="json")
    assert res.status_code == 200, res.json()
    body = res.json()
    sub.refresh_from_db()
    pending.refresh_from_db()
    assert sub.delivery_day == 25
    new_due = date.fromisoformat(body["next_billing_on"])
    assert pending.due_date == new_due == sub.next_billing_date
    assert last_call("update_payment") == {"payment_id": "pay_next", "dueDate": new_due.isoformat()}
    assert date.fromisoformat(last_call("update_subscription")["nextDueDate"]) > new_due
    assert pending.cycle.expected_delivery_on.day == 25
    # nunca duas cobranças muito próximas: pelo menos 20 dias depois da última paga
    paid = sub.cycles.filter(paid_at__isnull=False).first()
    assert (new_due - paid.billing_date).days >= 20
    assert sub.events.filter(kind="delivery_day_changed").exists()


def test_customer_cannot_pick_a_day_not_released_but_admin_can(auth, api, tutor, staff):
    sub = _paid_sub(auth, api, tutor)
    res = auth(tutor).post(f"/api/v1/me/subscriptions/{sub.pk}/delivery-day/", {"day": 10}, format="json")
    assert res.status_code == 400
    res = auth(staff["atendimento"]).post(f"/api/v1/admin/subscriptions/{sub.pk}/delivery_day/", {"day": 10}, format="json")
    assert res.status_code == 200, res.json()
    sub.refresh_from_db()
    assert sub.delivery_day == 10


def test_food_monthly_gets_day_and_biweekly_does_not(auth, tutor, seeded):
    sku = SKU.objects.filter(product__is_recurring_food=True, is_active=True).order_by("pk").first()
    sku.product.recurring_frequencies = [14, 30]
    sku.product.save(update_fields=["recurring_frequencies"])
    client = auth(tutor)
    address = tutor.addresses.first()
    for freq, expected in ((30, 5), (14, None)):
        items = [{"sku_id": sku.pk, "quantity": 1, "frequency_days": freq}]
        quote = client.post("/api/v1/checkout/food/quote/", {"items": items, "cep": address.cep}, format="json").json()
        res = client.post("/api/v1/checkout/food/", {
            "items": items, "address_id": address.pk, "billing_type": "CREDIT_CARD", "delivery_day": 5,
            "expected_total_cents": quote["total_per_delivery_cents"], "accept_terms": True,
        }, format="json", HTTP_IDEMPOTENCY_KEY=uuid.uuid4().hex)
        assert res.status_code == 201, res.json()
        sub = Subscription.objects.get(pk=res.json()["subscriptions"][0]["id"])
        assert sub.delivery_day == expected


def test_admin_configures_days_and_sees_agenda(auth, api, tutor, staff):
    _paid_sub(auth, api, tutor)
    client = auth(staff["gestor"])
    res = client.patch("/api/v1/admin/delivery-days/", {"days": [10, 20, 28], "prep_days_kit": 3}, format="json")
    assert res.status_code == 200, res.json()
    data = res.json()
    assert data["days"] == [10, 20, 28] and data["prep_days_kit"] == 3
    assert [d["day"] for d in data["simulation"]["kit"]] == [10, 20, 28]
    assert data["agenda"]["by_day"] == [{"day": 15, "kit": 1, "food": 0}]
    assert client.patch("/api/v1/admin/delivery-days/", {"days": [31]}, format="json").status_code == 400
    assert client.patch("/api/v1/admin/delivery-days/", {"days": []}, format="json").status_code == 400


@pytest.mark.parametrize("billing,expected", [(date(2027, 1, 2), date(2027, 1, 15)), (date(2027, 2, 1), date(2027, 2, 15)),
                                              (date(2027, 2, 28), date(2027, 3, 15))])
def test_delivery_for_billing_is_the_nearest_chosen_day(seeded, billing, expected):
    sub = Subscription(kind="kit", delivery_day=15, delivery_transit_days=5)
    assert dd.delivery_for_billing(sub, billing) == expected


def test_on_demand_food_adds_supplier_time_only_to_first_delivery(seeded):
    sku = SKU.objects.filter(product__is_recurring_food=True, is_active=True).first()
    today = date(2026, 12, 18)
    normal = dd.options("food", 5, today=today)
    late = dd.options("food", 5, today=today, first_extra=5)
    # dia 5: sem fornecedor, cobra 24/12 e entrega 05/01; com 5 dias úteis do fornecedor (7 corridos, 25/12) não dá
    assert normal["days"][0]["first_delivery_on"] == date(2027, 1, 5)
    assert late["days"][0]["first_delivery_on"] == date(2027, 2, 5)
    assert late["days"][1]["first_delivery_on"] == date(2027, 1, 15)
    sub = Subscription(kind="food", sku=sku, delivery_day=5, delivery_transit_days=5, frequency_days=30)
    # a renovação não soma nada: entrega prevista vem só do vencimento
    assert dd.delivery_for_billing(sub, date(2027, 1, 24)) == date(2027, 2, 5)
