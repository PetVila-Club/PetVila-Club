"""Painel de gestão: permissões, números do mês, cupons, custos, cadastros e boards."""

import uuid
from datetime import date

import pytest
from rest_framework.test import APIClient

from apps.backoffice.models import CostItem, Coupon
from apps.catalog.models import SKU
from apps.orders.models import Order

from .conftest import webhook


def sku(slug):
    return SKU.objects.get(product__slug=slug)


def checkout(client, user, items, total, **extra):
    return client.post(
        "/api/v1/checkout/store/",
        {"items": items, "address_id": user.addresses.first().pk, "billing_type": "PIX", "expected_total_cents": total,
         "accept_terms": True, **extra},
        format="json", HTTP_IDEMPOTENCY_KEY=uuid.uuid4().hex,
    )


def test_only_staff_reach_admin_api(auth, tutor, staff):
    assert auth(tutor).get("/api/v1/admin/me/").status_code == 403
    assert auth(tutor).get("/api/v1/admin/dashboard/").status_code == 403
    me = auth(staff["operacao"]).get("/api/v1/admin/me/").json()
    assert me["roles"] == ["operacao"]
    assert me["can"]["finance"] is False
    # operação vê o dashboard, mas não margem nem resultado
    dash = auth(staff["operacao"]).get("/api/v1/admin/dashboard/").json()
    assert dash["kpis"]["result_month_cents"] is None
    assert auth(staff["operacao"]).get("/api/v1/admin/finance/result/").status_code == 403
    assert auth(staff["operacao"]).get("/api/v1/admin/costs/").status_code == 403


def test_dashboard_shape(auth, staff):
    data = auth(staff["gestor"]).get("/api/v1/admin/dashboard/?months=6").json()
    assert len(data["series"]) == 6
    assert len(data["daily_revenue"]) == 30
    assert {"mrr_cents", "active_subscriptions", "revenue_month_cents"} <= set(data["kpis"])
    assert [m["code"] for m in data["mix"]]  # boxes ativos


def test_low_stock_follows_setting(auth, staff):
    """Configurações › Estoque baixo: o Resumo e a lista de Produtos usam o número configurado, não um 5 fixo."""
    from apps.core.models import OperationalSetting
    from apps.inventory.models import StockLevel

    s = sku("bolinha-vila")
    StockLevel.objects.filter(sku=s).update(physical=3, reserved=0, quarantine=0)
    client = auth(staff["gestor"])
    assert client.get("/api/v1/admin/lookups/").json()["low_stock_threshold"] == 5
    assert s.pk in [r["sku_id"] for r in client.get("/api/v1/admin/dashboard/").json()["low_stock"]]

    OperationalSetting.objects.update_or_create(key="low_stock_threshold", defaults={"value": 1})
    assert client.get("/api/v1/admin/lookups/").json()["low_stock_threshold"] == 1
    assert s.pk not in [r["sku_id"] for r in client.get("/api/v1/admin/dashboard/").json()["low_stock"]]

    # 0 vale (só os zerados), em vez de voltar para 5
    OperationalSetting.objects.update_or_create(key="low_stock_threshold", defaults={"value": 0})
    assert client.get("/api/v1/admin/lookups/").json()["low_stock_threshold"] == 0


