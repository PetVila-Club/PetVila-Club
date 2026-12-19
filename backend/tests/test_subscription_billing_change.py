"""Forma de pagamento da assinatura: aviso de cartão recusado, cartão pela página do Asaas e cartão ↔ Pix."""

import uuid
from datetime import date, timedelta

import pytest

from apps.core.models import AuditLog, OperationalAlert
from apps.notifications.models import OutboundEmail
from apps.payments.asaas import get_client
from apps.payments.models import Payment
from apps.subscriptions.models import Cycle, Subscription, SubscriptionEvent

from .test_pix_automatico import contract_pix
from .test_subscription_flow import contract, pay_first_cycle

WEBHOOK = "/api/v1/payments/asaas/webhook/"


def send(api, event, sub, pid, status, due=None, billing="CREDIT_CARD"):
    payload = {"id": f"evt_{uuid.uuid4().hex[:10]}", "event": event, "payment": {
        "id": pid, "status": status, "subscription": sub.asaas_subscription_id, "billingType": billing,
        "value": sub.total_per_cycle_cents / 100, "dueDate": (due or date.today() + timedelta(days=30)).isoformat(),
        "externalReference": f"subscription:{sub.pk}"}}
    return api.post(WEBHOOK, payload, format="json", HTTP_ASAAS_ACCESS_TOKEN="test-webhook-token")


def active_card_sub(auth, api, tutor) -> Subscription:
    data = contract(auth(tutor), tutor, [tutor.dogs.get(name="Thor")]).json()["subscriptions"][0]
    assert pay_first_cycle(api, data).status_code == 200
    return Subscription.objects.get(pk=data["id"])


def billing(client, sub, **body):
    return client.post(f"/api/v1/me/subscriptions/{sub.pk}/billing/", body, format="json")


@pytest.fixture
def checkout_on(settings):
    settings.ASAAS_CARD_CHECKOUT = True


def pay_checkout(api, sub, *, last4="4242", status="CONFIRMED", created=True):
    """O cliente paga na página do Asaas: chegam PAYMENT_CREATED e PAYMENT_CONFIRMED da assinatura nova."""
    sub.refresh_from_db()
    first = get_client().pay_checkout(sub.asaas_checkout_id, last4=last4, status=status)
    if created:
        r = api.post(WEBHOOK, {"id": f"evt_{uuid.uuid4().hex[:10]}", "event": "PAYMENT_CREATED",
                               "payment": {**first, "status": "PENDING"}},
                     format="json", HTTP_ASAAS_ACCESS_TOKEN="test-webhook-token")
        assert r.status_code == 200
    if status != "PENDING":
        r = api.post(WEBHOOK, {"id": f"evt_{uuid.uuid4().hex[:10]}", "event": "PAYMENT_CONFIRMED", "payment": first},
                     format="json", HTTP_ASAAS_ACCESS_TOKEN="test-webhook-token")
        assert r.status_code == 200
    return first


# ---------------- Aviso na primeira recusa ----------------


def test_first_card_refusal_warns_customer_and_team_once(auth, api, tutor):
    sub = active_card_sub(auth, api, tutor)
    send(api, "PAYMENT_CREATED", sub, "pay_m2", "PENDING")
    res = send(api, "PAYMENT_CREDIT_CARD_CAPTURE_REFUSED", sub, "pay_m2", "PENDING")
    assert res.json()["result"] == "card_refused"
    sub.refresh_from_db()
    assert sub.status == "active"  # o Asaas ainda tenta de novo: não vira inadimplente
    assert sub.card_refused_at is not None
    assert OutboundEmail.objects.filter(kind="card_refused", user=tutor).count() == 1
    assert OperationalAlert.objects.filter(dedupe_key="card-refused:pay_m2").count() == 1
    # nova recusa da mesma cobrança (outra tentativa do Asaas) não repete o e-mail nem o alerta
    send(api, "PAYMENT_CREDIT_CARD_CAPTURE_REFUSED", sub, "pay_m2", "PENDING")
    assert OutboundEmail.objects.filter(kind="card_refused", user=tutor).count() == 1
    assert OperationalAlert.objects.filter(dedupe_key="card-refused:pay_m2").count() == 1
    mine = auth(tutor).get(f"/api/v1/me/subscriptions/{sub.pk}/").json()
    assert mine["card_refused_at"]
    # a nova tentativa passou: some o aviso e o ciclo é liberado
    send(api, "PAYMENT_CONFIRMED", sub, "pay_m2", "CONFIRMED")
    sub.refresh_from_db()
    assert sub.card_refused_at is None
    assert Cycle.objects.get(subscription=sub, number=2).paid_at is not None


