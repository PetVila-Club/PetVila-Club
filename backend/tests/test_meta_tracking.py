"""Meta Ads: Pixel, Conversions API, consentimento, filas e catálogo (apps/tracking). A Meta é sempre simulada."""

import hashlib
import io
import json
import uuid
from datetime import timedelta

import pytest
import requests
from django.core.management import call_command
from django.db import DatabaseError
from django.utils import timezone

from apps.accounts.models import User
from apps.backoffice.customer_purge import anonymize_customer, delete_customer
from apps.backoffice.models import PurgeSnapshot
from apps.catalog.models import SKU
from apps.core.models import AuditLog, OperationalAlert, OperationalSetting
from apps.marketing.models import Contact
from apps.orders.models import Order
from apps.payments.models import Payment, Refund
from apps.subscriptions.models import Subscription
from apps.tracking import crypto, dispatch, meta, services
from apps.tracking.models import Acquisition, Delivery, Event, MetaConfig, Visitor

from .conftest import webhook
from .test_site_visits import buy
from .test_subscription_flow import contract, pay_first_cycle

API = "/api/v1/tracking/"
ADMIN = "/api/v1/admin/meta-ads/"
UA = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) Mobile/15E148"
VID = "visitante-0001"
TOKEN = "EAAB" + "x" * 60 + "WXYZ"
FBP = "fb.1.1766750000000.1234567890"


def tracking_on(value=True):
    OperationalSetting.objects.update_or_create(key="conversion_tracking_enabled", defaults={"value": value})


@pytest.fixture
def live(db, settings):
    tracking_on()
    settings.PAYMENTS_FAKE_MODE = True  # o provedor segue simulado; só a trava de ambiente é liberada
    settings.FRONTEND_URL = "https://loja.teste"
    return MetaConfig.objects.create(pk=1, mode="live", pixel_enabled=True, capi_enabled=True, pixel_id="1111111111",
                                     token_cipher=crypto.encrypt(TOKEN), test_event_code="TEST123",
                                     tester_key="chave-de-teste", catalog_key="chave-catalogo")


@pytest.fixture(autouse=True)
def _live_allowed(monkeypatch):
    monkeypatch.setattr(meta, "live_allowed", lambda: True)


class FakeMeta:
    def __init__(self):
        self.calls, self.answer = [], None

    def post(self, url, json=None, timeout=None, allow_redirects=None):
        self.calls.append({"url": url, **json})
        if isinstance(self.answer, Exception):
            raise self.answer
        status, body = self.answer(json) if callable(self.answer) else self.answer or (
            200, {"events_received": len(json["data"]), "fbtrace_id": "TRACE1"})
        res = requests.Response()
        res.status_code, res._content = status, __import__("json").dumps(body).encode()
        return res

    @property
    def events(self):
        return [e for c in self.calls for e in c["data"]]


@pytest.fixture(autouse=True)
def fb(monkeypatch):
    fake = FakeMeta()
    monkeypatch.setattr(meta.requests, "post", fake.post)
    return fake


def sku(slug="bolinha-vila"):
    return SKU.objects.get(product__slug=slug)


def touch(client, *, consent="granted", visitor=VID, clicks=None, **touch_data):
    res = client.post(API + "touch/", {"visitor": visitor, "consent": consent, "touch": touch_data or {"landing": "/"},
                                       "clicks": clicks if clicks is not None else {"fbp": FBP}},
                      format="json", HTTP_USER_AGENT=UA)
    assert res.json() == {"ok": True}


def browser(client, visitor=VID, consent="granted", **kwargs):
    """Cliente logado com o cabeçalho que a loja manda nas chamadas."""
    touch(client, consent=consent, visitor=visitor, **kwargs)
    client.credentials(HTTP_X_PV_VISITOR=visitor, HTTP_USER_AGENT=UA, HTTP_X_FORWARDED_FOR="203.0.113.9")
    return client


def fire(client, name, visitor=VID, **data):
    res = client.post(API + "events/", {"visitor": visitor, "name": name, "event_id": uuid.uuid4().hex, "pixel": True,
                                        "page": "/loja", **data}, format="json", HTTP_USER_AGENT=UA)
    assert res.status_code == 200
    return res.json()["event"]


def names():
    return sorted(Event.objects.values_list("name", flat=True))


def pay(api, payment, event="PAYMENT_CONFIRMED", status="CONFIRMED", **kw):
    res = webhook(api, event, payment.external_id, status, **kw)
    assert res.status_code == 200, res.content


def store_order(client, user, billing="PIX"):
    order = buy(client, user, sku(), billing)
    order = order if isinstance(order, Order) else Order.objects.filter(user=user).latest("pk")
    return order, order.payments.get()


# ---------------------------------------------------------------- navegação


def test_store_and_club_navigation(live, seeded, api, fb):
    browser(api)
    view = fire(api, "ViewContent", items=[{"sku_id": sku().pk}])
    assert view["data"]["content_ids"] == [f"pv-{sku().pk}"]
    assert (view["data"]["value"], view["data"]["currency"]) == (39.9, "BRL")
    assert view["data"]["business_vertical"] == "store" and view["data"]["sku"] == sku().code
    cart = fire(api, "AddToCart", items=[{"sku_id": sku().pk, "quantity": 2}])
    assert cart["data"]["value"] == 79.8 and cart["data"]["contents"][0]["quantity"] == 2
    checkout = fire(api, "InitiateCheckout", items=[{"sku_id": sku().pk, "quantity": 3}])
    assert checkout["data"]["num_items"] == 3 and checkout["data"]["value"] == 119.7
    club = fire(api, "ViewContent", plan="*")
    assert club["data"]["business_vertical"] == "club" and "club-care" in club["data"]["content_ids"]
    plan = fire(api, "InitiateCheckout", plan="care")
    assert plan["data"]["plan_id"] == "care" and "value" not in plan["data"]
    assert fire(api, "Search", search="  Ração  Filhote ")["data"]["search_string"] == "ração filhote"

    dispatch.run_once()
    assert len(fb.calls) == 1 and len(fb.events) == 6
    assert fb.calls[0]["url"] == "https://graph.facebook.com/v27.0/1111111111/events"
    sent = {e["event_id"]: e for e in fb.events}[view["event_id"]]
    assert sent["event_name"] == "ViewContent" and sent["custom_data"] == view["data"]  # Pixel e CAPI iguais
    assert sent["event_source_url"] == "https://loja.teste/loja" and sent["action_source"] == "website"
    assert sent["user_data"]["client_user_agent"] == UA and sent["user_data"]["fbp"] == FBP


