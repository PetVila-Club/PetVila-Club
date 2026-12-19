"""CRM central e lista de espera (PDR pré-lançamento): cadastro, unicidade, espera, conversão e importação."""

import json
import uuid

import pytest
from django.core.management import call_command

from apps.marketing import crm
from apps.marketing.legacy_import import import_rows
from apps.marketing.models import Contact, ContactEvent, Lead, WaitlistEntry
from apps.plans.models import Plan
from apps.subscriptions import admission
from apps.subscriptions.models import Subscription

from .conftest import webhook

SIGNUP = "/api/v1/crm/signup/"


def form(**over):
    data = {"name": "Ana Souza", "email": "Ana@Example.com", "phone": "(11) 98888-7777", "accept_privacy": True,
            "interests": ["club"], "plan": "care", "source": "home", "page": "/",
            "utm": {"utm_source": "instagram", "utm_campaign": "lancamento"}}
    data.update(over)
    return data


def test_signup_creates_contact_without_account_or_charge(api, db):
    response = api.post(SIGNUP, form(), format="json")
    assert response.status_code == 201 and response.json() == {"ok": True, "waitlist": False}
    contact = Contact.objects.get()
    assert contact.email == "ana@example.com" and contact.phone == "11988887777"
    assert contact.interests == ["club"] and contact.preferred_plan == "care"
    assert contact.first_source == "home" and contact.first_utm["utm_source"] == "instagram"
    assert contact.email_opt_in is False and contact.whatsapp_opt_in is False  # nunca presumido
    assert contact.user is None
    assert not Subscription.objects.exists()


def test_signup_requires_privacy_and_valid_data(api, db):
    assert api.post(SIGNUP, form(accept_privacy=False), format="json").status_code == 400
    assert api.post(SIGNUP, form(email="nao-e-email"), format="json").status_code == 400
    assert api.post(SIGNUP, form(phone="123"), format="json").status_code == 400
    assert not Contact.objects.exists()


def test_honeypot_is_silently_discarded(api, db):
    assert api.post(SIGNUP, form(website="http://spam"), format="json").status_code == 201
    assert not Contact.objects.exists()


def test_repeat_signup_merges_without_losing_origin_or_opt_in(api, db):
    api.post(SIGNUP, form(email_opt_in=True), format="json")
    api.post(SIGNUP, form(interests=["store"], source="club", email_opt_in=False,
                          utm={"utm_source": "google"}), format="json")
    contact = Contact.objects.get()
    assert contact.interests == ["club", "store"]
    assert contact.first_source == "home" and contact.first_utm["utm_source"] == "instagram"
    assert contact.email_opt_in is True  # o segundo envio sem a caixa não tira o opt-in
    assert contact.events.filter(kind="signup").count() == 2


def test_same_response_for_existing_customer(api, tutor):
    response = api.post(SIGNUP, form(email=tutor.email), format="json")
    assert response.status_code == 201 and response.json() == {"ok": True, "waitlist": False}
    assert Contact.objects.get().user == tutor  # conta confirmada: liga ao contato


def test_waitlist_only_when_club_is_closed_and_one_active_entry(api, db):
    api.post(SIGNUP, form(waitlist=True), format="json")
    assert not WaitlistEntry.objects.exists()  # Club aberto (sem controle): não há fila
    admission.update_config(None, reason="teste", mode="paused")
    r1 = api.post(SIGNUP, form(waitlist=True, plan="happy"), format="json")
    r2 = api.post(SIGNUP, form(waitlist=True, plan="essential"), format="json")
    assert r1.json()["waitlist"] and r2.json()["waitlist"]
    entry = WaitlistEntry.objects.get()
    assert entry.status == "waiting" and entry.preferred_plan == "essential"


def test_waitlist_leave_is_separate_from_opt_out(api, staff, auth, db):
    admission.update_config(None, reason="teste", mode="paused")
    api.post(SIGNUP, form(waitlist=True, email_opt_in=True), format="json")
    entry = WaitlistEntry.objects.get()
    client = auth(staff["atendimento"])
    assert client.post(f"/api/v1/admin/crm/waitlist/{entry.pk}/invite/", {}, format="json").status_code == 200
    assert client.post(f"/api/v1/admin/crm/waitlist/{entry.pk}/remove/", {"reason": "pediu"},
                       format="json").status_code == 200
    contact = Contact.objects.get()
    assert contact.email_opt_in is True  # sair da fila não descadastra
    # Pode voltar para a fila num novo ciclo; o histórico fica.
    api.post(SIGNUP, form(waitlist=True), format="json")
    assert list(contact.waitlist.order_by("pk").values_list("status", flat=True)) == ["removed", "waiting"]


