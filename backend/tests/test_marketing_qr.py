"""Campanhas com QR Code (14/12/2026): leitura, convite com lead + opt-in LGPD, atribuição e relatório no /admin."""

from django.core import mail

from apps.backoffice.models import Campaign, Coupon
from apps.marketing.models import CampaignVisit, Conversion, Lead
from apps.orders.models import Order

from .conftest import webhook
from .test_checkout_rapido import GUEST
from .test_store_checkout import sku

VISITOR = "a1b2c3d4-0000-4000-8000-ativacao0001"


def make_campaign(auth, staff, **extra):
    coupon = Coupon.objects.create(code="ATIVACAO10", kind="percent", percent_bp=1000, first_order_only=True)
    res = auth(staff["gestor"]).post("/api/v1/admin/campaigns/", {
        "name": "Ativação PetVila", "channel": "event", "status": "active", "starts_on": "2026-12-14",
        "destination": "/planos", "lead_coupon": coupon.pk, "lead_gift": "um petisco extra", **extra,
    }, format="json")
    assert res.status_code == 201, res.json()
    return res.json()


def ref(campaign):
    return {"HTTP_X_PV_REF": f"{VISITOR}.{campaign['utm_campaign']}"}


def test_campaign_gets_short_qr_link_and_utm_destination(auth, staff):
    camp = make_campaign(auth, staff)
    assert camp["qr_code"] == "ativacao-petvila"
    assert camp["qr_url"].endswith("/q/ativacao-petvila")
    assert "/planos?utm_source=event&utm_medium=link&utm_campaign=ativacao-petvila" in camp["link_url"]
    assert "10%" in camp["offer_preview"]["text"] and "petisco" in camp["offer_preview"]["text"]
    # destino só dentro da loja (sem redirecionar para outro site)
    bad = auth(staff["gestor"]).patch(f"/api/v1/admin/campaigns/{camp['id']}/", {"destination": "//evil.com"},
                                      format="json")
    assert bad.json()["destination"] == "/planos"
    # QR repetido ganha sufixo
    other = auth(staff["gestor"]).post("/api/v1/admin/campaigns/", {
        "name": "Outra", "utm_campaign": "ativacao-petvila", "starts_on": "2026-12-14"}, format="json").json()
    assert other["qr_code"] == "ativacao-petvila-2"


def test_scan_records_visit_and_returns_destination(api, auth, staff):
    camp = make_campaign(auth, staff)
    res = api.post("/api/v1/marketing/qr/ativacao-petvila/", {"visitor": VISITOR}, format="json",
                   HTTP_USER_AGENT="Mozilla/5.0 (iPhone)")
    assert res.status_code == 200
    body = res.json()
    assert body["destination"] == "/planos?utm_source=event&utm_medium=qr&utm_campaign=ativacao-petvila"
    assert body["offer"]["enabled"] and body["offer"]["has_coupon"]
    assert "ATIVACAO10" not in str(body)  # cupom só depois do lead
    visit = CampaignVisit.objects.get()
    assert visit.via_qr and visit.device == "celular" and visit.visitor == VISITOR
    assert api.post("/api/v1/marketing/qr/nao-existe/", {}, format="json").status_code == 404
    # chegada por link com UTM conta visita, mas não leitura
    api.post("/api/v1/marketing/visit/", {"campaign": camp["utm_campaign"], "visitor": VISITOR, "landing": "/loja"},
             format="json")
    funnel = auth(staff["gestor"]).get(f"/api/v1/admin/campaigns/{camp['id']}/report/").json()["funnel"]
    assert funnel["scans"] == 1 and funnel["visits"] == 2 and funnel["visitors"] == 1


def test_lead_requires_privacy_consent_and_gets_coupon_by_email(api, auth, staff, django_capture_on_commit_callbacks):
    camp = make_campaign(auth, staff)
    payload = {"campaign": camp["utm_campaign"], "visitor": VISITOR, "name": "Carla Souza",
               "email": "Carla@Exemplo.com", "phone": "(11) 97777-6666", "whatsapp_opt_in": True}
    assert api.post("/api/v1/marketing/leads/", payload, format="json").status_code == 400
    with django_capture_on_commit_callbacks(execute=True):
        res = api.post("/api/v1/marketing/leads/", {**payload, "accept_privacy": True}, format="json")
    assert res.status_code == 201, res.json()
    assert res.json()["coupon_code"] == "ATIVACAO10"
    lead = Lead.objects.get()
    assert lead.email == "carla@exemplo.com" and lead.phone == "11977776666"
    assert lead.whatsapp_opt_in and not lead.email_opt_in
    assert lead.consent_version and lead.consented_at and lead.gift == "um petisco extra"
    assert len(mail.outbox) == 1 and "ATIVACAO10" in mail.outbox[0].body
    # mesmo e-mail de novo: atualiza, não duplica nem reenvia
    again = api.post("/api/v1/marketing/leads/", {**payload, "accept_privacy": True, "email_opt_in": True},
                     format="json")
    assert again.status_code == 200 and Lead.objects.count() == 1 and Lead.objects.get().email_opt_in
    # WhatsApp marcado exige número
    no_phone = api.post("/api/v1/marketing/leads/", {**payload, "phone": "", "accept_privacy": True}, format="json")
    assert no_phone.status_code == 400


