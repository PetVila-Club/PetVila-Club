"""E-mails transacionais: fila, envio após o commit, dedupe, reenvio e recuperação de senha."""

import re

import pytest
from django.core import mail

from apps.curation.models import CycleKit
from apps.notifications import services as emails
from apps.notifications.models import OutboundEmail
from apps.orders.models import Order
from apps.orders.services import expire_unpaid_orders

from .conftest import webhook
from .test_store_checkout import checkout, sku
from .test_subscription_flow import contract, pay_first_cycle, run_until_shipped


def kinds():
    return list(OutboundEmail.objects.order_by("created_at").values_list("kind", flat=True))


def test_register_sends_welcome(api, seeded, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        response = api.post("/api/v1/auth/register/", {
            "full_name": "Ana Tutora", "email": "ana@exemplo.com", "password": "senha-forte-123", "accept_terms": True,
        }, format="json")
    assert response.status_code == 201, response.json()
    assert len(mail.outbox) == 1
    msg = mail.outbox[0]
    assert msg.to == ["ana@exemplo.com"]
    assert api.post("/api/v1/auth/login/", {"email": "ana@exemplo.com", "password": "senha-forte-123"}, format="json").status_code == 401
    token = re.search(r"/confirmar-email\?token=(\S+)", msg.body)[1]
    endpoint = "/api/v1/auth/email/confirm/"
    assert api.post(endpoint, {"token": token, "password": "errada"}, format="json").status_code == 400
    with django_capture_on_commit_callbacks(execute=True):
        assert api.post(endpoint, {"token": token, "password": "senha-forte-123"}, format="json").status_code == 200
    assert api.post(endpoint, {"token": token, "password": "senha-forte-123"}, format="json").status_code == 400
    assert api.post("/api/v1/auth/login/", {"email": "ana@exemplo.com", "password": "senha-forte-123"}, format="json").status_code == 200
    assert "/minha-vila" in mail.outbox[-1].body


def test_password_reset_flow(api, tutor, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        unknown = api.post("/api/v1/auth/password/forgot/", {"email": "ninguem@exemplo.com"}, format="json")
        known = api.post("/api/v1/auth/password/forgot/", {"email": tutor.email.upper()}, format="json")
    assert unknown.status_code == known.status_code == 200
    assert unknown.json() == known.json()  # não revela se a conta existe
    assert len(mail.outbox) == 1
    link = re.search(r"https?://\S+/redefinir-senha\?uid=(\S+)&token=(\S+)", mail.outbox[0].body)
    assert link
    uid, token = link.groups()
    record = OutboundEmail.objects.get(kind="password_reset")
    assert token not in str(record.context) and not record.retryable  # link não fica salvo no banco

    weak = api.post("/api/v1/auth/password/reset/", {"uid": uid, "token": token, "password": "12345678"}, format="json")
    assert weak.status_code == 400
    ok = api.post("/api/v1/auth/password/reset/", {"uid": uid, "token": token, "password": "nova-senha-forte-9"}, format="json")
    assert ok.status_code == 200
    tutor.refresh_from_db()
    assert tutor.check_password("nova-senha-forte-9")
    reused = api.post("/api/v1/auth/password/reset/", {"uid": uid, "token": token, "password": "outra-senha-forte-9"},
                      format="json")
    assert reused.status_code == 400  # link de uso único


def test_order_paid_email_once(auth, api, tutor, django_capture_on_commit_callbacks):
    client = auth(tutor)
    order = checkout(client, tutor, [{"sku_id": sku("bolinha-vila").pk, "quantity": 1}], 3990 + 1490).json()
    pid = order["payment"]["external_id"]
    with django_capture_on_commit_callbacks(execute=True):
        webhook(api, "PAYMENT_CONFIRMED", pid, "CONFIRMED", event_id="e1")
        webhook(api, "PAYMENT_RECEIVED", pid, "RECEIVED", event_id="e2")
    assert kinds() == ["order_paid"]
    msg = mail.outbox[0]
    assert Order.objects.get(pk=order["id"]).number in msg.subject
    assert "R$ 54,80" in msg.body


def test_expired_order_email(auth, tutor, django_capture_on_commit_callbacks):
    from datetime import timedelta

    from django.utils import timezone

    client = auth(tutor)
    order = checkout(client, tutor, [{"sku_id": sku("bolinha-vila").pk, "quantity": 1}], 3990 + 1490).json()
    Order.objects.filter(pk=order["id"]).update(expires_at=timezone.now() - timedelta(minutes=1))
    with django_capture_on_commit_callbacks(execute=True):
        assert expire_unpaid_orders() == 1
    assert kinds() == ["order_canceled"]


def test_subscription_lifecycle_emails(auth, api, tutor, staff, django_capture_on_commit_callbacks):
    client = auth(tutor)
    sub = contract(client, tutor, [tutor.dogs.get(name="Thor")]).json()["subscriptions"][0]
    pid = sub["pending_payment"]["external_id"]
    with django_capture_on_commit_callbacks(execute=True):
        webhook(api, "PAYMENT_OVERDUE", pid, "OVERDUE", event_id="o1")
        pay_first_cycle(api, sub)
        kit = CycleKit.objects.get(cycle__subscription_id=sub["id"])
        run_until_shipped(kit, staff)
        client.post(f"/api/v1/me/subscriptions/{sub['id']}/cancel/", {"reason": "teste"}, format="json")
    assert kinds() == ["payment_failed", "subscription_started", "shipped", "subscription_canceled"]
    shipped = next(m for m in mail.outbox if "saiu para entrega" in m.subject)
    assert "Thor" in shipped.subject and "BR123" in shipped.body


def test_provider_failure_never_breaks_flow_and_is_retried(auth, api, tutor, settings, monkeypatch,
                                                           django_capture_on_commit_callbacks):
    def boom(self, messages):
        raise ConnectionError("provedor fora do ar")

    monkeypatch.setattr("django.core.mail.backends.locmem.EmailBackend.send_messages", boom)
    client = auth(tutor)
    order = checkout(client, tutor, [{"sku_id": sku("bolinha-vila").pk, "quantity": 1}], 3990 + 1490).json()
    with django_capture_on_commit_callbacks(execute=True):
        result = webhook(api, "PAYMENT_CONFIRMED", order["payment"]["external_id"], "CONFIRMED", event_id="f1")
    assert result.json()["result"] == "paid"
    assert Order.objects.get(pk=order["id"]).status == "paid"
    email = OutboundEmail.objects.get()
    assert email.status == "pending" and email.attempts == 1 and "fora do ar" in email.error

    monkeypatch.undo()
    assert emails.send_pending() == {"sent": 1, "failed": 0, "expired": 0}
    email.refresh_from_db()
    assert email.status == "sent" and len(mail.outbox) == 1


@pytest.mark.parametrize("kind", [k for k, _ in OutboundEmail.Kind.choices])
def test_every_template_renders(kind, db):
    email = OutboundEmail(kind=kind, to_email="a@b.com", subject="x", context={
        "first_name": "Ana", "lines": [{"name": "Bolinha", "quantity": 1, "total": "R$ 1,00"}], "order_number": "P1",
        "what": "Seu pedido", "message": "ok", "valid_hours": 2})
    html, text = emails.render(email, {"reset_url": "https://x/r"})
    assert "Ana" in html and "Ana" in text
    assert "&lt;" not in text


# ---------------- /admin: modelos e histórico ----------------


def test_admin_templates_edit_preview_and_disable(auth, tutor, staff, api, django_capture_on_commit_callbacks):
    gestor = auth(staff["gestor"])
    listing = gestor.get("/api/v1/admin/emails/templates/").json()
    assert listing["can_edit"] and len(listing["templates"]) == len(OutboundEmail.Kind.choices)
    welcome = next(t for t in listing["templates"] if t["kind"] == "welcome")
    assert "{nome}" in welcome["subject"] and not welcome["customized"]

    bad = gestor.patch("/api/v1/admin/emails/templates/welcome/", {"subject": "Oi {apelido}"}, format="json")
    assert bad.status_code == 400 and "{apelido}" in bad.json()["detail"]

    prev = gestor.post("/api/v1/admin/emails/templates/welcome/preview/",
                       {"subject": "Que bom te ver, {nome}", "intro": "Linha nova para {nome}."}, format="json").json()
    assert prev["subject"] == "Que bom te ver, Ana" and "Linha nova para Ana." in prev["html"]

    saved = gestor.patch("/api/v1/admin/emails/templates/welcome/",
                         {"subject": "Que bom te ver, {nome}", "intro": "Linha nova para {nome}."}, format="json").json()
    assert saved["customized"]
    with django_capture_on_commit_callbacks(execute=True):
        api.post("/api/v1/auth/register/", {"full_name": "Bia Souza", "email": "bia@exemplo.com",
                                            "password": "senha-forte-123", "accept_terms": True}, format="json")
    token = re.search(r"/confirmar-email\?token=(\S+)", mail.outbox[-1].body)[1]
    with django_capture_on_commit_callbacks(execute=True):
        assert api.post("/api/v1/auth/email/confirm/", {"token": token, "password": "senha-forte-123"}, format="json").status_code == 200
    assert mail.outbox[-1].subject == "Que bom te ver, Bia"
    assert "Linha nova para Bia." in mail.outbox[-1].body

    # voltar ao padrão = mandar o texto padrão (ou vazio)
    reset = gestor.patch("/api/v1/admin/emails/templates/welcome/", {"subject": "", "intro": ""}, format="json").json()
    assert not reset["customized"]

    gestor.patch("/api/v1/admin/emails/templates/welcome/", {"enabled": False}, format="json")
    with django_capture_on_commit_callbacks(execute=True):
        api.post("/api/v1/auth/register/", {"full_name": "Cris", "email": "cris@exemplo.com",
                                            "password": "senha-forte-123", "accept_terms": True}, format="json")
    token = re.search(r"/confirmar-email\?token=(\S+)", mail.outbox[-1].body)[1]
    with django_capture_on_commit_callbacks(execute=True):
        assert api.post("/api/v1/auth/email/confirm/", {"token": token, "password": "senha-forte-123"}, format="json").status_code == 200
    assert not OutboundEmail.objects.filter(to_email="cris@exemplo.com", kind="welcome").exists()

    locked = gestor.patch("/api/v1/admin/emails/templates/password_reset/", {"enabled": False}, format="json")
    assert locked.status_code == 400


def test_admin_template_permissions_and_test_send(auth, staff):
    atendimento = auth(staff["atendimento"])
    assert atendimento.get("/api/v1/admin/emails/templates/").json()["can_edit"] is False
    assert atendimento.patch("/api/v1/admin/emails/templates/welcome/", {"subject": "x"}, format="json").status_code == 403
    assert auth(staff["curador"]).get("/api/v1/admin/emails/").status_code == 403
    sent = auth(staff["gestor"]).post("/api/v1/admin/emails/templates/order_paid/test/", {}, format="json")
    assert sent.status_code == 200
    assert mail.outbox[-1].subject.startswith("[Teste] Pedido P000123")
    assert mail.outbox[-1].to == [staff["gestor"].email]


def test_admin_history_detail_and_resend(auth, tutor, staff, monkeypatch, django_capture_on_commit_callbacks):
    monkeypatch.setattr("django.core.mail.backends.locmem.EmailBackend.send_messages",
                        lambda self, m: (_ for _ in ()).throw(ConnectionError("fora do ar")))
    with django_capture_on_commit_callbacks(execute=True):
        emails.notify(OutboundEmail.Kind.WELCOME, tutor, dedupe_key="t1", url="https://x", plans_url="https://y")
    monkeypatch.undo()
    atendimento = auth(staff["atendimento"])
    listing = atendimento.get("/api/v1/admin/emails/?status=pending").json()
    assert listing["total"] == 1 and listing["summary"]["pending"] == 1 and listing["can_resend"]
    row = listing["results"][0]
    detail = atendimento.get(f"/api/v1/admin/emails/{row['id']}/").json()
    assert "Bem-vindo" in detail["html"] and "fora do ar" in detail["error"]
    again = atendimento.post(f"/api/v1/admin/emails/{row['id']}/resend/").json()
    assert again["status"] == "sent" and len(mail.outbox) == 1
    # reenviar um já entregue cria um novo registro
    atendimento.post(f"/api/v1/admin/emails/{row['id']}/resend/")
    assert OutboundEmail.objects.count() == 2 and len(mail.outbox) == 2
    assert auth(staff["financeiro"]).post(f"/api/v1/admin/emails/{row['id']}/resend/").status_code == 403


# ---------------- /admin: visual dos e-mails ----------------


def test_brand_defaults_appear_in_every_email(db):
    html, text = emails.render(OutboundEmail(kind="welcome", to_email="a@b.com", subject="x",
                                             context={"first_name": "Ana", "url": "https://x"}))
    assert "/img/email/logo-club-chamego.png" in html and "/img/email/cao-chamego.png" in html
    assert "#e25d28" in html and "instagram.com/petvilaclub" in html
    assert "Equipe PetVila" in html and "Equipe PetVila" in text


def test_admin_brand_edit_preview_and_reset(auth, staff, tutor, django_capture_on_commit_callbacks):
    gestor = auth(staff["gestor"])
    data = gestor.get("/api/v1/admin/emails/brand/").json()
    assert data["can_edit"] and data["options"]["logo"] == "club-chamego" and len(data["logos"]) >= 4

    bad = gestor.patch("/api/v1/admin/emails/brand/", {"options": {"header_bg": "laranja"}}, format="json")
    assert bad.status_code == 400
    assert gestor.patch("/api/v1/admin/emails/brand/", {"options": {"logo": "custom"}}, format="json").status_code == 400

    prev = gestor.post("/api/v1/admin/emails/brand/preview/",
                       {"kind": "shipped", "options": {"header_bg": "#301f03", "illustration": "none"}}, format="json").json()
    assert "background:#301f03" in prev["html"] and "cao-chamego.png" not in prev["html"]
    # prévia não grava nada
    assert gestor.get("/api/v1/admin/emails/brand/").json()["options"]["header_bg"] == "#e25d28"

    saved = gestor.patch("/api/v1/admin/emails/brand/", {"options": {
        "header_bg": "#562A22", "signature": "Beijos,\nTime Vila", "whatsapp": "(11) 91234-5678",
        "instagram": "https://instagram.com/petvila.teste/", "logo_width": 999}}, format="json").json()
    opts = saved["options"]
    assert opts["header_bg"] == "#562a22" and opts["whatsapp"] == "11912345678"
    assert opts["instagram"] == "petvila.teste" and opts["logo_width"] == 280
    from apps.notifications.models import EmailBrand
    assert set(EmailBrand.current().options) == {"header_bg", "signature", "whatsapp", "instagram", "logo_width"}

    with django_capture_on_commit_callbacks(execute=True):
        emails.notify(OutboundEmail.Kind.WELCOME, tutor, dedupe_key="brand1", url="https://x")
    msg = mail.outbox[-1]
    html = msg.alternatives[0][0]
    assert "background:#562a22" in html and "Time Vila" in html and "wa.me/5511912345678" in html
    assert "Time Vila" in msg.body

    gestor.post("/api/v1/admin/emails/brand/reset/", {}, format="json")
    assert EmailBrand.current().options == {}


def test_admin_brand_permissions_logo_and_test(auth, staff, settings, tmp_path):
    from django.core.files.uploadedfile import SimpleUploadedFile
    from PIL import Image
    import io

    settings.MEDIA_ROOT = tmp_path
    atendimento = auth(staff["atendimento"])
    assert atendimento.get("/api/v1/admin/emails/brand/").json()["can_edit"] is False
    assert atendimento.patch("/api/v1/admin/emails/brand/", {"options": {}}, format="json").status_code == 403
    assert auth(staff["curador"]).get("/api/v1/admin/emails/brand/").status_code == 403

    gestor = auth(staff["gestor"])
    buf = io.BytesIO()
    Image.new("RGBA", (300, 80), (255, 0, 0, 0)).save(buf, "PNG")
    up = gestor.post("/api/v1/admin/emails/brand/logo/",
                     {"image": SimpleUploadedFile("logo.png", buf.getvalue(), "image/png")}, format="multipart")
    assert up.status_code == 200, up.json()
    assert up.json()["options"]["logo"] == "custom" and "/media/emails/" in up.json()["custom_logo_url"]
    html = emails.preview("welcome")["html"]
    assert "/media/emails/" in html

    sent = gestor.post("/api/v1/admin/emails/brand/test/", {"kind": "shipped"}, format="json")
    assert sent.status_code == 200 and mail.outbox[-1].subject.startswith("[Teste]")

    gone = gestor.delete("/api/v1/admin/emails/brand/logo/").json()
    assert gone["options"]["logo"] == "club-chamego" and not gone["custom_logo_url"]