def test_coupon_discount_is_server_side_and_reported(auth, api, tutor, staff):
    Coupon.objects.create(code="vila10", kind="percent", percent_bp=1000, max_uses_per_customer=1)
    client = auth(tutor)
    s = sku("bolinha-vila")
    q = client.post("/api/v1/checkout/quote/", {"items": [{"sku_id": s.pk, "quantity": 2}], "cep": "01310100",
                                                "coupon_code": "VILA10"}, format="json").json()
    assert q["coupon"]["valid"] is True
    assert q["coupon_discount_cents"] == 798
    assert q["total_cents"] == 2 * 3990 - 798 + 1490
    # código inválido não derruba a cotação, mas bloqueia o checkout
    bad = client.post("/api/v1/checkout/quote/", {"items": [{"sku_id": s.pk, "quantity": 1}], "cep": "01310100",
                                                  "coupon_code": "NAOEXISTE"}, format="json").json()
    assert bad["coupon"]["valid"] is False and bad["coupon_discount_cents"] == 0
    assert checkout(client, tutor, [{"sku_id": s.pk, "quantity": 1}], 3990 + 1490, coupon_code="NAOEXISTE").status_code == 409

    resp = checkout(client, tutor, [{"sku_id": s.pk, "quantity": 2}], q["total_cents"], coupon_code="vila10")
    assert resp.status_code == 201, resp.json()
    order = Order.objects.get(pk=resp.json()["id"])
    assert order.coupon.code == "VILA10" and order.coupon_discount_cents == 798
    # limite por cliente
    again = client.post("/api/v1/checkout/quote/", {"items": [{"sku_id": s.pk, "quantity": 1}], "cep": "01310100",
                                                    "coupon_code": "VILA10"}, format="json").json()
    assert again["coupon"]["valid"] is False

    webhook(api, "PAYMENT_CONFIRMED", resp.json()["payment"]["external_id"], "CONFIRMED")
    coupons = auth(staff["gestor"]).get("/api/v1/admin/coupons/").json()
    assert coupons[0]["stats"]["orders"] == 1
    assert coupons[0]["stats"]["discount_cents"] == 798


def test_coupon_not_for_members_unless_allowed(auth, tutor):
    from apps.subscriptions.models import Subscription

    Subscription.objects.create(user=tutor, kind="kit", status="active", price_cents=20990, billing_type="PIX",
                                shipping_address={}, dog=tutor.dogs.first())
    Coupon.objects.create(code="SOLOJA", kind="fixed", amount_cents=1000)
    Coupon.objects.create(code="FRETE", kind="free_shipping")
    s = sku("bolinha-vila")
    client = auth(tutor)

    def q(code):
        return client.post("/api/v1/checkout/quote/", {"items": [{"sku_id": s.pk, "quantity": 1}], "cep": "01310100",
                                                       "coupon_code": code}, format="json").json()

    assert q("SOLOJA")["coupon"]["valid"] is False
    frete = q("FRETE")
    assert frete["coupon"]["valid"] is True and frete["shipping_cents"] == 0


