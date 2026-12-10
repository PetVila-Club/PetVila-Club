"""Painel de gestão: clientes, créditos, atendimento e avaliações (antes só no /painel/)."""

from apps.orders.models import StoreCreditEntry
from apps.support.models import Ticket
from apps.support.services import open_ticket


def test_customer_list_excludes_staff_and_detail(auth, tutor, staff):
    rows = auth(staff["atendimento"]).get("/api/v1/admin/customers/").json()
    ids = {r["id"] for r in rows}
    assert tutor.pk in ids and staff["gestor"].pk not in ids
    assert auth(staff["atendimento"]).get(f"/api/v1/admin/customers/{staff['gestor'].pk}/").status_code == 404
    found = auth(staff["gestor"]).get(f"/api/v1/admin/customers/?q={tutor.dogs.first().name}").json()
    assert [r["id"] for r in found] == [tutor.pk]

    detail = auth(staff["operacao"]).get(f"/api/v1/admin/customers/{tutor.pk}/").json()
    assert detail["addresses"] and detail["dogs"] and detail["payments"] is None
    assert detail["can"] == {"edit": False, "credit": False, "delete": False}
    assert auth(staff["operacao"]).patch(f"/api/v1/admin/customers/{tutor.pk}/", {"phone": "1"}, format="json").status_code == 403

    resp = auth(staff["atendimento"]).patch(f"/api/v1/admin/customers/{tutor.pk}/", {"phone": "11988887777"}, format="json")
    assert resp.status_code == 200 and resp.json()["phone"] == "11988887777"
    tutor.refresh_from_db()
    assert tutor.phone == "11988887777"


def test_manual_credit_never_negative(auth, tutor, staff):
    url = f"/api/v1/admin/customers/{tutor.pk}/credit/"
    assert auth(staff["atendimento"]).post(url, {"amount_cents": 500, "note": "x"}, format="json").status_code == 403
    fin = auth(staff["financeiro"])
    assert fin.post(url, {"amount_cents": 1500, "note": "Cortesia por atraso"}, format="json").json()["credit_cents"] == 1500
    assert fin.post(url, {"amount_cents": -2000, "note": "Erro"}, format="json").status_code == 400
    assert fin.post(url, {"amount_cents": -500, "note": "Correção"}, format="json").json()["credit_cents"] == 1000
    assert StoreCreditEntry.objects.filter(user=tutor, kind="manual").count() == 2


def test_ticket_flow(auth, tutor, staff):
    t = open_ticket(tutor, kind="delivery", subject="Caixa não chegou", description="Já passou o prazo")
    assert auth(staff["operacao"]).get("/api/v1/admin/tickets/").status_code == 403
    att = auth(staff["atendimento"])
    data = att.get("/api/v1/admin/tickets/").json()
    assert data["counts"]["open"] == 1 and data["tickets"][0]["id"] == t.pk
    assert att.get(f"/api/v1/admin/tickets/?q={t.protocol}").json()["tickets"][0]["id"] == t.pk

    att.post(f"/api/v1/admin/tickets/{t.pk}/reply/", {"body": "Verificando com a transportadora", "internal": True}, format="json")
    t.refresh_from_db()
    assert t.status == "received" and t.assigned_to == staff["atendimento"]
    resp = att.post(f"/api/v1/admin/tickets/{t.pk}/reply/", {"body": "Sai amanhã, código XYZ"}, format="json").json()
    assert resp["status"] == "waiting_customer" and len(resp["messages"]) == 2
    # tutor não vê a nota interna
    mine = auth(tutor).get(f"/api/v1/me/tickets/{t.pk}/").json()
    assert all("transportadora" not in m["body"] for m in mine["messages"])

    assert att.patch(f"/api/v1/admin/tickets/{t.pk}/", {"status": "resolved"}, format="json").status_code == 400
    resp = att.patch(f"/api/v1/admin/tickets/{t.pk}/", {"status": "resolved", "resolution": "Entregue em 04/12."}, format="json")
    assert resp.status_code == 200 and resp.json()["resolved_at"]
    assert Ticket.objects.get(pk=t.pk).status == "resolved"


def test_reviews_access(auth, staff):
    assert auth(staff["operacao"]).get("/api/v1/admin/reviews/").status_code == 403
    data = auth(staff["curador"]).get("/api/v1/admin/reviews/?filter=all").json()
    assert "summary" in data and isinstance(data["reviews"], list)
