"""Forma de pagamento da assinatura: aviso de cartão recusado, troca de cartão e cartão ↔ Pix (18/12/2026)."""

import json
import uuid
from datetime import date, timedelta

from apps.core.models import AuditLog, OperationalAlert
from apps.notifications.models import OutboundEmail
from apps.payments.asaas import get_client
from apps.payments.models import Payment
from apps.subscriptions.models import Cycle, Subscription, SubscriptionEvent

from .test_pix_automatico import contract_pix
from .test_subscription_flow import contract, pay_first_cycle

WEBHOOK = "/api/v1/payments/asaas/webhook/"
CARD = {"holder_name": "Ana Tutora", "number": "4111 1111 1111 1111", "expiry_month": "05",
        "expiry_year": str(date.today().year + 3), "ccv": "123"}
REFUSED_CARD = {**CARD, "number": "5184 0198 0000 0000"}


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
    return client.post(f"/api/v1/me/subscriptions/{sub.pk}/billing/", body, format="json", REMOTE_ADDR="203.0.113.10")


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


# ---------------- Trocar o cartão ----------------


def test_change_card_goes_to_asaas_and_keeps_only_last4(auth, api, tutor):
    sub = active_card_sub(auth, api, tutor)
    send(api, "PAYMENT_CREATED", sub, "pay_m2", "PENDING")
    send(api, "PAYMENT_CREDIT_CARD_CAPTURE_REFUSED", sub, "pay_m2", "PENDING")
    client = get_client()
    client.calls.clear()
    res = billing(auth(tutor), sub, billing_type="CREDIT_CARD", card=CARD)
    assert res.status_code == 200, res.json()
    assert "final 1111" in res.json()["message"]
    sub.refresh_from_db()
    assert (sub.billing_type, sub.card_last4, sub.card_brand) == ("CREDIT_CARD", "1111", "VISA")
    assert sub.card_refused_at is None
    assert [c[0] for c in client.calls] == ["update_subscription_card"]
    # nada do cartão fica salvo: nem no histórico, nem na auditoria, nem nas chamadas registradas
    stored = json.dumps([list(SubscriptionEvent.objects.filter(subscription=sub).values("detail")),
                         list(AuditLog.objects.values("changes")), client.calls], default=str)
    assert "4111111111111111" not in stored and "123\"" not in stored.replace("1234", "")
    assert "4111 1111 1111 1111" not in stored


def test_refused_new_card_changes_nothing(auth, api, tutor):
    sub = active_card_sub(auth, api, tutor)
    res = billing(auth(tutor), sub, billing_type="CREDIT_CARD", card=REFUSED_CARD)
    assert res.status_code == 502
    assert "Nada foi cobrado" in res.json()["detail"]
    assert "5184" not in res.json()["detail"]
    sub.refresh_from_db()
    assert sub.card_last4 == ""


def test_card_form_is_validated_without_echoing_the_card(auth, api, tutor):
    sub = active_card_sub(auth, api, tutor)
    res = billing(auth(tutor), sub, billing_type="CREDIT_CARD", card={**CARD, "number": "4111", "ccv": "1"})
    assert res.status_code == 400
    body = res.json()["detail"]
    assert "número do cartão" in body and "código de segurança" in body and "4111" not in body
    expired = billing(auth(tutor), sub, billing_type="CREDIT_CARD", card={**CARD, "expiry_year": "2020"})
    assert expired.status_code == 400 and "vencido" in expired.json()["detail"]


def test_holder_cpf_required(auth, api, tutor):
    sub = active_card_sub(auth, api, tutor)
    tutor.cpf = ""
    tutor.save(update_fields=["cpf"])
    res = billing(auth(tutor), sub, billing_type="CREDIT_CARD", card=CARD)
    assert res.status_code == 400 and "CPF" in res.json()["detail"]
    ok = billing(auth(tutor), sub, billing_type="CREDIT_CARD", card=CARD, holder={"cpf_cnpj": "529.982.247-25"})
    assert ok.status_code == 200, ok.json()


def test_other_customer_cannot_change(auth, api, tutor, other_tutor):
    sub = active_card_sub(auth, api, tutor)
    assert billing(auth(other_tutor), sub, billing_type="PIX").status_code == 404


# ---------------- Cartão ↔ Pix ----------------