def test_refusal_email_text(auth, api, tutor):
    sub = active_card_sub(auth, api, tutor)
    send(api, "PAYMENT_CREATED", sub, "pay_m2", "PENDING")
    send(api, "PAYMENT_CREDIT_CARD_CAPTURE_REFUSED", sub, "pay_m2", "PENDING")
    from apps.notifications.services import render

    email = OutboundEmail.objects.get(kind="card_refused")
    text, html = render(email)
    assert "recusado" in email.subject
    assert "/minha-vila/assinaturas" in text
    assert "Pix" in text


def test_refusal_on_order_or_paid_payment_is_ignored(auth, api, tutor):
    sub = active_card_sub(auth, api, tutor)
    first = sub.payments.get()
    res = send(api, "PAYMENT_CREDIT_CARD_CAPTURE_REFUSED", sub, first.external_id, "CONFIRMED")
    assert "card_refused" not in res.json()["result"]
    assert not OutboundEmail.objects.filter(kind="card_refused").exists()


def test_overdue_after_refusal_still_blocks_cycle(auth, api, tutor):
    sub = active_card_sub(auth, api, tutor)
    send(api, "PAYMENT_CREATED", sub, "pay_m2", "PENDING")
    send(api, "PAYMENT_CREDIT_CARD_CAPTURE_REFUSED", sub, "pay_m2", "PENDING")
    send(api, "PAYMENT_OVERDUE", sub, "pay_m2", "OVERDUE")
    sub.refresh_from_db()
    assert sub.status == "past_due"
    assert Cycle.objects.get(subscription=sub, number=2).status == "payment_failed"


# ---------------- 1ª mensalidade na página de assinatura do Asaas ----------------


def test_card_subscription_goes_to_asaas_checkout(auth, api, tutor, checkout_on):
    client = get_client()
    client.calls.clear()
    res = contract(auth(tutor), tutor, [tutor.dogs.get(name="Thor")])
    assert res.status_code == 201, res.json()
    data = res.json()["subscriptions"][0]
    sub = Subscription.objects.get(pk=data["id"])
    # nada de cartão na PetVila: só o checkout do Asaas, sem assinatura criada ainda
    assert [c[0] for c in client.calls if c[0] != "create_customer"] == ["create_checkout"]
    call = client.calls[-1][1]
    assert call["cycle"] == "MONTHLY" and call["value_cents"] == sub.total_per_cycle_cents
    assert call["external_reference"] == f"subscription:{sub.pk}"
    assert call["next_due_date"] == date.today()
    assert sub.asaas_subscription_id is None and sub.asaas_checkout_id and sub.status == "pending"
    pending = data["pending_payment"]
    assert pending["billing_type"] == "CREDIT_CARD" and pending["invoice_url"].endswith(sub.asaas_checkout_id)
    # pagou no Asaas: a assinatura nova é ligada mesmo sem externalReference, pelo cliente e valor
    first = pay_checkout(api, sub, last4="4242")
    sub.refresh_from_db()
    assert sub.asaas_subscription_id == first["subscription"]
    assert (sub.status, sub.card_last4, sub.asaas_checkout_id) == ("active", "4242", "")
    cycle = Cycle.objects.get(subscription=sub)
    assert cycle.number == 1 and cycle.paid_at is not None
    assert SubscriptionEvent.objects.filter(subscription=sub, kind="provider_subscription_created").exists()


