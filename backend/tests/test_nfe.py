"""NF-e de produto pela Focus NFe: emissão na expedição, webhook, rejeição, cancelamento e regras (API simulada)."""

import pytest

from apps.catalog.models import SKU
from apps.core.exceptions import DomainError
from apps.core.models import OperationalAlert
from apps.curation import services as curation
from apps.fiscal import focusnfe
from apps.fiscal import services as nfe
from apps.fiscal.models import FiscalDocument, FiscalEvent, FiscalSettings
from apps.logistics import labels
from apps.logistics import services as logistics
from apps.logistics.models import Shipment
from apps.subscriptions.models import Cycle

from .conftest import webhook
from .test_backoffice import checkout, sku
from .test_subscription_flow import contract, pay_first_cycle

KEY = "35261212345678000195550010000000221923094166"

DANFE_PDF = b"%PDF-1.4\n% danfe simplificada\n"


class FakeFocus:
    def __init__(self):
        self.calls = []
        self.result = "processando_autorizacao"
        self.reject = False
        self.xml = None  # sem XML, a DANFE simplificada sai do PDF da Focus

    def issue(self, ref, body):
        self.calls.append(("issue", ref, body))
        return {"ref": ref, "status": "processando_autorizacao"}

    def get(self, ref):
        self.calls.append(("get", ref))
        if self.reject:
            return {"ref": ref, "status": "erro_autorizacao", "status_sefaz": "778",
                    "mensagem_sefaz": "Rejeição: NCM inexistente"}
        if self.result == "autorizado":
            return {"ref": ref, "status": "autorizado", "chave_nfe": "NFe" + KEY, "numero": "22", "serie": "1",
                    "caminho_danfe": "/arquivos/x/danfe.pdf", "caminho_xml_nota_fiscal": "/arquivos/x/nfe.xml",
                    "mensagem_sefaz": "Autorizado o uso da NF-e"}
        return {"ref": ref, "status": self.result}

    def download(self, url):
        self.calls.append(("download", url))
        if self.xml is None:
            raise focusnfe.FocusNFeError("HTTP 404 ao baixar o arquivo", status=404)
        return self.xml

    def danfe_label(self, ref):
        self.calls.append(("danfe_label", ref))
        return DANFE_PDF

    def cancel(self, ref, reason):
        self.calls.append(("cancel", ref, reason))
        return {"status": "cancelado", "mensagem_sefaz": "Evento registrado"}

    def hooks(self):
        return []

    def create_hook(self, cnpj, url, authorization):
        self.calls.append(("hook", cnpj, url, authorization))
        return {"id": "h1"}


@pytest.fixture
def focus(monkeypatch, settings, seeded):
    fake = FakeFocus()
    settings.FOCUS_NFE_TOKEN = "token-focus"
    settings.FOCUS_NFE_ENV = "homologacao"
    settings.FOCUS_NFE_WEBHOOK_TOKEN = "segredo-focus"
    monkeypatch.setattr(focusnfe, "get_client", lambda: fake)
    cfg = FiscalSettings.load()
    cfg.cnpj = "12345678000195"
    cfg.save()
    SKU.objects.update(ncm="42010090")
    return fake


def _store_shipment(auth, api, tutor, staff, qty=2):
    client = auth(tutor)
    s = sku("bolinha-vila")
    q = client.post("/api/v1/checkout/quote/", {"items": [{"sku_id": s.pk, "quantity": qty}], "cep": "01310100"},
                    format="json").json()
    response = checkout(client, tutor, [{"sku_id": s.pk, "quantity": qty}], q["total_cents"])
    assert response.status_code == 201, response.json()
    order = response.json()
    webhook(api, "PAYMENT_CONFIRMED", order["payment"]["external_id"], "CONFIRMED")
    shipment = Shipment.objects.get(order_id=order["id"])
    op = auth(staff["operacao"])
    base = f"/api/v1/admin/shipments/{shipment.pk}"
    assert op.post(f"{base}/start/", {}, format="json").status_code == 200
    assert op.post(f"{base}/check/", {"counted": {s.code: qty}}, format="json").status_code == 200
    return shipment, q