def test_conversion_only_on_confirmed_first_payment(api, auth, tutor):
    admission.update_config(None, reason="teste", mode="paused")
    api.post(SIGNUP, form(email=tutor.email, waitlist=True), format="json")
    admission.update_config(None, reason="abre", mode="open", limits={"care": 10, "happy": 10, "essential": 10})
    offer = Plan.objects.get(code="care").current_offer()
    response = auth(tutor).post(
        "/api/v1/checkout/subscription/",
        {"plan": "care", "dog_ids": [tutor.dogs.first().pk], "address_id": tutor.addresses.first().pk,
         "billing_type": "PIX", "commitment_months": 3, "offer_id": offer.pk, "accept_terms": True},
        format="json", HTTP_IDEMPOTENCY_KEY=uuid.uuid4().hex)
    sub = response.json()["subscriptions"][0]
    assert WaitlistEntry.objects.get().status == "waiting"  # o clique/checkout não converte
    payment = sub["pending_payment"]
    for n in (1, 2):
        webhook(api, "PAYMENT_CONFIRMED", payment["external_id"], "CONFIRMED", event_id=f"e{n}-{payment['external_id']}",
                subscription=Subscription.objects.get(pk=sub["id"]).asaas_subscription_id)
    entry = WaitlistEntry.objects.get()
    assert entry.status == "converted" and entry.subscription_id == sub["id"]
    assert ContactEvent.objects.filter(kind="converted").count() == 1


def test_campaign_lead_feeds_central_contact(api, db):
    response = api.post("/api/v1/marketing/leads/", {"name": "Bia", "email": "bia@example.com", "phone": "11977776666",
                                                     "accept_privacy": True, "whatsapp_opt_in": True}, format="json")
    assert response.status_code in (200, 201)
    contact = Contact.objects.get(email="bia@example.com")
    assert contact.whatsapp_opt_in is True and "store" in contact.interests
    assert Lead.objects.get().contact == contact


def test_admin_crm_permissions_and_filters(api, auth, staff, db):
    api.post(SIGNUP, form(), format="json")
    api.post(SIGNUP, form(email="caio@example.com", interests=["store"], plan=""), format="json")
    assert auth(staff["curador"]).get("/api/v1/admin/crm/contacts/").status_code == 403
    client = auth(staff["atendimento"])
    assert client.get("/api/v1/admin/crm/contacts/").json()["count"] == 2
    assert client.get("/api/v1/admin/crm/contacts/?interest=club").json()["count"] == 1
    assert client.get("/api/v1/admin/crm/contacts/?q=caio").json()["count"] == 1
    assert client.get("/api/v1/admin/crm/export/").status_code == 403  # exportar é só do gestor
    export = auth(staff["gestor"]).get("/api/v1/admin/crm/export/")
    assert export.status_code == 200 and b"caio@example.com" in export.content
    summary = client.get("/api/v1/admin/crm/summary/").json()
    assert summary["contacts"] == 2 and summary["events_in_period"]["signup"] == 2


def legacy_rows():
    return [
        {"id": "a1", "criado_em": "2026-10-06T12:00:00.000Z", "status": "novo", "nome": "Ana", "email": "ana@example.com",
         "whatsapp": "11988887777", "nome_cao": "Thor", "porte": "medio", "preferredPlan": "care",
         "consentimento": True, "consentimento_versao": "2026-10-05", "consentimento_texto": "Li e aceito",
         "whatsapp_opt_in": True, "whatsapp_opt_in_at": "2026-10-06T12:00:00.000Z", "utm_source": "instagram"},
        {"id": "a2", "criado_em": "07/10/2026 10:00:00", "status": "contatado", "nome": "Ana de novo",
         "email": "ANA@example.com", "preferredPlan": "Vila Happy"},
        {"id": "a3", "criado_em": "", "status": "novo", "nome": "Sem data", "email": "sd@example.com"},
        {"id": "a4", "criado_em": "2026-10-08T12:00:00Z", "status": "descartado", "nome": "Teste VPS",
         "email": "teste-vps@example.com"},
        {"id": "a5", "criado_em": "2026-10-08T12:00:00Z", "nome": "Sem email", "email": ""},
    ]


def test_legacy_import_dry_run_reconciles_and_writes_nothing(db):
    report = import_rows(legacy_rows(), dry_run=True)
    assert report["total"] == 5 and report["reconciled"]
    assert (report["created"], report["updated"], report["invalid"]) == (3, 1, 1)
    assert report["date_unknown_rows"] == ["a3"]
    assert not Contact.objects.exists()


