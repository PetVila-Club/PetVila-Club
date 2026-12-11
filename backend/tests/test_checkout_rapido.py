"""Checkout rápido (11/12/2026): conta criada no checkout, senha pelo e-mail, volta do Asaas e troca cartão ↔ Pix."""

import re
import uuid

import pytest
from django.core import mail
from rest_framework.test import APIClient

from apps.accounts.models import Address, User
from apps.core.models import OperationalAlert
from apps.orders.models import Order
from apps.payments import services as pay
from apps.payments.asaas import AsaasError, get_client
from apps.payments.models import Payment

from .conftest import webhook
from .test_store_checkout import sku

GUEST = {"full_name": "Bia Compradora", "email": "Bia@Exemplo.com", "cpf": "529.982.247-25", "phone": "(11) 98888-7777",
         "accept_terms": True}


def create_account(api, **extra):
    return api.post("/api/v1/auth/checkout-account/", {**GUEST, **extra}, format="json")


def bearer(access):
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {access}")
    return client


def test_guest_account_logs_in_and_gets_password_link(api, seeded, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        res = create_account(api)
    assert res.status_code == 201, res.json()
    user = User.objects.get(email="bia@exemplo.com")
    assert user.is_active and user.password_pending and not user.has_usable_password()
    assert user.cpf == "52998224725" and user.phone == "11988887777" and user.terms_accepted_at
    me = bearer(res.json()["access"]).get("/api/v1/me/").json()
    assert me["password_pending"] is True and me["email"] == "bia@exemplo.com"

    assert [m.to for m in mail.outbox] == [["bia@exemplo.com"]]
    token = re.search(r"/criar-senha\?token=(\S+)", mail.outbox[0].body)[1]
    record = user.emails.get()
    assert record.kind == "account_created" and token not in str(record.context)

    endpoint = "/api/v1/auth/password/create/"
    assert api.post(endpoint, {"token": token, "password": "12345678"}, format="json").status_code == 400
    ok = api.post(endpoint, {"token": token, "password": "senha-da-bia-9"}, format="json")
    assert ok.status_code == 200 and ok.json()["access"]
    assert api.post(endpoint, {"token": token, "password": "outra-senha-9"}, format="json").status_code == 400  # uso único
    user.refresh_from_db()
    assert user.check_password("senha-da-bia-9") and not user.password_pending
    assert api.post("/api/v1/auth/login/", {"email": "bia@exemplo.com", "password": "senha-da-bia-9"},
                    format="json").status_code == 200


def test_existing_account_never_gets_a_session(api, tutor):
    res = create_account(api, email=tutor.email.upper())
    assert res.status_code == 409
    assert res.json()["code"] == "account_exists" and "access" not in res.json()
    tutor.refresh_from_db()
    assert tutor.full_name != GUEST["full_name"]


def test_guest_account_twice_asks_to_log_in_and_forgot_resends_link(api, seeded, django_capture_on_commit_callbacks):
    assert create_account(api).status_code == 201
    again = create_account(api)
    assert again.status_code == 409 and again.json()["password_pending"] is True
    with django_capture_on_commit_callbacks(execute=True):
        api.post("/api/v1/auth/password/forgot/", {"email": "bia@exemplo.com"}, format="json")
    assert "/criar-senha?token=" in mail.outbox[-1].body


def test_unconfirmed_signup_is_replaced_by_checkout_data(api, seeded):
    User.objects.create_user("bia@exemplo.com", "senha-antiga-9", full_name="Nome Antigo", cpf="11144477735",
                             is_active=False, email_confirmation_pending=True)
    res = create_account(api)
    assert res.status_code == 201
    user = User.objects.get(email="bia@exemplo.com")
    assert user.full_name == "Bia Compradora" and user.cpf == "52998224725" and user.is_active


def test_guest_validation(api, seeded):
    bad = create_account(api, cpf="123", full_name="Bia", accept_terms=False)
    assert bad.status_code == 400
    assert set(bad.json()) >= {"cpf", "full_name", "accept_terms"}


def test_guest_can_checkout_right_away(api, seeded):
    access = create_account(api).json()["access"]
    client = bearer(access)
    addr = client.post("/api/v1/me/addresses/", {"recipient": "Bia", "cep": "01310100", "street": "Av. Paulista",
                                                 "number": "1000", "district": "Bela Vista", "city": "São Paulo",
                                                 "state": "SP"}, format="json")
    assert addr.status_code == 201, addr.json()
    items = [{"sku_id": sku("bolinha-vila").pk, "quantity": 1}]
    q = client.post("/api/v1/checkout/quote/", {"items": items, "cep": "01310100"}, format="json").json()
    order = client.post("/api/v1/checkout/store/", {"items": items, "address_id": addr.json()["id"],
                                                     "billing_type": "CREDIT_CARD", "expected_total_cents": q["total_cents"],
                                                     "accept_terms": True}, format="json",
                        HTTP_IDEMPOTENCY_KEY=uuid.uuid4().hex)
    assert order.status_code == 201, order.json()
    assert order.json()["payment"]["invoice_url"]


# ---------------- Volta automática do Asaas ----------------


def store_order(auth, user, billing="PIX"):
    client = auth(user)
    items = [{"sku_id": sku("bolinha-vila").pk, "quantity": 1}]
    q = client.post("/api/v1/checkout/quote/", {"items": items, "cep": "01310100"}, format="json").json()
    res = client.post("/api/v1/checkout/store/", {"items": items, "address_id": user.addresses.first().pk,
                                                   "billing_type": billing, "expected_total_cents": q["total_cents"],
                                                   "accept_terms": True}, format="json",
                      HTTP_IDEMPOTENCY_KEY=uuid.uuid4().hex)
    assert res.status_code == 201, res.json()
    return client, Order.objects.get(pk=res.json()["id"])


def test_charge_asks_asaas_to_return_to_store(auth, tutor, settings):
    settings.FRONTEND_URL = "https://store.petvilaclub.com.br"
    client = get_client()
    client.calls.clear()
    _, order = store_order(auth, tutor, "CREDIT_CARD")
    name, kwargs = client.calls[-1]
    assert name == "create_payment"
    assert kwargs["callback_url"] == f"https://store.petvilaclub.com.br/pagamento/concluido?ref=order-{order.pk}"


def test_refused_return_url_falls_back_without_it(db):
    calls = []

    def create(**kwargs):
        calls.append(kwargs)
        if kwargs.get("callback_url"):
            raise AsaasError("O domínio da URL de sucesso não está cadastrado", status=400)
        return {"id": "pay_x"}

    assert pay.call_with_return(create, callback_url="https://outro.site/x", value=1) == {"id": "pay_x"}
    assert calls == [{"callback_url": "https://outro.site/x", "value": 1}, {"value": 1}]
    assert OperationalAlert.objects.filter(dedupe_key="asaas-callback-refused").exists()


def test_return_redirect_can_be_switched_off(settings):
    settings.ASAAS_RETURN_REDIRECT = False
    assert pay.return_url("order-1") == ""


# ---------------- Trocar cartão ↔ Pix ----------------


def test_switch_pix_to_card_cancels_old_charge(auth, tutor, api):
    client, order = store_order(auth, tutor, "PIX")
    old = order.payments.get()
    res = client.post(f"/api/v1/me/orders/{order.pk}/billing/", {"billing_type": "CREDIT_CARD"}, format="json")
    assert res.status_code == 200, res.json()
    body = res.json()
    assert body["billing_type"] == "CREDIT_CARD" and body["payment"]["billing_type"] == "CREDIT_CARD"
    assert body["payment"]["external_id"] != old.external_id
    old.refresh_from_db()
    assert old.status == "DELETED"
    assert ("delete_payment", {"payment_id": old.external_id}) in get_client().calls
    # O aviso de exclusão da cobrança antiga não cancela o pedido.
    webhook(api, "PAYMENT_DELETED", old.external_id, "PENDING")
    order.refresh_from_db()
    assert order.status == Order.Status.PENDING_PAYMENT
    new = Payment.objects.get(external_id=body["payment"]["external_id"])
    webhook(api, "PAYMENT_CONFIRMED", new.external_id, "CONFIRMED", value=new.value_cents / 100)
    order.refresh_from_db()
    assert order.status == Order.Status.PAID
    # Pago: não troca mais.
    again = client.post(f"/api/v1/me/orders/{order.pk}/billing/", {"billing_type": "PIX"}, format="json")
    assert again.status_code == 400


def test_switch_rules(auth, tutor, other_tutor):
    client, order = store_order(auth, tutor, "CREDIT_CARD")
    assert client.post(f"/api/v1/me/orders/{order.pk}/billing/", {"billing_type": "BOLETO"}, format="json").status_code == 400
    same = client.post(f"/api/v1/me/orders/{order.pk}/billing/", {"billing_type": "CREDIT_CARD"}, format="json")
    assert same.status_code == 200 and order.payments.count() == 1  # mesmo meio: nada muda
    stranger = auth(other_tutor).post(f"/api/v1/me/orders/{order.pk}/billing/", {"billing_type": "PIX"}, format="json")
    assert stranger.status_code == 404


def test_switch_refused_when_old_charge_was_paid_meanwhile(auth, tutor, monkeypatch):
    client, order = store_order(auth, tutor, "PIX")
    old = order.payments.get()
    monkeypatch.setattr(type(get_client()), "get_payment", lambda self, pid: {"id": pid, "status": "RECEIVED"})
    res = client.post(f"/api/v1/me/orders/{order.pk}/billing/", {"billing_type": "CREDIT_CARD"}, format="json")
    assert res.status_code == 200
    order.refresh_from_db()
    assert order.status == Order.Status.PAID and order.payments.count() == 1
    old.refresh_from_db()
    assert old.status == "RECEIVED"


def test_failed_new_charge_keeps_order_open_and_can_retry(auth, tutor, monkeypatch):
    client, order = store_order(auth, tutor, "PIX")
    real = type(get_client()).create_payment

    def boom(self, **kwargs):
        raise AsaasError("fora do ar", status=503)

    monkeypatch.setattr(type(get_client()), "create_payment", boom)
    res = client.post(f"/api/v1/me/orders/{order.pk}/billing/", {"billing_type": "CREDIT_CARD"}, format="json")
    assert res.status_code == 502
    order.refresh_from_db()
    assert order.status == Order.Status.PENDING_PAYMENT and not order.payments.exclude(status="DELETED").exists()
    monkeypatch.setattr(type(get_client()), "create_payment", real)
    retry = client.post(f"/api/v1/me/orders/{order.pk}/billing/", {"billing_type": "CREDIT_CARD"}, format="json")
    assert retry.status_code == 200 and retry.json()["payment"]["billing_type"] == "CREDIT_CARD"
