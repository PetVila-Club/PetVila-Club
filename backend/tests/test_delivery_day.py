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


def ok_day():
    """Um dia que pode ser escolhido numa compra feita hoje (o último liberado)."""
    return dd.days_for_purchase()[-1]


def contract_kit(client, user, *, day=None, billing="CREDIT_CARD", no_day=False):
    day = None if no_day else (day or ok_day())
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


def test_offsets_and_days_allowed_by_purchase_date(seeded):
    # frete 5 dias úteis (7 corridos) + 2 de preparo do box (7 úteis = 11 corridos) + 2 de folga = cobra 13 dias antes
    assert dd.offsets("kit", 5) == {"ship": 7, "prep": 11, "billing": 13}
    assert dd.offsets("food", 5) == {"ship": 7, "prep": 10, "billing": 12}
    # regra do Felipe: compra no dia 18 → só dias a partir do 18; até o dia 5 → qualquer dia; depois do 25 → todos
    assert dd.days_for_purchase(date(2026, 12, 18)) == [20, 25]
    assert dd.days_for_purchase(date(2026, 12, 5)) == [5, 10, 15, 20, 25]
    assert dd.days_for_purchase(date(2026, 12, 28)) == [5, 10, 15, 20, 25]
    OperationalSetting.objects.update_or_create(key="delivery_min_days_after_purchase", defaults={"value": 7})
    assert dd.days_for_purchase(date(2026, 12, 18)) == [25]


def test_box_first_ships_now_and_chosen_day_starts_next_month(seeded):
    today = date(2026, 12, 18)
    opts = dd.options("kit", 5, today=today)
    assert opts["first_now"] and [d["day"] for d in opts["days"]] == [20, 25]
    row = opts["days"][1]
    # preparo do box 2 úteis + frete 5 = 7 úteis = 11 corridos
    assert row["first_delivery_on"] == date(2026, 12, 29)
    assert row["next_delivery_on"] == date(2027, 1, 25) and row["next_billing_on"] == date(2027, 1, 12)
    with pytest.raises(Exception):
        dd.check_day(5, "kit", today=today)


def test_food_first_ships_now_and_then_on_chosen_day(seeded):
    today = date(2026, 12, 18)
    opts = dd.options("food", 5, today=today)
    row = next(d for d in opts["days"] if d["day"] == 25)
    assert opts["first_now"] and row["charged_now"]
    # separação 1 dia útil + frete 5 = 6 úteis = 10 corridos
    assert row["first_delivery_on"] == date(2026, 12, 28)
    assert row["next_delivery_on"] == date(2027, 1, 25) and row["next_billing_on"] == date(2027, 1, 13)


def test_quinzenal_food_has_no_day(seeded):
    assert dd.supports("kit") and dd.supports("food", 30) and dd.supports("food", 60)
    assert not dd.supports("food", 14)
    assert dd.check_day(15, "food", 14) is None


def test_card_box_charges_now_then_realigns_next_charge(auth, api, tutor):
    res = contract_kit(auth(tutor), tutor)
    assert res.status_code == 201, res.json()
    data = res.json()["subscriptions"][0]
    sub = Subscription.objects.get(pk=data["id"])
    assert sub.delivery_day == ok_day() and sub.delivery_transit_days == dd.reserve_transit_days()
    assert data["delivery_day"] == ok_day()
    payment = Payment.objects.get(subscription=sub)
    assert payment.due_date == sub.next_billing_date == date.today()  # 1º box cobra e sai já
    cycle = payment.cycle
    assert 0 < (cycle.expected_delivery_on - date.today()).days <= 14
    webhook(api, "PAYMENT_RECEIVED", payment.external_id, "RECEIVED", subscription=sub.asaas_subscription_id)
    sub.refresh_from_db()
    nxt = dd.next_month_delivery(sub.delivery_day, "kit", sub.delivery_transit_days, today=date.today())
    assert nxt.day == ok_day() and nxt.month != date.today().month
    assert sub.next_billing_date == dd.schedule(nxt, "kit", sub.delivery_transit_days)["billing_on"]
    assert last_call("update_subscription")["nextDueDate"] == sub.next_billing_date.isoformat()


