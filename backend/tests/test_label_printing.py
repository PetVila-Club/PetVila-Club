"""Etiqueta na térmica pelo QZ Tray: certificado e assinatura, fila, compra e impressão automáticas após a NF-e."""

import base64

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding

from apps.core.models import OperationalAlert
from apps.fiscal import focusnfe
from apps.fiscal.models import FiscalDocument, FiscalSettings
from apps.logistics.models import LabelPrintJob, LabelPrintSettings, Shipment

from .test_melhorenvio import _paid_checked_shipment, fake_me  # noqa: F401 (fixture)
from .test_nfe import DANFE_PDF, KEY, FakeFocus

PDF = b"%PDF-1.4\n% etiqueta 10x15\n"


@pytest.fixture
def printer_me(fake_me):  # noqa: F811
    fake_me.files = []

    def label_file(fmt, order_id):
        fake_me.files.append((fmt, order_id))
        return PDF if fmt == "pdf" else b"^XA^FDPetVila^FS^XZ"

    fake_me.label_file = label_file
    return fake_me


def _buy(operator, base):
    response = operator.post(f"{base}/buy_label/", {}, format="json")
    assert response.status_code == 200, response.json()


def test_certificate_generation_and_signature(auth, staff, db):
    gestor, operator = auth(staff["gestor"]), auth(staff["operacao"])
    assert operator.get("/api/v1/admin/label-printing/").json()["certificate"]["ready"] is False
    assert operator.post("/api/v1/admin/label-printing/certificate/", {}, format="json").status_code == 403
    assert operator.post("/api/v1/admin/label-printing/sign/", {"request": "x"}, format="json").status_code == 400

    info = gestor.post("/api/v1/admin/label-printing/certificate/", {}, format="json").json()
    assert info["ready"] is True and info["source"] == "admin" and info["fingerprint"]
    again = gestor.post("/api/v1/admin/label-printing/certificate/", {}, format="json")
    assert again.status_code == 400  # trocar exige confirmação (o override.crt do computador muda)

    pem = operator.get("/api/v1/admin/label-printing/certificate/").json()["certificate"]
    assert "PRIVATE" not in pem
    cert = x509.load_pem_x509_certificate(pem.encode())
    message = "qz-tray-request-123"
    signature = operator.post("/api/v1/admin/label-printing/sign/", {"request": message}, format="json").json()["signature"]
    cert.public_key().verify(base64.b64decode(signature), message.encode(), padding.PKCS1v15(), hashes.SHA512())
    assert "private_key" not in str(gestor.get("/api/v1/admin/label-printing/").json())

    assert auth(staff["atendimento"]).get("/api/v1/admin/label-printing/").status_code == 403


def test_auto_print_queue_claim_and_reprint(auth, api, tutor, staff, printer_me, django_capture_on_commit_callbacks):
    operator, shipment, base = _paid_checked_shipment(auth, api, tutor, staff)
    with django_capture_on_commit_callbacks(execute=True):
        _buy(operator, base)  # auto_print ligado por padrão → entra na fila
    queue = operator.get("/api/v1/admin/label-printing/queue/").json()["jobs"]
    assert [j["shipment_number"] for j in queue] == [shipment.number] and queue[0]["source"] == "auto"
    job_id = queue[0]["id"]
    detail = operator.get(f"{base}/").json()["label"]
    assert detail["can_print"] is True and detail["last_print"]["status"] == "pending"
    assert "print_label" in operator.get(f"{base}/").json()["allowed_actions"]

    # pedir de novo enquanto está na fila não duplica
    assert operator.post(f"{base}/print_label/", {}, format="json").status_code == 200
    assert LabelPrintJob.objects.filter(shipment=shipment).count() == 1

    claimed = operator.post(f"/api/v1/admin/label-printing/jobs/{job_id}/claim/", {"printer": "Térmica"}, format="json").json()
    assert claimed["claimed"] is True and claimed["format"] == "pdf"
    assert base64.b64decode(claimed["data"]) == PDF and printer_me.files == [("pdf", "me-label-1")]
    # outra aba não pega a mesma etiqueta
    assert operator.post(f"/api/v1/admin/label-printing/jobs/{job_id}/claim/", {}, format="json").json() == {"claimed": False}
    assert operator.get("/api/v1/admin/label-printing/queue/").json()["jobs"] == []

    failed = operator.post(f"/api/v1/admin/label-printing/jobs/{job_id}/failed/", {"error": "Sem papel"}, format="json")
    assert failed.json()["status"] == "failed"
    assert OperationalAlert.objects.filter(title__contains="não imprimiu").exists()

    again = operator.post(f"/api/v1/admin/label-printing/jobs/{job_id}/reprint/", {}, format="json").json()
    assert again["id"] != job_id and again["status"] == "pending" and again["source"] == "manual"
    assert operator.post(f"/api/v1/admin/label-printing/jobs/{again['id']}/claim/", {}, format="json").json()["claimed"]
    done = operator.post(f"/api/v1/admin/label-printing/jobs/{again['id']}/done/", {}, format="json").json()
    assert done["status"] == "printed" and done["printed_at"]
    assert operator.get(f"{base}/").json()["label"]["last_print"]["status"] == "printed"


