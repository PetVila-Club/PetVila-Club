"""Assinatura por Pix com Pix Automático do Asaas (oferta automática em assinaturas, 18/12/2026)."""

import uuid
from datetime import date, timedelta

from apps.core.models import OperationalAlert
from apps.notifications.models import OutboundEmail
from apps.payments.asaas import get_client
from apps.payments.models import Payment, PaymentEvent
from apps.plans.models import Plan
from apps.subscriptions import pix_auto
from apps.subscriptions.models import Subscription

from .conftest import webhook

WEBHOOK = "/api/v1/payments/asaas/webhook/"


def contract_pix(client, user, dog):
    offer = Plan.objects.get(code="care").current_offer()
    return client.post("/api/v1/checkout/subscription/", {
        "plan": "care", "dog_ids": [dog.pk], "address_id": user.addresses.first().pk, "billing_type": "PIX",
        "commitment_months": 3, "offer_id": offer.pk, "accept_terms": True,
    }, format="json", HTTP_IDEMPOTENCY_KEY=uuid.uuid4().hex)


def send(api, payload):
    payload.setdefault("id", f"evt_{uuid.uuid4().hex[:10]}")
    return api.post(WEBHOOK, payload, format="json", HTTP_ASAAS_ACCESS_TOKEN="test-webhook-token")


def auth_event(api, name, sub, auth_id="auth-1", **extra):
    return send(api, {"event": f"PIX_AUTOMATIC_RECURRING_AUTHORIZATION_{name}",
                      "authorization": {"id": auth_id, "subscriptionId": sub.asaas_subscription_id, **extra}})


def paid_pix_sub(auth, api, tutor) -> Subscription:
    res = contract_pix(auth(tutor), tutor, tutor.dogs.get(name="Thor"))
    assert res.status_code == 201, res.json()
    data = res.json()["subscriptions"][0]
    sub = Subscription.objects.get(pk=data["id"])
    payment = data["pending_payment"]
    assert webhook(api, "PAYMENT_RECEIVED", payment["external_id"], "RECEIVED",
                   subscription=sub.asaas_subscription_id).json()["result"] == "paid"
    sub.refresh_from_db()
    return sub


def new_charge(api, sub, pay_id="pay_mes2"):
    return send(api, {"event": "PAYMENT_CREATED", "payment": {
        "id": pay_id, "subscription": sub.asaas_subscription_id, "externalReference": f"subscription:{sub.pk}",
        "status": "PENDING", "billingType": "PIX", "value": sub.total_per_cycle_cents / 100,
        "dueDate": (date.today() + timedelta(days=30)).isoformat(), "invoiceUrl": "https://asaas/i/2"}})


def test_plan_can_be_contracted_with_pix_and_gets_pix_auto_offer(auth, tutor):
    res = contract_pix(auth(tutor), tutor, tutor.dogs.get(name="Thor"))
    assert res.status_code == 201, res.json()
    data = res.json()["subscriptions"][0]
    assert data["billing_type"] == "PIX"
    assert data["pix_auto_status"] == "created"
    assert data["pending_payment"]["pix_payload"]  # QR Code do 1º mês fica na loja
    sub = Subscription.objects.get(pk=data["id"])
    assert sub.events.filter(kind="provider_subscription_created", detail__pix_automatic="OPTIONAL").exists()


def test_food_every_60_days_by_pix_has_no_pix_auto(tutor):
    """A cada 60 dias (BIMONTHLY) o Asaas não oferece Pix Automático: segue como Pix comum todo ciclo."""
    from apps.catalog.models import SKU
    from apps.orders.pricing import recurring_unit_price
    from apps.subscriptions import services

    sku = SKU.objects.get(product__slug="racao-adulto-frango")
    sku.product.recurring_frequencies = [30, 60]
    sku.product.save(update_fields=["recurring_frequencies"])
    sub = services.contract_food(tutor, sku_id=sku.pk, quantity=1, frequency_days=60, dog_id=None,
                                 address_id=tutor.addresses.first().pk, billing_type="PIX",
                                 expected_price_cents=recurring_unit_price(sku, False), accept_terms=True,
                                 checkout_key="k-food-60")
    assert sub.billing_type == "PIX" and sub.pix_auto_status == ""


def test_authorization_events_update_subscription_out_of_order(auth, api, tutor):
    sub = paid_pix_sub(auth, api, tutor)
    assert auth_event(api, "ACTIVATED", sub).json()["result"] == "pix_auto:active"
    # CREATED chegando depois não volta o estado
    assert auth_event(api, "CREATED", sub).json()["result"].startswith("ignored:late_event")
    sub.refresh_from_db()
    assert sub.pix_auto_status == "active" and sub.pix_auto_authorization_id == "auth-1"
    assert sub.pix_auto_active
    detail = auth(tutor).get(f"/api/v1/me/subscriptions/{sub.pk}/").json()
    assert detail["pix_auto_label"] == "Débito automático ativo"