def test_browser_cannot_forge_conversions_or_prices(live, seeded, api):
    browser(api)
    assert fire(api, "Purchase", items=[{"sku_id": sku().pk}], value=9999) is None
    assert fire(api, "ViewContent", items=[{"sku_id": sku().pk, "price": 1}], value=1)["data"]["value"] == 39.9
    assert fire(api, "ViewContent", items=[{"sku_id": 999999}]) is None
    assert fire(api, "ViewContent", items="x") is None
    assert fire(api, "InitiateCheckout", plan="nao-existe") is None


@pytest.mark.parametrize("term", ["ana@exemplo.com", "11 98765-4321", "123.456.789-09", "11987654321", "a"])
def test_personal_data_typed_in_search_is_ignored(live, seeded, api, term):
    browser(api)
    assert fire(api, "Search", search=term) is None


def test_same_event_twice_counts_once(live, seeded, api):
    browser(api)
    body = {"visitor": VID, "name": "AddToCart", "event_id": uuid.uuid4().hex, "items": [{"sku_id": sku().pk}]}
    first = api.post(API + "events/", body, format="json", HTTP_USER_AGENT=UA).json()["event"]
    again = api.post(API + "events/", body, format="json", HTTP_USER_AGENT=UA).json()["event"]
    assert first and again is None and Event.objects.count() == 1


# ---------------------------------------------------------------- compra avulsa


def test_pix_purchase_only_after_confirmation(live, tutor, auth, api, fb):
    client = browser(auth(tutor), utm_source="instagram", utm_medium="paid", utm_campaign="verao",
                     clicks={"fbp": FBP, "fbclid": "IwAR0abcDEF"})
    order, payment = store_order(client, tutor)
    assert names() == ["AddPaymentInfo"]
    dispatch.run_once()
    pay(api, payment, event_id="evt-1")
    assert names() == ["AddPaymentInfo", "Purchase"]
    dispatch.run_once()
    sent = next(e for e in fb.events if e["event_name"] == "Purchase")
    assert sent["event_id"] == f"pv.purchase.order.{order.pk}"
    data = sent["custom_data"]
    assert data["value"] == payment.value_cents / 100 == order.total_cents / 100 and data["currency"] == "BRL"
    assert data["order_id"] == order.number and data["purchase_type"] == "one_time"
    assert data["business_vertical"] == "store" and data["contents"][0]["id"] == f"pv-{sku().pk}"
    person = sent["user_data"]
    assert person["em"] == [hashlib.sha256(tutor.email.lower().encode()).hexdigest()]
    assert person["client_ip_address"] == "203.0.113.9" and person["fbc"].endswith(".IwAR0abcDEF")
    raw = json.dumps(fb.calls)
    for secret in (tutor.email, tutor.full_name, tutor.cpf or "sem-cpf"):
        assert secret not in raw
    acq = order.acquisition
    assert (acq.source, acq.utm_campaign, acq.first_touch["utm_campaign"]) == ("Instagram", "verao", "verao")
    done = Delivery.objects.get(event__name="Purchase")
    assert done.status == "sent" and done.trace_id == "TRACE1" and done.user_data == {}


def test_repeated_webhooks_send_one_purchase(live, tutor, auth, api, fb):
    order, payment = store_order(browser(auth(tutor)), tutor)
    pay(api, payment, event_id="evt-1")
    pay(api, payment, event_id="evt-1")
    pay(api, payment, "PAYMENT_RECEIVED", "RECEIVED", event_id="evt-2")
    dispatch.run_once()
    dispatch.run_once()
    assert [e["event_name"] for e in fb.events].count("Purchase") == 1


def test_card_approved_and_refused(live, tutor, auth, api):
    client = browser(auth(tutor))
    _order, refused = store_order(client, tutor, "CREDIT_CARD")
    pay(api, refused, "PAYMENT_CREDIT_CARD_CAPTURE_REFUSED", "PENDING", event_id="evt-r")
    assert "Purchase" not in names()
    pay(api, refused, event_id="evt-ok", value=refused.value_cents / 100)
    assert Event.objects.get(name="Purchase").value_cents == refused.value_cents


def test_unpaid_and_canceled_orders_never_become_purchase(live, tutor, auth, api):
    from apps.orders.services import cancel_unpaid_order

    order, payment = store_order(browser(auth(tutor)), tutor)
    pay(api, payment, "PAYMENT_OVERDUE", "OVERDUE", event_id="evt-o")
    cancel_unpaid_order(order.pk, reason="teste")
    pay(api, payment, event_id="evt-tarde")  # pagamento depois do cancelamento: decisão humana, não é venda
    assert "Purchase" not in names()


def test_refunded_before_sending_is_not_sent(live, tutor, auth, api, fb):
    order, payment = store_order(browser(auth(tutor)), tutor)
    pay(api, payment, event_id="evt-1")
    pay(api, payment, "PAYMENT_REFUNDED", "REFUNDED", event_id="evt-2")
    order.refresh_from_db()
    assert order.status == "refunded"
    assert conversions(api)["events"] == []  # nem pelo Pixel
    dispatch.run_once()
    assert "Purchase" not in [e["event_name"] for e in fb.events]
    assert Delivery.objects.get(event__name="Purchase").status == "skipped"


def refund(payment, cents, actor):
    from apps.payments.services import request_refund

    return request_refund(Payment.objects.get(pk=payment.pk), cents, actor=actor, reason="teste", key=uuid.uuid4().hex)


def revenue(client):
    body = client.get(ADMIN).json()["indicators"]
    return body, {r["key"]: (r["gross_cents"], r["refunded_cents"], r["net_cents"]) for r in body["revenue"]["rows"]}


def test_canceled_before_sending_is_not_sent(live, tutor, auth, api, fb, staff):
    order, payment = store_order(browser(auth(tutor)), tutor)
    pay(api, payment)
    Order.objects.filter(pk=order.pk).update(status="canceled")
    dispatch.run_once()
    assert fb.events == [] and revenue(auth(staff["gestor"]))[0]["purchases"] == 0


def test_partial_refund_before_sending_goes_with_what_was_kept(live, tutor, auth, api, fb, staff):
    order, payment = store_order(browser(auth(tutor), utm_source="instagram", utm_campaign="verao"), tutor)
    pay(api, payment)
    refund(payment, 1000, staff["gestor"])
    kept = payment.value_cents - 1000
    pixel = next(e for e in conversions(api)["events"] if e["name"] == "Purchase")
    dispatch.run_once()
    dispatch.run_once()
    sent = [e for e in fb.events if e["event_name"] == "Purchase"]
    assert len(sent) == 1 and sent[0]["custom_data"]["value"] == pixel["data"]["value"] == kept / 100
    assert Event.objects.get(name="Purchase").value_cents == kept
    body, rows = revenue(auth(staff["gestor"]))
    assert rows == {"store": (payment.value_cents, 1000, kept)} and body["purchases"] == 1
    assert body["campaigns"] == [{"name": "verao", "count": 1, "net_cents": kept}]


