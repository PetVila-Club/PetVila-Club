"""Medição do site: visitas, funil e carrinhos (apps/visits)."""

import uuid
from datetime import timedelta

import pytest
from django.utils import timezone

from apps.backoffice.customer_purge import anonymize_customer
from apps.catalog.models import SKU
from apps.core.models import OperationalSetting
from apps.marketing.models import Lead
from apps.orders.models import Order
from apps.visits import services
from apps.visits.models import Visit, VisitEvent, VisitorCart
from apps.visits.views import visit as visit_view

from .conftest import webhook
from .test_subscription_flow import contract, pay_first_cycle

URL = "/api/v1/site/visita/"
UA = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) Mobile/15E148"


def sku(slug="bolinha-vila"):
    return SKU.objects.filter(product__slug=slug).first()


def page(path):
    return {"type": "page", "path": path}


def cart(*items):
    return {"type": "cart", "items": [{"sku_id": s.pk, "quantity": q, "recurring": False} for s, q in items]}


def send(client, *events, visitor="visitante-1", session=None, source=None, ua=UA):
    res = client.post(URL, {"visitor": visitor, "session": session or f"sessao-{visitor}", "source": source or {},
                            "events": list(events)}, format="json", HTTP_USER_AGENT=ua)
    assert res.status_code == 204, res.content
    return res


def report(auth, staff, days=7):
    res = auth(staff["gestor"]).get(f"/api/v1/admin/site-funnel/?days={days}")
    assert res.status_code == 200, res.content
    return res.json()


def steps(funnel):
    return {s["key"]: s["people"] for s in funnel}


def idle(hours=2):
    VisitorCart.objects.update(active_at=timezone.now() - timedelta(hours=hours), created_at=timezone.now() - timedelta(hours=hours))


def buy(client, user, item, billing="PIX"):
    items = [{"sku_id": item.pk, "quantity": 1}]
    q = client.post("/api/v1/checkout/quote/", {"items": items, "cep": "01310100"}, format="json").json()
    res = client.post("/api/v1/checkout/store/", {"items": items, "address_id": user.addresses.first().pk, "billing_type": billing,
                                                  "expected_total_cents": q["total_cents"], "accept_terms": True},
                      format="json", HTTP_IDEMPOTENCY_KEY=uuid.uuid4().hex)
    assert res.status_code == 201, res.content
    return res.json()


# ---------------------------------------------------------------- registro


def test_full_store_funnel_until_payment(api, auth, tutor, staff):
    send(api, page("/"), source={"referrer": "https://l.instagram.com/", "landing": "/"})
    send(api, page("/"), visitor="visitante-2")
    client, item = auth(tutor), sku()
    send(client, page("/loja/bolinha-vila"), cart((item, 1)), page("/checkout"))
    order = buy(client, tutor, item)
    send(client, page(f"/pedido/{order['id']}"), {"type": "purchase", "orders": [order["id"]], "subscriptions": []})
    send(client, cart())  # a loja esvazia o carrinho ao fechar

    data = report(auth, staff)
    assert steps(data["store_funnel"]) == {"visited": 2, "product": 1, "cart": 1, "checkout": 1, "order": 1, "paid": 0}
    assert data["carts"]["count"] == 0 and VisitorCart.objects.get().status == "ordered"

    webhook(api, "PAYMENT_CONFIRMED", order["payment"]["external_id"], "CONFIRMED")
    data = report(auth, staff)
    assert steps(data["store_funnel"])["paid"] == 1 and data["kpis"]["buyers"] == 1
    assert data["sales"] == {"total": 1, "unlinked": 0}
    insta = next(s for s in data["sources"] if s["source"] == "Instagram")
    assert insta["buyers"] == 1 and insta["revenue_cents"] == Order.objects.get(pk=order["id"]).total_cents
    # O número do pedido não fica no histórico de páginas.
    assert not VisitEvent.objects.filter(path__contains=str(order["id"])).exists()


def test_empty_cart_notice_before_purchase_still_counts_as_order(auth, tutor):
    client, item = auth(tutor), sku()
    send(client, cart((item, 1)))
    order = buy(client, tutor, item)
    send(client, cart())
    send(client, {"type": "purchase", "orders": [order["id"]], "subscriptions": []})
    assert VisitorCart.objects.get().status == "ordered"


