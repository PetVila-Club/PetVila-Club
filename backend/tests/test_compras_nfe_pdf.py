"""Importação da nota de compra pelo DANFE em PDF (13/12/2026).

Os PDFs de teste foram gerados a partir de um XML de exemplo (tests/fixtures/danfe_nt2026.xml) nos dois layouts
de DANFE em uso: MOC 7.0 e NT 2026.010. Nenhum dado real de fornecedor.
"""

from pathlib import Path

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from apps.core.exceptions import DomainError
from apps.purchasing import nfe_pdf, services
from apps.purchasing.models import PurchaseInvoice

from .test_compras_nfe import URL, ready  # noqa: F401 - fixture reaproveitada

FIX = Path(__file__).parent / "fixtures"
KEY = "35261211222333000181550010000045211000045214"


def _pdf(name: str) -> bytes:
    return (FIX / name).read_bytes()


@pytest.mark.parametrize("name", ["danfe_nt2026.pdf", "danfe_moc70.pdf"])
def test_reads_both_danfe_layouts(name):
    p = nfe_pdf.parse_pdf(_pdf(name))
    assert p.access_key == KEY and p.number == "4521" and p.series == "1" and p.model == "55"
    assert p.supplier["cnpj"] == "11222333000181" and p.supplier["legal_name"] == "Distribuidora Teste de Pet LTDA"
    assert p.recipient_document == "69194320000126" and p.protocol == "135260000000001"
    assert p.totals["products_cents"] == 97680 and p.totals["total_cents"] == 104314
    assert p.totals["freight_cents"] == 6000 and p.totals["discount_cents"] == 500 and p.totals["ipi_cents"] == 1134
    assert [(i.supplier_code, i.ncm, i.cfop, i.commercial_unit, i.total_cents) for i in p.items] == [
        ("PCN12", "05119999", "5102", "CX", 45000), ("BMB7", "95030099", "5102", "UN", 30000),
        ("SHN500", "33051000", "5102", "UN", 22680)]
    assert p.items[0].description == "PALITO COURO BOVINO NATURAL 12CM CX C/10 UNIDADES PREMIUM SELECIONADO"
    assert [i.ipi_cents for i in p.items] == [0, 0, 1134]
    assert [d["amount_cents"] for d in p.payment["duplicates"]] == [30000, 68494]
    assert p.warnings[0] == nfe_pdf.PDF_WARNING and len(p.warnings) == 1


def test_multi_page_with_wrapped_descriptions():
    p = nfe_pdf.parse_pdf(_pdf("danfe_nt2026_45itens.pdf"))
    assert len(p.items) == 45 and sum(i.total_cents for i in p.items) == p.totals["products_cents"]
    assert p.items[44].description.endswith("ESPECIAL 45") and p.items[44].supplier_code == "X045"


def test_pdf_import_goes_through_the_same_review_and_reconciles(ready, staff):  # noqa: F811
    inv = services.import_xml(_pdf("danfe_nt2026.pdf"), staff["financeiro"], filename="danfe.pdf")
    assert inv.source == "pdf" and inv.status == PurchaseInvoice.Status.IN_REVIEW and bytes(inv.pdf_content)[:4] == b"%PDF"
    assert inv.xml_content == "" and inv.items.count() == 3 and inv.costing["reconciles"] is True
    assert any("PDF" in w for w in inv.warnings)
    services.approve(inv, staff["financeiro"])
    assert sorted(p.amount_cents for p in inv.payables.all()) == [30000, 68494]


def test_xml_replaces_pdf_reading_before_approval_and_is_attached_after(ready, staff):  # noqa: F811
    xml = (FIX / "danfe_nt2026.xml").read_bytes()
    inv = services.import_xml(_pdf("danfe_moc70.pdf"), staff["financeiro"])
    again = services.import_xml(xml, staff["financeiro"])
    assert again.pk == inv.pk and again.source == "xml" and again.items.get(line=1).gtin == ""
    assert any("XML importado no lugar" in w for w in again.warnings)
    with pytest.raises(DomainError):  # o mesmo XML de novo é duplicidade
        services.import_xml(xml, staff["financeiro"])

    PurchaseInvoice.objects.all().delete()
    inv = services.import_xml(_pdf("danfe_nt2026.pdf"), staff["financeiro"])
    services.approve(inv, staff["financeiro"])
    kept = services.import_xml(xml, staff["financeiro"])
    kept.refresh_from_db()
    assert kept.pk == inv.pk and kept.source == "pdf" and kept.xml_content and kept.status == "approved"


