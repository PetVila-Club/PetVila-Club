"""Melhor Envio: cotação no checkout, etiqueta no /admin, webhook de rastreio e conexão OAuth (API simulada)."""

import base64
import hashlib
import hmac
import json

import pytest

from apps.core.models import OperationalAlert, OperationalSetting
from apps.fiscal.models import FiscalDocument
from apps.logistics import melhorenvio as me
from apps.logistics.models import MelhorEnvioConfig, Shipment, TrackingEvent, ShipmentVolume
from apps.orders.models import FreeShippingRule, Order

from .conftest import webhook
from .test_backoffice import checkout, sku

SENDER = {"name": "PetVila Club", "company_document": "12345678000195", "state_register": "123456789",
          "phone": "11999998888", "email": "loja@petvila.local", "postal_code": "04538133", "address": "Av. Teste",
          "number": "100", "district": "Itaim", "city": "São Paulo", "state_abbr": "SP"}


class FakeME:
    def __init__(self):
        self.calls = []
        self.fail_checkout = False
        self.quote_error = None
        self.with_jadlog = False
        self.cart_needs_agency = False

    def calculate(self, body):
        self.calls.append(("calculate", body))
        if self.quote_error:
            raise me.MelhorEnvioError(self.quote_error, status=500)
        pkg = [{"weight": "0.70", "dimensions": {"height": 6, "width": 11, "length": 16}}]
        return [
            {"id": 2, "name": "SEDEX", "price": "31.50", "custom_price": "31.50", "delivery_time": 2,
             "custom_delivery_time": 2, "company": {"name": "Correios", "picture": ""}, "packages": pkg},
            {"id": 1, "name": "PAC", "price": "19.90", "custom_price": "19.90", "delivery_time": 6,
             "custom_delivery_time": 6, "company": {"name": "Correios", "picture": ""}, "packages": pkg},
            {"id": 3, "name": ".Package", "error": "Serviço indisponível para o trecho."}
            if not self.with_jadlog else
            {"id": 3, "name": ".Package", "price": "15.00", "delivery_time": 5,
             "company": {"id": 2, "name": "Jadlog", "picture": ""}, "packages": pkg},
        ]

    def add_to_cart(self, body):
        self.calls.append(("cart", body))
        if self.cart_needs_agency and not body.get("agency"):
            raise me.MelhorEnvioError("Houve um erro ao salvar o pedido no carrinho.", status=500,
                                      payload={"message": "Houve um erro ao salvar o pedido no carrinho."})
        return {"id": "me-label-1", "status": "pending", "price": 19.9}

    def checkout(self, ids):
        self.calls.append(("checkout", ids))
        if self.fail_checkout:
            raise me.MelhorEnvioError("Saldo insuficiente", status=422)
        return {"purchase": {"id": "p1"}}

    def generate(self, ids):
        self.calls.append(("generate", ids))
        return {}

    def print_url(self, ids):
        return "https://sandbox.melhorenvio.com.br/imprimir/abc"

    def order(self, label_id):
        return {"id": label_id, "status": "generated", "tracking": None, "self_tracking": "ME123BR", "protocol": "ORD-1"}

    def remove_from_cart(self, label_id):
        self.calls.append(("remove", label_id))

    def cancel(self, label_id, description):
        self.calls.append(("cancel", label_id))
        return {label_id: {"canceled": True}}

    def agencies(self, company_id, state, city):
        self.calls.append(("agencies", (company_id, state, city)))
        return [{"id": 77, "name": "Agência Jadlog Itaim"}] if city else []

    def balance(self):
        return {"balance": "150.00"}


@pytest.fixture
def fake_me(monkeypatch, settings, seeded):
    fake = FakeME()
    settings.MELHOR_ENVIO_TOKEN = "token-teste"
    settings.MELHOR_ENVIO_CLIENT_SECRET = "segredo-app"
    settings.MELHOR_ENVIO_ENV = "sandbox"
    monkeypatch.setattr(me, "get_client", lambda: fake)
    config = MelhorEnvioConfig.load()
    config.sender = SENDER
    config.save()
    OperationalSetting.objects.update_or_create(key="melhorenvio_quote_enabled", defaults={"value": True})
    return fake