@pytest.mark.parametrize("full", [False, True])
def test_refund_after_sending_changes_only_our_numbers(live, tutor, auth, api, fb, staff, full):
    _order, payment = store_order(browser(auth(tutor), utm_source="instagram"), tutor)
    pay(api, payment, event_id="evt-1")
    dispatch.run_once()
    before = len(fb.events)
    value = payment.value_cents if full else 1500
    refund(payment, value, staff["gestor"])
    if full:
        pay(api, payment, "PAYMENT_REFUNDED", "REFUNDED", event_id="evt-2")
    dispatch.run_once()
    assert len(fb.events) == before  # nenhum evento de compra negativa ou artificial
    body, rows = revenue(auth(staff["gestor"]))
    assert rows["store"] == (payment.value_cents, value, payment.value_cents - value)
    assert body["purchases"] == (0 if full else 1)
    assert body["revenue"]["net_cents"] == payment.value_cents - value
    assert Refund.objects.filter(status="done").count() == 1


def test_chargeback_leaves_the_net_revenue(live, tutor, auth, api, staff, fb):
    _order, payment = store_order(browser(auth(tutor), utm_source="instagram"), tutor)
    pay(api, payment, event_id="evt-1")
    pay(api, payment, "PAYMENT_CHARGEBACK_REQUESTED", "CHARGEBACK_REQUESTED", event_id="evt-2")
    dispatch.run_once()
    assert "Purchase" not in [e["event_name"] for e in fb.events]
    assert revenue(auth(staff["gestor"]))[1]["store"][2] == 0


def test_team_purchase_is_not_a_result(live, tutor, auth, api, staff):
    tutor.groups.add(staff["atendimento"].groups.first())
    _order, payment = store_order(browser(auth(tutor)), tutor)
    pay(api, payment)
    assert not Event.objects.exists()


# ---------------------------------------------------------------- assinatura


def first_box(auth, api, tutor):
    client = browser(auth(tutor))
    res = contract(client, tutor, [tutor.dogs.first()])
    assert res.status_code == 201, res.content
    payload = res.json()["subscriptions"][0]
    assert "Purchase" not in names() and "Subscribe" not in names()
    assert pay_first_cycle(api, payload).status_code == 200
    return Subscription.objects.get(pk=payload["id"])


def test_first_box_payment_is_purchase_plus_subscribe_without_value(live, tutor, auth, api, fb):
    sub = first_box(auth, api, tutor)
    dispatch.run_once()
    sent = {e["event_name"]: e["custom_data"] for e in fb.events}
    paid = Payment.objects.get(subscription=sub)
    assert sent["Purchase"]["value"] == paid.value_cents / 100
    assert "value" not in sent["Subscribe"] and "currency" not in sent["Subscribe"]
    for data in (sent["Purchase"], sent["Subscribe"]):
        assert data["business_vertical"] == "club" and data["purchase_type"] == "subscription_initial"
        assert (data["plan_id"], data["plan_name"]) == ("care", sub.plan.name)
        assert data["subscription_period"] == "trimestral" and data["content_ids"] == ["club-care"]


@pytest.mark.parametrize("send_renewals", [False, True])
def test_renewal_is_never_a_new_purchase(live, tutor, auth, api, fb, send_renewals):
    MetaConfig.objects.update(send_renewals=send_renewals)
    sub = first_box(auth, api, tutor)
    dispatch.run_once()
    fb.calls.clear()
    res = webhook(api, "PAYMENT_CONFIRMED", "pay_renovacao", "CONFIRMED", event_id="evt-ren", value=sub.price_cents / 100,
                  subscription=sub.asaas_subscription_id, due_date="2027-02-10")
    assert res.status_code == 200
    renewal = Event.objects.get(name="SubscriptionRenewal")
    assert renewal.purchase_type == "subscription_renewal"
    dispatch.run_once()
    assert [e["event_name"] for e in fb.events] == (["SubscriptionRenewal"] if send_renewals else [])
    if send_renewals:
        assert fb.events[0]["action_source"] == "system_generated"
        assert "client_ip_address" not in fb.events[0]["user_data"]
    assert names().count("Purchase") == names().count("Subscribe") == 1
    webhooks_again = webhook(api, "PAYMENT_CONFIRMED", "pay_renovacao", "CONFIRMED", event_id="evt-ren2")
    assert webhooks_again.status_code == 200 and names().count("SubscriptionRenewal") == 1


def test_cancellation_sends_nothing(live, tutor, auth, api):
    sub = first_box(auth, api, tutor)
    before = Event.objects.count()
    res = auth(tutor).post(f"/api/v1/me/subscriptions/{sub.pk}/cancel/", {"reason": "teste"}, format="json")
    assert res.status_code == 200, res.content
    assert Event.objects.count() == before


def test_subscription_canceled_or_refunded(live, tutor, auth, api, staff, fb):
    sub = first_box(auth, api, tutor)
    paid = Payment.objects.get(subscription=sub)
    webhook(api, "PAYMENT_CONFIRMED", "pay_renovacao", "CONFIRMED", event_id="evt-ren", value=sub.price_cents / 100,
            subscription=sub.asaas_subscription_id, due_date="2027-02-10")
    Payment.objects.filter(pk=paid.pk).update(confirmed_at=timezone.now() - timedelta(minutes=5))
    renewal = Payment.objects.get(external_id="pay_renovacao")
    Subscription.objects.filter(pk=sub.pk).update(status="canceled")
    gestor = auth(staff["gestor"])
    body, rows = revenue(gestor)
    # cancelar não devolve dinheiro: a venda conta, com o aviso de que já foi cancelada
    assert (body["subscriptions"], body["canceled_subscriptions"]) == (1, 1)
    assert rows == {"club_new": (paid.value_cents, 0, paid.value_cents),
                    "club_renewal": (renewal.value_cents, 0, renewal.value_cents)}  # sem somar Purchase com Subscribe
    dispatch.run_once()
    assert sorted(e["event_name"] for e in fb.events) == ["AddPaymentInfo", "Purchase"]  # cancelada antes: sem Subscribe
    refund(paid, paid.value_cents, staff["gestor"])
    body, rows = revenue(gestor)
    assert body["subscriptions"] == 0 and rows["club_new"][2] == 0 and rows["club_renewal"][2] == renewal.value_cents


# ---------------------------------------------------------------- Pixel e CAPI juntos


def conversions(client, **extra):
    return client.post(API + "conversions/", {"visitor": VID, **extra}, format="json").json()