def test_purchase_only_links_own_orders_and_only_once(api, auth, tutor, other_tutor):
    order = buy(auth(tutor), tutor, sku())
    event = {"type": "purchase", "orders": [order["id"]], "subscriptions": []}
    send(api, event)
    send(auth(other_tutor), event, visitor="visitante-2")
    assert not VisitEvent.objects.filter(kind="order").exists()
    send(auth(tutor), event)
    send(auth(tutor), event)
    assert VisitEvent.objects.filter(kind="order").count() == 1


def test_cart_counts_only_what_was_added(api, seeded):
    a, b = sku(), SKU.objects.exclude(product__slug="bolinha-vila").first()
    send(api, cart((a, 1)))
    send(api, cart((a, 1)))  # recarregou a página
    assert VisitEvent.objects.filter(kind="cart").count() == 1
    send(api, cart((a, 1), (b, 2)))
    send(api, cart((b, 1)))
    assert list(VisitEvent.objects.filter(kind="cart").order_by("pk").values_list("product_id", flat=True)) == [a.product_id, b.product_id]
    assert VisitorCart.objects.get().items == [{"sku_id": b.pk, "quantity": 1, "recurring": False}]
    send(api, cart())
    assert VisitorCart.objects.get().status == "emptied"


@pytest.mark.parametrize("src, ua, expected", [
    ({"utm_source": "evento", "utm_medium": "qr"}, UA, "QR Code"),
    ({"utm_source": "ig"}, UA, "Instagram"),
    ({"utm_source": "parceiro-x", "referrer": "https://www.google.com/"}, UA, "parceiro-x"),
    ({"referrer": "https://www.google.com.br/"}, UA, "Google"),
    ({"referrer": "https://blog.exemplo.com/post"}, UA, "blog.exemplo.com"),
    ({"referrer": "https://www.asaas.com/i/1"}, UA, "Direto"),
    ({"referrer": "https://store.petvilaclub.com.br/"}, UA, "Direto"),
    ({}, UA + " Instagram 300.0", "Instagram"),
    ({"referrer": "http://[mal"}, UA, "Direto"),
    ({}, UA, "Direto"),
])
def test_source(api, db, src, ua, expected):
    send(api, page("/"), source=src, ua=ua)
    assert Visit.objects.get().source == expected


def test_team_and_bots_stay_out(api, auth, staff, seeded):
    send(api, page("/"), visitor="equipe-123")
    send(auth(staff["gestor"]), {"type": "identify"}, visitor="equipe-123")
    send(api, page("/loja"), visitor="equipe-123", session="outra-sessao")  # saiu da conta, mesmo navegador
    send(api, page("/"), visitor="robo-12345", ua="Mozilla/5.0 (compatible; Googlebot/2.1)")
    data = report(auth, staff)
    assert data["kpis"]["people"] == 0 and data["kpis"]["visits"] == 0
    assert not Visit.objects.filter(visitor="robo-12345").exists()


# ---------------------------------------------------------------- nunca atrapalha a loja


@pytest.mark.parametrize("body", [
    {}, [], "texto", {"visitor": "x"}, {"visitor": 1, "session": {}, "events": 3},
    {"visitor": "visitante-1", "session": "sessao-123", "source": "x", "events": [1, None, {"type": []}, {"type": "page", "path": {}},
     {"type": "page", "path": "/a\x00b"}, {"type": "cart", "items": [{"sku_id": "1"}, {"sku_id": 10**30, "quantity": 1}, 7]}]},
])
def test_garbage_is_ignored(api, db, body):
    assert api.post(URL, body, format="json", HTTP_USER_AGENT=UA).status_code == 204


def test_broken_json_and_internal_failure_answer_204(api, db, monkeypatch):
    assert api.post(URL, "{quebrado", content_type="application/json", HTTP_USER_AGENT=UA).status_code == 204

    def boom(request):
        raise RuntimeError("banco fora")

    monkeypatch.setattr(services, "record", boom)
    send(api, page("/"))


def test_own_rate_limit_and_switch(api, db):
    # Limite separado: medir não consome as chamadas que a pessoa usa para comprar.
    throttle, = visit_view.cls.throttle_classes
    assert throttle.scope == "visits" and throttle().parse_rate(throttle.rate) == (120, 60)
    OperationalSetting.objects.update_or_create(key="site_metrics_enabled", defaults={"value": False})
    send(api, page("/"))
    assert not Visit.objects.exists()


# ---------------------------------------------------------------- carrinhos abandonados