def _quote(client, product, qty=2, service=None):
    tutor_address = client.get("/api/v1/me/addresses/").json()
    cep = (tutor_address["results"] if isinstance(tutor_address, dict) else tutor_address)[0]["cep"]
    body = {"items": [{"sku_id": product.pk, "quantity": qty}], "cep": cep}
    if service:
        body["shipping_service_id"] = service
    return client.post("/api/v1/checkout/quote/", body, format="json").json()


def test_checkout_quotes_melhorenvio_and_keeps_chosen_service(auth, api, tutor, staff, fake_me):
    client = auth(tutor)
    product = sku("bolinha-vila")
    quote = _quote(client, product)
    assert quote["shipping_provider"] == "melhorenvio"
    assert [o["id"] for o in quote["shipping_options"]] == [1, 2]  # mais barata primeiro, com erro fora
    assert quote["shipping_service_id"] == 1 and quote["shipping_cents"] == 1990
    assert quote["eta_days"] == 7  # 6 da transportadora + 1 de separação

    sedex = _quote(client, product, service=2)
    assert sedex["shipping_cents"] == 3150 and sedex["shipping_service"] == "Correios SEDEX"
    response = checkout(client, tutor, [{"sku_id": product.pk, "quantity": 2}], sedex["total_cents"], shipping_service_id=2)
    assert response.status_code == 201, response.json()
    order = Order.objects.get(pk=response.json()["id"])
    assert (order.shipping_provider, order.shipping_service_id, order.shipping_cents) == ("melhorenvio", 2, 3150)

    # valor cotado com um serviço e pedido com outro: o servidor recalcula e pede nova ciência
    stale = checkout(client, tutor, [{"sku_id": product.pk, "quantity": 2}], sedex["total_cents"], shipping_service_id=1)
    assert stale.status_code == 409


def test_free_shipping_and_fallback_to_reserve(auth, tutor, fake_me):
    client = auth(tutor)
    product = sku("bolinha-vila")
    FreeShippingRule.objects.create(name="Pedido a partir de R$ 1,00", min_merchandise_cents=100, options="cheapest")
    quote = _quote(client, product)
    assert quote["shipping_cents"] == 0 and quote["shipping_options"][0]["free"] is True

    fake_me.quote_error = "fora do ar"
    from django.core.cache import cache

    cache.clear()
    fallback = _quote(client, product)
    assert fallback["shipping_provider"] == "reserve" and fallback["can_checkout"]
    assert OperationalAlert.objects.filter(kind="integration").exists()


def _paid_checked_shipment(auth, api, tutor, staff):
    client = auth(tutor)
    product = sku("bolinha-vila")
    quote = _quote(client, product)
    response = checkout(client, tutor, [{"sku_id": product.pk, "quantity": 2}], quote["total_cents"],
                        shipping_service_id=quote["shipping_service_id"])
    assert response.status_code == 201, response.json()
    order = response.json()
    webhook(api, "PAYMENT_CONFIRMED", order["payment"]["external_id"], "CONFIRMED")
    operator = auth(staff["operacao"])
    shipment = Shipment.objects.get(order_id=order["id"])
    base = f"/api/v1/admin/shipments/{shipment.pk}"
    assert operator.post(f"{base}/start/", {}, format="json").status_code == 200
    assert operator.post(f"{base}/check/", {"counted": {product.code: 2}}, format="json").status_code == 200
    confirm_packing(operator, base)
    return operator, shipment, base