def test_pix_box_first_is_one_off_and_subscription_starts_aligned(auth, api, tutor):
    """Pix: nunca mudar a data depois (cancelaria o Pix Automático). 1ª entrega numa cobrança avulsa."""
    res = contract_kit(auth(tutor), tutor, billing="PIX")
    assert res.status_code == 201, res.json()
    sub = Subscription.objects.get(pk=res.json()["subscriptions"][0]["id"])
    payments = list(Payment.objects.filter(subscription=sub).order_by("pk"))
    first = payments[0]
    assert first.due_date == date.today() and first.cycle.number == 1
    created = [kw for call, kw in get_client().calls if call == "create_subscription"][-1]
    assert sub.next_billing_date > date.today()
    if len(payments) > 1:
        assert payments[1].due_date == sub.next_billing_date
    calls_before = len(get_client().calls)
    webhook(api, "PAYMENT_RECEIVED", first.external_id, "RECEIVED")
    sub.refresh_from_db()
    assert sub.status == "active"
    assert sub.next_billing_date == date.fromisoformat(sub.accepted_terms["realigned"])
    assert not [c for c, kw in get_client().calls[calls_before:] if c in ("update_subscription", "update_payment")]
    assert created["value_cents"] == sub.total_per_cycle_cents


def test_day_not_released_is_refused(auth, tutor):
    res = contract_kit(auth(tutor), tutor, day=7)
    assert res.status_code == 400
    assert "escolha um destes dias" in res.json()["detail"]


def test_without_day_keeps_billing_today(auth, tutor):
    res = contract_kit(auth(tutor), tutor, no_day=True)
    sub = Subscription.objects.get(pk=res.json()["subscriptions"][0]["id"])
    assert sub.delivery_day is None and sub.next_billing_date == date.today()


def test_disabled_feature_ignores_day(auth, tutor):
    OperationalSetting.objects.update_or_create(key="delivery_day_enabled", defaults={"value": False})
    res = contract_kit(auth(tutor), tutor)
    sub = Subscription.objects.get(pk=res.json()["subscriptions"][0]["id"])
    assert sub.delivery_day is None


def test_checkout_lists_days_with_first_delivery(api, tutor):
    res = api.post("/api/v1/checkout/delivery-days/", {"kind": "kit", "plan": "care", "cep": tutor.addresses.first().cep},
                   format="json")
    data = res.json()
    assert data["enabled"] and [d["day"] for d in data["days"]] == dd.days_for_purchase()
    assert all(d["first_delivery_on"] for d in data["days"])
    food = api.post("/api/v1/checkout/delivery-days/", {"kind": "food", "items": [{"sku_id": 1, "frequency_days": 14}]},
                    format="json").json()
    assert food["enabled"] is False


def _paid_sub(auth, api, tutor):
    res = contract_kit(auth(tutor), tutor)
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
    assert options["can_change"] and [d["day"] for d in options["days"]] == [5, 10, 15, 20, 25]
    new_day = 10 if sub.delivery_day != 10 else 15
    res = client.post(f"/api/v1/me/subscriptions/{sub.pk}/delivery-day/", {"day": new_day}, format="json")
    assert res.status_code == 200, res.json()
    body = res.json()
    sub.refresh_from_db()
    pending.refresh_from_db()
    assert sub.delivery_day == new_day
    new_due = date.fromisoformat(body["next_billing_on"])
    assert pending.due_date == new_due == sub.next_billing_date
    assert last_call("update_payment") == {"payment_id": "pay_next", "dueDate": new_due.isoformat()}
    assert date.fromisoformat(last_call("update_subscription")["nextDueDate"]) > new_due
    assert pending.cycle.expected_delivery_on.day == new_day
    # nunca duas cobranças muito próximas: pelo menos 20 dias depois da última paga
    paid = sub.cycles.filter(paid_at__isnull=False).first()
    assert (new_due - paid.billing_date).days >= 20
    assert sub.events.filter(kind="delivery_day_changed").exists()


