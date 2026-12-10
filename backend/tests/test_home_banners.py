"""Banners do carrossel da home: cadastro no /admin, regras de exibição e leitura pública."""

import io
from datetime import timedelta

from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone
from PIL import Image

from apps.backoffice.models import HomeBanner
from apps.catalog.models import Product, ProductImage


def png(name="banner.png"):
    buf = io.BytesIO()
    Image.new("RGB", (20, 20), "orange").save(buf, "PNG")
    return SimpleUploadedFile(name, buf.getvalue(), content_type="image/png")


def public(api):
    return api.get("/api/v1/store/banners/").json()


def test_seeded_banners_are_public_in_order(api, seeded):
    data = public(api)
    names = [b["cta_label"] for b in data["banners"]]
    assert names[:2] == ["Explorar a loja", "Conhecer os boxes"]
    assert data["autoplay_seconds"] == 0
    assert data["banners"][0]["secondary_url"] == "/planos"


def test_only_gestor_edits_and_rules_are_checked(auth, staff, seeded):
    body = {"name": "Natal", "title": "Natal na", "emphasis": "Vila.", "cta_label": "Ver presentes", "cta_url": "/loja"}
    assert auth(staff["operacao"]).get("/api/v1/admin/home-banners/").status_code == 200
    assert auth(staff["operacao"]).post("/api/v1/admin/home-banners/", body, format="json").status_code == 403
    g = auth(staff["gestor"])
    bad = g.post("/api/v1/admin/home-banners/", {**body, "cta_url": "javascript:alert(1)"}, format="json")
    assert bad.status_code == 400
    bad = g.post("/api/v1/admin/home-banners/", {**body, "secondary_label": "Só texto"}, format="json")
    assert bad.status_code == 400
    now = timezone.now()
    bad = g.post("/api/v1/admin/home-banners/", {**body, "starts_at": now.isoformat(),
                                                 "ends_at": (now - timedelta(days=1)).isoformat()}, format="json")
    assert bad.status_code == 400
    ok = g.post("/api/v1/admin/home-banners/", body, format="json")
    assert ok.status_code == 201, ok.content
    assert ok.json()["status"] == "live"
    assert ok.json()["position"] == HomeBanner.objects.count() - 1


def test_period_and_active_flag_control_the_store(api, auth, staff, seeded):
    g = auth(staff["gestor"])
    now = timezone.now()
    future = g.post("/api/v1/admin/home-banners/", {
        "name": "Black Friday", "title": "Black", "cta_label": "Aproveitar", "cta_url": "https://petvilaclub.com.br/bf",
        "starts_at": (now + timedelta(days=2)).isoformat()}, format="json").json()
    assert future["status"] == "scheduled"
    assert "Aproveitar" not in [b["cta_label"] for b in public(api)["banners"]]
    g.patch(f"/api/v1/admin/home-banners/{future['id']}/", {"starts_at": (now - timedelta(hours=1)).isoformat()},
            format="json")
    assert "Aproveitar" in [b["cta_label"] for b in public(api)["banners"]]
    g.patch(f"/api/v1/admin/home-banners/{future['id']}/", {"is_active": False}, format="json")
    assert "Aproveitar" not in [b["cta_label"] for b in public(api)["banners"]]


def test_photo_banner_needs_a_picture(api, auth, staff, seeded):
    g = auth(staff["gestor"])
    b = g.post("/api/v1/admin/home-banners/", {"name": "Foto", "title": "Foto", "cta_label": "Ver foto",
                                               "cta_url": "/loja", "visual": "photo_round"}, format="json").json()
    assert b["status"] == "no_picture"
    assert "Ver foto" not in [x["cta_label"] for x in public(api)["banners"]]
    # foto de produto
    product = Product.objects.filter(is_active=True).first()
    ProductImage.objects.create(product=product, image=png("p.png"))
    r = g.patch(f"/api/v1/admin/home-banners/{b['id']}/", {"product": product.pk}, format="json").json()
    assert r["status"] == "live" and r["picture"].startswith("/media/products/")
    assert any(p["id"] == product.pk for p in g.get("/api/v1/admin/home-banners/products/").json())
    # foto enviada tem preferência
    up = g.post(f"/api/v1/admin/home-banners/{b['id']}/image/", {"image": png()}, format="multipart").json()
    assert up["picture"].startswith("/media/banners/")
    live = next(x for x in public(api)["banners"] if x["cta_label"] == "Ver foto")
    assert live["picture"] == up["picture"]
    assert g.post(f"/api/v1/admin/home-banners/{b['id']}/image/",
                  {"image": SimpleUploadedFile("x.png", b"nada", content_type="image/png")},
                  format="multipart").status_code == 400
    back = g.delete(f"/api/v1/admin/home-banners/{b['id']}/image/").json()
    assert back["picture"].startswith("/media/products/")


def test_reorder_and_autoplay(api, auth, staff, seeded):
    g = auth(staff["gestor"])
    ids = [b["id"] for b in g.get("/api/v1/admin/home-banners/").json()["banners"]]
    data = g.post("/api/v1/admin/home-banners/order/", {"ids": list(reversed(ids))}, format="json").json()
    assert [b["id"] for b in data["banners"]] == list(reversed(ids))
    assert g.post("/api/v1/admin/home-banners/order/", {"ids": ids[:1]}, format="json").status_code == 400
    assert g.post("/api/v1/admin/home-banners/autoplay/", {"seconds": 3}, format="json").status_code == 400
    assert g.post("/api/v1/admin/home-banners/autoplay/", {"seconds": 7}, format="json").json()["autoplay_seconds"] == 7
    assert public(api)["autoplay_seconds"] == 7
    assert auth(staff["operacao"]).post("/api/v1/admin/home-banners/autoplay/", {"seconds": 0},
                                        format="json").status_code == 403


def test_delete_banner(auth, staff, seeded):
    g = auth(staff["gestor"])
    first = HomeBanner.objects.first()
    assert g.delete(f"/api/v1/admin/home-banners/{first.pk}/").status_code == 204
    assert not HomeBanner.objects.filter(pk=first.pk).exists()