def confirm_packing(operator, base):
    """Conferência de expedição aceitando a sugestão do motor (obrigatória antes da etiqueta da loja)."""
    volumes = operator.get(f"{base}/packing/").json()["suggestion"]["volumes"]
    response = operator.post(f"{base}/packing/", {"action": "confirm", "volumes": volumes, "accept_changes": True},
                             format="json")
    assert response.status_code == 200, response.json()
    return response.json()


def test_buy_label_tracks_and_ships_on_webhook(auth, api, tutor, staff, fake_me):
    operator, shipment, base = _paid_checked_shipment(auth, api, tutor, staff)
    detail = operator.get(f"{base}/").json()
    assert "buy_label" in detail["allowed_actions"] and detail["label"]["fiscal_mode"] == "declaration"
    options = operator.get(f"{base}/shipping-options/").json()
    assert options["chosen_service_id"] == 1

    fake_me.fail_checkout = True
    failed = operator.post(f"{base}/buy_label/", {}, format="json")
    assert failed.status_code == 502 and "Saldo" in failed.json()["detail"]
    fake_me.fail_checkout = False
    ok = operator.post(f"{base}/buy_label/", {}, format="json")
    assert ok.status_code == 200, ok.json()
    assert [c[0] for c in fake_me.calls].count("cart") == 1  # retomou sem colocar outra etiqueta no carrinho
    cart = next(c[1] for c in fake_me.calls if c[0] == "cart")
    assert cart["service"] == 1 and cart["options"]["non_commercial"] is True and "invoice" not in cart["options"]
    assert cart["from"]["state_register"] == "" and cart["to"]["document"] and cart["to"]["state_register"] == "ISENTO"
    volume = ShipmentVolume.objects.get(shipment=shipment)  # o que foi confirmado na conferência
    assert cart["volumes"] == [{"height": float(volume.height_cm), "width": float(volume.width_cm),
                                "length": float(volume.length_cm), "weight": volume.gross_weight_g / 1000}]
    assert all(isinstance(p["quantity"], str) and isinstance(p["unitary_value"], str) for p in cart["products"])

    shipment.refresh_from_db()
    assert shipment.tracking_code == "ME123BR" and shipment.label_print_url and shipment.label_registered_at
    assert shipment.carrier == "Correios" and shipment.service == "PAC"

    # postagem avisada pelo webhook confirma o envio sozinho (com a nota liberada)
    FiscalDocument.objects.filter(shipment=shipment).update(status="not_required", decision_note="teste")
    payload = {"event": "order.posted", "data": {"id": "me-label-1", "status": "posted", "tracking": "AA123456789BR"}}
    body = json.dumps(payload).encode()
    bad = api.post("/api/v1/logistics/melhorenvio/webhook/", body, content_type="application/json",
                   HTTP_X_ME_SIGNATURE="errada")
    assert bad.status_code == 401
    signature = base64.b64encode(hmac.new(b"segredo-app", body, hashlib.sha256).digest()).decode()
    good = api.post("/api/v1/logistics/melhorenvio/webhook/", body, content_type="application/json",
                    HTTP_X_ME_SIGNATURE=signature)
    assert good.status_code == 200 and good.json()["matched"] is True
    shipment.refresh_from_db()
    assert shipment.status == "shipped" and shipment.tracking_code == "AA123456789BR"
    assert shipment.tracking_url.endswith("AA123456789BR")
    assert shipment.order.status == "shipped"

    delivered = json.dumps({"event": "order.delivered", "data": {"id": "me-label-1", "status": "delivered"}}).encode()
    sig = base64.b64encode(hmac.new(b"segredo-app", delivered, hashlib.sha256).digest()).decode()
    api.post("/api/v1/logistics/melhorenvio/webhook/", delivered, content_type="application/json", HTTP_X_ME_SIGNATURE=sig)
    shipment.refresh_from_db()
    assert shipment.status == "delivered" and shipment.delivery_source == "carrier"
    assert TrackingEvent.objects.count() == 2