def test_month_result_counts_revenue_cost_and_registered_costs(auth, api, tutor, staff):
    s = sku("bolinha-vila")
    s.cost_cents = 1500
    s.save()
    resp = checkout(auth(tutor), tutor, [{"sku_id": s.pk, "quantity": 2}], 2 * 3990 + 1490)
    webhook(api, "PAYMENT_CONFIRMED", resp.json()["payment"]["external_id"], "CONFIRMED")
    today = date.today()
    CostItem.objects.create(name="Contador", category="services", kind="fixed", amount_cents=50000, starts_on=today)
    CostItem.objects.create(name="Simples", category="taxes", kind="percent_revenue", rate_bp=600, starts_on=today)
    CostItem.objects.create(name="Frete médio", category="logistics", kind="per_order", amount_cents=1800, starts_on=today)
    data = auth(staff["financeiro"]).get("/api/v1/admin/finance/result/").json()
    lines = {line["key"]: line["value_cents"] for line in data["lines"]}
    gross = 2 * 3990 + 1490
    assert lines["gross"] == gross
    assert lines["cogs"] == -3000
    assert lines["taxes"] == -(gross * 600 // 10000)
    assert lines["fixed"] == -50000
    assert lines["variable"] == -1800  # com "frete médio" cadastrado, o frete real da loja não é somado de novo
    assert data["store_freight"]["manual_per_order"] is True
    assert lines["result"] == lines["contribution"] - 50000


def test_cost_item_validation(auth, staff):
    client = auth(staff["gestor"])
    bad = client.post("/api/v1/admin/costs/", {"name": "Imposto", "kind": "percent_revenue", "category": "taxes",
                                               "starts_on": "2026-12-01"}, format="json")
    assert bad.status_code == 400
    ok = client.post("/api/v1/admin/costs/", {"name": "Aluguel", "kind": "fixed", "category": "rent",
                                              "amount_cents": 200000, "starts_on": "2026-12-01"}, format="json")
    assert ok.status_code == 201, ok.json()


def test_plan_offer_new_version_flow(auth, staff):
    client = auth(staff["gestor"])
    plans = client.get("/api/v1/admin/plans/").json()
    plan = plans[0]
    assert plan["economics"]["prices"]
    created = client.post(f"/api/v1/admin/plans/{plan['id']}/offers/",
                          {"prices": {"1": 17990, "3": 16990, "6": 15990, "12": 14990}}, format="json")
    assert created.status_code == 201, created.json()
    oid = created.json()["id"]
    assert client.post(f"/api/v1/admin/offers/{oid}/approve/", {"note": ""}, format="json").status_code == 400
    assert client.post(f"/api/v1/admin/offers/{oid}/approve/", {"note": "Reunião 02/12"}, format="json").status_code == 200
    assert client.post(f"/api/v1/admin/offers/{oid}/publish/", {}, format="json").status_code == 200
    from apps.plans.models import Plan

    assert Plan.objects.get(pk=plan["id"]).current_offer().pk == oid
    # curador não publica preço
    assert auth(staff["curador"]).post(f"/api/v1/admin/plans/{plan['id']}/offers/", {"prices": {"1": 1}},
                                       format="json").status_code == 403


def test_product_crud_and_stock(auth, staff):
    from apps.catalog.models import Category

    client = auth(staff["operacao"])
    cat = Category.objects.first()
    prod = client.post("/api/v1/admin/products/", {"name": "Mordedor Teste", "category": cat.pk,
                                                    "description": "Teste"}, format="json")
    assert prod.status_code == 201, prod.json()
    pid = prod.json()["id"]
    assert prod.json()["slug"] == "mordedor-teste"
    sk = client.post("/api/v1/admin/skus/", {"product": pid, "code": "MT-01", "price_cents": 4990,
                                             "member_price_cents": 4490, "cost_cents": 2000}, format="json")
    assert sk.status_code == 201, sk.json()
    assert sk.json()["margin"] == round((4990 - 2000) / 4990, 4)
    bad = client.patch(f"/api/v1/admin/skus/{sk.json()['id']}/", {"member_price_cents": 9999}, format="json")
    assert bad.status_code == 400
    st = client.post(f"/api/v1/admin/skus/{sk.json()['id']}/stock/", {"kind": "entry", "quantity": 12}, format="json")
    assert st.json()["available"] == 12
    adj = client.post(f"/api/v1/admin/skus/{sk.json()['id']}/stock/", {"kind": "adjust", "quantity": -2}, format="json")
    assert adj.status_code == 400  # ajuste exige motivo
    assert auth(staff["financeiro"]).post("/api/v1/admin/products/", {"name": "x", "category": cat.pk},
                                          format="json").status_code == 403


def test_boards_and_lists(auth, staff):
    client = auth(staff["gestor"])
    for path in ("boards/orders/", "boards/curation/", "boards/shipping/", "subscriptions/", "alerts/", "lookups/",
                 "finance/series/?months=3", "finance/plans/", "projection/defaults/", "campaigns/", "scenarios/"):
        resp = client.get(f"/api/v1/admin/{path}")
        assert resp.status_code == 200, (path, resp.content[:300])


def test_campaign_with_coupon_stats(auth, staff):
    client = auth(staff["gestor"])
    camp = client.post("/api/v1/admin/campaigns/", {"name": "Lançamento Natal", "channel": "instagram",
                                                    "starts_on": "2026-12-01", "ends_on": "2026-12-31",
                                                    "budget_cents": 300000, "spent_cents": 120000}, format="json")
    assert camp.status_code == 201, camp.json()
    assert camp.json()["utm_campaign"] == "lancamento-natal"
    cp = client.post("/api/v1/admin/coupons/", {"code": "natal15", "kind": "percent", "percent_bp": 1500,
                                                "campaign": camp.json()["id"]}, format="json")
    assert cp.status_code == 201, cp.json()
    assert cp.json()["code"] == "NATAL15"
    data = client.get(f"/api/v1/admin/campaigns/{camp.json()['id']}/").json()
    assert data["coupons"][0]["code"] == "NATAL15"
    assert data["stats"]["budget_used"] == 0.4


def test_scenario_saved(auth, staff):
    client = auth(staff["financeiro"])
    resp = client.post("/api/v1/admin/scenarios/", {"name": "Base", "inputs": {"monthly_churn": 0.05}}, format="json")
    assert resp.status_code == 201
    assert client.get("/api/v1/admin/scenarios/").json()[0]["created_by_name"]


def test_set_available_stock(auth, staff):
    client = auth(staff["operacao"])
    s = sku("bolinha-vila")
    before = s.stock.available
    r = client.post(f"/api/v1/admin/skus/{s.pk}/stock/", {"kind": "set", "quantity": before + 7}, format="json")
    assert r.status_code == 200, r.json()
    assert r.json()["available"] == before + 7
    r = client.post(f"/api/v1/admin/skus/{s.pk}/stock/", {"kind": "set", "quantity": 3}, format="json")
    assert r.json()["available"] == 3
    assert s.movements.filter(kind="adjust").count() == 2
    assert client.post(f"/api/v1/admin/skus/{s.pk}/stock/", {"kind": "set", "quantity": -1},
                       format="json").status_code == 400
    assert auth(staff["financeiro"]).post(f"/api/v1/admin/skus/{s.pk}/stock/", {"kind": "set", "quantity": 1},
                                          format="json").status_code == 403


def test_delete_product_without_history_and_archive_with_history(auth, api, tutor, staff):
    from apps.catalog.models import Category, Product

    client = auth(staff["operacao"])
    pid = client.post("/api/v1/admin/products/", {"name": "Item Errado", "category": Category.objects.first().pk},
                      format="json").json()["id"]
    sid = client.post("/api/v1/admin/skus/", {"product": pid, "code": "ERR-01", "price_cents": 1000,
                                              "member_price_cents": 900, "cost_cents": 500}, format="json").json()["id"]
    client.post(f"/api/v1/admin/skus/{sid}/stock/", {"kind": "entry", "quantity": 5}, format="json")
    r = client.delete(f"/api/v1/admin/products/{pid}/")
    assert r.status_code == 200 and r.json()["result"] == "deleted"
    assert not Product.objects.filter(pk=pid).exists() and not SKU.objects.filter(pk=sid).exists()

    # SKU já vendido: arquiva, não apaga
    sold = sku("bolinha-vila")
    r = checkout(auth(tutor), tutor, [{"sku_id": sold.pk, "quantity": 1}], 3990 + 1490)
    assert r.status_code == 201, r.json()
    order = Order.objects.get(pk=r.json()["id"])
    r = client.delete(f"/api/v1/admin/skus/{sold.pk}/")
    assert r.json()["result"] == "archived"
    sold.refresh_from_db()
    assert sold.is_active is False and order.lines.filter(sku=sold).exists()
    r = client.delete(f"/api/v1/admin/products/{sold.product_id}/")
    assert r.json()["result"] == "archived"
    assert Product.objects.get(pk=sold.product_id).is_active is False


def _png(name="foto.png"):
    import io

    from django.core.files.uploadedfile import SimpleUploadedFile
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (8, 8), (240, 120, 40)).save(buf, "PNG")
    return SimpleUploadedFile(name, buf.getvalue(), content_type="image/png")