def test_customer_cannot_pick_a_day_not_released_but_admin_can(auth, api, tutor, staff):
    sub = _paid_sub(auth, api, tutor)
    res = auth(tutor).post(f"/api/v1/me/subscriptions/{sub.pk}/delivery-day/", {"day": 12}, format="json")
    assert res.status_code == 400
    res = auth(staff["atendimento"]).post(f"/api/v1/admin/subscriptions/{sub.pk}/delivery_day/", {"day": 12}, format="json")
    assert res.status_code == 200, res.json()
    sub.refresh_from_db()
    assert sub.delivery_day == 12


def test_food_monthly_gets_day_and_biweekly_does_not(auth, tutor, seeded):
    sku = SKU.objects.filter(product__is_recurring_food=True, is_active=True).order_by("pk").first()
    sku.product.recurring_frequencies = [14, 30]
    sku.product.save(update_fields=["recurring_frequencies"])
    client = auth(tutor)
    address = tutor.addresses.first()
    for freq, expected in ((30, ok_day()), (14, None)):
        items = [{"sku_id": sku.pk, "quantity": 1, "frequency_days": freq}]
        quote = client.post("/api/v1/checkout/food/quote/", {"items": items, "cep": address.cep}, format="json").json()
        res = client.post("/api/v1/checkout/food/", {
            "items": items, "address_id": address.pk, "billing_type": "CREDIT_CARD", "delivery_day": ok_day(),
            "expected_total_cents": quote["total_per_delivery_cents"], "accept_terms": True,
        }, format="json", HTTP_IDEMPOTENCY_KEY=uuid.uuid4().hex)
        assert res.status_code == 201, res.json()
        sub = Subscription.objects.get(pk=res.json()["subscriptions"][0]["id"])
        assert sub.delivery_day == expected


def test_admin_configures_days_and_sees_agenda(auth, api, tutor, staff):
    chosen = _paid_sub(auth, api, tutor).delivery_day
    client = auth(staff["gestor"])
    res = client.patch("/api/v1/admin/delivery-days/", {"days": [10, 20, 28], "prep_days_kit": 3}, format="json")
    assert res.status_code == 200, res.json()
    data = res.json()
    assert data["days"] == [10, 20, 28] and data["prep_days_kit"] == 3
    assert [d["day"] for d in data["simulation"]["kit"]] == dd.days_for_purchase()
    assert data["agenda"]["by_day"] == [{"day": chosen, "kit": 1, "food": 0}]
    assert client.patch("/api/v1/admin/delivery-days/", {"days": [31]}, format="json").status_code == 400
    assert client.patch("/api/v1/admin/delivery-days/", {"days": []}, format="json").status_code == 400


@pytest.mark.parametrize("billing,expected", [(date(2027, 1, 2), date(2027, 1, 15)), (date(2027, 2, 1), date(2027, 2, 15)),
                                              (date(2027, 2, 28), date(2027, 3, 15))])
def test_delivery_for_billing_is_the_nearest_chosen_day(seeded, billing, expected):
    sub = Subscription(kind="kit", delivery_day=15, delivery_transit_days=5)
    assert dd.delivery_for_billing(sub, billing) == expected


def test_on_demand_food_adds_supplier_time_only_to_first_delivery(seeded):
    today = date(2026, 12, 18)
    late = dd.options("food", 5, today=today, first_extra=3)
    row = next(d for d in late["days"] if d["day"] == 25)
    # 1 de separação + 3 do fornecedor + 5 de frete = 9 úteis = 13 corridos; a próxima não soma nada
    assert row["first_delivery_on"] == date(2026, 12, 31)
    assert row["next_delivery_on"] == date(2027, 1, 25)


