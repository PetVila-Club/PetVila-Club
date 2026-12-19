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


def test_background_images_and_text_only_banner(api, auth, staff, seeded):
    g = auth(staff["gestor"])
    b = g.post("/api/v1/admin/home-banners/", {"name": "Fundo", "title": "Fundo", "cta_label": "Ver fundo",
                                               "cta_url": "/loja", "visual": "none"}, format="json").json()
    assert b["status"] == "live"  # só texto não precisa de foto
    up = g.post(f"/api/v1/admin/home-banners/{b['id']}/image/?slot=background", {"image": png()}, format="multipart").json()
    assert up["background_image"] and not up["image"]
    g.post(f"/api/v1/admin/home-banners/{b['id']}/image/?slot=background_mobile", {"image": png("m.png")},
           format="multipart")
    live = next(x for x in public(api)["banners"] if x["cta_label"] == "Ver fundo")
    assert live["background"].startswith("/media/banners/") and live["background_mobile"].startswith("/media/banners/")
    assert g.post(f"/api/v1/admin/home-banners/{b['id']}/image/?slot=outra", {"image": png()},
                  format="multipart").status_code == 400
    gone = g.delete(f"/api/v1/admin/home-banners/{b['id']}/image/?slot=background_mobile").json()
    assert gone["background_image_mobile"] is None and gone["background_image"]


def test_free_colors(api, auth, staff, seeded):
    g = auth(staff["gestor"])
    body = {"name": "Cor", "title": "Cor", "cta_label": "Ver cor", "cta_url": "/loja", "bg_color": "#1A2B3C",
            "text_color": "#ffffff", "button_color": "#e25d28"}
    assert g.post("/api/v1/admin/home-banners/", {**body, "emphasis_color": "vermelho"}, format="json").status_code == 400
    b = g.post("/api/v1/admin/home-banners/", body, format="json").json()
    assert b["bg_color"] == "#1a2b3c"
    live = next(x for x in public(api)["banners"] if x["cta_label"] == "Ver cor")
    assert live["colors"] == {"bg": "#1a2b3c", "text": "#ffffff", "button": "#e25d28"}


def _section(api, section, department=""):
    url = f"/api/v1/store/banners/?section={section}"
    if department:
        url += f"&department={department}"
    return [b["title"] for b in api.get(url).json()["banners"]]


def test_banners_by_store_section(api, auth, staff, seeded):
    from apps.catalog.models import Category

    dept = Category.objects.get(slug="brinquedos")
    sub = Category.objects.create(parent=dept, slug=f"{dept.slug}-sub", name="Sub")
    other = Category.objects.create(slug="outro-dept", name="Outro")
    g = auth(staff["gestor"])
    body = {"title": "T", "cta_label": "Ver", "cta_url": "/loja"}
    # banner antigo continua na home; seções novas começam vazias
    assert _section(api, "loja") == [] and _section(api, "club") == []
    assert g.post("/api/v1/admin/home-banners/", {**body, "name": "Club", "title": "Club", "section": "club"},
                  format="json").status_code == 201
    assert g.post("/api/v1/admin/home-banners/", {**body, "name": "Loja", "title": "Loja toda", "section": "loja"},
                  format="json").status_code == 201
    r = g.post("/api/v1/admin/home-banners/", {**body, "name": "D", "title": "Só dept", "section": "loja",
                                                 "department": dept.slug}, format="json")
    assert r.status_code == 201, r.content
    # departamento só na Loja e precisa existir
    assert g.post("/api/v1/admin/home-banners/", {**body, "name": "x", "section": "club", "department": dept.slug},
                  format="json").status_code == 400
    assert g.post("/api/v1/admin/home-banners/", {**body, "name": "x", "section": "loja", "department": "nao-existe"},
                  format="json").status_code == 400
    assert g.post("/api/v1/admin/home-banners/", {**body, "name": "x", "section": "xyz"},
                  format="json").status_code == 400

    assert _section(api, "club") == ["Club"]
    assert "Club" not in _section(api, "home")
    assert _section(api, "loja") == ["Loja toda"]
    assert _section(api, "loja", dept.slug) == ["Só dept"]
    assert _section(api, "loja", sub.slug) == ["Só dept"]  # subcategoria usa o banner do departamento
    assert _section(api, "loja", other.slug) == ["Loja toda"]  # departamento sem banner usa os da loja toda
    assert api.get("/api/v1/store/banners/?section=xyz").status_code == 400

    # painel: lista por seção, contadores e ordem só dentro da seção
    data = g.get(f"/api/v1/admin/home-banners/?section=loja&department={dept.slug}").json()
    assert [b["title"] for b in data["banners"]] == ["Só dept"]
    counts = {s["value"]: s for s in data["sections"]}
    assert counts["loja"]["total"] == 2 and counts["club"]["live"] == 1
    assert next(d for d in data["departments"] if d["slug"] == dept.slug)["total"] == 1
    assert data["all_store"]["total"] == 1
    second = g.post("/api/v1/admin/home-banners/", {**body, "name": "Club 2", "title": "Club 2", "section": "club"},
                    format="json").json()
    club = g.get("/api/v1/admin/home-banners/?section=club").json()["banners"]
    ids = [b["id"] for b in club]
    assert ids[-1] == second["id"]
    r = g.post("/api/v1/admin/home-banners/order/", {"section": "club", "ids": ids[::-1]}, format="json")
    assert [b["id"] for b in r.json()["banners"]] == ids[::-1]
    assert _section(api, "club") == ["Club 2", "Club"]
    # ids de outra seção não entram
    assert g.post("/api/v1/admin/home-banners/order/", {"section": "club", "ids": ids + [r.json()["banners"][0]["id"] + 999]},
                  format="json").status_code == 400