def test_legacy_import_apply_is_idempotent_and_keeps_history(api, db):
    api.post(SIGNUP, form(email="ana@example.com", source="home"), format="json")  # já existia no CRM novo
    report = import_rows(legacy_rows(), dry_run=False, skip_status=("descartado",))
    assert (report["created"], report["updated"], report["invalid"], report["skipped_test"]) == (1, 2, 1, 1)
    assert report["reconciled"]
    ana = Contact.objects.get(email="ana@example.com")
    # A entrada da landing é mais antiga: vira a origem; o opt-in de e-mail não é inventado.
    assert ana.first_source == "landing-primeiros-da-vila" and ana.first_seen_at.month == 10
    assert ana.email_opt_in is False and ana.whatsapp_opt_in is True
    assert ana.preferred_plan == "happy"
    assert ana.events.filter(kind="imported").count() == 2
    assert ana.events.get(dedupe_key="legacy-sheet:a1").data["dog_profile"]["nome_cao"] == "Thor"
    assert Contact.objects.get(email="sd@example.com").first_seen_at is None  # data não fabricada

    again = import_rows(legacy_rows(), dry_run=False, skip_status=("descartado",))
    assert again["already_imported"] == 3 and again["created"] == 0 and again["reconciled"]
    assert Contact.objects.count() == 2


def test_import_command_from_file(tmp_path, db, capsys):
    path = tmp_path / "leads.json"
    path.write_text(json.dumps({"leads": legacy_rows()}), encoding="utf-8")
    call_command("import_legacy_leads", "--file", str(path))
    out = capsys.readouterr().out
    assert "SIMULAÇÃO" in out and "soma bate" in out and "ana@example.com" not in out  # sem PII no relatório
    assert not Contact.objects.exists()
    call_command("import_legacy_leads", "--file", str(path), "--apply")
    assert Contact.objects.count() == 3


@pytest.mark.parametrize("raw,expected", [("+55 (11) 98888-7777", "11988887777"), ("1133334444", "1133334444"),
                                          ("123", "")])
def test_phone_normalization(raw, expected):
    assert crm.normalize_phone(raw) == expected


def test_heard_from_is_saved_filtered_and_exported(api, auth, staff, db):
    """'Por onde você conheceu a PetVila?': identifica quem veio do condomínio (cupom próprio)."""
    assert api.post(SIGNUP, form(heard_from="foguete"), format="json").status_code == 400
    response = api.post(SIGNUP, form(heard_from="condominio"), format="json")
    assert response.status_code == 400 and "heard_from_detail" in response.json()  # condomínio pede o nome
    assert not Contact.objects.exists()
    api.post(SIGNUP, form(heard_from="condominio", heard_from_detail="  Residencial Jardins "), format="json")
    api.post(SIGNUP, form(email="caio@example.com", heard_from="instagram"), format="json")
    api.post(SIGNUP, form(email="duda@example.com"), format="json")  # sem resposta continua aceito
    ana = Contact.objects.get(email="ana@example.com")
    assert (ana.heard_from, ana.heard_from_detail) == ("condominio", "Residencial Jardins")
    assert ana.events.get().data["heard_from"] == "condominio"
    client = auth(staff["atendimento"])
    rows = client.get("/api/v1/admin/crm/contacts/?heard_from=condominio").json()["results"]
    assert [r["email"] for r in rows] == ["ana@example.com"]
    assert rows[0]["heard_from_label"] == "Meu condomínio" and rows[0]["heard_from_detail"] == "Residencial Jardins"
    assert client.get("/api/v1/admin/crm/contacts/?heard_from_detail=jardins").json()["count"] == 1
    export = auth(staff["gestor"]).get("/api/v1/admin/crm/export/").content.decode("utf-8")
    assert "Meu condomínio;Residencial Jardins" in export
    # A resposta mais recente vale (é a que decide o cupom).
    api.post(SIGNUP, form(heard_from="indicacao", heard_from_detail="Bia"), format="json")
    ana.refresh_from_db()
    assert (ana.heard_from, ana.heard_from_detail) == ("indicacao", "Bia")


def test_legacy_import_reads_heard_from_from_sheet(db):
    rows = [{"id": "h1", "criado_em": "2026-12-20T12:00:00Z", "nome": "Gabi", "email": "gabi@example.com",
             "origem": "Meu condomínio", "origem_detalhe": "Residencial Jardins"},
            {"id": "h2", "criado_em": "2026-12-20T12:00:00Z", "nome": "Leo", "email": "leo@example.com",
             "origem": "instagram"}]
    import_rows(rows, dry_run=False)
    gabi, leo = Contact.objects.get(email="gabi@example.com"), Contact.objects.get(email="leo@example.com")
    assert (gabi.heard_from, gabi.heard_from_detail) == ("condominio", "Residencial Jardins")
    assert leo.heard_from == "instagram"
