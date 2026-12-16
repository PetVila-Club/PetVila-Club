"""Descrições pelo rótulo: a IA lê as fotos do produto, a equipe revisa e aplica em lote."""

import io

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image

from apps.backoffice import label_drafts
from apps.catalog.models import LabelDraft, Product, ProductImage

URL = "/api/v1/admin/label-drafts/"


def jpg(name="f.jpg"):
    buf = io.BytesIO()
    Image.new("RGB", (30, 30), "orange").save(buf, "JPEG")
    return SimpleUploadedFile(name, buf.getvalue(), content_type="image/jpeg")


@pytest.fixture
def setup(settings, tmp_path, auth, staff, monkeypatch):
    settings.MEDIA_ROOT = tmp_path
    settings.ANTHROPIC_API_KEY = "test-key"
    frango = Product.objects.get(slug="biscoito-frango")
    carne = Product.objects.get(slug="biscoito-carne")
    Product.objects.filter(pk__in=[frango.pk, carne.pk]).update(description="", short_description="", conservation="")
    carne.refresh_from_db()
    carne.conservation = "Guardar em local seco."
    carne.save()
    for p in (frango, carne):
        ProductImage.objects.create(product=p, image=jpg(), position=0)
        ProductImage.objects.create(product=p, image=jpg("verso.jpg"), position=1)

    calls = []

    def fake(product, images):
        calls.append((product.pk, len(images)))
        return {"brand": "Vila Snacks", "short_description": f"{product.name} assado para cães.",
                "description": "Petisco crocante.\n\nIngredientes: frango, farinha de arroz.",
                "conservation": "Depois de aberto, manter fechado em local seco.", "missing": ""}

    monkeypatch.setattr(label_drafts, "ai_call", fake)
    return {"g": auth(staff["gestor"]), "frango": frango, "carne": carne, "calls": calls}


def test_generate_review_and_apply_in_bulk(setup):
    g, frango, carne = setup["g"], setup["frango"], setup["carne"]
    listing = g.get(URL).json()
    ids = {r["id"] for r in listing["results"]}
    assert {frango.pk, carne.pk} <= ids and listing["vision_enabled"] is True

    row = g.post(f"{URL}generate/", {"product": frango.pk}, format="json").json()
    assert row["draft"]["brand"] == "Vila Snacks" and row["draft"]["photos_used"] == 2
    second = g.post(f"{URL}generate/", {"product": carne.pk}, format="json").json()
    assert setup["calls"] == [(frango.pk, 2), (carne.pk, 2)]

    # gerar de novo troca o rascunho anterior
    again = g.post(f"{URL}generate/", {"product": frango.pk}, format="json").json()
    assert LabelDraft.objects.filter(product=frango, status="pending").count() == 1

    edited = g.patch(f"{URL}{again['draft']['id']}/", {"short_description": "Biscoito de frango crocante."}, format="json").json()
    assert edited["short_description"] == "Biscoito de frango crocante."
    assert g.get(f"{URL}?show=draft").json()["counts"]["draft"] == 2

    out = g.post(f"{URL}apply/", {"ids": [again["draft"]["id"], second["draft"]["id"]], "mode": "empty"}, format="json").json()
    assert out["applied"] == 2
    frango.refresh_from_db()
    carne.refresh_from_db()
    assert frango.short_description == "Biscoito de frango crocante."
    assert "Ingredientes: frango" in frango.description
    assert frango.brand == "Vila Snacks"
    assert carne.conservation == "Guardar em local seco."  # só preenche o que estava vazio
    assert g.post(f"{URL}apply/", {"ids": [second["draft"]["id"]], "mode": "replace"}, format="json").json()["failed"] == 1


def test_replace_and_discard(setup):
    g, carne = setup["g"], setup["carne"]
    d = g.post(f"{URL}generate/", {"product": carne.pk}, format="json").json()["draft"]
    g.post(f"{URL}apply/", {"ids": [d["id"]], "mode": "replace"}, format="json")
    carne.refresh_from_db()
    assert carne.conservation.startswith("Depois de aberto")
    d2 = g.post(f"{URL}generate/", {"product": carne.pk}, format="json").json()["draft"]
    assert g.post(f"{URL}discard/", {"ids": [d2["id"]]}, format="json").json() == {"discarded": 1}


def test_without_key_or_photos(setup, settings):
    g = setup["g"]
    no_photo = Product.objects.get(slug="corda-algodao")
    r = g.post(f"{URL}generate/", {"product": no_photo.pk}, format="json")
    assert r.status_code == 400 and "não tem foto" in r.json()["detail"]
    settings.ANTHROPIC_API_KEY = ""
    r = g.post(f"{URL}generate/", {"product": setup["frango"].pk}, format="json")
    assert r.status_code == 400 and "desligada" in r.json()["detail"]
    assert g.get(URL).json()["vision_enabled"] is False


def test_ai_failure_is_friendly(setup, monkeypatch):
    def broken(product, images):
        raise RuntimeError("timeout")

    monkeypatch.setattr(label_drafts, "ai_call", broken)
    r = setup["g"].post(f"{URL}generate/", {"product": setup["frango"].pk}, format="json")
    assert r.status_code == 400 and "Tente de novo" in r.json()["detail"]


def test_roles(setup, auth, staff):
    assert auth(staff["atendimento"]).get(URL).status_code == 403
    assert auth(staff["curador"]).get(URL).status_code == 200