def test_shortcut_icons(api, auth, staff, seeded, settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path
    path = "/api/v1/admin/home-banners/icons/alimentos/"
    public_path = "/api/v1/catalog/departments/alimentos/"
    assert auth(staff["operacao"]).post(path, {"image": png()}, format="multipart").status_code == 403
    g = auth(staff["gestor"])
    bad = SimpleUploadedFile("bad.svg", b"<svg></svg>", content_type="image/svg+xml")
    assert g.post(path, {"image": bad}, format="multipart").status_code == 400
    assert g.post(path, {"image": png()}, format="multipart").status_code == 200
    icon = api.get(public_path).json()["shortcut_icon"]
    assert "/department-icons/" in icon
    assert g.post(path, {"image": png()}, format="multipart").json()["shortcut_icon"] != icon
    assert g.delete(path).status_code == 200
    assert api.get(public_path).json()["shortcut_icon"] is None


def test_copy_banner_to_other_section(auth, staff, seeded, api):
    """Copiar para…: o banner da home vira um igual na aba Promoções, com foto própria e editável à parte."""
    g = auth(staff["gestor"])
    body = {"name": "Ofertas", "title": "Ofertas", "emphasis": "da Vila.", "intro": "Por tempo limitado",
            "cta_label": "Ver ofertas", "cta_url": "/promocoes", "visual": "photo"}
    src = g.post("/api/v1/admin/home-banners/", body, format="json").json()
    g.post(f"/api/v1/admin/home-banners/{src['id']}/image/", {"image": png()}, format="multipart")
    assert auth(staff["operacao"]).post(f"/api/v1/admin/home-banners/{src['id']}/copy/", {"section": "promocoes"},
                                        format="json").status_code == 403
    assert g.post(f"/api/v1/admin/home-banners/{src['id']}/copy/", {"section": "xyz"}, format="json").status_code == 400

    res = g.post(f"/api/v1/admin/home-banners/{src['id']}/copy/", {"section": "promocoes"}, format="json").json()
    assert [b["title"] for b in res["banners"]] == ["Ofertas"]
    copy = HomeBanner.objects.get(pk=res["banners"][0]["id"])
    orig = HomeBanner.objects.get(pk=src["id"])
    assert copy.section == "promocoes" and copy.intro == "Por tempo limitado" and copy.cta_url == "/promocoes"
    assert copy.image and copy.image.name != orig.image.name
    pub = api.get("/api/v1/store/banners/?section=promocoes").json()["banners"]
    assert [b["title"] for b in pub] == ["Ofertas"]

    # Apagar a cópia não leva a foto do original.
    g.delete(f"/api/v1/admin/home-banners/{copy.pk}/")
    orig.refresh_from_db()
    assert orig.image.storage.exists(orig.image.name)
    assert HomeBanner.objects.filter(section="home", name="Ofertas").count() == 1


def test_promo_menu_is_editable_in_admin(api, auth, staff, seeded):
    pub = api.get("/api/v1/store/promo-menu/").json()
    assert pub["label"] == "Promoções" and pub["visibility"] == "auto" and pub["title"] == "Promoções"
    body = {"section": "promocoes", "label": "Ofertas", "visibility": "always", "title": "Ofertas", "emphasis": "de Natal.",
            "intro": "Só até o Natal", "description": ""}
    assert auth(staff["operacao"]).post("/api/v1/admin/home-banners/promo-menu/", body, format="json").status_code == 403
    g = auth(staff["gestor"])
    res = g.post("/api/v1/admin/home-banners/promo-menu/", body, format="json")
    assert res.status_code == 200 and res.json()["promo_menu"]["label"] == "Ofertas"
    pub = api.get("/api/v1/store/promo-menu/").json()
    assert pub == {"label": "Ofertas", "visibility": "always", "title": "Ofertas", "emphasis": "de Natal.",
                   "intro": "Só até o Natal", "description": ""}
    assert g.post("/api/v1/admin/home-banners/promo-menu/", {"visibility": "talvez"}, format="json").status_code == 400
    assert g.post("/api/v1/admin/home-banners/promo-menu/", {"label": "x" * 31}, format="json").status_code == 400
    # Vazio volta ao padrão no texto do link e no título.
    g.post("/api/v1/admin/home-banners/promo-menu/", {"label": " ", "title": "", "visibility": "off"}, format="json")
    pub = api.get("/api/v1/store/promo-menu/").json()
    assert pub["label"] == "Promoções" and pub["title"] == "Promoções" and pub["visibility"] == "off"


def test_home_hero_is_editable_in_admin(api, auth, staff, seeded):
    pub = api.get("/api/v1/store/home-hero/").json()
    assert pub["title"] == "Cuidado que faz parte" and pub["emphasis"] == "da rotina." and pub["cta_url"] == "/club"
    body = {"section": "home", "label": "", "title": "Natal na Vila", "emphasis": "", "text": "Boxes de fim de ano.",
            "cta_label": "Ver boxes", "cta_url": "/club", "secondary_label": "", "secondary_url": ""}
    assert auth(staff["operacao"]).post("/api/v1/admin/home-banners/home-hero/", body, format="json").status_code == 403
    g = auth(staff["gestor"])
    res = g.post("/api/v1/admin/home-banners/home-hero/", body, format="json")
    assert res.status_code == 200 and res.json()["home_hero"]["title"] == "Natal na Vila"
    pub = api.get("/api/v1/store/home-hero/").json()
    assert pub == {k: v for k, v in body.items() if k != "section"}
    # Links: só página do site ou https; segundo botão precisa de texto e link juntos.
    assert g.post("/api/v1/admin/home-banners/home-hero/", {"cta_url": "javascript:alert(1)"}, format="json").status_code == 400
    assert g.post("/api/v1/admin/home-banners/home-hero/", {"cta_url": "//evil.example"}, format="json").status_code == 400
    assert g.post("/api/v1/admin/home-banners/home-hero/", {"secondary_label": "Loja"}, format="json").status_code == 400
    assert g.post("/api/v1/admin/home-banners/home-hero/", {"title": "x" * 61}, format="json").status_code == 400
    # Título e botão principal vazios voltam ao padrão.
    g.post("/api/v1/admin/home-banners/home-hero/", {"title": " ", "cta_label": "", "cta_url": ""}, format="json")
    pub = api.get("/api/v1/store/home-hero/").json()
    assert pub["title"] == "Cuidado que faz parte" and pub["cta_label"] == "Conheça o Club" and pub["cta_url"] == "/club"
    assert pub["text"] == "Boxes de fim de ano."