def test_monthly_charge_by_pix_emails_customer_only_without_pix_auto(auth, api, tutor):
    sub = paid_pix_sub(auth, api, tutor)
    assert new_charge(api, sub, "pay_mes2").status_code == 200
    email = OutboundEmail.objects.get(kind="subscription_pix_due")
    assert email.context["pix_payload"] and email.context["pix_auto_offer"] is True
    assert Payment.objects.get(external_id="pay_mes2").subscription_id == sub.pk

    auth_event(api, "ACTIVATED", sub)
    new_charge(api, sub, "pay_mes3")
    assert OutboundEmail.objects.filter(kind="subscription_pix_due").count() == 1  # débito automático: sem e-mail


def test_first_charge_does_not_send_pix_due_email(auth, api, tutor):
    contract_pix(auth(tutor), tutor, tutor.dogs.get(name="Thor"))
    assert not OutboundEmail.objects.filter(kind="subscription_pix_due").exists()


def test_refused_debit_sends_pix_to_pay_manually(auth, api, tutor):
    sub = paid_pix_sub(auth, api, tutor)
    auth_event(api, "ACTIVATED", sub)
    new_charge(api, sub, "pay_mes2")
    res = send(api, {"event": "PIX_AUTOMATIC_RECURRING_PAYMENT_INSTRUCTION_REFUSED",
                     "paymentInstruction": {"id": "ins-1", "status": "REFUSED", "paymentId": "pay_mes2",
                                            "authorization": {"id": "auth-1"}}})
    assert res.json()["result"] == "instruction:refused"
    email = OutboundEmail.objects.get(kind="subscription_pix_due")
    assert email.context["debit_refused"] is True
    assert PaymentEvent.objects.filter(payment_external_id="pay_mes2",
                                       event_type__endswith="INSTRUCTION_REFUSED").exists()
    assert sub.events.filter(kind="pix_auto_debit_refused").exists()


def test_cancellation_not_by_payer_raises_alert(auth, api, tutor):
    sub = paid_pix_sub(auth, api, tutor)
    auth_event(api, "ACTIVATED", sub)
    auth_event(api, "CANCELLED", sub, cancellationReason="SUBSCRIPTION_UPDATED")
    sub.refresh_from_db()
    assert sub.pix_auto_status == "cancelled"
    assert OperationalAlert.objects.filter(title__startswith="Pix Automático cancelado").exists()


def test_payer_cancellation_has_no_alert_and_new_authorization_replaces_old(auth, api, tutor):
    sub = paid_pix_sub(auth, api, tutor)
    auth_event(api, "ACTIVATED", sub)
    auth_event(api, "CANCELLED", sub, cancellationReason="REQUESTED_BY_PAYER_USER")
    assert not OperationalAlert.objects.filter(title__startswith="Pix Automático cancelado").exists()
    assert auth_event(api, "CREATED", sub, auth_id="auth-2").json()["result"] == "pix_auto:created"
    sub.refresh_from_db()
    assert sub.pix_auto_authorization_id == "auth-2" and sub.pix_auto_status == "created"


def test_unknown_authorization_is_ignored(api, seeded):
    res = send(api, {"event": "PIX_AUTOMATIC_RECURRING_AUTHORIZATION_ACTIVATED",
                     "authorization": {"id": "x", "subscriptionId": "sub_nao_existe"}})
    assert res.json()["result"] == "ignored:unknown_authorization"


def test_sync_reads_authorization_from_provider(auth, tutor):
    res = contract_pix(auth(tutor), tutor, tutor.dogs.get(name="Thor"))
    sub = Subscription.objects.get(pk=res.json()["subscriptions"][0]["id"])
    client = get_client()
    client._authorizations[sub.asaas_subscription_id]["status"] = "ACTIVE"
    Subscription.objects.filter(pk=sub.pk).update(pix_auto_updated_at=None)
    result = pix_auto.sync_open_authorizations()
    assert result["changed"] == 1
    sub.refresh_from_db()
    assert sub.pix_auto_status == "active" and sub.pix_auto_authorization_id
    # conferido agora: a próxima rodada não consulta de novo
    assert pix_auto.sync_open_authorizations()["checked"] == 0


def test_ineligible_account_raises_alert(api, seeded):
    res = send(api, {"event": "PIX_AUTOMATIC_RECURRING_ELIGIBILITY_UPDATED",
                     "eligibility": {"status": "INELIGIBLE", "ineligibleReasons": ["PIX_KEY_MISSING"]}})
    assert res.json()["result"] == "eligibility:INELIGIBLE"
    assert OperationalAlert.objects.filter(title="Conta do Asaas sem Pix Automático").exists()


def test_eligible_account_reminds_team_to_enable_events(api, seeded):
    send(api, {"event": "PIX_AUTOMATIC_RECURRING_ELIGIBILITY_UPDATED", "eligibility": {"status": "ELIGIBLE"}})
    assert OperationalAlert.objects.filter(title="Conta do Asaas liberada para o Pix Automático").exists()
