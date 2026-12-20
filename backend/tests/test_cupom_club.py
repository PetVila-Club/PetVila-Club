"""Cupom valendo na assinatura do Club (20/12/2026): o /admin escolhe se vale só na 1ª mensalidade ou em todas."""

from apps.backoffice.models import Coupon
from apps.marketing.models import SubscriptionPromo
from apps.payments.asaas import get_client
from apps.plans.models import Plan
from apps.subscriptions.models import Subscription

from .conftest import webhook
from .test_marketing_qr import make_campaign, ref, VISITOR


def _contract(client, user, key, code="", **headers):
    thor = user.dogs.get(name="Thor")
    return client.post("/api/v1/checkout/subscription/", {
        "plan": "care", "dog_ids": [thor.pk], "address_id": user.addresses.first().pk, "billing_type": "CREDIT_CARD",
        "commitment_months": 3, "offer_id": Plan.objects.get(code="care").current_offer().pk, "accept_terms": True,
        "coupon_code": code,
    }, format="json", HTTP_IDEMPOTENCY_KEY=key, **headers)


def _pay(api, client, sub, event):
    pay = client.get(f"/api/v1/me/subscriptions/{sub.pk}/").json()["pending_payment"]
    webhook(api, "PAYMENT_CONFIRMED", pay["external_id"], "CONFIRMED", event_id=event,
            subscription=sub.asaas_subscription_id)
    sub.refresh_from_db()


def test_admin_creates_club_coupon_and_store_rejects_it(auth, staff, tutor):
    res = auth(staff["gestor"]).post("/api/v1/admin/coupons/", {
        "code": "condominio15", "kind": "percent", "percent_bp": 1500, "valid_in_store": False, "valid_in_club": True,
        "club_months": 0,
    }, format="json")
    assert res.status_code == 201, res.json()
    body = res.json()
    assert body["summary"] == "15% na mensalidade do box, em todas as mensalidades"
    # frete grátis não vale na assinatura; e o cupom precisa valer em algum lugar
    bad = auth(staff["gestor"]).post("/api/v1/admin/coupons/", {
        "code": "FRETECLUB", "kind": "free_shipping", "valid_in_club": True}, format="json")
    assert bad.status_code == 400
    none = auth(staff["gestor"]).post("/api/v1/admin/coupons/", {
        "code": "NENHUM", "kind": "percent", "percent_bp": 1000, "valid_in_store": False}, format="json")
    assert none.status_code == 400

    from apps.backoffice.coupons import evaluate

    r = evaluate("CONDOMINIO15", tutor, merchandise_cents=10000, shipping_cents=0, member_pricing=False)
    assert r.error == "Este cupom vale só na assinatura do Club."


def test_store_only_coupon_is_refused_in_club(api, auth, tutor):
    Coupon.objects.create(code="VILA10", kind="percent", percent_bp=1000)
    client = auth(tutor)
    preview = client.post("/api/v1/checkout/subscription/coupon/", {"plan": "care", "commitment_months": 3,
                                                                     "code": "vila10"}, format="json").json()
    assert preview["coupon"]["valid"] is False and "loja avulsa" in preview["coupon"]["error"]
    res = _contract(client, tutor, "assina-vila10", "VILA10")
    assert res.status_code == 400 and not Subscription.objects.filter(user=tutor).exists()


def test_club_coupon_first_month_only(api, auth, tutor):
    Coupon.objects.create(code="BEMVINDO", kind="percent", percent_bp=2000, valid_in_store=False, valid_in_club=True,
                          club_months=1)
    client = auth(tutor)
    full = Plan.objects.get(code="care").current_offer().price_for(3)
    preview = client.post("/api/v1/checkout/subscription/coupon/", {"plan": "care", "commitment_months": 3,
                                                                     "code": "bemvindo"}, format="json").json()["coupon"]
    assert preview["valid"] and preview["months"] == 1
    assert preview["price_cents"] == full - round(full * 0.2)
    assert preview["description"] == "20% na mensalidade do box, só na 1ª mensalidade"

    res = _contract(client, tutor, "assina-bemvindo", "bemvindo")
    assert res.status_code == 201, res.json()
    sub = Subscription.objects.get(user=tutor, kind="kit")
    assert sub.price_cents == full - round(full * 0.2)
    assert sub.accepted_terms["coupon"]["code"] == "BEMVINDO"
    promo = SubscriptionPromo.objects.get(subscription=sub)
    assert promo.coupon.code == "BEMVINDO" and promo.campaign is None and promo.months == 1

    _pay(api, client, sub, "evt-bemvindo")
    assert sub.price_cents == full  # da 2ª mensalidade em diante, preço cheio
    calls = [c for c in get_client().calls if c[0] == "update_subscription" and c[1]["id"] == sub.asaas_subscription_id]
    assert calls and calls[-1][1]["value"] == (full + sub.shipping_cents) / 100
    promo.refresh_from_db()
    assert promo.ended_at
    # um uso por cliente (padrão): não vale de novo
    again = client.post("/api/v1/checkout/subscription/coupon/", {"plan": "care", "commitment_months": 3,
                                                                   "code": "BEMVINDO"}, format="json").json()["coupon"]
    assert again["valid"] is False
    coupon = Coupon.objects.get(code="BEMVINDO")
    from apps.backoffice.coupons import uses_of

    assert uses_of(coupon) == 1


def test_club_coupon_all_months_fixed_value(api, auth, tutor):
    Coupon.objects.create(code="CONDOMINIO", kind="fixed", amount_cents=1000, valid_in_store=True, valid_in_club=True,
                          club_months=0)
    client = auth(tutor)
    full = Plan.objects.get(code="care").current_offer().price_for(3)
    assert _contract(client, tutor, "assina-condominio", "CONDOMINIO").status_code == 201
    sub = Subscription.objects.get(user=tutor, kind="kit")
    assert sub.price_cents == full - 1000
    _pay(api, client, sub, "evt-condominio")
    promo = SubscriptionPromo.objects.get(subscription=sub)
    assert sub.price_cents == full - 1000 and promo.paid_cycles == 1 and promo.ended_at is None


def test_club_coupon_does_not_stack_with_qr_campaign(api, auth, staff, tutor):
    camp = make_campaign(auth, staff, subscription_discount_bp=2000)
    api.post("/api/v1/marketing/qr/ativacao-petvila/", {"visitor": VISITOR}, format="json")
    Coupon.objects.create(code="EXTRA", kind="percent", percent_bp=1000, valid_in_club=True)
    client = auth(tutor)
    res = _contract(client, tutor, "assina-extra", "EXTRA", **ref(camp))
    assert res.status_code == 400 and "campanha" in str(res.json())
    preview = client.post("/api/v1/checkout/subscription/coupon/", {"plan": "care", "commitment_months": 3, "code": "EXTRA"},
                          format="json", **ref(camp)).json()["coupon"]
    assert preview["valid"] is False
