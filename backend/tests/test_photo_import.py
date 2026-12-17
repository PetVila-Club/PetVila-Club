"""Importador de fotos de produtos em lote: sugestão do produto, revisão e publicação em lote."""

import io
import json

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image

from apps.backoffice import photo_import
from apps.catalog.models import SKU, PhotoImport, Product, ProductImage

URL = "/api/v1/admin/photo-imports/"


def jpg(name, color="orange", size=(40, 30)):
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, "JPEG")
    return SimpleUploadedFile(name, buf.getvalue(), content_type="image/jpeg")


def send(client, *files, codes=None):
    data = {"images": list(files)}
    if codes:
        data["codes"] = json.dumps(codes)
    return client.post(URL, data, format="multipart")


@pytest.fixture
def gestor(auth, staff):
    return auth(staff["gestor"])


@pytest.fixture
def media(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path
    settings.ANTHROPIC_API_KEY = ""
    return tmp_path


def pending(client):
    return {r["file"]: r for r in client.get(URL).json()["results"]}


def test_suggests_by_ean_sku_and_name(gestor, media):
    frango = Product.objects.get(slug="biscoito-frango")
    corda = Product.objects.get(slug="corda-algodao")
    tapete = Product.objects.get(slug="tapete-farejar")
    SKU.objects.filter(product=frango).update(gtin="7891234567895")
    corda_code = corda.skus.first().code

    r = send(gestor, jpg("7891234567895.jpg", "red"), jpg(f"{corda_code}-frente.jpg", "blue"),
             jpg("tapete de farejar.jpeg", "green"), jpg("IMG_2034.jpg", "white"))
    assert r.status_code == 201, r.content
    assert len(r.json()["created"]) == 4

    rows = pending(gestor)
    assert rows["7891234567895.jpg"]["product"]["id"] == frango.pk
    assert rows["7891234567895.jpg"]["source"] == "ean"
    assert rows["7891234567895.jpg"]["confidence"] == 100
    assert rows[f"{corda_code}-frente.jpg"]["product"]["id"] == corda.pk
    assert rows[f"{corda_code}-frente.jpg"]["source"] == "sku"
    assert rows["tapete de farejar.jpeg"]["product"]["id"] == tapete.pk
    assert rows["tapete de farejar.jpeg"]["source"] == "name"
    assert rows["IMG_2034.jpg"]["product"] is None
    assert rows["IMG_2034.jpg"]["vision_status"] == "off"


def test_barcode_read_by_browser_wins(gestor, media):
    carne = Product.objects.get(slug="biscoito-carne")
    SKU.objects.filter(product=carne).update(gtin="07891000100103")
    r = send(gestor, jpg("IMG_1.jpg"), codes={"0": ["7891000100103"]})
    assert r.status_code == 201
    row = pending(gestor)["IMG_1.jpg"]
    assert row["product"]["id"] == carne.pk and row["source"] == "barcode"


def test_duplicate_and_invalid_files_are_skipped(gestor, media):
    same = jpg("a.jpg", "red")
    send(gestor, same)
    again = jpg("copia.jpg", "red")
    bad = SimpleUploadedFile("nota.jpg", b"isto nao e imagem", content_type="image/jpeg")
    r = send(gestor, again, bad).json()
    assert r["created"] == []
    reasons = {s["file"]: s["reason"] for s in r["skipped"]}
    assert "já está na lista" in reasons["copia.jpg"]
    assert "imagem" in reasons["nota.jpg"]


def test_bulk_publish_first_keeps_upload_order_and_respects_limit(gestor, media):
    tapete = Product.objects.get(slug="tapete-farejar")
    ProductImage.objects.create(product=tapete, image=jpg("antiga.jpg", "gray"), position=0)
    send(gestor, jpg("tapete farejar 1.jpg", "red"), jpg("tapete farejar 2.jpg", "blue"))
    ids = [r["id"] for r in gestor.get(URL).json()["results"]]

    out = gestor.post(f"{URL}publish/", {"ids": ids, "mode": "first"}, format="json").json()
    assert out["published"] == 2 and out["failed"] == 0
    names = [i.image.name for i in tapete.images.order_by("position")]
    assert len(names) == 3
    assert PhotoImport.objects.get(pk=ids[0]).image.name == names[0]
    assert PhotoImport.objects.get(pk=ids[1]).image.name == names[1]
    assert names[2].endswith("antiga.jpg")
    assert gestor.get(URL).json()["counts"] == {"pending": 0, "published": 2}

    # galeria com 5: a próxima não cabe, a menos que substitua
    for i in range(2):
        ProductImage.objects.create(product=tapete, image=jpg(f"x{i}.jpg"), position=10 + i)
    send(gestor, jpg("tapete farejar 3.jpg", "yellow"))
    pid = gestor.get(URL).json()["results"][0]["id"]
    out = gestor.post(f"{URL}publish/", {"ids": [pid], "mode": "last"}, format="json").json()
    assert out["failed"] == 1 and "máximo 5" in out["results"][0]["error"]
    out = gestor.post(f"{URL}publish/", {"ids": [pid], "mode": "replace"}, format="json").json()
    assert out["published"] == 1
    assert tapete.images.count() == 1


def test_publish_reports_photos_without_product_and_manual_choice(gestor, media):
    corda = Product.objects.get(slug="corda-algodao")
    send(gestor, jpg("IMG_9.jpg"), jpg("IMG_10.jpg", "blue"))
    a, b = gestor.get(URL).json()["results"]
    changed = gestor.patch(f"{URL}{a['id']}/", {"product": corda.pk}, format="json").json()
    assert changed["product"]["id"] == corda.pk and changed["source"] == "manual"
    out = gestor.post(f"{URL}publish/", {"ids": [a["id"], b["id"]], "mode": "last"}, format="json").json()
    assert out["published"] == 1 and out["failed"] == 1
    assert {r["id"]: r.get("error") for r in out["results"]}[b["id"]] == "sem produto escolhido"
    assert corda.images.count() == 1


def test_discard_removes_from_list(gestor, media):
    send(gestor, jpg("IMG_1.jpg"))
    pid = gestor.get(URL).json()["results"][0]["id"]
    assert gestor.post(f"{URL}discard/", {"ids": [pid]}, format="json").json() == {"discarded": 1}
    assert gestor.get(URL).json()["results"] == []
    # descartada pode ser enviada de novo
    assert send(gestor, jpg("IMG_1.jpg")).json()["created"]


def test_vision_suggestion(gestor, media, settings, monkeypatch):
    settings.ANTHROPIC_API_KEY = "test-key"
    pelucia = Product.objects.get(slug="pelucia-patinha")
    send(gestor, jpg("IMG_5.jpg"))
    pid = gestor.get(URL).json()["results"][0]["id"]

    def fake(photo, cands):
        assert any(c.product_id == pelucia.pk for c in cands)
        return {"product_id": pelucia.pk, "confidence": 88, "read_text": "Pelúcia Patinha PetVila", "reason": "nome"}

    monkeypatch.setattr(photo_import, "vision_call", fake)
    row = gestor.post(f"{URL}{pid}/identify/").json()
    assert row["product"]["id"] == pelucia.pk and row["source"] == "vision" and row["confidence"] == 88
    assert row["vision_status"] == "done"

    def broken(photo, cands):
        raise RuntimeError("sem rede")

    send(gestor, jpg("IMG_6.jpg", "blue"))
    other = [r for r in gestor.get(URL).json()["results"] if r["file"] == "IMG_6.jpg"][0]
    monkeypatch.setattr(photo_import, "vision_call", broken)
    row = gestor.post(f"{URL}{other['id']}/identify/").json()
    assert row["vision_status"] == "failed" and row["product"] is None


def test_roles(auth, staff, media):
    assert auth(staff["atendimento"]).get(URL).status_code == 403
    assert auth(staff["financeiro"]).post(f"{URL}publish/", {"ids": [1]}, format="json").status_code == 403
    assert auth(staff["operacao"]).get(URL).status_code == 200
    assert auth(staff["curador"]).get(f"{URL}catalog/").status_code == 200


def test_fallback_only_for_models_that_accept_it():
    assert photo_import.vision_fallback_args("claude-haiku-5-5") == {}
    assert photo_import.vision_fallback_args("claude-opus-5-5")["fallbacks"] == "default"