def test_rejects_pdf_that_is_not_a_danfe(ready, staff):  # noqa: F811
    with pytest.raises(DomainError) as exc:
        services.import_xml(b"%PDF-1.4\n%garbage\n", staff["financeiro"])
    assert exc.value.code == "invalid_pdf"


def test_upload_and_download_pdf_by_api(ready, staff, auth):  # noqa: F811
    client = auth(staff["financeiro"])
    res = client.post(f"{URL}/invoices/", {"xml": SimpleUploadedFile("danfe.pdf", _pdf("danfe_nt2026.pdf"),
                                                                     content_type="application/pdf")},
                      format="multipart")
    assert res.status_code == 201, res.content
    pk = res.json()["results"][0]["invoice_id"]
    detail = client.get(f"{URL}/invoices/{pk}/").json()
    assert detail["source"] == "pdf" and detail["has_pdf"] and not detail["has_xml"]
    file = client.get(f"{URL}/invoices/{pk}/xml/")
    assert file.status_code == 200 and file["Content-Type"] == "application/pdf"
    assert client.get(f"{URL}/invoices/").json()["invoices"][0]["source"] == "pdf"


def test_itens_da_segunda_folha_sem_titulo_com_ean_lote_e_cfop_com_ponto():
    """Segunda folha só repete o cabeçalho das colunas; EAN e lotes vêm embaixo da descrição."""
    from apps.purchasing import nfe_pdf

    head = ("CÓDIGO       DESCRIÇÃO DOS PRODUTOS / SERVIÇOS            NCM/SH       CST     CFOP    UNID.    QUANT."
            "    VLR. UNIT.    VLR. TOTAL    BC ICMS    VLR. ICMS    VLR. IPI  %ICMS     %IPI")
    lines = [
        "DADOS DO PRODUTO/SERVIÇO", head,
        "AAA1         Brinquedo Teste Um                           95030099       020    5.101     UN      10,00"
        "         15,60        156,00     106,31        19,14     10,14     18,00    6,50",
        "            GTIN/EAN: 7891000315507",
        "DADOS ADICIONAIS", " Informações complementares", "\f",
        "                    EMITENTE TESTE                       DANFE", "FOLHA: 2 de 2", head,
        "BBB2         Brinquedo Teste Dois                         95030099       020    5.101     UN       5,00"
        "         42,00        210,00     143,11        25,76     13,65    18,00    6,50",
        "             #lotes: 131600 (22/07/2099)",
        "              GTIN/EAN: 7891000053508",
        "\f",
    ]
    groups = nfe_pdf._item_groups(lines)
    items = [nfe_pdf._parse_item(i + 1, line, conts, col) for i, (line, conts, col) in enumerate(groups)]
    assert [i.supplier_code for i in items] == ["AAA1", "BBB2"]
    assert [i.description for i in items] == ["Brinquedo Teste Um", "Brinquedo Teste Dois"]
    assert [i.cfop for i in items] == ["5101", "5101"]
    assert [i.commercial_unit for i in items] == ["UN", "UN"]
    assert [i.total_cents for i in items] == [15600, 21000]
    assert [i.ipi_cents for i in items] == [1014, 1365]
    assert items[0].gtin == "7891000315507" and items[1].gtin == "7891000053508"
    assert items[0].lots == []
    assert items[1].lots == [{"code": "131600", "quantity": "", "manufactured_on": "", "expires_on": "2099-07-22"}]


def test_pdf_em_conferencia_pode_ser_relido(ready, staff):  # noqa: F811
    """Nota lida do PDF e ainda não aprovada: reprocessar ou enviar o PDF de novo relê o arquivo, sem duplicar."""
    inv = services.import_xml(_pdf("danfe_nt2026.pdf"), staff["financeiro"])
    inv.items.filter(line=3).delete()
    again = services.reprocess(inv, staff["financeiro"])
    assert again.pk == inv.pk and again.items.count() == 3 and again.attempts == inv.attempts + 1
    upload = services.import_xml(_pdf("danfe_nt2026.pdf"), staff["financeiro"])
    assert upload.pk == inv.pk and upload.items.count() == 3
    assert PurchaseInvoice.objects.count() == 1
    services.approve(upload, staff["financeiro"])
    with pytest.raises(DomainError):  # aprovada: o mesmo PDF de novo é duplicidade
        services.import_xml(_pdf("danfe_nt2026.pdf"), staff["financeiro"])