def test_product_gallery_up_to_five(auth, api, staff, settings, tmp_path):
    from apps.catalog.models import Category

    settings.MEDIA_ROOT = tmp_path
    client = auth(staff["curador"])
    pid = client.post("/api/v1/admin/products/", {"name": "Brinquedo Foto", "category": Category.objects.first().pk},
                      format="json").json()["id"]
    r = client.post(f"/api/v1/admin/products/{pid}/images/", {"images": [_png("a.png"), _png("b.png"), _png("c.png")]},
                    format="multipart")
    assert r.status_code == 200, r.json()
    imgs = r.json()["images"]
    assert len(imgs) == 3 and r.json()["picture"] == imgs[0]["url"]
    assert imgs[0]["url"].startswith("/media/products/")
    # limite de 5
    r = client.post(f"/api/v1/admin/products/{pid}/images/", {"images": [_png(), _png(), _png()]}, format="multipart")
    assert r.status_code == 400 and "até 5" in r.json()["detail"]
    # arquivo que não é imagem
    from django.core.files.uploadedfile import SimpleUploadedFile
    bad = SimpleUploadedFile("x.png", b"nao sou imagem", content_type="image/png")
    assert client.post(f"/api/v1/admin/products/{pid}/images/", {"images": [bad]}, format="multipart").status_code == 400
    # reordenar: a última vira principal
    ids = [i["id"] for i in imgs]
    r = client.post(f"/api/v1/admin/products/{pid}/images/order/", {"ids": [ids[2], ids[0], ids[1]]}, format="json")
    assert [i["id"] for i in r.json()["images"]] == [ids[2], ids[0], ids[1]]
    # remover
    r = client.delete(f"/api/v1/admin/products/{pid}/images/{ids[2]}/")
    assert [i["id"] for i in r.json()["images"]] == [ids[0], ids[1]]
    assert r.json()["picture"] == imgs[0]["url"]
    # atendimento não edita fotos
    assert auth(staff["atendimento"]).post(f"/api/v1/admin/products/{pid}/images/", {"images": [_png()]},
                                           format="multipart").status_code == 403