def test_same_checkout_retry_reuses_the_open_page(auth, api, tutor, checkout_on):
    key = uuid.uuid4().hex
    first = contract(auth(tutor), tutor, [tutor.dogs.get(name="Thor")], key=key).json()["subscriptions"][0]
    again = contract(auth(tutor), tutor, [tutor.dogs.get(name="Thor")], key=key).json()["subscriptions"][0]
    assert first["pending_payment"]["invoice_url"] == again["pending_payment"]["invoice_url"]
    assert [c[0] for c in get_client().calls].count("create_checkout") >= 1
    assert Subscription.objects.filter(user=tutor).count() == 1


def test_two_dogs_two_checkouts_linked_in_order(auth, api, tutor, checkout_on):
    dogs = list(tutor.dogs.filter(is_active=True)[:2])
    assert len(dogs) == 2
    subs = [Subscription.objects.get(pk=d["id"]) for d in contract(auth(tutor), tutor, dogs).json()["subscriptions"]]
    a = pay_checkout(api, subs[0])
    b = pay_checkout(api, subs[1])
    for sub in subs:
        sub.refresh_from_db()
    assert {subs[0].asaas_subscription_id, subs[1].asaas_subscription_id} == {a["subscription"], b["subscription"]}
    assert all(s.status == "active" for s in subs)


def test_checkout_with_external_reference_links_directly(auth, api, tutor, checkout_on):
    sub = Subscription.objects.get(pk=contract(auth(tutor), tutor, [tutor.dogs.get(name="Thor")]).json()["subscriptions"][0]["id"])
    first = get_client().pay_checkout(sub.asaas_checkout_id)
    first.update(externalReference=f"subscription:{sub.pk}", customer="cus_outro", value=1)
    api.post(WEBHOOK, {"id": "evt_ref", "event": "PAYMENT_CONFIRMED", "payment": first}, format="json",
             HTTP_ASAAS_ACCESS_TOKEN="test-webhook-token")
    sub.refresh_from_db()
    assert sub.asaas_subscription_id == first["subscription"] and sub.status == "active"


def test_checkout_unavailable_falls_back_to_invoice(auth, api, tutor, checkout_on, monkeypatch):
    from apps.payments.asaas import AsaasError

    client = get_client()

    def broken(**kwargs):
        raise AsaasError("Checkout não habilitado", status=400)

    monkeypatch.setattr(client, "create_checkout", broken)
    res = contract(auth(tutor), tutor, [tutor.dogs.get(name="Thor")])
    assert res.status_code == 201, res.json()
    sub = Subscription.objects.get(pk=res.json()["subscriptions"][0]["id"])
    assert sub.asaas_subscription_id and not sub.asaas_checkout_id  # fatura do Asaas, como antes
    assert OperationalAlert.objects.filter(dedupe_key="asaas-checkout-unavailable").exists()


def test_unpaid_checkout_can_switch_to_pix(auth, api, tutor, checkout_on):
    sub = Subscription.objects.get(pk=contract(auth(tutor), tutor, [tutor.dogs.get(name="Thor")]).json()["subscriptions"][0]["id"])
    checkout = sub.asaas_checkout_id
    res = billing(auth(tutor), sub, billing_type="PIX")
    assert res.status_code == 200, res.json()
    sub.refresh_from_db()
    assert sub.billing_type == "PIX" and sub.asaas_subscription_id and not sub.asaas_checkout_id
    assert ("cancel_checkout", {"id": checkout}) in get_client().calls
    assert res.json()["subscription"]["pending_payment"]["billing_type"] == "PIX"


def test_cancel_drops_open_checkout(auth, api, tutor, checkout_on):
    sub = Subscription.objects.get(pk=contract(auth(tutor), tutor, [tutor.dogs.get(name="Thor")]).json()["subscriptions"][0]["id"])
    checkout = sub.asaas_checkout_id
    assert auth(tutor).post(f"/api/v1/me/subscriptions/{sub.pk}/cancel/", {}, format="json").status_code == 200
    assert ("cancel_checkout", {"id": checkout}) in get_client().calls