def test_food_second_charge_is_realigned_after_first_payment(auth, api, tutor, seeded):
    sku = SKU.objects.filter(product__is_recurring_food=True, is_active=True).order_by("pk").first()
    client = auth(tutor)
    address = tutor.addresses.first()
    items = [{"sku_id": sku.pk, "quantity": 1, "frequency_days": 30}]
    quote = client.post("/api/v1/checkout/food/quote/", {"items": items, "cep": address.cep}, format="json").json()
    res = client.post("/api/v1/checkout/food/", {
        "items": items, "address_id": address.pk, "billing_type": "CREDIT_CARD", "delivery_day": ok_day(),
        "expected_total_cents": quote["total_per_delivery_cents"], "accept_terms": True,
    }, format="json", HTTP_IDEMPOTENCY_KEY=uuid.uuid4().hex)
    sub = Subscription.objects.get(pk=res.json()["subscriptions"][0]["id"])
    assert sub.next_billing_date == date.today()  # 1ª ração cobra e sai já
    first = Payment.objects.get(subscription=sub)
    webhook(api, "PAYMENT_RECEIVED", first.external_id, "RECEIVED", subscription=sub.asaas_subscription_id)
    sub.refresh_from_db()
    cycle = first.cycle
    cycle.refresh_from_db()
    assert (cycle.expected_delivery_on - date.today()).days <= 14
    expected_next = dd.next_month_delivery(sub.delivery_day, "food", sub.delivery_transit_days, today=date.today())
    assert sub.next_billing_date == dd.schedule(expected_next, "food", sub.delivery_transit_days)["billing_on"]
    assert last_call("update_subscription")["nextDueDate"] == sub.next_billing_date.isoformat()
    assert sub.events.filter(kind="delivery_day_realigned").exists()


def test_first_payment_email_shows_aligned_next_charge(auth, api, tutor):
    """O aviso do 1º pagamento mostrava compra + 1 mês; deve mostrar a 2ª cobrança já alinhada (22/12/2026)."""
    from apps.notifications.models import OutboundEmail

    sub = _paid_sub(auth, api, tutor)
    cycle = sub.cycles.get(number=1)
    mail = OutboundEmail.objects.get(dedupe_key=f"cycle_paid:{cycle.pk}")  # 1º pagamento: "Assinatura ativada"
    assert mail.context["next_billing"] == sub.next_billing_date.strftime("%d/%m/%Y")
    assert sub.next_billing_date != dd._add_months(date.today(), 1, date.today().day)  # não é compra + 1 mês


def test_box_label_uses_a_carrier_that_meets_the_promised_time(auth, api, tutor):
    from apps.logistics import labels
    from apps.logistics.models import Shipment
    from apps.logistics.shipping import ShippingOption

    sub = _paid_sub(auth, api, tutor)
    sub.delivery_transit_days = 4
    sub.save(update_fields=["delivery_transit_days"])
    cycle = sub.cycles.get(number=1)
    shipment = Shipment(cycle=cycle, user=sub.user)

    def opt(id, price, eta):
        return ShippingOption(id=id, name=f"s{id}", company="c", picture="", price_cents=price, full_price_cents=price,
                              eta_days=eta)

    cheap_slow, mid, fast = opt(1, 1000, 8), opt(2, 1500, 4), opt(3, 3000, 2)
    assert labels.promised_option(shipment, [cheap_slow, mid, fast]).id == 2
    assert labels.promised_option(shipment, [cheap_slow, opt(4, 2000, 6)]).id == 4  # nenhuma chega: a mais rápida
    assert labels.default_service_id(shipment, [cheap_slow, mid, fast]) == 2
    shipment.label_service_id = 3  # escolha manual da Expedição vale
    assert labels.default_service_id(shipment, [cheap_slow, mid, fast]) == 3
    sub.delivery_day = None
    sub.save(update_fields=["delivery_day"])
    shipment.label_service_id = None
    assert labels.promised_option(Shipment(cycle=sub.cycles.get(number=1), user=sub.user), [cheap_slow, mid]) is None