def test_pixel_fires_the_same_event_id_once(live, tutor, auth, api, fb):
    order, payment = store_order(browser(auth(tutor)), tutor)
    pay(api, payment)
    waiting = conversions(api)["events"]
    assert [e["name"] for e in waiting] == ["AddPaymentInfo", "Purchase"]
    ids = [e["event_id"] for e in waiting]
    assert conversions(api, ids=ids)["claimed"] == ids
    assert conversions(api, ids=ids)["claimed"] == []  # outra aba ou F5
    assert conversions(api)["events"] == []
    dispatch.run_once()
    assert {e["event_id"] for e in fb.events} == set(ids)
    assert {e["event_id"]: e["custom_data"] for e in fb.events} == {e["event_id"]: e["data"] for e in waiting}
    assert conversions(api, visitor="outro-visitante")["events"] == []


def test_server_copy_expires_before_meta_stops_joining_them(live, tutor, auth, api, fb):
    _order, payment = store_order(browser(auth(tutor)), tutor)
    pay(api, payment)
    Event.objects.filter(name="Purchase").update(browser_at=timezone.now() - timedelta(hours=48))
    dispatch.run_once()
    assert "Purchase" not in [e["event_name"] for e in fb.events]


# ---------------------------------------------------------------- consentimento


@pytest.mark.parametrize("choice", ["denied", ""])
def test_without_consent_nothing_goes_to_meta(live, tutor, auth, api, fb, choice):
    client = browser(auth(tutor), consent=choice, utm_source="instagram", utm_campaign="verao",
                     clicks={"fbp": FBP, "fbclid": "IwAR0abcDEF", "gclid": "Cj0KCQiA"})
    assert fire(client, "ViewContent", items=[{"sku_id": sku().pk}]) is None
    order, payment = store_order(client, tutor)
    pay(api, payment)
    dispatch.run_once()
    assert fb.calls == [] and not Delivery.objects.exists() and conversions(api)["events"] == []
    assert not Event.objects.exists()
    row = Visitor.objects.get()
    assert not any([row.fbclid, row.gclid, row.fbp, row.fbc])
    if choice == "denied":  # recusou: nem a origem própria é guardada
        assert not Acquisition.objects.exists() and not any([row.utm_campaign, row.landing, row.first_touch])
        return
    acq = Acquisition.objects.get(order=order)
    assert acq.utm_campaign == "verao"  # origem própria da loja, sem identificador de anúncio
    assert not any([acq.fbclid, acq.gclid, acq.fbp, acq.fbc, acq.client_ip, acq.user_agent, acq.consent])


def test_order_without_visitor_header_sends_nothing(live, tutor, auth, api):
    _order, payment = store_order(auth(tutor), tutor)
    pay(api, payment)
    assert not Event.objects.exists() and not Acquisition.objects.exists()


def test_withdrawing_consent_cancels_the_queue(live, tutor, auth, api, fb):
    client = browser(auth(tutor), utm_source="instagram", utm_campaign="verao")
    order, payment = store_order(client, tutor)
    touch(client, consent="denied")
    pay(api, payment)  # pagou depois de retirar o aceite
    dispatch.run_once()
    assert fb.calls == []
    assert set(Delivery.objects.values_list("status", flat=True)) == {"skipped"}
    assert not Delivery.objects.exclude(user_data={}).exists()
    acq = Acquisition.objects.get(order=order)
    assert not acq.consent and not acq.fbp and not acq.client_ip and not acq.visitor and acq.utm_campaign == "verao"
    row = Visitor.objects.get()
    assert (row.consent, row.utm_campaign, row.fbp, row.first_touch) == ("denied", "", "", {})
    events, acquisitions = Event.objects.count(), Acquisition.objects.count()
    touch(client, consent="denied", utm_source="google", utm_campaign="outra")  # segue navegando e compra de novo
    fire(client, "ViewContent", items=[{"sku_id": sku().pk}])
    _order, payment = store_order(client, tutor)
    pay(api, payment)
    assert (Event.objects.count(), Acquisition.objects.count()) == (events, acquisitions)
    assert Visitor.objects.get().utm_campaign == ""


def test_withdrawal_while_the_batch_is_leaving(live, tutor, auth, api, fb):
    client = browser(auth(tutor))
    _order, payment = store_order(client, tutor)
    pay(api, payment)
    rows = dispatch._claim(False, timezone.now())
    assert len(rows) == 2
    touch(client, consent="denied")
    assert dispatch._send(rows, meta.credentials(MetaConfig.load()), timezone.now())["sent"] == 0
    assert fb.calls == [] and set(Delivery.objects.values_list("status", flat=True)) == {"skipped"}


def test_withdrawal_counts_even_with_tracking_off(live, tutor, auth, api, fb):
    client = browser(auth(tutor))
    store_order(client, tutor)
    tracking_on(False)
    touch(client, consent="denied")
    assert Delivery.objects.get().status == "skipped"
    touch(client, consent="granted")
    touch(client, consent="denied", visitor="visitante-0002")
    assert Visitor.objects.get().consent == "denied"  # desligada: nada novo é guardado


# ---------------------------------------------------------------- Meta fora do ar


def test_meta_down_never_touches_the_payment_and_is_retried(live, tutor, auth, api, fb):
    fb.answer = requests.ConnectionError(f"https://graph.facebook.com?access_token={TOKEN}")
    order, payment = store_order(browser(auth(tutor)), tutor)
    pay(api, payment)
    order.refresh_from_db()
    assert order.status == "paid" and fb.calls == []  # o webhook nem fala com a Meta
    assert dispatch.run_once()["retry"] == 2
    row = Delivery.objects.get(event__name="Purchase")
    assert row.status == "pending" and row.attempts == 1 and row.next_attempt_at > timezone.now()
    assert TOKEN not in row.message
    dispatch.run_once()
    assert len(fb.calls) == 1  # ainda não chegou a hora
    fb.answer = None
    Delivery.objects.update(next_attempt_at=timezone.now())
    assert dispatch.run_once()["sent"] == 2


def test_tracking_failure_never_breaks_checkout_or_payment(live, tutor, auth, api, monkeypatch):
    def broken(*a, **k):
        Event.objects.raw("select 1/0")[0]

    monkeypatch.setattr(services, "_record", broken)
    order, payment = store_order(browser(auth(tutor)), tutor)
    pay(api, payment)
    order.refresh_from_db()
    assert order.status == "paid" and order.shipments.exists() and not Event.objects.exists()
    with pytest.raises(DatabaseError):
        broken()