def test_food_recurring_card_goes_to_checkout(auth, api, tutor, checkout_on):
    from apps.catalog.models import SKU

    sku = SKU.objects.filter(product__is_recurring_food=True, is_active=True).order_by("pk").first()
    quote = auth(tutor).post("/api/v1/checkout/food/quote/", {"items": [{"sku_id": sku.pk, "quantity": 1}],
                                                              "cep": tutor.addresses.first().cep}, format="json").json()
    assert quote["can_checkout"], quote
    res = auth(tutor).post("/api/v1/checkout/food/", {
        "items": [{"sku_id": sku.pk, "quantity": 1}], "address_id": tutor.addresses.first().pk,
        "billing_type": "CREDIT_CARD", "expected_total_cents": quote["total_per_delivery_cents"], "accept_terms": True,
    }, format="json", HTTP_IDEMPOTENCY_KEY=uuid.uuid4().hex)
    assert res.status_code == 201, res.json()
    data = res.json()["subscriptions"][0]
    assert data["pending_payment"]["invoice_url"]
    sub = Subscription.objects.get(pk=data["id"])
    pay_checkout(api, sub)
    sub.refresh_from_db()
    assert sub.status == "active"


# ---------------- Trocar o cartão pela página do Asaas ----------------


def test_change_card_opens_checkout_for_next_month(auth, api, tutor):
    sub = active_card_sub(auth, api, tutor)
    send(api, "PAYMENT_CREATED", sub, "pay_m2", "PENDING", due=date.today() + timedelta(days=20))
    old_id = sub.asaas_subscription_id
    res = billing(auth(tutor), sub, billing_type="CREDIT_CARD")
    assert res.status_code == 200, res.json()
    assert "nada é cobrado agora" in res.json()["message"]
    call = [c for c in get_client().calls if c[0] == "create_checkout"][-1][1]
    assert call["next_due_date"] == date.today() + timedelta(days=20)
    assert res.json()["checkout_url"].endswith(call["id"])
    # até pagar no Asaas, nada muda
    sub.refresh_from_db()
    assert sub.asaas_subscription_id == old_id
    m2_cycle = Payment.objects.get(external_id="pay_m2").cycle
    first = pay_checkout(api, sub, last4="5555", status="PENDING")
    sub.refresh_from_db()
    assert sub.asaas_subscription_id == first["subscription"] and sub.card_last4 == "5555"
    assert ("cancel_subscription", {"id": old_id}) in get_client().calls
    assert Payment.objects.get(external_id="pay_m2").status == "DELETED"
    new = Payment.objects.get(external_id=first["id"])
    assert new.cycle_id == m2_cycle.pk  # a cobrança nova assume o mês 2
    assert Cycle.objects.filter(subscription=sub).count() == 2
    # o Asaas apaga a cobrança antiga: o ciclo continua com a cobrança nova
    send(api, "PAYMENT_DELETED", sub, "pay_m2", "PENDING")
    assert Cycle.objects.get(pk=m2_cycle.pk).status == "awaiting_payment"
    assert SubscriptionEvent.objects.filter(subscription=sub, kind="card_changed").exists()


def test_refused_card_new_card_pays_open_month_now(auth, api, tutor):
    sub = active_card_sub(auth, api, tutor)
    send(api, "PAYMENT_CREATED", sub, "pay_m2", "PENDING", due=date.today())
    send(api, "PAYMENT_CREDIT_CARD_CAPTURE_REFUSED", sub, "pay_m2", "PENDING", due=date.today())
    send(api, "PAYMENT_OVERDUE", sub, "pay_m2", "OVERDUE", due=date.today())
    sub.refresh_from_db()
    assert sub.status == "past_due"
    res = billing(auth(tutor), sub, billing_type="CREDIT_CARD")
    assert res.status_code == 200, res.json()
    call = [c for c in get_client().calls if c[0] == "create_checkout"][-1][1]
    assert call["next_due_date"] == date.today()
    m2_cycle = Payment.objects.get(external_id="pay_m2").cycle
    pay_checkout(api, sub, last4="7777")
    sub.refresh_from_db()
    assert (sub.status, sub.card_refused_at, sub.card_last4) == ("active", None, "7777")
    m2_cycle.refresh_from_db()
    assert m2_cycle.paid_at is not None and m2_cycle.status not in ("payment_failed", "canceled")


