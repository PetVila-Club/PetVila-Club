"""Fotos e vídeos da comunidade: envio pela equipe, regras de exibição no carrossel da loja e compressão."""

import io
import shutil
import subprocess

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone
from PIL import Image

from apps.community import services
from apps.community.models import CommunityMedia

URL = "/api/v1/admin/community-media/"


@pytest.fixture(autouse=True)
def _media(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path
    settings.COMMUNITY_PROCESS_INLINE = True


def jpg_with_gps(size=(3000, 2000)):
    img = Image.new("RGB", size, "orange")
    exif = Image.Exif()
    exif[0x0112] = 6  # celular de pé: precisa girar
    exif[0x8825] = {1: "S", 2: (23.0, 33.0, 0.0)}  # GPS
    buf = io.BytesIO()
    img.save(buf, "JPEG", exif=exif)
    return SimpleUploadedFile("pet.jpg", buf.getvalue(), content_type="image/jpeg")


def public(api):
    return api.get("/api/v1/community/media/?placement=home").json()["items"]


def send(client, f=None, **data):
    body = {"file": f or jpg_with_gps(), "credit": "Thor e Ana", "caption": "Primeiro passeio", "consent_store": "1",
            "show_in_store": "1", **data}
    return client.post(URL, body, format="multipart")


def test_team_upload_shrinks_photo_strips_gps_and_goes_live(api, auth, staff, seeded):
    g = auth(staff["gestor"])
    res = send(g)
    assert res.status_code == 201, res.content
    item = res.json()
    assert item["kind"] == "photo" and item["status"] == "approved" and item["in_store"]
    assert item["source"] == "team" and item["consent_version"] == "equipe-v1"
    media = CommunityMedia.objects.get(pk=item["id"])
    with media.file.open("rb") as fh:
        img = Image.open(fh)
        assert max(img.size) == services.PHOTO_MAX_SIDE
        assert img.size[1] > img.size[0]  # girou pelo EXIF
        assert not img.getexif().get(0x8825)  # sem GPS
    items = public(api)
    assert [i["credit"] for i in items] == ["Thor e Ana"]
    assert set(items[0]) == {"id", "kind", "url", "poster", "caption", "credit", "width", "height",
                             "fit", "focus_x", "focus_y"}
    assert items[0]["fit"] == "auto"  # sem ajuste, a loja decide pelo formato da foto


def test_framing_is_saved_on_upload_and_edit(api, auth, staff, seeded):
    g = auth(staff["gestor"])
    item = send(g, fit="cover", focus_x="50", focus_y="3").json()
    assert (item["fit"], item["focus_x"], item["focus_y"]) == ("cover", 50, 3)
    assert public(api)[0]["focus_y"] == 3
    url = f"{URL}{item['id']}/"
    assert g.patch(url, {"fit": "contain"}, format="json").status_code == 200
    assert public(api)[0]["fit"] == "contain"
    assert g.patch(url, {"focus_y": 101}, format="json").status_code == 400
    assert g.patch(url, {"fit": "zoom"}, format="json").status_code == 400
    odd = send(g, fit="cover", focus_x="nan", focus_y="900").json()
    assert (odd["focus_x"], odd["focus_y"]) == (50, 100)
    assert send(g, fit="zoom", focus_y="3").json()["fit"] == "auto"


def test_consent_is_required_and_only_gestor_sends(auth, staff, seeded):
    assert send(auth(staff["operacao"])).status_code == 403
    assert auth(staff["operacao"]).get(URL).status_code == 200
    g = auth(staff["gestor"])
    res = send(g, consent_store="0")
    assert res.status_code == 400
    assert "autorizou" in res.json()["detail"]
    bad = g.post(URL, {"file": SimpleUploadedFile("x.txt", b"oi", content_type="text/plain"), "consent_store": "1"},
                 format="multipart")
    assert bad.status_code == 400


def test_store_shows_only_approved_marked_and_authorized(api, auth, staff, seeded, tutor):
    g = auth(staff["gestor"])
    first = send(g, credit="Thor").json()
    second = send(g, credit="Mel").json()
    hidden = send(g, credit="Bob", show_in_store="0").json()
    assert [i["credit"] for i in public(api)] == ["Thor", "Mel"]
    # Reordenar
    g.post(URL + "order/", {"ids": [second["id"], first["id"]]}, format="json")
    assert [i["credit"] for i in public(api)] == ["Mel", "Thor"]
    # Tirar da loja e arquivar
    g.patch(f"{URL}{second['id']}/", {"show_in_store": False}, format="json")
    g.post(f"{URL}{first['id']}/archive/")
    assert public(api) == []
    assert hidden["in_store"] is False
    # Envio de assinante pendente não aparece até aprovar, e só com autorização dele
    pending = CommunityMedia.objects.create(customer=tutor, source="subscriber", status="pending", file="community/x.jpg",
                                            consent_store=True, consent_accepted_at=timezone.now(), consent_version="v1")
    no_consent = CommunityMedia.objects.create(customer=tutor, source="subscriber", status="pending",
                                               file="community/y.jpg", consent_store=False)
    assert public(api) == []
    assert g.post(f"{URL}{pending.pk}/approve/", {"show_in_store": True}, format="json").json()["in_store"] is True
    assert g.post(f"{URL}{no_consent.pk}/approve/", {"show_in_store": True}, format="json").json()["in_store"] is False
    assert g.patch(f"{URL}{no_consent.pk}/", {"consent_store": True}, format="json").status_code == 400
    assert g.patch(f"{URL}{no_consent.pk}/", {"show_in_store": True}, format="json").status_code == 400
    assert [i["id"] for i in public(api)] == [pending.pk]
    rejected = g.post(f"{URL}{pending.pk}/reject/", {"reason": "Foto escura"}, format="json").json()
    assert rejected["status"] == "rejected" and rejected["rejection_reason"] == "Foto escura"
    assert public(api) == []


def test_delete_removes_files(auth, staff, seeded, django_capture_on_commit_callbacks):
    g = auth(staff["gestor"])
    item = send(g).json()
    path = CommunityMedia.objects.get(pk=item["id"]).file.path
    with django_capture_on_commit_callbacks(execute=True):
        assert g.delete(f"{URL}{item['id']}/").status_code == 204
    import os
    assert not os.path.exists(path)


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="sem ffmpeg nesta máquina")
def test_video_is_compressed_with_poster(api, auth, staff, seeded, tmp_path, django_capture_on_commit_callbacks):
    src = tmp_path / "raw.mov"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=1080x1920:rate=30:duration=3",
                    "-f", "lavfi", "-i", "sine=duration=3", "-shortest", "-c:v", "libx264", "-c:a", "aac", str(src)],
                   check=True)
    with django_capture_on_commit_callbacks(execute=True):
        res = send(auth(staff["gestor"]), SimpleUploadedFile("passeio.mov", src.read_bytes(),
                                                             content_type="video/quicktime"))
    assert res.status_code == 201, res.content
    media = CommunityMedia.objects.get(pk=res.json()["id"])
    assert media.kind == "video" and media.processing == "ready", media.processing_error
    assert (media.width, media.height) == (720, 1280)
    assert media.file.name.endswith(".mp4") and media.poster
    assert "originais" not in media.file.name
    item = public(api)[0]
    assert item["kind"] == "video" and item["poster"].endswith(".jpg")


def test_video_without_ffmpeg_keeps_small_and_refuses_big(auth, staff, seeded, monkeypatch):
    monkeypatch.setattr(services, "ffmpeg_available", lambda: False)
    monkeypatch.setattr(services, "VIDEO_MAX_BYTES_NO_FFMPEG", 500)
    g = auth(staff["gestor"])
    small = send(g, SimpleUploadedFile("a.mp4", b"0" * 100, content_type="video/mp4"))
    assert small.status_code == 201 and small.json()["processing"] == "ready"
    assert send(g, SimpleUploadedFile("b.mp4", b"0" * 1000, content_type="video/mp4")).status_code == 400


def test_broken_video_is_marked_failed(auth, staff, seeded, django_capture_on_commit_callbacks):
    if not services.ffmpeg_available():
        pytest.skip("sem ffmpeg")
    with django_capture_on_commit_callbacks(execute=True):
        res = send(auth(staff["gestor"]), SimpleUploadedFile("x.mp4", b"not a video" * 50, content_type="video/mp4"))
    media = CommunityMedia.objects.get(pk=res.json()["id"])
    assert media.processing == "failed" and media.processing_error