def test_manual_print_when_auto_print_off_and_zpl(auth, api, tutor, staff, printer_me,
                                                  django_capture_on_commit_callbacks):
    LabelPrintSettings.objects.update_or_create(pk=1, defaults={"auto_print": False, "file_format": "zpl"})
    operator, shipment, base = _paid_checked_shipment(auth, api, tutor, staff)
    assert operator.post(f"{base}/print_label/", {}, format="json").status_code == 400  # sem etiqueta ainda
    with django_capture_on_commit_callbacks(execute=True):
        _buy(operator, base)
    assert not LabelPrintJob.objects.exists()
    assert operator.post(f"{base}/print_label/", {}, format="json").status_code == 200
    job = LabelPrintJob.objects.get()
    claimed = operator.post(f"/api/v1/admin/label-printing/jobs/{job.pk}/claim/", {}, format="json").json()
    assert claimed["format"] == "zpl" and claimed["data"].startswith("^XA")


def test_settings_only_for_gestor(auth, staff, db):
    operator, gestor = auth(staff["operacao"]), auth(staff["gestor"])
    assert operator.patch("/api/v1/admin/label-printing/", {"auto_print": False}, format="json").status_code == 403
    data = gestor.patch("/api/v1/admin/label-printing/", {"auto_buy_on_invoice": True, "file_format": "zpl"},
                        format="json").json()
    assert data["settings"] == {"auto_buy_on_invoice": True, "auto_print": True, "auto_print_danfe": True,
                                "file_format": "zpl"}
    assert gestor.patch("/api/v1/admin/label-printing/", {"file_format": "png"}, format="json").status_code == 400


def test_invoice_authorized_buys_and_queues_label(auth, api, tutor, staff, printer_me, settings, monkeypatch,
                                                  django_capture_on_commit_callbacks):
    settings.MELHOR_ENVIO_ENV = "production"
    settings.FOCUS_NFE_TOKEN, settings.FOCUS_NFE_ENV = "token-focus", "producao"
    settings.FOCUS_NFE_WEBHOOK_TOKEN = "segredo-focus"
    focus = FakeFocus()
    focus.result = "autorizado"
    monkeypatch.setattr(focusnfe, "get_client", lambda: focus)
    cfg = FiscalSettings.load()
    cfg.cnpj = "12345678000195"
    cfg.save()
    LabelPrintSettings.objects.update_or_create(pk=1, defaults={"auto_buy_on_invoice": True})
    operator, shipment, base = _paid_checked_shipment(auth, api, tutor, staff)
    from apps.catalog.models import SKU

    SKU.objects.update(ncm="42010090")
    doc = FiscalDocument.objects.get(shipment=shipment)
    fin = auth(staff["financeiro"])
    assert fin.post(f"/api/v1/admin/fiscal/{doc.pk}/issue/", {}, format="json").status_code == 200
    with django_capture_on_commit_callbacks(execute=True):
        response = api.post("/api/v1/fiscal/focusnfe/webhook/", {"ref": FiscalDocument.objects.get(pk=doc.pk).provider_ref,
                                                                 "status": "autorizado"},
                            format="json", HTTP_AUTHORIZATION="segredo-focus")
    assert response.status_code == 200
    shipment.refresh_from_db()
    assert shipment.label_registered_at and shipment.label_commercial is True
    cart = next(c[1] for c in printer_me.calls if c[0] == "cart")
    assert cart["options"]["invoice"] == {"key": KEY}
    jobs = operator.get("/api/v1/admin/label-printing/queue/").json()["jobs"]
    assert [(j["kind"], j["source"]) for j in jobs] == [("label", "auto"), ("danfe", "auto")]  # DANFE logo depois

    # a DANFE simplificada vem da Focus em PDF, mesmo com a etiqueta em ZPL
    LabelPrintSettings.objects.update(file_format="zpl")
    url = f"/api/v1/admin/label-printing/jobs/{jobs[1]['id']}"
    claimed = operator.post(f"{url}/claim/", {}, format="json").json()
    ref = FiscalDocument.objects.get(pk=doc.pk).provider_ref
    assert claimed["format"] == "pdf" and base64.b64decode(claimed["data"]) == DANFE_PDF
    assert ("danfe_label", ref) in focus.calls and printer_me.files == []
    assert operator.post(f"{url}/done/", {}, format="json").json()["status"] == "printed"
    row = operator.get(f"{base}/").json()
    assert row["fiscal_documents"][0]["danfe_print"]["status"] == "printed"
    assert row["label"]["last_print"]["status"] == "pending"  # a etiqueta continua na fila
    again = operator.post(f"{url}/reprint/", {}, format="json").json()
    assert again["kind"] == "danfe" and again["status"] == "pending"

    # um segundo aviso da mesma nota não compra outra etiqueta
    with django_capture_on_commit_callbacks(execute=True):
        api.post("/api/v1/fiscal/focusnfe/webhook/", {"ref": FiscalDocument.objects.get(pk=doc.pk).provider_ref, "status": "autorizado"},
                 format="json", HTTP_AUTHORIZATION="segredo-focus")
    assert [c[0] for c in printer_me.calls].count("cart") == 1


def test_auto_buy_off_or_homologation_does_nothing(auth, api, tutor, staff, printer_me):
    from apps.logistics import printing

    operator, shipment, base = _paid_checked_shipment(auth, api, tutor, staff)
    printing.after_invoice_authorized(shipment.pk)  # desligado por padrão
    LabelPrintSettings.objects.update_or_create(pk=1, defaults={"auto_buy_on_invoice": True})
    printing.after_invoice_authorized(shipment.pk)  # sandbox sem nota: fiscal_mode é declaração, não compra
    assert not any(c[0] == "cart" for c in printer_me.calls)
    assert Shipment.objects.get(pk=shipment.pk).label_registered_at is None