def test_card_to_pix_moves_open_charges(auth, api, tutor):
    sub = active_card_sub(auth, api, tutor)
    send(api, "PAYMENT_CREATED", sub, "pay_m2", "PENDING")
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
    assert ("update_payment", {"id": "pay_m2", "billingType": "PIX"}) in client.calls
    assert res.json()["subscription"]["pending_payment"]["billing_type"] == "PIX"


def test_pix_to_card_and_refused_card_rolls_back(auth, api, tutor):
    res = contract_pix(auth(tutor), tutor, tutor.dogs.get(name="Thor"))
    data = res.json()["subscriptions"][0]
    sub = Subscription.objects.get(pk=data["id"])
    assert sub.pix_auto_status == "created"
    client = get_client()
    client.calls.clear()
    refused = billing(auth(tutor), sub, billing_type="CREDIT_CARD", card=REFUSED_CARD)
    assert refused.status_code == 502
    sub.refresh_from_db()
    assert sub.billing_type == "PIX" and sub.pix_auto_status == "created"
    pending = sub.payments.get()
    assert pending.billing_type == "PIX"
    # o Asaas também volta para Pix (assinatura e cobrança em aberto)
    assert client.calls[-2:] == [
        ("update_subscription", {"id": sub.asaas_subscription_id, "billingType": "PIX", "updatePendingPayments": True}),
        ("update_payment", {"id": pending.external_id, "billingType": "PIX"}),
    ]
    ok = billing(auth(tutor), sub, billing_type="CREDIT_CARD", card=CARD)
    assert ok.status_code == 200, ok.json()
    sub.refresh_from_db()
    assert (sub.billing_type, sub.pix_auto_status, sub.card_last4) == ("CREDIT_CARD", "", "1111")
    assert sub.payments.get().billing_type == "CREDIT_CARD"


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


# ---------------- 1ª mensalidade com o cartão digitado na loja ----------------


def contract_with_card(client, user, card, key=None, dogs=None):
    from apps.plans.models import Plan

    offer = Plan.objects.get(code="care").current_offer()
    return client.post("/api/v1/checkout/subscription/", {
        "plan": "care", "dog_ids": [d.pk for d in (dogs or [user.dogs.get(name="Thor")])],
        "address_id": user.addresses.first().pk, "billing_type": "CREDIT_CARD", "commitment_months": 3,
        "offer_id": offer.pk, "accept_terms": True, "card": card,
    }, format="json", HTTP_IDEMPOTENCY_KEY=key or uuid.uuid4().hex, REMOTE_ADDR="203.0.113.10")


def test_first_payment_with_card_in_store_activates_at_once(auth, api, tutor):
    client = get_client()
    client.calls.clear()
    res = contract_with_card(auth(tutor), tutor, CARD)
    assert res.status_code == 201, res.json()
    data = res.json()["subscriptions"][0]
    assert data["status"] == "active" and data["pending_payment"] is None
    sub = Subscription.objects.get(pk=data["id"])
    assert sub.card_last4 == "1111"
    cycle = Cycle.objects.get(subscription=sub)
    assert cycle.paid_at is not None and cycle.status == "curation"
    call = next(c for c in client.calls if c[0] == "create_subscription")
    assert call[1]["callback_url"] == "" and call[1]["card_last4"] == "1111"
    assert OutboundEmail.objects.filter(kind="subscription_started", user=tutor).exists()
    # o webhook que chega depois não libera de novo
    pay = sub.payments.get()
    again = send(api, "PAYMENT_CONFIRMED", sub, pay.external_id, "CONFIRMED")
    assert again.json()["result"] == "noop"
    stored = json.dumps([list(SubscriptionEvent.objects.filter(subscription=sub).values("detail")),
                         list(AuditLog.objects.values("changes")), client.calls, sub.accepted_terms], default=str)
    assert "4111111111111111" not in stored