def test_store_detail_lists_gallery(seeded, api, settings, tmp_path):
    from apps.catalog.models import Product, ProductImage

    settings.MEDIA_ROOT = tmp_path
    p = Product.objects.get(slug="bolinha-vila")
    ProductImage.objects.create(product=p, image=_png("2.png"), position=1)
    ProductImage.objects.create(product=p, image=_png("1.png"), position=0)
    d = api.get("/api/v1/catalog/products/bolinha-vila/").json()
    assert len(d["images"]) == 2 and d["images"][0].endswith("1.png") and d["picture"] == d["images"][0]


def test_admin_session_is_separate_from_store(api, tutor, staff):
    """Login da loja não abre o painel; login do painel não vale na loja; cliente não entra no painel."""
    from apps.accounts.models import User

    gestor = staff["gestor"]
    gestor.set_password("senha-forte-123")
    gestor.save()
    store = api.post("/api/v1/auth/login/", {"email": gestor.email, "password": "senha-forte-123"}, format="json").json()
    admin = api.post("/api/v1/admin/auth/login/", {"email": gestor.email, "password": "senha-forte-123"},
                     format="json")
    assert admin.status_code == 200, admin.json()
    admin = admin.json()

    def get(path, token):
        return APIClient().get(path, HTTP_AUTHORIZATION=f"Bearer {token}")

    # token da loja não abre o painel
    r = get("/api/v1/admin/me/", store["access"])
    assert r.status_code == 401
    # token do painel abre o painel...
    assert get("/api/v1/admin/me/", admin["access"]).json()["roles"] == ["gestor"]
    # ...mas não vale na loja
    assert get("/api/v1/me/", admin["access"]).status_code == 401
    assert get("/api/v1/me/", store["access"]).status_code == 200
    # catálogo público com token do painel: trata como visitante, não quebra
    assert get("/api/v1/catalog/products/", admin["access"]).status_code == 200
    # renovações não se misturam
    assert api.post("/api/v1/auth/refresh/", {"refresh": admin["refresh"]}, format="json").status_code == 401
    assert api.post("/api/v1/admin/auth/refresh/", {"refresh": store["refresh"]}, format="json").status_code == 401
    fresh = api.post("/api/v1/admin/auth/refresh/", {"refresh": admin["refresh"]}, format="json").json()
    assert get("/api/v1/admin/me/", fresh["access"]).status_code == 200

    # cliente não entra no painel
    customer = User.objects.get(pk=tutor.pk)
    customer.set_password("senha-forte-123")
    customer.save()
    r = api.post("/api/v1/admin/auth/login/", {"email": customer.email, "password": "senha-forte-123"}, format="json")
    assert r.status_code == 403
    assert "access" not in r.json()