def test_production_label_requires_invoice_key(auth, api, tutor, staff, fake_me, settings):
    settings.MELHOR_ENVIO_ENV = "production"
    operator, shipment, base = _paid_checked_shipment(auth, api, tutor, staff)
    blocked = operator.post(f"{base}/buy_label/", {}, format="json")
    assert blocked.status_code == 400 and "NF-e" in blocked.json()["detail"]
    assert not any(c[0] == "cart" for c in fake_me.calls)

    key = "35261212345678000195550010000001231000001234"
    FiscalDocument.objects.filter(shipment=shipment).update(status="authorized", number="123", access_key=key)
    ok = operator.post(f"{base}/buy_label/", {}, format="json")
    assert ok.status_code == 200, ok.json()
    cart = next(c[1] for c in fake_me.calls if c[0] == "cart")
    assert cart["options"]["invoice"] == {"key": key} and cart["options"]["non_commercial"] is False
    assert cart["from"]["state_register"] == "123456789"


def test_cancel_label_frees_shipment_for_new_one(auth, api, tutor, staff, fake_me):
    operator, shipment, base = _paid_checked_shipment(auth, api, tutor, staff)
    assert operator.post(f"{base}/buy_label/", {"service_id": 2}, format="json").status_code == 200
    assert operator.post(f"{base}/cancel_label/", {}, format="json").status_code == 400  # sem motivo
    assert operator.post(f"{base}/cancel_label/", {"reason": "endereço errado"}, format="json").status_code == 200
    assert ("cancel", "me-label-1") in fake_me.calls
    shipment.refresh_from_db()
    assert not shipment.tracking_code and not shipment.label_external_id and shipment.label_registered_at is None
    # outra etiqueta só depois de conferir de novo; a cancelada fica no histórico
    assert "buy_label" not in operator.get(f"{base}/").json()["allowed_actions"]
    confirm_packing(operator, base)
    detail = operator.get(f"{base}/").json()
    assert "buy_label" in detail["allowed_actions"]
    assert [(x["external_id"], x["active"], x["refund_status"]) for x in detail["labels"]] == [("me-label-1", False, "pending")]


def test_admin_connection_status_and_sender(auth, staff, fake_me, settings):
    gestor = auth(staff["gestor"])
    status = gestor.get("/api/v1/admin/integrations/melhorenvio/").json()
    assert status["connected"] and status["connection"] == "token" and status["balance_cents"] == 15000
    assert status["sender_missing"] == []
    bad = gestor.patch("/api/v1/admin/integrations/melhorenvio/", {"sender": {**SENDER, "postal_code": "123"}}, format="json")
    assert bad.status_code == 400
    assert auth(staff["operacao"]).patch("/api/v1/admin/integrations/melhorenvio/", {"sender": SENDER},
                                         format="json").status_code == 403

    settings.MELHOR_ENVIO_CLIENT_ID = ""
    assert gestor.post("/api/v1/admin/integrations/melhorenvio/connect/").status_code == 400
    settings.MELHOR_ENVIO_CLIENT_ID = "123"
    url = gestor.post("/api/v1/admin/integrations/melhorenvio/connect/").json()["url"]
    assert url.startswith(settings.MELHOR_ENVIO_BASE_URL + "/oauth/authorize?") and "shipping-checkout" in url


def test_oauth_callback_stores_tokens(api, staff, settings, monkeypatch, db):
    from apps.logistics.views import make_oauth_state

    settings.MELHOR_ENVIO_CLIENT_ID, settings.MELHOR_ENVIO_CLIENT_SECRET = "123", "segredo"
    monkeypatch.setattr(me, "_token_request", lambda data: {"access_token": "novo", "refresh_token": "r1", "expires_in": 2592000})
    monkeypatch.setattr(me.MelhorEnvioClient, "me", lambda self: {"firstname": "Felipe", "lastname": "PetVila", "email": "f@x"})
    bad = api.get("/api/v1/logistics/melhorenvio/callback/", {"code": "c", "state": "forjado"})
    assert bad.status_code == 302 and "melhorenvio=erro" in bad["Location"]
    ok = api.get("/api/v1/logistics/melhorenvio/callback/", {"code": "c", "state": make_oauth_state(staff["gestor"])})
    assert "melhorenvio=conectado" in ok["Location"]
    config = MelhorEnvioConfig.load()
    assert config.access_token == "novo" and config.account_name == "Felipe PetVila"
    assert config.connected_by == staff["gestor"] and me.access_token() == "novo"


