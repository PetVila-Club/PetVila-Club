"""Minha Vila: envio de fotos pelo assinante, autorização de uso de imagem, aprovação, Mural da Vila e curtidas."""

import io

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image

from apps.community.models import CommunityLike, CommunityMedia
from apps.notifications.models import OutboundEmail
from apps.pets.models import Dog

MINE = "/api/v1/me/community/photos/"
MURAL = "/api/v1/community/mural/"
ADMIN = "/api/v1/admin/community-media/"


@pytest.fixture(autouse=True)
def _media(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path
    settings.COMMUNITY_PROCESS_INLINE = True


@pytest.fixture
def member(monkeypatch):
    state = {"on": True}
    monkeypatch.setattr("apps.community.me_views.is_member", lambda user: state["on"])
    return state


def jpg(size=(1200, 900), gps=True):
    img = Image.new("RGB", size, "teal")
    exif = Image.Exif()
    if gps:
        exif[0x8825] = {1: "S", 2: (23.0, 33.0, 0.0)}
    buf = io.BytesIO()
    img.save(buf, "JPEG", exif=exif)
    return SimpleUploadedFile("thor.jpg", buf.getvalue(), content_type="image/jpeg")


def dog_of(user):
    return Dog.objects.create(tutor=user, name="Thor", size="medio")


def send(client, **data):
    body = {"file": jpg(), "caption": "Depois do banho", "accept_terms": "1", **data}
    return client.post(MINE, body, format="multipart")


def test_member_sends_photo_pending_with_consent(auth, tutor, member):
    dog = dog_of(tutor)
    c = auth(tutor)
    res = send(c, dog=dog.pk, consent_store="1")
    assert res.status_code == 201, res.content
    item = res.json()
    assert item["status"] == "pending" and item["status_label"] == "Em análise"
    assert item["consent_store"] and not item["consent_social"] and item["consent_version"] == "assinante-v1"
    media = CommunityMedia.objects.get(pk=item["id"])
    assert media.source == "subscriber" and media.customer == tutor and media.credit.startswith("Thor e ")
    with media.file.open("rb") as fh:
        assert not Image.open(fh).getexif().get(0x8825)  # GPS removido
    listing = c.get(MINE).json()
    assert listing["can_send"] and listing["consent_text"] and dog.pk in [d["id"] for d in listing["dogs"]]
    assert [i["id"] for i in listing["items"]] == [item["id"]]
    # nada aparece antes da aprovação
    assert c.get(MURAL).json()["items"] == []


def test_member_framing_goes_to_the_carousel(auth, tutor, member):
    pk = send(auth(tutor), consent_store="1", fit="cover", focus_y="3").json()["id"]
    media = CommunityMedia.objects.get(pk=pk)
    assert (media.fit, media.focus_x, media.focus_y) == ("cover", 50, 3)


def test_send_requires_terms_membership_and_own_dog(auth, tutor, other_tutor, member):
    c = auth(tutor)
    assert send(c, accept_terms="").status_code == 400
    assert send(c, dog=dog_of(other_tutor).pk).status_code == 400
    member["on"] = False
    res = send(c)
    assert res.status_code == 400 and "assinantes" in res.json()["detail"]
    assert not CommunityMedia.objects.exists()
    assert c.get(MINE).json()["can_send"] is False


def test_approval_shows_in_mural_emails_and_likes(api, auth, tutor, other_tutor, staff, member):
    c = auth(tutor)
    pk = send(c, dog=dog_of(tutor).pk).json()["id"]
    g = auth(staff["gestor"])
    # sem autorização da loja, aprovar com "exibir na loja" não coloca na loja
    res = g.post(f"{ADMIN}{pk}/approve/", {"show_in_store": True}, format="json")
    assert res.status_code == 200 and res.json()["status"] == "approved" and not res.json()["in_store"]
    assert api.get("/api/v1/community/media/?placement=home").json()["items"] == []
    mail = OutboundEmail.objects.get(kind="community_approved")
    assert mail.user == tutor and "Thor" in mail.subject

    other = auth(other_tutor)
    mural = other.get(MURAL).json()
    assert [(i["id"], i["likes"], i["liked"], i["mine"]) for i in mural["items"]] == [(pk, 0, False, False)]
    assert other.post(f"{MURAL}{pk}/like/").json() == {"id": pk, "likes": 1, "liked": True}
    assert other.post(f"{MURAL}{pk}/like/").json()["likes"] == 1  # curtir de novo não duplica
    assert c.get(MURAL).json()["items"][0]["mine"] is True
    admin_item = next(i for i in g.get(ADMIN).json()["items"] if i["id"] == pk)
    assert admin_item["likes"] == 1
    assert other.delete(f"{MURAL}{pk}/like/").json()["likes"] == 0
    assert api.get(MURAL).status_code == 401  # mural só para clientes logados


def test_reject_emails_reason(auth, tutor, staff, member):
    c = auth(tutor)
    pk = send(c).json()["id"]
    auth(staff["gestor"]).post(f"{ADMIN}{pk}/reject/", {"reason": "Foto escura"}, format="json")
    item = c.get(MINE).json()["items"][0]
    assert item["status"] == "rejected" and item["rejection_reason"] == "Foto escura"
    mail = OutboundEmail.objects.get(kind="community_rejected")
    assert mail.context["reason"] == "Foto escura"
    assert c.get(MURAL).json()["items"] == []


def test_customer_revokes_store_consent_and_deletes(api, auth, tutor, other_tutor, staff, member,
                                                   django_capture_on_commit_callbacks):
    c = auth(tutor)
    pk = send(c, consent_store="1").json()["id"]
    auth(staff["gestor"]).post(f"{ADMIN}{pk}/approve/", {"show_in_store": True}, format="json")
    store = lambda: api.get("/api/v1/community/media/?placement=home").json()["items"]  # noqa: E731
    assert [i["id"] for i in store()] == [pk]
    # outro cliente não mexe na foto
    assert auth(other_tutor).patch(f"{MINE}{pk}/", {"consent_store": False}, format="json").status_code == 404
    res = c.patch(f"{MINE}{pk}/", {"consent_store": False}, format="json")
    assert res.status_code == 200 and not res.json()["in_store"]
    assert store() == [] and not CommunityMedia.objects.get(pk=pk).show_in_store
    # a equipe não consegue dar a autorização de volta no lugar do assinante
    assert auth(staff["gestor"]).patch(f"{ADMIN}{pk}/", {"consent_store": True}, format="json").status_code == 400
    CommunityLike.objects.create(media_id=pk, user=other_tutor)
    path = CommunityMedia.objects.get(pk=pk).file.path
    with django_capture_on_commit_callbacks(execute=True):
        assert c.delete(f"{MINE}{pk}/").status_code == 204
    assert not CommunityMedia.objects.filter(pk=pk).exists() and not CommunityLike.objects.exists()
    import os

    assert not os.path.exists(path)


def test_pending_limit(auth, tutor, member, monkeypatch):
    monkeypatch.setattr("apps.community.me_views.MAX_PENDING", 2)
    c = auth(tutor)
    assert send(c).status_code == 201 and send(c).status_code == 201
    assert send(c).status_code == 400


def test_dog_profile_photo(auth, tutor, other_tutor):
    dog = dog_of(tutor)
    c = auth(tutor)
    res = c.post(f"/api/v1/me/dogs/{dog.pk}/photo/", {"photo": jpg(size=(2000, 1500))}, format="multipart")
    assert res.status_code == 200, res.content
    assert res.json()["photo"]
    dog.refresh_from_db()
    with dog.photo.open("rb") as fh:
        img = Image.open(fh)
        assert max(img.size) == 900 and not img.getexif().get(0x8825)
    assert dog.profile_version == 0  # foto não gera versão nova do perfil
    assert auth(other_tutor).post(f"/api/v1/me/dogs/{dog.pk}/photo/", {"photo": jpg()},
                                  format="multipart").status_code == 404
    bad = SimpleUploadedFile("x.jpg", b"not an image", content_type="image/jpeg")
    assert c.post(f"/api/v1/me/dogs/{dog.pk}/photo/", {"photo": bad}, format="multipart").status_code == 400
    assert c.delete(f"/api/v1/me/dogs/{dog.pk}/photo/").json()["photo"] is None