def test_team_managed_only_by_principal(auth, api, staff, admin_user):
    from apps.accounts.models import User

    # gestor comum não gerencia a equipe
    assert auth(staff["gestor"]).get("/api/v1/admin/team/").status_code == 403
    principal = auth(admin_user)
    listing = principal.get("/api/v1/admin/team/").json()
    assert any(m["email"] == staff["gestor"].email for m in listing["members"])
    assert {r["code"] for r in listing["roles"]} == {"gestor", "financeiro", "operacao", "curador", "atendimento"}

    r = principal.post("/api/v1/admin/team/", {"full_name": "Bia Operação", "email": "Bia@PetVilaClub.com",
                                               "roles": ["operacao"]}, format="json")
    assert r.status_code == 201, r.json()
    body = r.json()
    assert body["member"]["roles"] == ["operacao"] and body["temp_password"]
    bia = User.objects.get(email="bia@petvilaclub.com")
    assert bia.is_staff and bia.check_password(body["temp_password"])
    # entra no painel com a senha provisória
    login = api.post("/api/v1/admin/auth/login/", {"email": "bia@petvilaclub.com", "password": body["temp_password"]},
                     format="json")
    assert login.status_code == 200
    # duplicado
    assert principal.post("/api/v1/admin/team/", {"full_name": "x", "email": "bia@petvilaclub.com", "roles": ["gestor"]},
                          format="json").status_code == 400
    # muda papéis e desativa
    r = principal.patch(f"/api/v1/admin/team/{bia.pk}/", {"roles": ["operacao", "curador"]}, format="json")
    assert r.json()["member"]["roles"] == ["curador", "operacao"]
    r = principal.patch(f"/api/v1/admin/team/{bia.pk}/", {"is_active": False}, format="json")
    assert r.json()["member"]["is_active"] is False
    assert api.post("/api/v1/admin/auth/login/", {"email": "bia@petvilaclub.com", "password": body["temp_password"]},
                    format="json").status_code == 401
    # nova senha provisória
    principal.patch(f"/api/v1/admin/team/{bia.pk}/", {"is_active": True}, format="json")
    reset = principal.post(f"/api/v1/admin/team/{bia.pk}/reset-password/").json()
    assert User.objects.get(pk=bia.pk).check_password(reset["temp_password"])
    # não desativa a si mesmo
    assert principal.patch(f"/api/v1/admin/team/{admin_user.pk}/", {"is_active": False},
                           format="json").status_code == 400


def test_bootstrap_promotes_petvila_domain_account(db):
    from django.contrib.auth.models import Group
    from django.core.management import call_command

    from apps.accounts.models import User

    call_command("bootstrap", stdout=__import__("io").StringIO())
    felipe = User.objects.create_user(email="felipe@petvilaclub.com", password="x" * 10, full_name="Felipe")
    felipe.groups.add(Group.objects.get(name="gestor"))
    User.objects.create_user(email="cliente@petvilaclub.com", password="x" * 10, full_name="Cliente")  # fora da equipe
    call_command("bootstrap", stdout=__import__("io").StringIO())
    felipe.refresh_from_db()
    assert felipe.is_superuser and felipe.is_staff
    assert not User.objects.get(email="cliente@petvilaclub.com").is_superuser
    # idempotente: com um principal do domínio, ninguém mais é promovido
    other = User.objects.create_user(email="outra@petvilaclub.com", password="x" * 10, full_name="Outra", is_staff=True)
    call_command("bootstrap", stdout=__import__("io").StringIO())
    other.refresh_from_db()
    assert not other.is_superuser


def test_principal_changes_team_email(auth, staff, admin_user):
    principal = auth(admin_user)
    r = principal.patch(f"/api/v1/admin/team/{admin_user.pk}/", {"email": "Contato@PetVilaClub.com"}, format="json")
    assert r.status_code == 200, r.json()
    admin_user.refresh_from_db()
    assert admin_user.email == "contato@petvilaclub.com"
    clash = principal.patch(f"/api/v1/admin/team/{admin_user.pk}/", {"email": staff["gestor"].email}, format="json")
    assert clash.status_code == 400
    assert auth(staff["gestor"]).patch(f"/api/v1/admin/team/{staff['gestor'].pk}/", {"email": "x@petvilaclub.com"},
                                       format="json").status_code == 403