def test_one_bad_event_does_not_hold_the_batch(live, tutor, auth, api, fb):
    _order, payment = store_order(browser(auth(tutor)), tutor)
    pay(api, payment)

    def answer(body):
        if any(e["event_name"] == "AddPaymentInfo" for e in body["data"]):
            return 400, {"error": {"message": "Invalid parameter", "code": 100, "fbtrace_id": "T9"}}
        return 200, {"events_received": len(body["data"]), "fbtrace_id": "T1"}

    fb.answer = answer
    assert dispatch.run_once() == {"sent": 1, "failed": 1, "retry": 0, "expired": 0}
    bad = Delivery.objects.get(event__name="AddPaymentInfo")
    assert bad.status == "failed" and "código 100" in bad.message and bad.trace_id == "T9"


def test_expired_token_keeps_queue_and_warns(live, tutor, auth, api, fb):
    _order, payment = store_order(browser(auth(tutor)), tutor)
    pay(api, payment)
    fb.answer = (400, {"error": {"message": f"Error validating access token {TOKEN}", "code": 190}})
    assert dispatch.run_once()["retry"] == 2
    cfg = MetaConfig.load()
    assert cfg.check_ok is False and TOKEN not in cfg.check_message
    alert = OperationalAlert.objects.get(dedupe_key__startswith="meta-auth")
    assert TOKEN not in alert.detail


def test_old_events_expire_and_lose_personal_data(live, tutor, auth, api, fb):
    _order, payment = store_order(browser(auth(tutor)), tutor)
    pay(api, payment)
    Event.objects.update(occurred_at=timezone.now() - timedelta(days=7))
    Delivery.objects.filter(event__name="AddPaymentInfo").update(status="failed")  # já tinha falhado antes
    assert dispatch.run_once()["expired"] == 1 and fb.calls == []
    services.purge_old()  # rotina de hora em hora
    assert not Delivery.objects.exclude(status="failed", user_data={}).exists()


def test_worker_that_died_is_resumed(live, tutor, auth, api, fb):
    _order, payment = store_order(browser(auth(tutor)), tutor)
    Delivery.objects.update(status="sending", lease_until=timezone.now() + timedelta(minutes=2))
    assert dispatch.run_once()["sent"] == 0
    Delivery.objects.update(lease_until=timezone.now() - timedelta(seconds=1))
    assert dispatch.run_once()["sent"] == 1


# ---------------------------------------------------------------- teste x produção, liga/desliga


def test_everything_starts_off(seeded, tutor, auth, api, fb):
    conf = api.post(API + "config/", {}, format="json").json()
    assert conf["active"] is False and conf["tracking"] is False
    client = browser(auth(tutor), utm_source="instagram", utm_campaign="verao")
    assert fire(client, "ViewContent", items=[{"sku_id": sku().pk}]) is None
    order, payment = store_order(client, tutor)
    pay(api, payment)
    order.refresh_from_db()
    assert order.status == "paid" and dispatch.run_once()["sent"] == 0 and fb.calls == []
    for model in (Visitor, Acquisition, Event, Delivery):  # nem o registro interno existe
        assert not model.objects.exists()
    assert api.get(API + "catalog/meta.csv").status_code == 404
    MetaConfig.objects.create(pk=1, mode="live", capi_enabled=True, pixel_id="1111111111", token_cipher=crypto.encrypt(TOKEN))
    dispatch.run_once()
    assert fb.calls == []  # ligar não manda o passado


def test_test_mode_only_reaches_testers_and_always_carries_the_test_code(live, tutor, auth, api, fb):
    MetaConfig.objects.update(mode="test")
    assert api.post(API + "config/", {}, format="json").json()["active"] is False
    conf = api.post(API + "config/", {"test_key": "chave-de-teste"}, format="json").json()
    assert conf["active"] and conf["test"] and conf["pixel_id"] == "1111111111"
    assert TOKEN not in json.dumps(conf)
    client = browser(auth(tutor))
    _order, payment = store_order(client, tutor)
    pay(api, payment)
    assert not Delivery.objects.exists()

    client.post(API + "touch/", {"visitor": VID, "consent": "granted", "test_key": "chave-de-teste"}, format="json")
    _order, payment = store_order(client, tutor)
    pay(api, payment)
    dispatch.run_once()
    assert fb.calls and all(c["test_event_code"] == "TEST123" and c["access_token"] == TOKEN for c in fb.calls)
    MetaConfig.objects.update(test_event_code="")
    fire(client, "ViewContent", items=[{"sku_id": sku().pk}])
    fb.calls.clear()
    dispatch.run_once()
    assert fb.calls == []  # sem o código, um teste cairia nos números reais


def test_test_code_never_goes_with_production_events(live, tutor, auth, api, staff, fb, settings):
    settings.META_TEST_EVENT_CODE = "TESTENV"
    MetaConfig.objects.update(mode="test")
    key = {"visitor": VID, "consent": "granted", "test_key": "chave-de-teste"}
    client = auth(tutor)
    client.post(API + "touch/", key, format="json", HTTP_USER_AGENT=UA)
    client.credentials(HTTP_X_PV_VISITOR=VID, HTTP_USER_AGENT=UA)
    _order, payment = store_order(client, tutor)  # pedido de teste ainda na fila
    assert Delivery.objects.get().test

    assert save(auth(staff["gestor"]), mode="live").status_code == 200
    pay(api, payment)  # pago depois da virada: continua sendo teste
    dispatch.run_once()
    assert fb.calls == [] and Delivery.objects.get().status == "skipped"

    client.post(API + "touch/", key, format="json", HTTP_USER_AGENT=UA)  # o link de teste não vale mais
    assert not Visitor.objects.get().tester
    _order, payment = store_order(client, tutor)
    pay(api, payment)
    dispatch.run_once()
    assert len(fb.events) == 2 and all("test_event_code" not in c for c in fb.calls)
    auth(staff["gestor"]).post(ADMIN + "test/")
    assert "test_event_code" not in fb.calls[-1]


def test_real_pixel_requires_real_payments(live, settings, monkeypatch, api):
    monkeypatch.undo()
    settings.PAYMENTS_FAKE_MODE, settings.ASAAS_ENV = True, "production"
    assert not meta.live_allowed()
    settings.PAYMENTS_FAKE_MODE, settings.ASAAS_ENV = False, "sandbox"
    assert not meta.live_allowed() and api.post(API + "config/", {}, format="json").json()["active"] is False
    settings.ASAAS_ENV = "production"
    assert meta.live_allowed()


def test_kill_switch(live, tutor, auth, api, fb):
    tracking_on(False)
    assert api.post(API + "config/", {}, format="json").json()["active"] is False
    client = auth(tutor)
    client.credentials(HTTP_X_PV_VISITOR=VID)
    _order, payment = store_order(client, tutor)
    pay(api, payment)
    assert not Event.objects.exists() and not Acquisition.objects.exists()


# ---------------------------------------------------------------- contato e cadastro