def test_oauth_callback_returns_to_admin_subdomain(api, settings, db):
    """Com o painel em subdomínio próprio, a volta do Melhor Envio cai no painel, não no site da loja."""
    settings.ADMIN_URL = "https://gestao.petvilaclub.com.br"
    resp = api.get("/api/v1/logistics/melhorenvio/callback/", {"error": "access_denied"})
    assert resp["Location"].startswith("https://gestao.petvilaclub.com.br/admin/configuracoes?")


def test_invalid_invoice_key_falls_back_or_blocks(auth, api, tutor, staff, fake_me, settings):
    operator, shipment, base = _paid_checked_shipment(auth, api, tutor, staff)
    nfce = "35261212345678000195650010000001231000001234"  # modelo 65 (NFC-e)
    FiscalDocument.objects.filter(shipment=shipment).update(status="authorized", number="1", access_key=nfce)
    settings.MELHOR_ENVIO_ENV = "production"
    blocked = operator.post(f"{base}/buy_label/", {}, format="json")
    assert blocked.status_code == 400 and "modelo 55" in blocked.json()["detail"]
    settings.MELHOR_ENVIO_ENV = "sandbox"
    assert operator.post(f"{base}/buy_label/", {}, format="json").status_code == 200
    cart = next(c[1] for c in fake_me.calls if c[0] == "cart")
    assert cart["options"]["non_commercial"] is True and "invoice" not in cart["options"]


def test_jadlog_cart_retries_with_agency_and_errors_are_detailed(auth, api, tutor, staff, fake_me):
    fake_me.with_jadlog = True
    fake_me.cart_needs_agency = True
    operator, shipment, base = _paid_checked_shipment(auth, api, tutor, staff)
    ok = operator.post(f"{base}/buy_label/", {"service_id": 3}, format="json")
    assert ok.status_code == 200, ok.json()
    carts = [c[1] for c in fake_me.calls if c[0] == "cart"]
    assert len(carts) == 2 and "agency" not in carts[0] and carts[1]["agency"] == 77
    assert ("agencies", (2, "SP", "São Paulo")) in fake_me.calls


def test_cart_refusal_shows_full_reason_and_raises_alert(auth, api, tutor, staff, fake_me, monkeypatch):
    operator, shipment, base = _paid_checked_shipment(auth, api, tutor, staff)

    def refuse(body):
        raise me.MelhorEnvioError(me._error_message(payload, 422), status=422, payload=payload)

    payload = {"message": "The given data was invalid.", "errors": {"to.postal_code": ["CEP não corresponde à UF."]}}
    monkeypatch.setattr(fake_me, "add_to_cart", refuse)
    failed = operator.post(f"{base}/buy_label/", {}, format="json")
    assert failed.status_code == 502
    assert "CEP não corresponde à UF" in failed.json()["detail"] and "Correios PAC" in failed.json()["detail"]
    alert = OperationalAlert.objects.get(kind="integration", title__contains=shipment.number)
    assert "to.postal_code" in alert.detail


def test_missing_customer_cpf_is_explained(auth, api, tutor, staff, fake_me):
    operator, shipment, base = _paid_checked_shipment(auth, api, tutor, staff)
    shipment.user.cpf = ""
    shipment.user.save(update_fields=["cpf"])
    failed = operator.post(f"{base}/buy_label/", {}, format="json")
    assert failed.status_code == 400 and "CPF" in failed.json()["detail"]
    assert not [c for c in fake_me.calls if c[0] == "cart"]
