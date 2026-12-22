"""DANFE Simplificado - Etiqueta da PetVila, desenhado em 100 x 150 mm a partir do XML autorizado (Felipe, 22/12/2026).

O PDF pronto da Focus é feito para folha A4: encolhido na etiqueta, a letra fica abaixo dos 6 pontos que a NT 2020.004
pede. Este layout traz os campos exigidos (chave, código de barras, protocolo, emitente, dados gerais e destinatário)
em letra maior e, abaixo, os produtos. Os produtos não são obrigatórios neste modelo: se não couberem todos com letra
legível, a etiqueta diz quantos faltam e a lista completa fica na DANFE normal e no XML.
"""

from __future__ import annotations

import io
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

from defusedxml import ElementTree as SafeET
from reportlab.graphics.barcode.code128 import Code128
from reportlab.lib.units import mm
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen.canvas import Canvas

WIDTH, HEIGHT = 100 * mm, 150 * mm
MARGIN = 3 * mm
PAD = 1.5 * mm
LEFT, RIGHT = MARGIN + PAD, WIDTH - MARGIN - PAD
INNER = RIGHT - LEFT
FONT, BOLD = "Helvetica", "Helvetica-Bold"
MIN_FONT = 6.0
ITEM_FONTS = (9.0, 8.0, 7.0, MIN_FONT)
BAR_MODULE = 0.31 * mm  # código com 86 mm: legível mesmo em térmica de 203 dpi, com área livre dos dois lados
BAR_HEIGHT = 14 * mm
LOGO = Path(__file__).parent / "assets" / "logo-petvila-preto.png"
NS = "{http://www.portalfiscal.inf.br/nfe}"


class LayoutError(ValueError):
    """O XML não serve para desenhar a etiqueta."""


@dataclass
class Party:
    name: str
    document: str
    ie: str
    address: str
    city: str


@dataclass
class Invoice:
    key: str
    protocol: str
    authorized_at: str
    number: str
    series: str
    kind: str
    issued_on: str
    total: str
    is_test: bool
    issuer: Party
    recipient: Party
    items: list[tuple[str, str, str]]  # quantidade, descrição, valor


# ---------------------------------------------------------------- leitura do XML


def _get(node, path: str) -> str:
    found = node.find("/".join(NS + tag for tag in path.split("/"))) if node is not None else None
    # Helvetica padrão só tem os caracteres do Windows-1252; o que estiver fora vira "?" em vez de quebrar
    return " ".join((found.text or "").split()).encode("cp1252", "replace").decode("cp1252") if found is not None else ""


def _number(value: str, places: int = 2) -> str:
    try:
        text = f"{Decimal(value):,.{places}f}"
    except InvalidOperation as exc:
        raise LayoutError(f"número inválido no XML: {value!r}") from exc
    return text.replace(",", "_").replace(".", ",").replace("_", ".")


def _quantity(value: str) -> str:
    text = _number(value, 3)
    return text.rstrip("0").rstrip(",")


def _date(value: str, fmt: str) -> str:
    try:
        return datetime.fromisoformat(value).strftime(fmt)
    except ValueError as exc:
        raise LayoutError(f"data inválida no XML: {value!r}") from exc


def _document(node) -> str:
    cnpj, cpf = _get(node, "CNPJ"), _get(node, "CPF")
    if len(cnpj) == 14:
        return f"CNPJ {cnpj[:2]}.{cnpj[2:5]}.{cnpj[5:8]}/{cnpj[8:12]}-{cnpj[12:]}"
    if len(cpf) == 11:
        return f"CPF {cpf[:3]}.{cpf[3:6]}.{cpf[6:9]}-{cpf[9:]}"
    return cnpj or cpf or _get(node, "idEstrangeiro")


def _party(node, address_tag: str) -> Party:
    def field(tag: str) -> str:
        return _get(node, f"{address_tag}/{tag}")

    cep = field("CEP")
    street = ", ".join(x for x in (field("xLgr"), field("nro"), field("xCpl"), field("xBairro")) if x)
    city = " - ".join(x for x in (field("xMun"), field("UF")) if x)
    return Party(name=_get(node, "xNome"), document=_document(node), ie=_get(node, "IE"), address=street,
                 city=" · ".join(x for x in (city, f"CEP {cep[:5]}-{cep[5:]}" if len(cep) == 8 else "") if x))


