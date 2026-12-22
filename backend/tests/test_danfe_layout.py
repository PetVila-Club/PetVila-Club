"""DANFE simplificada própria em 10x15: campos exigidos, letra mínima de 6 pontos e volta para a da Focus."""

import io
from pathlib import Path

import pytest
from pypdf import PdfReader

from apps.fiscal import danfe_layout, focusnfe
from apps.fiscal import services as nfe
from apps.fiscal.models import FiscalDocument

from .test_nfe import DANFE_PDF, _store_shipment, focus  # noqa: F401 (fixture)

XML = (Path(__file__).parent / "fixtures" / "danfe_nt2026.xml").read_bytes()
KEY = "35261211222333000181550010000045211000045214"


def read(pdf):
    page = PdfReader(io.BytesIO(pdf)).pages
    assert len(page) == 1
    sizes = []
    text = page[0].extract_text(visitor_text=lambda t, cm, tm, font, size: t.strip() and sizes.append(size))
    assert min(sizes) >= 6  # NT 2020.004
    assert [round(float(v) / 72 * 25.4) for v in page[0].mediabox[2:]] == [100, 150]
    return text


def with_items(count, name="Petisco natural"):
    start, end = XML.index(b'<det nItem="1">'), XML.rindex(b"</det>") + 6
    det = f"<det><prod><xProd>{name}</xProd><qCom>2.0000</qCom><vProd>1234.50</vProd></prod></det>".encode()
    return XML[:start] + det * count + XML[end:]


def test_required_fields_and_products():
    text = read(danfe_layout.render(XML, access_key=KEY, reference="Envio EX-000012"))
    for expected in ("DANFE SIMPLIFICADO - ETIQUETA", "3526 1211 2223", "135260000000001 - 10/12/2026 10:01:00", "4521",
                     "1 - SAÍDA", "10/12/2026", "Distribuidora Teste de Pet LTDA", "CNPJ 11.222.333/0001-81",
                     "IE 123456789", "Campinas - SP", "PETVILA CLUB LTDA", "CNPJ 69.194.320/0001-26",
                     "BOLA MACICA BORRACHA NATURAL", "300,00", "Envio EX-000012"):
        assert expected in text, expected
    assert "SEM VALOR FISCAL" not in text


def test_many_items_are_counted_and_test_note_is_marked():
    text = read(danfe_layout.render(with_items(40), access_key=KEY))
    shown = text.count("Petisco natural")
    assert 5 < shown < 40 and f"+ {40 - shown} itens" in text and "1.234,50" in text
    assert "+ " not in read(danfe_layout.render(with_items(6), access_key=KEY))
    homolog = XML.replace(b"<tpAmb>1</tpAmb><finNFe>", b"<tpAmb>2</tpAmb><finNFe>")
    assert "SEM VALOR FISCAL" in read(danfe_layout.render(homolog, access_key=KEY))


def test_long_words_and_unusual_characters_do_not_break():
    assert "?" in read(danfe_layout.render(with_items(2, "\u4e2d" + "X" * 200), access_key=KEY))


@pytest.mark.parametrize("xml,key", [(XML, "1" * 44), (XML.replace(b"<nProt>135260000000001</nProt>", b""), KEY)])
def test_refuses_other_invoice_or_without_protocol(xml, key):
    with pytest.raises(danfe_layout.LayoutError):
        danfe_layout.render(xml, access_key=key)


def test_service_uses_own_layout_and_falls_back_to_focus(auth, api, tutor, staff, focus):  # noqa: F811
    shipment, _ = _store_shipment(auth, api, tutor, staff)
    FiscalDocument.objects.filter(shipment=shipment).update(
        status="authorized", provider_ref="pv1", provider_environment="homologacao", access_key=KEY,
        xml_url="https://api.focusnfe.com.br/arquivos/x/nfe.xml")
    doc = FiscalDocument.objects.get(shipment=shipment)
    focus.xml = XML
    assert f"Envio {shipment.number}" in read(nfe.danfe_label(doc))
    assert not any(c[0] == "danfe_label" for c in focus.calls)
    for broken in (None, b"<html>erro</html>"):
        focus.xml = broken
        assert nfe.danfe_label(doc) == DANFE_PDF


def test_token_only_goes_to_the_focus_domain(monkeypatch, settings):
    settings.FOCUS_NFE_BASE_URL = "https://api.focusnfe.com.br"
    seen = []

    class Response:
        status_code, content = 200, XML

    monkeypatch.setattr(focusnfe.requests, "get", lambda url, **kw: seen.append(kw["auth"]) or Response())
    client = focusnfe.Client("tok")
    client.download("https://api.focusnfe.com.br/arquivos/x.xml")
    client.download("https://api.focusnfe.com.br.outro.com/x.xml")
    assert seen == [("tok", ""), None]