def test_abandoned_cart_with_contact(api, auth, tutor, staff):
    item = sku()
    send(api, cart((item, 2)), page("/checkout"))
    assert report(auth, staff)["carts"]["active_now"] == 1 and report(auth, staff)["carts"]["count"] == 0
    idle()
    carts = report(auth, staff)["carts"]
    row, = carts["rows"]
    assert row["contact"] is None and row["reached_checkout"] is True and carts["rate"] == 1
    assert row["value_cents"] == carts["value_cents"] == item.price_cents * 2

    send(auth(tutor), {"type": "identify"})  # identificou-se no checkout
    idle()
    contact = report(auth, staff)["carts"]["rows"][0]["contact"]
    assert contact["email"] == tutor.email and contact["marketing_opt_in"] is tutor.marketing_opt_in


def test_cart_contact_from_campaign_lead_and_bought_elsewhere(api, auth, tutor, staff):
    send(api, cart((sku(), 1)))
    Lead.objects.create(visitor="visitante-1", name="Bia", email="bia@exemplo.com", email_opt_in=True)
    idle()
    assert report(auth, staff)["carts"]["rows"][0]["contact"]["email"] == "bia@exemplo.com"
    send(auth(tutor), {"type": "identify"})
    idle()
    buy(auth(tutor), tutor, sku())  # fechou em outro aparelho
    assert report(auth, staff)["carts"]["count"] == 0


def test_product_out_of_catalog_does_not_break_report(api, auth, staff, seeded):
    item = sku()
    send(api, page("/loja/bolinha-vila"), page("/loja/nao-existe"), cart((item, 1)))
    VisitorCart.objects.update(items=[{"sku_id": 999999, "quantity": 1, "recurring": False}])
    idle()
    data = report(auth, staff)
    assert data["carts"]["rows"][0]["items"] == [] and data["products"][0]["cart"] == 1


# ---------------------------------------------------------------- acesso e privacidade


def test_only_marketing_roles_see_the_funnel(api, auth, staff, tutor):
    for role, code in [("gestor", 200), ("financeiro", 200), ("atendimento", 200), ("operacao", 403), ("curador", 403)]:
        assert auth(staff[role]).get("/api/v1/admin/site-funnel/").status_code == code
    assert auth(tutor).get("/api/v1/admin/site-funnel/").status_code == 403
    assert api.get("/api/v1/admin/site-funnel/").status_code == 401


@pytest.mark.parametrize("days", ["1", "30", "90", "abc", "99999"])
def test_empty_report(auth, staff, seeded, days):
    data = report(auth, staff, days)
    assert data["kpis"]["people"] == 0 and len(data["daily"]) == data["days"] and data["measuring_since"] is None


def test_anonymized_customer_is_unlinked_and_old_data_leaves(auth, tutor, staff):
    send(auth(tutor), page("/"), cart((sku(), 1)))
    tutor.subscriptions.all().update(status="canceled")
    anonymize_customer(tutor, staff["gestor"], "EXCLUIR")
    assert Visit.objects.get().user is None and VisitorCart.objects.get().user is None
    Visit.objects.update(started_at=timezone.now() - timedelta(days=services.KEEP_DAYS + 1))
    idle(hours=24 * (services.KEEP_DAYS + 1))
    services.purge_old()
    assert not Visit.objects.exists() and not VisitEvent.objects.exists() and not VisitorCart.objects.exists()


def test_club_funnel_until_payment(api, auth, tutor, staff):
    client = auth(tutor)
    send(client, page("/"), page("/club"), page("/assinar/care"), source={"utm_source": "evento", "utm_medium": "qr"})
    dog = tutor.dogs.first()
    res = contract(client, tutor, [dog])
    assert res.status_code == 201, res.content
    sub = res.json()["subscriptions"][0]
    send(client, page("/assinatura/confirmada"), {"type": "purchase", "orders": [], "subscriptions": [sub["id"]]})
    club = {"visited": 1, "club": 1, "subscribe": 1, "subscribed": 1, "paid": 0}
    data = report(auth, staff)
    assert steps(data["club_funnel"]) == club and steps(data["store_funnel"])["order"] == 0
    pay_first_cycle(api, sub)
    data = report(auth, staff)
    assert steps(data["club_funnel"]) == {**club, "paid": 1}
    assert data["sources"][0]["source"] == "QR Code" and data["sources"][0]["buyers"] == 1