def test_lead_and_registration(live, seeded, api, fb):
    browser(api)
    lead = {"name": "Ana", "email": "Ana@Exemplo.com", "phone": "11987654321", "accept_privacy": True, "page": "/club"}
    assert api.post("/api/v1/crm/signup/", lead, format="json").status_code == 201
    api.post("/api/v1/crm/signup/", lead, format="json")
    assert api.post("/api/v1/crm/signup/", {**lead, "email": "robo@x.com", "website": "x"}, format="json").status_code == 201
    assert names() == ["Lead"] and Contact.objects.count() == 1
    dispatch.run_once()
    person = fb.events[0]["user_data"]
    assert person["em"] == [hashlib.sha256(b"ana@exemplo.com").hexdigest()]
    assert person["ph"] == [hashlib.sha256(b"5511987654321").hexdigest()]

    user = User.objects.create_user("novo@petvila.local", "senha-forte-123", full_name="Novo")
    services.registration(user)
    assert names() == ["Lead"]  # sem aceite conhecido, nada é registrado
    Acquisition.objects.create(signup=user, visitor=VID, consent=True)
    services.registration(user)
    services.registration(user)
    assert names() == ["CompleteRegistration", "Lead"]


def test_account_created_at_checkout_is_one_registration(live, seeded, api):
    browser(api, utm_source="google", utm_medium="cpc")
    res = api.post("/api/v1/auth/checkout-account/", {
        "full_name": "Compra Rápida", "email": "rapida@exemplo.com", "cpf": "11144477735", "phone": "11987654321",
        "accept_terms": True}, format="json")
    assert res.status_code == 201, res.content
    user = User.objects.get(email="rapida@exemplo.com")
    assert Event.objects.get(name="CompleteRegistration").consent and user.acquisition.source == "Google"


def test_direct_visit_keeps_the_campaign_for_30_days(live, api):
    touch(api, utm_source="facebook", utm_campaign="janeiro")
    touch(api, landing="/loja")
    row = Visitor.objects.get()
    assert row.utm_campaign == "janeiro"
    touch(api, utm_source="google", utm_campaign="busca")
    row.refresh_from_db()
    assert row.utm_campaign == "busca" and row.first_touch["utm_campaign"] == "janeiro"
    Visitor.objects.update(touched_at=timezone.now() - timedelta(days=31))
    touch(api, landing="/loja")
    row.refresh_from_db()
    assert row.utm_campaign == "" and "utm_campaign" not in row.first_touch


# ---------------------------------------------------------------- LGPD


def test_anonymize_and_delete_remove_ad_identifiers(live, tutor, auth, api, admin_user):
    order, payment = store_order(browser(auth(tutor)), tutor)
    pay(api, payment)
    anonymize_customer(tutor, admin_user, "EXCLUIR")
    acq = Acquisition.objects.get(order=order)
    assert not any([acq.visitor, acq.fbp, acq.client_ip, acq.user_agent])
    assert not Visitor.objects.exists() and not Delivery.objects.exclude(user_data={}).exists()
    assert not Event.objects.exclude(visitor="").exists()


def test_deleted_customer_snapshot_has_no_ad_identifiers(live, tutor, auth, admin_user):
    store_order(browser(auth(tutor)), tutor)
    delete_customer(tutor, admin_user, "EXCLUIR")
    data = PurgeSnapshot.objects.get().data
    raw = json.dumps([r for r in (json.loads(data) if isinstance(data, str) else data) if r["model"].startswith("tracking.")])
    assert "tracking.acquisition" in raw and FBP not in raw and "203.0.113.9" not in raw
    assert not Acquisition.objects.exists()


def test_retention(live, tutor, auth, api):
    client = browser(auth(tutor))
    fire(client, "ViewContent", items=[{"sku_id": sku().pk}])
    order, _payment = store_order(client, tutor)
    old = timezone.now() - timedelta(days=100)
    Event.objects.update(occurred_at=old)
    Acquisition.objects.update(created_at=old)
    Visitor.objects.update(seen_at=old)
    services.purge_old()
    assert names() == ["AddPaymentInfo"] and not Visitor.objects.exists()
    acq = Acquisition.objects.get(order=order)
    assert not acq.client_ip and not acq.fbp


# ---------------------------------------------------------------- painel


def save(client, **data):
    return client.post(ADMIN + "config/", data, format="json")


def test_admin_config_hides_token_and_validates(seeded, staff, auth):
    gestor = auth(staff["gestor"])
    ready = {"pixel_id": "1111111111", "token": TOKEN, "test_event_code": "TEST9"}
    refused = save(gestor, **ready, capi_enabled=True)
    assert refused.status_code == 400 and "medição de origem" in refused.content.decode()
    assert save(gestor, tracking_enabled=True).json()["tracking_enabled"] is True
    assert AuditLog.objects.filter(action="setting_changed").exists()
    assert save(gestor, capi_enabled=True).status_code == 400
    assert save(gestor, pixel_id="abc").status_code == 400
    assert save(gestor, pixel_id="1111111111", token=TOKEN, capi_enabled=True).status_code == 400  # falta o código
    res = save(gestor, pixel_id="1111111111", token=TOKEN, test_event_code="TEST9", capi_enabled=True, pixel_enabled=True)
    assert res.status_code == 200, res.content
    body = gestor.get(ADMIN).json()
    assert body["config"]["token"] == {"set": True, "last4": "WXYZ", "from_env": False, "unreadable": False}
    assert TOKEN not in json.dumps(body) + res.content.decode()
    row = MetaConfig.objects.get()
    assert TOKEN not in row.token_cipher and crypto.decrypt(row.token_cipher) == TOKEN
    assert TOKEN not in json.dumps(list(AuditLog.objects.values_list("changes", flat=True)), default=str)
    save(gestor, test_event_code="TEST8", token="")
    assert crypto.decrypt(MetaConfig.objects.get().token_cipher) == TOKEN  # campo vazio mantém o token


def test_environment_variables_win_over_the_panel(live, staff, auth, api, settings, fb):
    settings.META_PIXEL_ID, settings.META_CAPI_ACCESS_TOKEN = "3333333333", "E" * 50 + "ENVS"
    config = auth(staff["gestor"]).get(ADMIN).json()["config"]
    assert config["pixel_id"] == "3333333333" and config["from_env"]["pixel_id"]
    assert config["token"]["last4"] == "ENVS" and config["token"]["from_env"]
    assert "E" * 50 not in json.dumps(config) + repr(meta.credentials(MetaConfig.load()))
    assert api.post(API + "config/", {}, format="json").json()["pixel_id"] == "3333333333"
    auth(staff["gestor"]).post(ADMIN + "test/")
    assert "3333333333" in fb.calls[0]["url"] and fb.calls[0]["access_token"].endswith("ENVS")