def test_pix_to_card_via_checkout(auth, api, tutor):
    data = contract_pix(auth(tutor), tutor, tutor.dogs.get(name="Thor")).json()["subscriptions"][0]
    sub = Subscription.objects.get(pk=data["id"])
    first_pix = sub.payments.get()
    api.post(WEBHOOK, {"id": "evt_pix1", "event": "PAYMENT_RECEIVED", "payment": {
        "id": first_pix.external_id, "status": "RECEIVED", "subscription": sub.asaas_subscription_id,
        "billingType": "PIX"}}, format="json", HTTP_ASAAS_ACCESS_TOKEN="test-webhook-token")
    sub.refresh_from_db()
    assert sub.status == "active" and sub.pix_auto_status == "created"
    old_id = sub.asaas_subscription_id
    res = billing(auth(tutor), sub, billing_type="CREDIT_CARD")
    assert res.status_code == 200, res.json()
    sub.refresh_from_db()
    assert sub.billing_type == "PIX"  # só muda depois de pagar no Asaas
    first = pay_checkout(api, sub, status="PENDING")
    sub.refresh_from_db()
    assert (sub.billing_type, sub.pix_auto_status, sub.asaas_subscription_id) == ("CREDIT_CARD", "", first["subscription"])
    assert ("cancel_subscription", {"id": old_id}) in get_client().calls
    assert SubscriptionEvent.objects.filter(subscription=sub, kind="billing_changed").exists()


def test_unknown_payment_of_other_customer_is_not_adopted(auth, api, tutor, other_tutor):
    sub = active_card_sub(auth, api, tutor)
    billing(auth(tutor), sub, billing_type="CREDIT_CARD")
    sub.refresh_from_db()
    old_id = sub.asaas_subscription_id
    first = get_client().pay_checkout(sub.asaas_checkout_id)
    first.update(customer="cus_de_outro")
    res = api.post(WEBHOOK, {"id": "evt_x", "event": "PAYMENT_CREATED", "payment": first}, format="json",
                   HTTP_ASAAS_ACCESS_TOKEN="test-webhook-token")
    assert res.json()["result"] == "unknown_payment"
    sub.refresh_from_db()
    assert sub.asaas_subscription_id == old_id


def test_other_customer_cannot_change(auth, api, tutor, other_tutor):
    sub = active_card_sub(auth, api, tutor)
    assert billing(auth(other_tutor), sub, billing_type="PIX").status_code == 404
    assert billing(auth(other_tutor), sub, billing_type="CREDIT_CARD").status_code == 404


# ---------------- Cartão → Pix ----------------


def test_card_to_pix_moves_open_charges(auth, api, tutor):
    sub = active_card_sub(auth, api, tutor)
    send(api, "PAYMENT_CREATED", sub, "pay_m2", "PENDING", due=date.today() + timedelta(days=5))
    client = get_client()
    client.calls.clear()
    res = billing(auth(tutor), sub, billing_type="PIX")
    assert res.status_code == 200, res.json()
    sub.refresh_from_db()
    assert sub.billing_type == "PIX"
    assert ("update_subscription", {"id": sub.asaas_subscription_id, "billingType": "PIX",
                                    "updatePendingPayments": True}) in client.calls
    m2 = Payment.objects.get(external_id="pay_m2")
    assert m2.billing_type == "PIX" and m2.pix_payload
    assert ("update_payment", {"payment_id": "pay_m2", "billingType": "PIX"}) in client.calls
    assert res.json()["subscription"]["pending_payment"]["billing_type"] == "PIX"


def test_switch_respects_admin_payment_switches(auth, api, tutor, staff):
    sub = active_card_sub(auth, api, tutor)
    gestor = auth(staff["gestor"])
    assert gestor.patch("/api/v1/admin/settings/payment_recurring_pix_enabled/", {"value": False},
                        format="json").status_code == 200
    res = billing(auth(tutor), sub, billing_type="PIX")
    assert res.status_code == 400


def test_canceled_subscription_cannot_change(auth, api, tutor):
    sub = active_card_sub(auth, api, tutor)
    Subscription.objects.filter(pk=sub.pk).update(status="canceled")
    assert billing(auth(tutor), sub, billing_type="PIX").status_code == 400
    assert billing(auth(tutor), sub, billing_type="CREDIT_CARD").status_code == 400