def test_signup_order_and_lead_status_reach_the_report(api, auth, staff, tutor):
    camp = make_campaign(auth, staff)
    api.post("/api/v1/marketing/qr/ativacao-petvila/", {"visitor": VISITOR}, format="json")
    # cadastro pelo checkout rápido, vindo da campanha
    res = api.post("/api/v1/auth/checkout-account/", GUEST, format="json", **ref(camp))
    assert res.status_code == 201
    assert Conversion.objects.filter(kind="signup", campaign_id=camp["id"]).count() == 1

    # lead de quem já é cliente (tutor) e depois compra na loja, com o cabeçalho da campanha
    api.post("/api/v1/marketing/leads/", {"campaign": camp["utm_campaign"], "name": "Ana", "email": tutor.email,
                                          "accept_privacy": True}, format="json")
    lead = Lead.objects.get(email=tutor.email)
    assert lead.user_id == tutor.pk
    client = auth(tutor)
    s = sku("bolinha-vila")
    order = client.post("/api/v1/checkout/store/", {
        "items": [{"sku_id": s.pk, "quantity": 1}], "address_id": tutor.addresses.first().pk, "billing_type": "PIX",
        "expected_total_cents": 3990 + 1490, "accept_terms": True}, format="json",
        HTTP_IDEMPOTENCY_KEY="ativacao-1", **ref(camp))
    assert order.status_code == 201, order.json()
    conv = Conversion.objects.get(kind="order")
    assert conv.order_id == order.json()["id"] and conv.visitor == VISITOR

    gestor = auth(staff["gestor"])
    funnel = gestor.get(f"/api/v1/admin/campaigns/{camp['id']}/report/").json()["funnel"]
    assert funnel["signups"] == 1 and funnel["orders"] == 0 and funnel["pending_orders"] == 1
    leads = gestor.get("/api/v1/admin/leads/", {"campaign": camp["id"]}).json()
    assert leads["counts"]["not_bought"] == 1

    webhook(api, "PAYMENT_CONFIRMED", order.json()["payment"]["external_id"], "CONFIRMED")
    funnel = gestor.get(f"/api/v1/admin/campaigns/{camp['id']}/report/").json()["funnel"]
    assert funnel["orders"] == 1 and funnel["revenue_cents"] == Order.objects.get().total_cents
    assert funnel["buyers"] == 1 and funnel["leads"] == 1 and funnel["leads_not_bought"] == 0
    rows = gestor.get("/api/v1/admin/leads/", {"status": "bought"}).json()["results"]
    assert rows[0]["status"] == "bought" and rows[0]["coupon_code"] == "ATIVACAO10"


def test_lead_actions_and_permissions(api, auth, staff, tutor):
    camp = make_campaign(auth, staff)
    api.post("/api/v1/marketing/leads/", {"campaign": camp["utm_campaign"], "name": "Davi", "email": "davi@x.com",
                                          "phone": "11966665555", "whatsapp_opt_in": True, "accept_privacy": True},
             format="json")
    lead = Lead.objects.get()
    assert auth(tutor).get("/api/v1/admin/leads/").status_code == 403
    row = auth(staff["atendimento"]).patch(f"/api/v1/admin/leads/{lead.pk}/", {"contacted": True},
                                           format="json").json()
    assert row["contacted_at"] and row["whatsapp_url"] == "https://wa.me/5511966665555"
    # opt-out pode ser registrado; opt-in nunca é ligado pela equipe
    auth(staff["gestor"]).patch(f"/api/v1/admin/leads/{lead.pk}/", {"whatsapp_opt_in": False, "email_opt_in": True},
                                format="json")
    lead.refresh_from_db()
    assert not lead.whatsapp_opt_in and not lead.email_opt_in
    assert auth(staff["atendimento"]).delete(f"/api/v1/admin/leads/{lead.pk}/").status_code == 403
    # campanha com lead não pode ser excluída
    assert auth(staff["gestor"]).delete(f"/api/v1/admin/campaigns/{camp['id']}/").status_code in (400, 409)
    assert auth(staff["gestor"]).delete(f"/api/v1/admin/leads/{lead.pk}/").status_code == 204
    assert Campaign.objects.filter(pk=camp["id"]).exists()


def test_anonymizing_customer_removes_their_leads(api, auth, staff, tutor):
    from apps.backoffice.customer_purge import _delete_leads

    camp = make_campaign(auth, staff)
    api.post("/api/v1/marketing/leads/", {"campaign": camp["utm_campaign"], "name": "Ana", "email": tutor.email,
                                          "accept_privacy": True}, format="json")
    _delete_leads(tutor)
    assert not Lead.objects.exists()