def test_admin_permissions(live, staff, auth, tutor):
    assert auth(tutor).get(ADMIN).status_code == 403
    assert auth(staff["curador"]).get(ADMIN).status_code == 403
    support = auth(staff["atendimento"])
    body = support.get(ADMIN).json()
    assert body["can_edit"] is False and body["config"]["tester_link"] == "" and body["config"]["catalog_url"] == ""
    assert save(support, pixel_enabled=False).status_code == 403
    for path in ("test/", "reprocess/"):
        assert support.post(ADMIN + path, {}, format="json").status_code == 403


def test_tracking_switch_lives_only_in_the_meta_ads_page(seeded, staff, auth):
    gestor = auth(staff["gestor"])
    key = "conversion_tracking_enabled"
    assert key not in [r["key"] for r in gestor.get("/api/v1/admin/settings/").json()["settings"]]
    assert gestor.patch(f"/api/v1/admin/settings/{key}/", {"value": True}, format="json").status_code == 400
    assert save(auth(staff["atendimento"]), tracking_enabled=True).status_code == 403
    assert not services.enabled()


def test_panel_kill_switch_works_with_pixel_on(live, staff, auth, api):
    assert save(auth(staff["gestor"]), tracking_enabled=False).json()["pixel_enabled"] is True
    assert api.post(API + "config/", {}, format="json").json() == {
        "tracking": False, "active": False, "pixel_id": "", "test": False, "consent_version": services.CONSENT_VERSION}


def test_agent_key_cannot_write_meta_config(live, staff):
    from apps.backoffice.agent_auth import _BLOCKED_WRITE

    assert _BLOCKED_WRITE.match("meta-ads/config/")


def test_connection_button(live, staff, auth, fb):
    gestor = auth(staff["gestor"])
    MetaConfig.objects.update(mode="test")
    assert gestor.post(ADMIN + "test/").json()["ok"] is True
    assert fb.events[0]["event_name"] == "PetVilaTeste" and fb.calls[0]["test_event_code"] == "TEST123"
    fb.answer = (401, {"error": {"message": "Token inválido", "code": 190}})
    assert gestor.post(ADMIN + "test/").json()["ok"] is False
    assert gestor.get(ADMIN).json()["config"]["check_ok"] is False


def test_status_history_reprocess_and_indicators(live, tutor, auth, api, staff, fb):
    client = browser(auth(tutor), utm_source="instagram", utm_campaign="verao")
    order, payment = store_order(client, tutor)
    pay(api, payment)
    fb.answer = (400, {"error": {"message": "Invalid parameter", "code": 100}})
    dispatch.run_once()
    gestor = auth(staff["gestor"])
    body = gestor.get(ADMIN).json()
    assert body["status"]["failed"] == 2 and body["status"]["sent"] == 0
    assert body["indicators"]["purchases"] == 1 and body["indicators"]["subscriptions"] == 0
    assert body["indicators"]["origins"] == [{"name": "Instagram", "count": 1, "net_cents": payment.value_cents}]
    assert body["indicators"]["campaigns"] == [{"name": "verao", "count": 1, "net_cents": payment.value_cents}]
    listing = gestor.get(ADMIN + "deliveries/?status=failed&event=Purchase")
    rows = listing.json()["results"]
    assert len(rows) == 1 and rows[0]["can_reprocess"] and rows[0]["reference"] == order.number
    assert tutor.email not in listing.content.decode() and "user_data" not in listing.content.decode()
    fb.answer = None
    assert gestor.post(ADMIN + "reprocess/", {"ids": [rows[0]["id"], 999]}, format="json").json() == {"queued": 1, "ignored": 1}
    assert dispatch.run_once()["sent"] == 1
    assert gestor.post(ADMIN + "reprocess/", {"ids": [rows[0]["id"]]}, format="json").json()["queued"] == 0


# ---------------------------------------------------------------- catálogo e rotina


def test_catalog_matches_events_and_store(live, seeded, api, staff, auth):
    import csv

    MetaConfig.objects.update(catalog_enabled=True)
    assert api.get(API + "catalog/meta.csv?key=errada").status_code == 404
    from apps.catalog.models import Product

    Product.objects.update(image_url="https://img.teste/p.jpg", brand="PetVila")
    promo = sku()
    promo.promo_price_cents = 2990
    promo.save()
    url = API + "catalog/meta.csv?key=chave-catalogo"
    rows = {r["id"]: r for r in csv.DictReader(io.StringIO(api.get(url).content.decode()))}
    item = rows[f"pv-{promo.pk}"]
    assert (item["price"], item["sale_price"], item["availability"]) == ("39.90 BRL", "29.90 BRL", "in stock")
    assert item["link"] == f"https://loja.teste/loja/bolinha-vila?sku={promo.pk}" and item["condition"] == "new"
    assert not any(k.startswith("club") for k in rows)
    browser(api)
    assert fire(api, "ViewContent", items=[{"sku_id": promo.pk}])["data"]["content_ids"] == [item["id"]]
    from apps.inventory.models import StockLevel

    StockLevel.objects.filter(sku=promo).update(physical=0, reserved=0)
    rows = {r["id"]: r for r in csv.DictReader(io.StringIO(api.get(url).content.decode()))}
    assert rows[f"pv-{promo.pk}"]["availability"] == "out of stock"
    assert auth(staff["gestor"]).get(ADMIN + "catalog/").json()["ready"] == len(rows)


def feed(api):
    import csv

    res = api.get(API + "catalog/meta.csv?key=chave-catalogo")
    assert res.status_code == 200
    return {r["id"]: r for r in csv.DictReader(io.StringIO(res.content.decode()))}


def variant(base, code, name, cents, **extra):
    from apps.inventory.models import StockLevel

    new = SKU.objects.create(product=base.product, code=code, variant_name=name, unit_description="1 unidade",
                             price_cents=cents, sellable_in_store=True, purpose="store", **extra)
    StockLevel.objects.update_or_create(sku=new, defaults={"physical": 5, "reserved": 0})
    return new


@pytest.fixture
def shop(live, seeded):
    from apps.catalog.models import Product

    MetaConfig.objects.update(catalog_enabled=True)
    Product.objects.update(image_url="https://img.teste/p.jpg", brand="PetVila")