def test_allocate_never_loses_cents():
    assert nfe.allocate(1000, [1, 1, 1]) == [334, 333, 333]
    assert sum(nfe.allocate(4990, [1200, 350, 990])) == 4990
    assert nfe.allocate(0, [1, 2]) == [0, 0]


def test_issue_from_expedition_then_webhook_authorizes(auth, api, tutor, staff, focus):
    shipment, quote = _store_shipment(auth, api, tutor, staff)
    doc = FiscalDocument.objects.get(shipment=shipment)
    op = auth(staff["operacao"])
    detail = op.get(f"/api/v1/admin/shipments/{shipment.pk}/").json()
    row = detail["fiscal_documents"][0]
    assert row["can_issue"] is True and row["problems"] == []

    resp = op.post(f"/api/v1/admin/fiscal/{doc.pk}/issue/", {}, format="json")
    assert resp.status_code == 200, resp.json()
    assert resp.json()["status"] == "processing"
    ref, body = focus.calls[0][1], focus.calls[0][2]
    assert ref == f"pv{doc.pk}"
    assert body["cnpj_emitente"] == "12345678000195" and body["cpf_destinatario"]
    assert body["nome_destinatario"].startswith("NF-E EMITIDA EM AMBIENTE DE HOMOLOGACAO")
    assert body["local_destino"] == 1 and body["items"][0]["cfop"] == "5102"
    assert body["items"][0]["codigo_ncm"] == "42010090" and body["items"][0]["quantidade_comercial"] == 2
    total = sum(i["valor_bruto"] + i.get("valor_frete", 0) - i.get("valor_desconto", 0) for i in body["items"])
    assert round(total * 100) == quote["total_cents"] == body["formas_pagamento"][0]["valor_pagamento"] * 100
    assert body["formas_pagamento"][0]["forma_pagamento"] == "17"  # Pix

    # enquanto processa, não libera a expedição
    assert logistics.fiscal_ok(shipment) == (False, "NF-e em processamento na SEFAZ. Em geral leva poucos segundos.")

    focus.result = "autorizado"
    assert api.post("/api/v1/fiscal/focusnfe/webhook/", {"ref": ref, "status": "autorizado"}, format="json",
                    HTTP_AUTHORIZATION="errado").status_code == 401
    ok = api.post("/api/v1/fiscal/focusnfe/webhook/", {"ref": ref, "status": "autorizado"}, format="json",
                  HTTP_AUTHORIZATION="segredo-focus")
    assert ok.status_code == 200 and ok.json()["matched"] is True
    doc.refresh_from_db()
    assert doc.status == "authorized" and doc.access_key == KEY and doc.number == "22"
    assert doc.file_url.endswith("/arquivos/x/danfe.pdf") and doc.provider_environment == "homologacao"
    assert FiscalEvent.objects.filter(document=doc).exists()

    # nota de homologação não vale para etiqueta real nem para expedir
    assert labels.invoice_key(shipment) == ""
    ready, reason = logistics.fiscal_ok(shipment)
    assert not ready and "homologação" in reason


def test_production_note_releases_label_and_cancel(auth, api, tutor, staff, focus, settings):
    settings.FOCUS_NFE_ENV = "producao"
    shipment, _ = _store_shipment(auth, api, tutor, staff)
    doc = FiscalDocument.objects.get(shipment=shipment)
    focus.result = "autorizado"
    fin = auth(staff["financeiro"])
    assert fin.post(f"/api/v1/admin/fiscal/{doc.pk}/issue/", {}, format="json").status_code == 200
    assert fin.post(f"/api/v1/admin/fiscal/{doc.pk}/sync/", {}, format="json").json()["status"] == "authorized"
    body = focus.calls[0][2]
    assert body["nome_destinatario"] != nfe.HOMOLOG_NAME
    assert labels.invoice_key(shipment) == KEY and logistics.fiscal_ok(shipment) == (True, "")
    # emitir de novo não duplica
    again = fin.post(f"/api/v1/admin/fiscal/{doc.pk}/issue/", {}, format="json")
    assert again.status_code == 400

    op = auth(staff["operacao"])
    assert op.post(f"/api/v1/admin/fiscal/{doc.pk}/cancel/", {"reason": "Pedido cancelado pelo cliente"},
                   format="json").status_code == 403
    assert fin.post(f"/api/v1/admin/fiscal/{doc.pk}/cancel/", {"reason": "curto"}, format="json").status_code == 400
    resp = fin.post(f"/api/v1/admin/fiscal/{doc.pk}/cancel/", {"reason": "Pedido cancelado pelo cliente"}, format="json")
    assert resp.status_code == 200 and resp.json()["status"] == "canceled"