def _contract(client, user, headers, key):
    from apps.plans.models import Plan

    thor = user.dogs.get(name="Thor")
    return client.post("/api/v1/checkout/subscription/", {
        "plan": "care", "dog_ids": [thor.pk], "address_id": user.addresses.first().pk, "billing_type": "CREDIT_CARD",
        "commitment_months": 3, "offer_id": Plan.objects.get(code="care").current_offer().pk, "accept_terms": True,
    }, format="json", HTTP_IDEMPOTENCY_KEY=key, **headers)


def test_qr_subscription_discount_first_box_then_full_price(api, auth, staff, tutor):
    from apps.marketing.models import SubscriptionPromo
    from apps.payments.asaas import get_client
    from apps.subscriptions.models import Subscription

    camp = make_campaign(auth, staff, subscription_discount_bp=2000, subscription_discount_months=1)
    client = auth(tutor)
    # sem ter chegado pela campanha (visitante sem visita registrada): sem desconto
    assert client.get("/api/v1/marketing/subscription-promo/", **ref(camp)).json()["promo"] is None
    scan = api.post("/api/v1/marketing/qr/ativacao-petvila/", {"visitor": VISITOR}, format="json").json()
    assert scan["offer"]["subscription_promo"] == "20% off no primeiro box"
    promo = client.get("/api/v1/marketing/subscription-promo/", **ref(camp)).json()["promo"]
    assert promo["percent_bp"] == 2000 and promo["months"] == 1

    res = _contract(client, tutor, ref(camp), "assina-ativacao")
    assert res.status_code == 201, res.json()
    sub = Subscription.objects.get(user=tutor, kind="kit")
    full = sub.offer.price_for(3)
    assert sub.price_cents == full - round(full * 0.2)
    assert sub.accepted_terms["campaign_discount"]["percent_bp"] == 2000
    assert SubscriptionPromo.objects.get(subscription=sub).full_price_cents == full
    assert Conversion.objects.filter(kind="subscription", subscription=sub).exists()

    payload = client.get(f"/api/v1/me/subscriptions/{sub.pk}/").json()
    pay = payload["pending_payment"]
    webhook(api, "PAYMENT_CONFIRMED", pay["external_id"], "CONFIRMED", event_id="evt-ativacao",
            subscription=sub.asaas_subscription_id)
    sub.refresh_from_db()
    assert sub.started_at and sub.price_cents == full  # 2ª mensalidade em diante no preço cheio
    calls = [c for c in get_client().calls if c[0] == "update_subscription" and c[1]["id"] == sub.asaas_subscription_id]
    assert calls and calls[-1][1]["value"] == (full + sub.shipping_cents) / 100
    assert SubscriptionPromo.objects.get(subscription=sub).ended_at
    funnel = auth(staff["gestor"]).get(f"/api/v1/admin/campaigns/{camp['id']}/report/").json()["funnel"]
    assert funnel["subscriptions"] == 1

    # quem já teve box não ganha de novo
    assert client.get("/api/v1/marketing/subscription-promo/", **ref(camp)).json()["promo"] is None


def test_qr_subscription_discount_forever_keeps_price(api, auth, staff, tutor):
    """Decisão do Felipe (14/12/2026): os 20% de quem assina pelo QR valem enquanto durar a assinatura."""
    from apps.marketing.models import SubscriptionPromo
    from apps.subscriptions.models import Subscription

    camp = make_campaign(auth, staff, subscription_discount_bp=2000)
    assert camp["subscription_discount_months"] == 0
    assert camp["offer_preview"]["subscription_promo"] == "20% off na mensalidade"
    api.post("/api/v1/marketing/qr/ativacao-petvila/", {"visitor": VISITOR}, format="json")
    client = auth(tutor)
    assert _contract(client, tutor, ref(camp), "assina-sempre").status_code == 201
    sub = Subscription.objects.get(user=tutor, kind="kit")
    discounted_price = sub.price_cents
    pay = client.get(f"/api/v1/me/subscriptions/{sub.pk}/").json()["pending_payment"]
    webhook(api, "PAYMENT_CONFIRMED", pay["external_id"], "CONFIRMED", event_id="evt-sempre",
            subscription=sub.asaas_subscription_id)
    sub.refresh_from_db()
    promo = SubscriptionPromo.objects.get(subscription=sub)
    assert sub.price_cents == discounted_price < promo.full_price_cents
    assert promo.paid_cycles == 1 and promo.ended_at is None


def test_lead_email_gets_subscription_discount_on_another_device(api, auth, staff, tutor, django_capture_on_commit_callbacks):
    """Deixou o contato no QR e assinou depois pelo link do e-mail, em outro aparelho: o desconto vale pelo e-mail."""
    camp = make_campaign(auth, staff, subscription_discount_bp=2000)
    with django_capture_on_commit_callbacks(execute=True):
        api.post("/api/v1/marketing/leads/", {"campaign": camp["utm_campaign"], "name": "Ana", "email": tutor.email,
                                              "accept_privacy": True}, format="json")
    body = mail.outbox[-1].body
    assert "20% off na mensalidade" in body and "utm_campaign=ativacao-petvila" in body
    client = auth(tutor)
    promo = client.get("/api/v1/marketing/subscription-promo/").json()["promo"]
    assert promo and promo["percent_bp"] == 2000