def test_every_ad_opens_its_own_variant_with_the_same_price_and_stock(shop, api):
    """Confere o arquivo inteiro com o que a página do produto recebe da API para um visitante."""
    from urllib.parse import parse_qs, urlsplit

    from apps.inventory.models import StockLevel

    base = sku()
    big = variant(base, "VAR-3KG", "3 kg", 8990, promo_price_cents=7990)
    out = variant(base, "VAR-10KG", "10 kg", 19990)
    StockLevel.objects.filter(sku=out).update(physical=0)
    rows = feed(api)
    assert rows[f"pv-{big.pk}"]["sale_price"] == "79.90 BRL" and rows[f"pv-{out.pk}"]["availability"] == "out of stock"
    assert len({r["link"] for r in rows.values()}) == len(rows) > 5
    for cid, row in rows.items():
        url = urlsplit(row["link"])
        pk = int(parse_qs(url.query)["sku"][0])
        assert cid == f"pv-{pk}"
        page = api.get(f"/api/v1/catalog/products/{url.path.rsplit('/', 1)[1]}/")
        assert page.status_code == 200, row["link"]  # nenhum anúncio leva a uma página que não existe
        shown = next(s for s in page.json()["skus"] if s["id"] == pk)
        assert not shown["exclusive"] and not shown["locked"]
        assert (row["sale_price"] or row["price"]) == f"{shown['price_cents'] / 100:.2f} BRL"
        assert (row["availability"] == "in stock") is shown["sellable"]
    browser(api)
    for one in (base, big):
        assert fire(api, "ViewContent", items=[{"sku_id": one.pk}])["data"]["content_ids"] == [f"pv-{one.pk}"]
        assert f"pv-{one.pk}" in rows


def test_sizes_weights_and_flavours(shop, api):
    base = sku()
    SKU.objects.filter(pk=base.pk).update(variant_name="1 kg")
    three = variant(base, "V3", "3 kg", 8990)
    rows = feed(api)
    assert (rows[f"pv-{base.pk}"]["size"], rows[f"pv-{three.pk}"]["size"]) == ("1 kg", "3 kg")
    assert rows[f"pv-{base.pk}"]["item_group_id"] == rows[f"pv-{three.pk}"]["item_group_id"]
    flavour = variant(base, "VF", "Frango, cenoura", 8990)
    rows = feed(api)  # o grupo inteiro usa o mesmo campo
    assert [rows[f"pv-{s.pk}"]["additional_variant_attribute"] for s in (base, three, flavour)] == [
        "Variante:1 kg", "Variante:3 kg", "Variante:Frango. cenoura"]
    assert not any(rows[f"pv-{s.pk}"]["size"] for s in (base, three, flavour))


@pytest.mark.parametrize("label,size", [("300 g", True), ("10,1 kg", True), ("Tamanho M", True), ("G", True), ("PP", True),
                                        ("Frango", False), ("Azul", False), ("Mordedor", False), ("Grande (até 30 kg)", True)])
def test_size_or_other_variation(label, size):
    from apps.tracking.catalog import _SIZE_RE

    assert bool(_SIZE_RE.fullmatch(label)) is size


def test_what_the_public_cannot_buy_stays_out(shop, api):
    from apps.catalog.models import Category, Product

    base = sku()
    cid = f"pv-{base.pk}"
    assert cid in feed(api)
    for purpose in ("box", "members"):
        SKU.objects.filter(pk=base.pk).update(purpose=purpose)
        assert cid not in feed(api)
    SKU.objects.filter(pk=base.pk).update(purpose="store")
    for change in ({"is_active": False}, {"sellable_in_store": False}, {"price_cents": None}):
        old = {k: getattr(base, k) for k in change}
        SKU.objects.filter(pk=base.pk).update(**change)
        assert cid not in feed(api), change
        SKU.objects.filter(pk=base.pk).update(**old)
    Product.objects.filter(pk=base.product_id).update(is_active=False)
    assert cid not in feed(api)
    Product.objects.filter(pk=base.product_id).update(is_active=True)
    Category.objects.filter(pk=base.product.category_id).update(show_in_store=False)
    assert cid not in feed(api)


def test_on_demand_follows_the_supplier_not_the_stock(shop, api):
    from apps.catalog.models import CommercialStatus
    from apps.inventory.models import StockLevel
    from apps.purchasing.models import Supplier, SupplierProductLink

    base = sku()
    cid = f"pv-{base.pk}"
    StockLevel.objects.filter(sku=base).update(physical=0, reserved=0)
    SKU.objects.filter(pk=base.pk).update(supply_mode="on_demand", commercial_status=CommercialStatus.AVAILABLE)
    assert feed(api)[cid]["availability"] == "out of stock"  # sem fornecedor com custo
    link = SupplierProductLink.objects.create(supplier=Supplier.objects.create(legal_name="F"), sku=base, cost_cents=1000,
                                              is_primary=True)
    assert link.available and feed(api)[cid]["availability"] == "in stock"  # vende sem saldo próprio
    SKU.objects.filter(pk=base.pk).update(commercial_status=CommercialStatus.UNAVAILABLE)
    assert feed(api)[cid]["availability"] == "out of stock"
    SKU.objects.filter(pk=base.pk).update(commercial_status=CommercialStatus.INACTIVE)
    assert cid not in feed(api)


def test_new_feed_address_kills_the_old_one(shop, api, staff, auth):
    gestor = auth(staff["gestor"])
    url = save(gestor, new_catalog_link=True).json()["catalog_url"]
    assert "chave-catalogo" not in url
    assert api.get(API + "catalog/meta.csv?key=chave-catalogo").status_code == 404
    assert api.get(url.replace("https://loja.teste", "")).status_code == 200
    assert api.get(API + "catalog/meta.csv").status_code == 404
    save(gestor, catalog_enabled=False)
    assert api.get(url.replace("https://loja.teste", "")).status_code == 404


def test_photo_warnings(shop, staff, auth, settings, tmp_path):
    from django.core.files.uploadedfile import SimpleUploadedFile
    from PIL import Image

    settings.MEDIA_ROOT = tmp_path
    buffer = io.BytesIO()
    Image.new("RGB", (300, 300)).save(buffer, "WEBP")
    base = sku()
    base.image = SimpleUploadedFile("v.webp", buffer.getvalue())
    base.save()
    found = auth(staff["gestor"]).get(ADMIN + "catalog/").json()["missing"]
    assert ["foto em WEBP (a Meta pede JPG ou PNG)"] in [m["problems"] for m in found if m["id"] == f"pv-{base.pk}"]


def test_scheduler_sends_between_rounds(monkeypatch):
    from apps.core.management.commands import run_daily_jobs as jobs

    clock = {"t": 0.0}
    monkeypatch.setattr(jobs.time, "monotonic", lambda: clock["t"])
    monkeypatch.setattr(jobs.time, "sleep", lambda s: clock.__setitem__("t", clock["t"] + s))
    calls = []
    command = jobs.Command()
    monkeypatch.setattr(command, "conversions", lambda: calls.append(clock["t"]))
    command.wait(100)
    assert calls == [30, 60, 90, 100]


def test_daily_routine_runs(live, seeded):
    call_command("run_daily_jobs", stdout=io.StringIO())
