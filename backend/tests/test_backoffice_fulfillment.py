"""Painel de gestão: estoque fino, ocorrências, devolução, documento fiscal e troca de item do kit."""

from apps.catalog.models import SKU
from apps.curation import services as curation
from apps.fiscal.models import FiscalDocument
from apps.inventory.models import Lot, StockLevel
from apps.logistics.models import Incident, Shipment
from apps.subscriptions.models import Cycle

from .test_subscription_flow import contract, pay_first_cycle, run_until_shipped


def _kit(auth, api, tutor):
    sub = contract(auth(tutor), tutor, [tutor.dogs.get(name="Thor")]).json()["subscriptions"][0]
    pay_first_cycle(api, sub)
    return curation.generate_kit(Cycle.objects.get(subscription_id=sub["id"]))


def test_receive_with_lot_inspect_and_movements(auth, staff):
    sku = SKU.objects.get(product__slug="bolinha-vila")
    assert auth(staff["atendimento"]).get("/api/v1/admin/stock/").status_code == 403
    op = auth(staff["operacao"])
    resp = op.post(f"/api/v1/admin/stock/{sku.pk}/receive/", {"quantity": 10, "lot_code": "L-77", "expires_on": "2027-06-30"}, format="json")
    assert resp.status_code == 200, resp.json()
    lot = Lot.objects.get(code="L-77")
    assert lot.quantity_remaining == 10
    lots = op.get("/api/v1/admin/lots/?q=L-77").json()["lots"]
    assert lots[0]["id"] == lot.pk
    assert op.patch(f"/api/v1/admin/lots/{lot.pk}/", {"is_blocked": True}, format="json").status_code == 400  # sem motivo
    assert op.patch(f"/api/v1/admin/lots/{lot.pk}/", {"is_blocked": True, "reason": "Embalagem úmida"}, format="json").status_code == 200
    assert Lot.objects.get(pk=lot.pk).is_blocked

    StockLevel.objects.filter(sku=sku).update(quarantine=3)
    assert op.post(f"/api/v1/admin/stock/{sku.pk}/inspect/", {"quantity": 5, "approved": True, "reason": "ok"}, format="json").status_code == 400
    before = StockLevel.objects.get(sku=sku).physical
    assert op.post(f"/api/v1/admin/stock/{sku.pk}/inspect/", {"quantity": 2, "approved": True, "reason": "Lacre intacto"}, format="json").status_code == 200
    level = StockLevel.objects.get(sku=sku)
    assert level.quarantine == 1 and level.physical == before + 2
    kinds = [m["kind"] for m in op.get(f"/api/v1/admin/stock-movements/?sku={sku.pk}").json()["movements"]]
    assert "entry" in kinds and "return_approved" in kinds


def test_incident_resend_return_and_fiscal(auth, api, tutor, staff):
    kit = _kit(auth, api, tutor)
    shipment = run_until_shipped(kit, staff)
    op = auth(staff["operacao"])
    url = f"/api/v1/admin/shipments/{shipment.pk}/"
    resp = op.post(f"{url}incident/", {"kind": "damaged", "source": "carrier", "description": "Caixa amassada"}, format="json")
    assert resp.status_code == 200, resp.json()
    detail = op.get(url).json()
    assert detail["status"] == "exception" and detail["incidents"][0]["kind"] == "damaged"
    incident = Incident.objects.get(shipment=shipment)
    line = shipment.lines.first()
    resp = op.post(f"/api/v1/admin/incidents/{incident.pk}/resend/", {"items": {line.sku_code: 1}, "reason": "Item avariado"}, format="json")
    assert resp.status_code == 200, resp.json()
    assert resp.json()["resend"]["number"]
    assert Shipment.objects.filter(resend_of=shipment).count() == 1
    assert op.post(f"/api/v1/admin/incidents/{incident.pk}/resolve/", {"note": "Reenvio despachado"}, format="json").json()["status"] == "resolved"

    assert op.post(f"{url}return/", {"sku_code": line.sku_code, "quantity": 99, "reason": "x"}, format="json").status_code == 400
    assert op.post(f"{url}return/", {"sku_code": line.sku_code, "quantity": 1, "reason": "Devolvido pelo tutor"}, format="json").status_code == 200
    assert StockLevel.objects.get(sku__code=line.sku_code).quarantine == 1

    resend = Shipment.objects.get(resend_of=shipment)
    doc = FiscalDocument.objects.get(shipment=resend)
    assert op.patch(f"/api/v1/admin/fiscal/{doc.pk}/", {"status": "authorized"}, format="json").status_code == 403
    fin = auth(staff["financeiro"])
    assert fin.patch(f"/api/v1/admin/fiscal/{doc.pk}/", {"status": "authorized"}, format="json").status_code == 400
    resp = fin.patch(f"/api/v1/admin/fiscal/{doc.pk}/", {"status": "authorized", "number": "4567", "series": "1"}, format="json")
    assert resp.status_code == 200 and resp.json()["status"] == "authorized"


def test_kit_detail_and_swap(auth, api, tutor, staff):
    kit = _kit(auth, api, tutor)
    assert auth(staff["financeiro"]).get(f"/api/v1/admin/kits/{kit.pk}/").status_code == 403
    cur = auth(staff["curador"])
    data = cur.get(f"/api/v1/admin/kits/{kit.pk}/").json()
    line = next(row for row in data["lines"] if row["candidates"])
    # o mordedor de látex nunca aparece para o Thor (restrição)
    assert all("látex" not in c["name"].lower() for row in data["lines"] for c in row["candidates"])
    target = line["candidates"][0]
    assert cur.post(f"/api/v1/admin/kit-lines/{line['id']}/swap/", {"sku_id": target["id"], "justification": ""}, format="json").status_code == 400
    resp = cur.post(f"/api/v1/admin/kit-lines/{line['id']}/swap/", {"sku_id": target["id"], "justification": "Preferência do tutor"}, format="json")
    assert resp.status_code == 200, resp.json()
    data = cur.get(f"/api/v1/admin/kits/{kit.pk}/").json()
    assert any(row["sku_code"] == target["code"] and row["replaces"] == line["sku_code"] for row in data["lines"])
