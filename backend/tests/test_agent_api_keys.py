"""Chaves de API dos agentes (Paperclip) na API do painel: leitura por papel e escrita só com aprovação."""

import io

import pytest
from rest_framework.test import APIClient

pytestmark = pytest.mark.django_db


def _create_key(auth, admin_user, **body):
    data = {"name": "COO", "roles": ["operacao"], "can_request_changes": False, **body}
    r = auth(admin_user).post("/api/v1/admin/api-keys/", data, format="json")
    assert r.status_code == 201, r.json()
    return r.json()


def _client(api_key):
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Api-Key {api_key}")
    return client


def _png(name="a.png"):
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (8, 8), (200, 100, 50)).save(buf, "PNG")
    buf.seek(0)
    buf.name = name
    return buf


def test_only_principal_manages_keys(auth, admin_user, staff):
    assert auth(staff["gestor"]).post("/api/v1/admin/api-keys/", {"name": "X", "roles": ["curador"]},
                                      format="json").status_code == 403
    assert auth(staff["gestor"]).get("/api/v1/admin/api-keys/").status_code == 403
    assert auth(staff["gestor"]).get("/api/v1/admin/change-requests/").status_code == 403
    created = _create_key(auth, admin_user)
    assert created["api_key"].startswith("pvk_")
    listed = auth(admin_user).get("/api/v1/admin/api-keys/").json()["keys"]
    assert [k["name"] for k in listed] == ["COO"]
    assert "api_key" not in listed[0]  # o segredo só aparece na criação
    team = auth(admin_user).get("/api/v1/admin/team/").json()["members"]
    assert all("agentes.petvilaclub.com.br" not in m["email"] for m in team)


def test_key_reads_by_role_and_read_only_key_cannot_request(auth, admin_user):
    from apps.catalog.models import Category

    client = _client(_create_key(auth, admin_user, roles=["curador"])["api_key"])
    assert client.get("/api/v1/admin/products/").status_code == 200
    assert client.get("/api/v1/admin/me/").json()["roles"] == ["curador"]
    assert client.get("/api/v1/admin/finance/result/").status_code == 403  # papel não permite
    r = client.post("/api/v1/admin/products/", {"name": "X", "category": Category.objects.first().pk}, format="json")
    assert r.status_code == 403
    assert client.get("/api/v1/admin/team/").status_code == 403
    assert client.get("/api/v1/admin/api-keys/").status_code == 403
    assert client.get("/api/v1/me/orders/").status_code == 401  # não vale na loja


def test_bad_or_revoked_key_is_rejected(auth, admin_user):
    created = _create_key(auth, admin_user, can_request_changes=True)
    key = created["api_key"]
    assert _client(key[:-2] + "zz").get("/api/v1/admin/products/").status_code == 401
    assert _client("pvk_nada").get("/api/v1/admin/products/").status_code == 401
    assert _client(key[:-2] + "zz").post("/api/v1/admin/coupons/", {}, format="json").status_code == 401
    pending = _client(key).post("/api/v1/admin/coupons/", {"code": "X"}, format="json")
    assert pending.status_code == 202
    auth(admin_user).post(f"/api/v1/admin/api-keys/{created['key']['id']}/revoke/")
    assert _client(key).get("/api/v1/admin/products/").status_code == 401
    cr = auth(admin_user).get(f"/api/v1/admin/change-requests/{pending.json()['change_request']}/").json()
    assert cr["status"] == "rejected"  # revogar recusa o que estava pendente


def test_writes_wait_for_approval_then_apply_as_agent(auth, admin_user, staff):
    from apps.catalog.models import Category, Product
    from apps.core.models import AuditLog

    client = _client(_create_key(auth, admin_user, roles=["operacao"], can_request_changes=True)["api_key"])
    cat = Category.objects.first()
    r = client.post("/api/v1/admin/products/", {"name": "Bolinha Agente", "category": cat.pk},
                    format="json", HTTP_X_CHANGE_REASON="Produto novo do fornecedor X")
    assert r.status_code == 202, r.content
    cr_id = r.json()["change_request"]
    assert not Product.objects.filter(name="Bolinha Agente").exists()  # nada muda antes da aprovação

    # O agente acompanha só os próprios pedidos; não decide.
    mine = client.get("/api/v1/admin/change-requests/").json()
    assert mine["pending"] == 1 and mine["requests"][0]["reason"] == "Produto novo do fornecedor X"
    assert client.post(f"/api/v1/admin/change-requests/{cr_id}/approve/").status_code == 403
    # Só o administrador principal aprova.
    assert auth(staff["gestor"]).post(f"/api/v1/admin/change-requests/{cr_id}/approve/").status_code == 403

    done = auth(admin_user).post(f"/api/v1/admin/change-requests/{cr_id}/approve/").json()
    assert done["status"] == "applied" and done["result_status"] == 201
    product = Product.objects.get(name="Bolinha Agente")
    assert AuditLog.objects.filter(action="product_created", object_id=str(product.pk),
                                   actor__email__endswith="agentes.petvilaclub.com.br").exists()
    assert auth(admin_user).post(f"/api/v1/admin/change-requests/{cr_id}/approve/").status_code == 400  # uma vez

    # Recusado: nada acontece.
    r2 = client.patch(f"/api/v1/admin/products/{product.pk}/", {"description": "Outra"}, format="json")
    auth(admin_user).post(f"/api/v1/admin/change-requests/{r2.json()['change_request']}/reject/", {"note": "não"},
                          format="json")
    product.refresh_from_db()
    assert product.description != "Outra"

    # Foto (multipart) também passa pela fila.
    r3 = client.post(f"/api/v1/admin/products/{product.pk}/images/", {"images": [_png()]}, format="multipart")
    assert r3.status_code == 202
    applied = auth(admin_user).post(f"/api/v1/admin/change-requests/{r3.json()['change_request']}/approve/").json()
    assert applied["status"] == "applied", applied
    assert product.images.count() == 1


def test_approved_change_still_obeys_agent_roles(auth, admin_user):
    client = _client(_create_key(auth, admin_user, roles=["curador"], can_request_changes=True)["api_key"])
    r = client.post("/api/v1/admin/costs/", {"name": "Aluguel", "amount_cents": 100}, format="json")
    assert r.status_code == 202
    done = auth(admin_user).post(f"/api/v1/admin/change-requests/{r.json()['change_request']}/approve/").json()
    assert done["status"] == "failed" and done["result_status"] == 403
    # Áreas em que a chave nunca pede escrita.
    assert client.post("/api/v1/admin/team/", {}, format="json").status_code == 403
    assert client.post("/api/v1/admin/api-keys/", {}, format="json").status_code == 403
