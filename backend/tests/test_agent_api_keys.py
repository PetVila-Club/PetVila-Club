"""Chaves de API dos agentes (Paperclip) na API do painel."""

import pytest
from rest_framework.test import APIClient

pytestmark = pytest.mark.django_db


def _create_key(auth, admin_user, **body):
    data = {"name": "COO", "roles": ["curador"], "can_write_catalog": False, **body}
    r = auth(admin_user).post("/api/v1/admin/api-keys/", data, format="json")
    assert r.status_code == 201, r.json()
    return r.json()


def _client(api_key):
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Api-Key {api_key}")
    return client


def test_only_principal_manages_keys(auth, admin_user, staff):
    assert auth(staff["gestor"]).post("/api/v1/admin/api-keys/", {"name": "X", "roles": ["curador"]},
                                      format="json").status_code == 403
    assert auth(staff["gestor"]).get("/api/v1/admin/api-keys/").status_code == 403
    created = _create_key(auth, admin_user)
    assert created["api_key"].startswith("pvk_")
    listed = auth(admin_user).get("/api/v1/admin/api-keys/").json()["keys"]
    assert [k["name"] for k in listed] == ["COO"]
    assert "api_key" not in listed[0]  # o segredo só aparece na criação
    # A conta de serviço não aparece nem é gerenciada pela tela Equipe.
    team = auth(admin_user).get("/api/v1/admin/team/").json()["members"]
    assert all("agentes.petvilaclub.com.br" not in m["email"] for m in team)


def test_key_reads_by_role_and_cannot_write_by_default(auth, admin_user):
    from apps.catalog.models import Category

    key = _create_key(auth, admin_user, roles=["curador"])["api_key"]
    client = _client(key)
    assert client.get("/api/v1/admin/products/").status_code == 200
    assert client.get("/api/v1/admin/me/").json()["roles"] == ["curador"]
    # Resultado financeiro exige papel de finanças.
    assert client.get("/api/v1/admin/finance/result/").status_code == 403
    r = client.post("/api/v1/admin/products/", {"name": "X", "category": Category.objects.first().pk}, format="json")
    assert r.status_code == 403
    # Áreas sempre bloqueadas para chave, mesmo só leitura.
    assert client.get("/api/v1/admin/team/").status_code == 403
    assert client.get("/api/v1/admin/emails/").status_code == 403
    # A chave não vale na loja.
    assert client.get("/api/v1/me/orders/").status_code == 401


def test_bad_or_revoked_key_is_rejected(auth, admin_user):
    created = _create_key(auth, admin_user)
    key = created["api_key"]
    assert _client(key[:-2] + "zz").get("/api/v1/admin/products/").status_code == 401
    assert _client("pvk_nada").get("/api/v1/admin/products/").status_code == 401
    assert _client(key).get("/api/v1/admin/products/").status_code == 200
    r = auth(admin_user).post(f"/api/v1/admin/api-keys/{created['key']['id']}/revoke/")
    assert r.json()["key"]["is_active"] is False
    assert _client(key).get("/api/v1/admin/products/").status_code == 401


def test_catalog_key_creates_hidden_products_only(auth, admin_user, staff):
    from apps.catalog.models import SKU, Category, Product
    from apps.core.models import AuditLog

    client = _client(_create_key(auth, admin_user, roles=["curador"], can_write_catalog=True)["api_key"])
    cat = Category.objects.first()
    r = client.post("/api/v1/admin/products/", {"name": "Bolinha Agente", "category": cat.pk, "is_active": True},
                    format="json")
    assert r.status_code == 201, r.json()
    pid = r.json()["id"]
    assert r.json()["is_active"] is False  # nasce oculto mesmo pedindo o contrário
    assert AuditLog.objects.filter(action="product_created", object_id=str(pid),
                                   actor__email__endswith="agentes.petvilaclub.com.br").exists()

    sku = client.post("/api/v1/admin/skus/", {"product": pid, "code": "BA-01", "price_cents": 2990,
                                               "member_price_cents": 2490, "cost_cents": 1200}, format="json")
    assert sku.status_code == 201, sku.json()
    assert client.patch(f"/api/v1/admin/skus/{sku.json()['id']}/", {"price_cents": 3190},
                        format="json").status_code == 200
    assert client.patch(f"/api/v1/admin/products/{pid}/", {"description": "Nova"}, format="json").status_code == 200
    # Não publica, não apaga, não mexe em estoque.
    assert client.patch(f"/api/v1/admin/products/{pid}/", {"is_active": True}, format="json").status_code == 400
    assert Product.objects.get(pk=pid).is_active is False
    assert client.delete(f"/api/v1/admin/products/{pid}/").status_code == 403
    assert client.post(f"/api/v1/admin/skus/{sku.json()['id']}/stock/", {"kind": "entry", "quantity": 5},
                       format="json").status_code == 403

    # Produto visível (publicado pela equipe) fica fora do alcance da chave.
    visible = Product.objects.filter(is_active=True).first()
    assert client.patch(f"/api/v1/admin/products/{visible.pk}/", {"description": "x"},
                        format="json").status_code == 400
    vsku = SKU.objects.filter(product=visible).first()
    if vsku:
        assert client.patch(f"/api/v1/admin/skus/{vsku.pk}/", {"price_cents": 1},
                            format="json").status_code == 400
    assert client.post("/api/v1/admin/skus/", {"product": visible.pk, "code": "ZZ-99", "price_cents": 100},
                       format="json").status_code == 400
    # Fora do catálogo, nenhuma escrita.
    assert client.post("/api/v1/admin/coupons/", {"code": "AGENTE10"}, format="json").status_code == 403

    # A equipe publica normalmente.
    assert auth(staff["gestor"]).patch(f"/api/v1/admin/products/{pid}/", {"is_active": True},
                                       format="json").status_code == 200