def test_danfe_label_download_and_manual_print(auth, api, tutor, staff, focus, settings):
    settings.FOCUS_NFE_ENV = "producao"
    shipment, _ = _store_shipment(auth, api, tutor, staff)
    doc = FiscalDocument.objects.get(shipment=shipment)
    fin, op = auth(staff["financeiro"]), auth(staff["operacao"])
    url = f"/api/v1/admin/fiscal/{doc.pk}"
    assert fin.get(f"{url}/danfe-simplificada/").status_code == 400  # ainda sem nota
    assert op.post(f"{url}/print_danfe/", {}, format="json").status_code == 400

    # nota registrada à mão não tem DANFE simplificada na Focus
    FiscalDocument.objects.filter(pk=doc.pk).update(status="authorized", number="9")
    assert fin.get(f"{url}/").json()["has_danfe_label"] is False
    FiscalDocument.objects.filter(pk=doc.pk).update(status="pending", number="")

    focus.result = "autorizado"
    fin.post(f"{url}/issue/", {}, format="json")
    assert fin.post(f"{url}/sync/", {}, format="json").json()["has_danfe_label"] is True
    pdf = fin.get(f"{url}/danfe-simplificada/")
    assert pdf.status_code == 200 and pdf["Content-Type"] == "application/pdf" and pdf.content == DANFE_PDF
    assert ("download", doc_xml := FiscalDocument.objects.get(pk=doc.pk).xml_url) in focus.calls and doc_xml
    assert "danfe-simplificada-22.pdf" in pdf["Content-Disposition"]
    assert auth(staff["atendimento"]).get(f"{url}/danfe-simplificada/").status_code == 403

    assert fin.post(f"{url}/print_danfe/", {}, format="json").status_code == 403  # impressão: gestor e operação
    assert op.post(f"{url}/print_danfe/", {}, format="json").json()["danfe_print"]["status"] == "pending"
    op.post(f"{url}/print_danfe/", {}, format="json")
    job = shipment.print_jobs.get()  # pedir de novo não duplica

    # nota cancelada com a DANFE na fila: não imprime
    fin.post(f"{url}/cancel/", {"reason": "Pedido cancelado pelo cliente"}, format="json")
    assert op.post(f"/api/v1/admin/label-printing/jobs/{job.pk}/claim/", {}, format="json").status_code == 400
    job.refresh_from_db()
    assert job.status == "failed" and OperationalAlert.objects.filter(title__startswith="DANFE simplificada de").exists()


def test_danfe_label_client_request(monkeypatch, settings):
    settings.FOCUS_NFE_BASE_URL = "https://api.focusnfe.com.br"
    seen = {}

    class Response:
        status_code = 200
        content = DANFE_PDF

        def json(self):
            return {"codigo": "nao_encontrado", "mensagem": "Nota não encontrada"}

    def get(url, **kwargs):
        seen.update(url=url, **kwargs)
        return Response()

    monkeypatch.setattr(focusnfe.requests, "get", get)
    assert focusnfe.Client("tok").danfe_label("pv7") == DANFE_PDF
    assert seen["url"] == "https://api.focusnfe.com.br/v2/nfe/pv7/danfe_etiqueta.pdf" and seen["auth"] == ("tok", "")
    Response.status_code = 404
    with pytest.raises(focusnfe.FocusNFeError, match="Nota não encontrada"):
        focusnfe.Client("tok").danfe_label("pv7")


def test_rejection_raises_alert_and_reissue_reuses_ref(auth, api, tutor, staff, focus):
    shipment, _ = _store_shipment(auth, api, tutor, staff)
    doc = FiscalDocument.objects.get(shipment=shipment)
    doc = nfe.issue(doc, actor=staff["gestor"])
    focus.reject = True
    nfe.sync(doc)
    doc.refresh_from_db()
    assert doc.status == "rejected" and "NCM" in doc.rejection_reason
    assert OperationalAlert.objects.filter(title__contains=shipment.number).exists()
    focus.reject = False
    nfe.issue(doc, actor=staff["gestor"])
    assert [c[1] for c in focus.calls if c[0] == "issue"] == [f"pv{doc.pk}", f"pv{doc.pk}"]


