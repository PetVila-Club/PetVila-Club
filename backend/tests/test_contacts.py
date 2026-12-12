"""E-mails de contato por departamento: padrão, edição no /admin, resposta de cada aviso e canais públicos da loja."""

from django.core import mail

from apps.core import contacts
from apps.notifications import services as emails
from apps.notifications.models import OutboundEmail


def test_defaults_route_replies_by_subject(db):
    assert contacts.reply_to_for("password_reset") == "suporte@petvilaclub.com"
    assert contacts.reply_to_for("payment_failed") == "financeiro@petvilaclub.com"
    assert contacts.reply_to_for("shipped") == "atendimento@petvilaclub.com"
    assert contacts.reply_to_for(None) == "atendimento@petvilaclub.com"
    assert set(contacts.REPLY_TO_DEFAULTS) == set(OutboundEmail.Kind.values)


def test_email_uses_department_reply_to_and_footer(tutor, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        emails.notify(OutboundEmail.Kind.PAYMENT_FAILED, user=tutor, context={"url": "https://x", "amount": "R$ 1,00"})
    msg = mail.outbox[-1]
    assert msg.reply_to == ["financeiro@petvilaclub.com"]
    assert msg.from_email.endswith("nao-responda@petvilaclub.com.br>")
    assert "financeiro@petvilaclub.com" in msg.body
    assert "mailto:financeiro@petvilaclub.com" in msg.alternatives[0][0]


def test_admin_edits_directory(auth, staff, django_capture_on_commit_callbacks):
    gestor = auth(staff["gestor"])
    data = gestor.get("/api/v1/admin/contacts/").json()
    assert len(data["departments"]) == 11 and data["can_edit"]
    assert auth(staff["atendimento"]).get("/api/v1/admin/contacts/").json()["can_edit"] is False
    assert auth(staff["atendimento"]).patch("/api/v1/admin/contacts/", {"emails": {}}, format="json").status_code == 403

    bad = gestor.patch("/api/v1/admin/contacts/", {"emails": {"suporte": "suporte@petvilaclub.com.br"}}, format="json")
    assert bad.status_code == 400 and "não recebe" in bad.json()["detail"]
    assert gestor.patch("/api/v1/admin/contacts/", {"emails": {"suporte": "nada"}}, format="json").status_code == 400

    r = gestor.patch("/api/v1/admin/contacts/", {"emails": {"suporte": "Ajuda@PetVilaClub.com"},
                                                  "reply_to": {"welcome": "suporte"}}, format="json")
    assert r.status_code == 200, r.json()
    assert contacts.reply_to_for("welcome") == "ajuda@petvilaclub.com"
    assert contacts.reply_to_for("password_reset") == "ajuda@petvilaclub.com"
    assert gestor.patch("/api/v1/admin/contacts/", {"reply_to": {"welcome": "x"}}, format="json").status_code == 400
    # em branco volta ao padrão
    gestor.patch("/api/v1/admin/contacts/", {"emails": {"suporte": ""}, "reply_to": {}}, format="json")
    assert contacts.reply_to_for("welcome") == "atendimento@petvilaclub.com"
    assert contacts.email("suporte") == "suporte@petvilaclub.com"


def test_public_contacts_hide_internal(api, db):
    rows = api.get("/api/v1/store/contacts/").json()["contacts"]
    keys = [r["key"] for r in rows]
    assert "atendimento" in keys and "suporte" in keys
    assert "felipe" not in keys and "compras" not in keys and "tecnologia" not in keys