def test_refused_card_at_checkout_charges_nothing_and_can_retry(auth, api, tutor):
    key = uuid.uuid4().hex
    refused = contract_with_card(auth(tutor), tutor, REFUSED_CARD, key=key)
    assert refused.status_code == 402
    detail = refused.json()["detail"]
    assert "não foi aprovado" in detail and "Nada foi cobrado" in detail and "5184" not in detail
    sub = Subscription.objects.get(user=tutor, checkout_key=key)
    assert sub.asaas_subscription_id is None and sub.status == "pending"
    ok = contract_with_card(auth(tutor), tutor, CARD, key=key)
    assert ok.status_code == 201, ok.json()
    assert Subscription.objects.filter(user=tutor, checkout_key=key).count() == 1
    sub.refresh_from_db()
    assert sub.status == "active" and sub.asaas_subscription_id


def test_refused_card_then_pix_with_same_checkout(auth, api, tutor):
    from apps.plans.models import Plan

    key = uuid.uuid4().hex
    assert contract_with_card(auth(tutor), tutor, REFUSED_CARD, key=key).status_code == 402
    offer = Plan.objects.get(code="care").current_offer()
    res = auth(tutor).post("/api/v1/checkout/subscription/", {
        "plan": "care", "dog_ids": [tutor.dogs.get(name="Thor").pk], "address_id": tutor.addresses.first().pk,
        "billing_type": "PIX", "commitment_months": 3, "offer_id": offer.pk, "accept_terms": True,
    }, format="json", HTTP_IDEMPOTENCY_KEY=key)
    assert res.status_code == 201, res.json()
    assert res.json()["subscriptions"][0]["billing_type"] == "PIX"


def test_invalid_card_format_creates_nothing(auth, api, tutor):
    key = uuid.uuid4().hex
    res = contract_with_card(auth(tutor), tutor, {**CARD, "number": "1234"}, key=key)
    assert res.status_code == 400
    assert not Subscription.objects.filter(user=tutor, checkout_key=key).exists()


def test_food_recurring_with_card_in_store(auth, api, tutor):
    from apps.catalog.models import SKU

    sku = SKU.objects.filter(product__is_recurring_food=True, is_active=True).order_by("pk").first()
    quote = auth(tutor).post("/api/v1/checkout/food/quote/", {"items": [{"sku_id": sku.pk, "quantity": 1}],
                                                              "cep": tutor.addresses.first().cep}, format="json").json()
    assert quote["can_checkout"], quote
    res = auth(tutor).post("/api/v1/checkout/food/", {
        "items": [{"sku_id": sku.pk, "quantity": 1}], "address_id": tutor.addresses.first().pk,
        "billing_type": "CREDIT_CARD", "expected_total_cents": quote["total_per_delivery_cents"], "accept_terms": True,
        "card": CARD,
    }, format="json", HTTP_IDEMPOTENCY_KEY=uuid.uuid4().hex, REMOTE_ADDR="203.0.113.10")
    assert res.status_code == 201, res.json()
    assert all(s["status"] == "active" for s in res.json()["subscriptions"])


# ---------------- Compra avulsa com o cartão digitado na loja ----------------


def store_checkout(client, user, card, key=None):
    from apps.catalog.models import SKU

    s = SKU.objects.get(product__slug="bolinha-vila")
    items = [{"sku_id": s.pk, "quantity": 1}]
    q = client.post("/api/v1/checkout/quote/", {"items": items, "cep": "01310100"}, format="json").json()
    return client.post("/api/v1/checkout/store/", {
        "items": items, "address_id": user.addresses.first().pk, "billing_type": "CREDIT_CARD",
        "expected_total_cents": q["total_cents"], "accept_terms": True, "card": card,
    }, format="json", HTTP_IDEMPOTENCY_KEY=key or uuid.uuid4().hex, REMOTE_ADDR="203.0.113.10")


def test_store_order_paid_with_card_in_store(auth, api, tutor):
    res = store_checkout(auth(tutor), tutor, CARD)
    assert res.status_code == 201, res.json()
    body = res.json()
    assert body["status"] != "pending_payment"
    assert body["payment"]["is_paid"]


def test_store_order_refused_card_releases_stock(auth, api, tutor):
    from apps.inventory.models import StockLevel
    from apps.orders.models import Order

    res = store_checkout(auth(tutor), tutor, REFUSED_CARD)
    assert res.status_code == 402
    assert "não foi aprovado" in res.json()["detail"]
    order = Order.objects.get(user=tutor)
    assert order.status == "canceled"
    assert StockLevel.objects.get(sku__product__slug="bolinha-vila").reserved == 0