def test_missing_data_blocks_issue_with_clear_list(auth, api, tutor, staff, focus):
    shipment, _ = _store_shipment(auth, api, tutor, staff)
    SKU.objects.update(ncm="")
    tutor.cpf = ""
    tutor.save()
    doc = FiscalDocument.objects.get(shipment=shipment)
    with pytest.raises(DomainError) as exc:
        nfe.issue(doc, actor=staff["gestor"])
    assert "NCM" in exc.value.message and "CPF" in exc.value.message
    assert focus.calls == []


def test_kit_value_split_and_interstate_cfop_and_auto_issue(auth, api, tutor, staff, focus,
                                                            django_capture_on_commit_callbacks):
    cfg = FiscalSettings.load()
    cfg.auto_issue = True
    cfg.state = "MG"  # emitente em outro estado: venda para SP vira interestadual
    cfg.save()
    sub = contract(auth(tutor), tutor, [tutor.dogs.get(name="Thor")]).json()["subscriptions"][0]
    pay_first_cycle(api, sub)
    cycle = Cycle.objects.get(subscription_id=sub["id"])
    kit = curation.generate_kit(cycle)
    curation.approve_kit(kit, actor=staff["curador"], note="ok")
    curation.close_kit(kit, actor=staff["operacao"])
    shipment = Shipment.objects.get(cycle=kit.cycle, resend_of=None)
    logistics.start_picking(shipment, actor=staff["operacao"])
    with django_capture_on_commit_callbacks(execute=True):
        logistics.check_shipment(shipment, logistics.expected_counts(shipment), actor=staff["operacao"])
    issued = [c for c in focus.calls if c[0] == "issue"]
    assert len(issued) == 1, "emissão automática na conferência"
    body = issued[0][2]
    assert {i["cfop"] for i in body["items"]} == {"6108"} and body["local_destino"] == 2
    cycle.refresh_from_db()
    produtos = sum(i["valor_bruto"] for i in body["items"])
    assert round(produtos * 100) == cycle.price_cents
    assert body["formas_pagamento"][0]["forma_pagamento"] == "03"
    # Box sai com NF-e (contador, 13/12/2026): itens são os produtos enviados e a nota explica o rateio do ciclo.
    assert "valor do ciclo foi distribuído entre os produtos enviados" in body["informacoes_adicionais_contribuinte"]
    from apps.fiscal.services import notices

    doc = shipment.fiscal_documents.first()
    assert doc is not None
    line = shipment.lines.select_related("sku").first()
    line.sku.purpose, line.sku.ncm_status = "promo", "divergent"
    line.sku.save(update_fields=["purpose", "ncm_status"])
    texts = " ".join(notices(doc))
    assert "brinde" in texts and "NCM diferente" in texts


def test_register_webhook_and_settings(auth, staff, focus):
    fin = auth(staff["financeiro"])
    data = fin.get("/api/v1/admin/integrations/nfe/").json()
    assert data["configured"] is True and data["environment"] == "homologacao"
    payload = {**data["settings"], "cfop_internal": "51A2"}
    assert fin.patch("/api/v1/admin/integrations/nfe/", {"settings": payload}, format="json").status_code == 400
    payload["cfop_internal"] = "5405"
    assert fin.patch("/api/v1/admin/integrations/nfe/", {"settings": payload}, format="json").status_code == 200
    assert FiscalSettings.load().cfop_internal == "5405"
    assert auth(staff["operacao"]).patch("/api/v1/admin/integrations/nfe/", {"settings": payload},
                                         format="json").status_code == 403
    assert fin.post("/api/v1/admin/integrations/nfe/webhook/", {}, format="json").status_code == 200
    hook = next(c for c in focus.calls if c[0] == "hook")
    assert hook[2].endswith("/api/v1/fiscal/focusnfe/webhook/") and hook[3] == "segredo-focus"