def parse(xml: bytes) -> Invoice:
    root = SafeET.fromstring(xml)
    info = root.find(f".//{NS}infNFe")
    proof = root.find(f".//{NS}protNFe/{NS}infProt")
    if info is None or proof is None or not _get(proof, "nProt"):
        raise LayoutError("o XML não tem a nota e o protocolo de autorização")
    key = (info.get("Id") or "").removeprefix("NFe")
    if len(key) != 44 or not key.isdigit():
        raise LayoutError("chave de acesso inválida no XML")
    items = [(_quantity(_get(det, "prod/qCom")), _get(det, "prod/xProd"), _number(_get(det, "prod/vProd")))
             for det in info.findall(f"{NS}det")]
    return Invoice(
        key=key, protocol=_get(proof, "nProt"), authorized_at=_date(_get(proof, "dhRecbto"), "%d/%m/%Y %H:%M:%S"),
        number=_get(info, "ide/nNF"), series=_get(info, "ide/serie"),
        kind="0 - ENTRADA" if _get(info, "ide/tpNF") == "0" else "1 - SAÍDA",
        issued_on=_date(_get(info, "ide/dhEmi"), "%d/%m/%Y"), total=_number(_get(info, "total/ICMSTot/vNF")),
        is_test=_get(info, "ide/tpAmb") != "1", issuer=_party(info.find(f"{NS}emit"), "enderEmit"),
        recipient=_party(info.find(f"{NS}dest"), "enderDest"), items=items)


# ---------------------------------------------------------------- desenho


def wrap(text: str, font: str, size: float, width: float) -> list[str]:
    lines, current = [], ""
    for word in text.split():
        while stringWidth(word, font, size) > width:  # palavra maior que a linha: corta
            cut = next(n for n in range(len(word), 0, -1) if n == 1 or stringWidth(word[:n], font, size) <= width)
            if current:
                lines.append(current)
                current = ""
            lines.append(word[:cut])
            word = word[cut:]
            if not word:
                break
        attempt = f"{current} {word}".strip()
        if stringWidth(attempt, font, size) <= width:
            current = attempt
        else:
            lines.append(current)
            current = word
    return [*lines, current] if current else lines


class _Label:
    def __init__(self, canvas: Canvas):
        self.c = canvas
        self.y = HEIGHT - MARGIN

    def rule(self, gap: float = 1.2 * mm) -> None:
        self.y -= gap
        self.c.setLineWidth(1)
        self.c.line(MARGIN, self.y, WIDTH - MARGIN, self.y)

    def text(self, text: str, size: float, font: str = FONT, align: str = "left", max_lines: int = 1) -> None:
        """Escreve quebrando linhas; se passar do limite, diminui a letra até 6 pontos e só então corta."""
        lines = wrap(text, font, size, INNER)
        while len(lines) > max_lines and size > MIN_FONT:
            size = max(size - 0.5, MIN_FONT)
            lines = wrap(text, font, size, INNER)
        for line in lines[:max_lines]:
            self.y -= size * 1.18
            self.c.setFont(font, size)
            if align == "center":
                self.c.drawCentredString(WIDTH / 2, self.y, line)
            else:
                self.c.drawString(LEFT, self.y, line)

    def fields(self, *fields: tuple[float, str, str]) -> None:
        """Uma linha de campos (posição de 0 a 1, título, valor): título pequeno em cima, valor grande embaixo."""
        top = self.y
        for position, title, value in fields:
            x = LEFT + INNER * position
            self.c.setFont(BOLD, 6.5)
            self.c.drawString(x, top - 8, title)
            self.c.setFont(BOLD, 11)
            self.c.drawString(x, top - 19, value)
        self.y = top - 20

    def party(self, title: str, party: Party) -> None:
        self.text(title, 7, BOLD)
        self.text(party.name, 11, BOLD, max_lines=2)
        self.text(party.document + (f" · IE {party.ie}" if party.ie else ""), 9.5)
        self.text(party.address, 9, max_lines=2)
        self.text(party.city, 9)

    def items(self, items: list[tuple[str, str, str]], bottom: float) -> None:
        self.c.setFont(BOLD, 6.5)
        self.y -= 8
        self.c.drawString(LEFT, self.y, "QTD")
        self.c.drawString(LEFT + 11 * mm, self.y, "PRODUTO")
        self.c.drawRightString(RIGHT, self.y, "VALOR (R$)")
        self.y -= 2
        room = self.y - bottom
        text_width = INNER - 11 * mm - 17 * mm
        rows: list[list[str]] = []
        for size in ITEM_FONTS:
            max_lines = 2 if size > MIN_FONT else 1
            rows = [wrap(name, FONT, size, text_width)[:max_lines] for _, name, _ in items]
            if sum(len(r) * size * 1.12 + 2 for r in rows) <= room:
                break
        shown, used, notice = [], 0.0, MIN_FONT * 1.3 + 2
        for index, row in enumerate(rows):
            height = len(row) * size * 1.12 + 2
            reserve = 0 if index == len(rows) - 1 else notice
            if used + height + reserve > room:
                break
            used += height
            shown.append(row)
        for (quantity, _, value), row in zip(items, shown):
            self.c.setFont(FONT, size)
            for n, line in enumerate(row):
                self.y -= size * 1.12
                if n == 0:
                    self.c.drawString(LEFT, self.y, quantity)
                    self.c.drawRightString(RIGHT, self.y, value)
                self.c.drawString(LEFT + 11 * mm, self.y, line)
            self.y -= 2
        if missing := len(items) - len(shown):
            self.text(f"+ {missing} {'item' if missing == 1 else 'itens'}: lista completa na DANFE e no XML", 7, BOLD)


def draw(invoice: Invoice, reference: str = "") -> bytes:
    out = io.BytesIO()
    canvas = Canvas(out, pagesize=(WIDTH, HEIGHT), invariant=1)
    canvas.setTitle(f"DANFE Simplificado NF-e {invoice.number}")
    canvas.setLineWidth(1)
    canvas.rect(MARGIN, MARGIN, WIDTH - 2 * MARGIN, HEIGHT - 2 * MARGIN)
    label = _Label(canvas)

    label.y -= 1 * mm
    label.text("DANFE SIMPLIFICADO - ETIQUETA", 13, BOLD, "center")
    if invoice.is_test:
        label.text("NOTA DE TESTE - SEM VALOR FISCAL", 11, BOLD, "center")
    label.y -= 2 * mm + BAR_HEIGHT
    bars = Code128(invoice.key, barWidth=BAR_MODULE, barHeight=BAR_HEIGHT, quiet=0)
    bars.drawOn(canvas, (WIDTH - bars.width) / 2, label.y)
    label.y -= 0.5 * mm
    label.text("CHAVE DE ACESSO", 6.5, BOLD, "center")
    label.text(" ".join(invoice.key[i:i + 4] for i in range(0, 44, 4)), 9.5, BOLD, "center")
    label.text("PROTOCOLO DE AUTORIZAÇÃO", 6.5, BOLD, "center")
    label.text(f"{invoice.protocol} - {invoice.authorized_at}", 9.5, FONT, "center")
    label.rule()
    label.fields((0, "NÚMERO", invoice.number), (0.2, "SÉRIE", invoice.series), (0.32, "TIPO", invoice.kind),
                 (0.57, "EMISSÃO", invoice.issued_on), (0.8, "TOTAL (R$)", invoice.total))
    label.rule()
    label.party("EMITENTE", invoice.issuer)
    label.rule()
    label.party("DESTINATÁRIO", invoice.recipient)
    label.rule()

    footer = MARGIN + 7 * mm
    label.items(invoice.items, footer + 1 * mm)
    canvas.line(MARGIN, footer, WIDTH - MARGIN, footer)
    canvas.drawImage(str(LOGO), LEFT, MARGIN + 1.2 * mm, height=4.6 * mm, width=25 * mm, preserveAspectRatio=True,
                     anchor="w")
    if reference:
        canvas.setFont(BOLD, 10)
        canvas.drawRightString(RIGHT, MARGIN + 2.3 * mm, reference)
    canvas.save()
    return out.getvalue()


def render(xml: bytes, *, access_key: str, reference: str = "") -> bytes:
    """PDF 10x15 da nota. Recusa XML de outra nota."""
    invoice = parse(xml)
    if invoice.key != access_key:
        raise LayoutError("o XML é de outra nota")
    return draw(invoice, reference)
