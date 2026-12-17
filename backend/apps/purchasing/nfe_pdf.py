"""Leitura do DANFE em PDF (pedido do Felipe, 13/12/2026).

O PDF é só a representação impressa da NF-e: não tem EAN, lote nem a tributação completa de cada item, e o layout
muda conforme o emissor (MOC 7.0 e NT 2026.010). A leitura aqui é pelo texto do PDF e tudo o que sai dela passa pela
mesma conferência do XML. Nada é inventado: o que não for lido com segurança fica em branco ou vira aviso.

Regras de segurança: arquivo até 10 MB e 30 páginas, PDF criptografado ou só com imagem é recusado.
"""

from __future__ import annotations

import io
import re
from datetime import datetime

from django.utils import timezone
from decimal import Decimal, InvalidOperation

from .nfe_xml import NFeXMLError, ParsedInvoice, ParsedItem, access_key_is_valid, clean_gtin, digits

MAX_PDF_BYTES = 10 * 1024 * 1024
MAX_PAGES = 30

PDF_WARNING = ("Importada do PDF (DANFE): o PDF nem sempre traz EAN, lotes e todos os impostos de cada item. Confira os "
               "itens com o documento. Se o fornecedor mandar o XML, importe-o depois: ele substitui a leitura do PDF.")

NUM = r"\d{1,3}(?:\.\d{3})*,\d{2,10}"
NUM_RE = re.compile(rf"^{NUM}$")
CNPJ_RE = re.compile(r"\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2}")
CPF_RE = re.compile(r"\d{3}\.\d{3}\.\d{3}-\d{2}")
DATE_RE = re.compile(r"(\d{2})/(\d{2})/(\d{4})")
KEY_RE = re.compile(r"(?:\d{4}[ .]?){10}\d{4}")
NCM_RE = re.compile(r"(?:\[NCM\s*(\d{8})\]|(?<![\d,./])(\d{8})(?![\d,./]))")
GTIN_LINE_RE = re.compile(r"(?:GTIN|EAN)(?:\s*/\s*(?:EAN|GTIN))?\s*:?\s*(\d{8,14})\b", re.I)
LOT_RE = re.compile(r"#?\s*lotes?\s*:?\s*([A-Za-z0-9./-]+)\s*(?:\((\d{2}/\d{2}/\d{4})\))?", re.I)
UNIT_SKIP = {"CSOSN", "CFOP", "CST", "NCM", "IPI", "ICMS", "ST", "BC", "IBS", "CBS", "IS", "SH", "UF"}


def _num(text: str) -> Decimal:
    return Decimal(text.replace(".", "").replace(",", "."))


def _cents(text: str) -> int:
    return int((_num(text) * 100).quantize(Decimal("1")))


def extract_text(data: bytes) -> list[str]:
    """Linhas do PDF com as colunas preservadas (modo layout do pypdf)."""
    if len(data) > MAX_PDF_BYTES:
        raise NFeXMLError("PDF maior que 10 MB.")
    if not data.startswith(b"%PDF"):
        raise NFeXMLError("O arquivo não é um PDF.")
    try:
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(data), strict=False)
        if reader.is_encrypted:
            raise NFeXMLError("PDF protegido por senha: envie o XML ou um PDF sem senha.")
        if len(reader.pages) > MAX_PAGES:
            raise NFeXMLError(f"PDF com mais de {MAX_PAGES} páginas.")
        lines: list[str] = []
        for page in reader.pages:
            text = page.extract_text(extraction_mode="layout") or ""
            lines.extend(line.rstrip() for line in text.splitlines())
            lines.append("\f")
    except NFeXMLError:
        raise
    except Exception as exc:  # noqa: BLE001 - PDF malformado de qualquer tipo
        raise NFeXMLError("Não consegui ler este PDF. Envie o XML da nota.") from exc
    if not any(re.search(r"[A-Za-z]{3}", line) for line in lines):
        raise NFeXMLError("Este PDF não tem texto (parece escaneado). Envie o XML ou o PDF gerado pelo emissor.")
    return lines


# ---------------------------------------------------------------- campos com rótulo em cima e valor embaixo


def _cells(line: str) -> list[tuple[int, int, str]]:
    """Células de uma linha: trechos separados por 2+ espaços, com coluna inicial e final."""
    return [(m.start(), m.end(), m.group(0).strip()) for m in re.finditer(r"\S+(?: \S+)*", line)]


def _labeled(lines: list[str], label: str, pattern: str = NUM) -> str:
    """Valor de um campo do DANFE: procura o rótulo e lê o valor na mesma coluna das linhas de baixo."""
    want = _norm(label)
    for i, line in enumerate(lines):
        cells = _cells(line)
        hit = next((c for c in cells if _norm(c[2]) == want), None) or \
            next((c for c in cells if _norm(c[2]).startswith(want)), None)
        if hit is None:
            continue
        labels = [c for c in cells if re.search(r"[A-Za-zÀ-ú]{3}", c[2])]
        for below in lines[i + 1:i + 4]:
            if below == "\f":
                break
            values = [c for c in _cells(below) if re.fullmatch(pattern, c[2])]
            if not values:
                if re.search(r"[A-Za-zÀ-ú]{4}", below):
                    break
                continue
            if len(values) == len(labels) and labels:
                return values[labels.index(hit)][2]
            # Valor alinhado à direita dentro da célula: a célula vai do rótulo até o próximo rótulo.
            k = labels.index(hit)
            right = labels[k + 1][0] if k + 1 < len(labels) else 10 ** 6
            inside = [c for c in values if hit[0] - 2 <= c[1] <= right + 2 or hit[0] <= c[0] < right]
            if inside:
                return inside[0][2]
            return ""
    return ""


def _norm(text: str) -> str:
    import unicodedata

    t = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().upper()
    return re.sub(r"\s+", " ", t).strip()


def _section(lines: list[str], start: str, stops: tuple[str, ...]) -> list[str]:
    out, inside = [], False
    for line in lines:
        n = _norm(line)
        if not inside and start in n:
            inside = True
            continue
        if inside:
            if any(s in n for s in stops) or line == "\f":
                break
            out.append(line)
    return out


# ---------------------------------------------------------------- itens


def _money_tokens(line: str) -> list[tuple[int, str]]:
    return [(m.start(), m.group(0)) for m in re.finditer(r"\S+", line) if NUM_RE.match(m.group(0))]


def _item_groups(lines: list[str]) -> list[tuple[str, list[str], int]]:
    """Itens da tabela de produtos de todas as páginas: (linha do item, linhas seguintes, coluna do IPI).

    Uma linha é item quando tem três números seguidos em que quantidade × unitário = total. O NCM e a quebra da
    descrição podem estar na linha de baixo (layout NT 2026.010).
    Da segunda folha em diante o DANFE costuma repetir só o cabeçalho das colunas (sem o título "DADOS DO
    PRODUTO"): esse cabeçalho também abre a tabela.
    """
    groups: list[tuple[str, list[str], int]] = []
    inside = False
    ipi_col = -1
    for line in lines:
        n = _norm(line)
        if "DADOS DO PRODUTO" in n or "DADOS DOS PRODUTOS" in n:
            inside = True
            continue
        if "DESCRICAO" in n and ("QUANT" in n or "QTD" in n) and ("UNIT" in n or "TOTAL" in n):
            inside = True
            hm = re.search(r"V\.\s?IPI|VLR\.?\s?IPI|VALOR\s+IPI", line.upper())
            ipi_col = hm.start() if hm else ipi_col
            continue
        if not inside:
            continue
        if line == "\f" or "DADOS ADICIONAIS" in n or "CALCULO DO ISSQN" in n:
            inside = False
            continue
        hm = re.search(r"V\.\s?IPI|VLR\.?\s?IPI|VALOR\s+IPI", line.upper())
        if hm:
            ipi_col = hm.start()
            continue
        if _triple(_money_tokens(line)) is not None:
            groups.append((line, [], ipi_col))
        elif groups and line.strip():
            groups[-1][1].append(line)
    return groups


def _triple(tokens: list[tuple[int, str]]) -> tuple[int, Decimal, Decimal, int] | None:
    """Quantidade, valor unitário e total: três números seguidos em que qtd × unitário = total."""
    for i in range(len(tokens) - 2):
        q, u, t = (_num(tokens[i + k][1]) for k in range(3))
        if q > 0 and t > 0 and abs(q * u - t) <= max(Decimal("0.02"), t * Decimal("0.0005")):
            return i, q, u, _cents(tokens[i + 2][1])
    return None


def _parse_item(n: int, line: str, conts: list[str], ipi_col: int) -> ParsedItem | None:
    money = _money_tokens(line)
    found = _triple(money)
    if found is None:
        return None
    idx, qty, unit_value, total = found
    block = "\n".join([line, *conts])
    m = NCM_RE.search(block)
    ncm = (m.group(1) or m.group(2)) if m else ""
    # Fim da descrição: NCM, rótulos CSOSN/CST/CFOP ou o primeiro número da linha do item.
    stops = [money[idx][0]]
    for pat in (r"\[NCM", r"(?<!\d)\d{8}(?!\d)", r"\bCSOSN\b", r"\bCST\b", r"\bCFOP\b"):
        mm = re.search(pat, line)
        if mm:
            stops.append(mm.start())
    desc_end = min(stops)
    head = line[:desc_end].strip()
    code, desc = "", head
    first = head.split(" ")[0] if head else ""
    if ":" in first:
        code, desc = head.split(":", 1)
    else:
        parts = re.split(r"\s{2,}", head, maxsplit=1)
        if len(parts) == 2 and " " not in parts[0] and len(parts[0]) <= 60:
            code, desc = parts
    desc_col = line.find(desc.strip()[:10]) if desc.strip() else 0
    # EAN e lotes que alguns emissores imprimem embaixo da descrição ("GTIN/EAN: 789...", "#lotes: 131700 (21/08/2099)").
    gtin_raw = ""
    lots: list[dict] = []
    for c in conts:
        g = GTIN_LINE_RE.search(c)
        if g and not gtin_raw:
            gtin_raw = g.group(1)
        if re.search(r"#\s*lotes?\b|\blotes?\s*:", c, re.I):
            for lm in LOT_RE.finditer(c):
                exp = ""
                if lm.group(2):
                    d, mth, y = lm.group(2).split("/")
                    exp = f"{y}-{mth}-{d}"
                lots.append({"code": lm.group(1)[:20], "quantity": "", "manufactured_on": "", "expires_on": exp})
    for c in conts:
        c = GTIN_LINE_RE.sub("", c)
        c = re.sub(r"#\s*lotes?\s*:.*$|\blotes?\s*:.*$", "", c, flags=re.I)
        left = re.sub(r"\[NCM\s*\d{8}\]", "", c[:desc_end]).rstrip()
        indent = len(left) - len(left.lstrip())
        if left.strip() and re.search(r"[A-Za-z]{2}", left) and not re.search(NUM, left) \
                and indent <= desc_col + 2 and not _norm(left).startswith(("CFOP", "CSOSN", "CST")):
            desc += " " + left.strip()
    tail_tokens = line[desc_end:].split() + [t for c in conts[:4] for t in c[desc_end:].split()]
    cfop_tok = next((t for t in tail_tokens if re.fullmatch(r"[1-7]\.?\d{3}", t)), "")
    cfop = cfop_tok.replace(".", "")
    unit = ""
    if cfop_tok:
        rest = tail_tokens[tail_tokens.index(cfop_tok) + 1:]
        unit = next((t for t in rest if re.fullmatch(r"[A-Za-z]{1,6}\.?", t) and t.upper().strip(".") not in UNIT_SKIP), "")
    ipi = 0
    nt = re.search(rf"IPI\s+{NUM}%?\s+IPI\s+{NUM}%\s+IPI\s+({NUM})", line)
    if nt:
        ipi = _cents(nt.group(1))
    elif ipi_col >= 0:
        near = [(pos, tok) for pos, tok in money[idx + 3:]
                if abs(pos - ipi_col) <= 8 or abs(pos + len(tok) - (ipi_col + 5)) <= 8]
        if near:
            pos, tok = min(near, key=lambda pt: min(abs(pt[0] - ipi_col), abs(pt[0] + len(pt[1]) - (ipi_col + 5))))
            ipi = _cents(tok)
    unit = unit.strip(".").upper()[:6]
    return ParsedItem(
        line=n, supplier_code=code.strip()[:60], description=re.sub(r"\s+", " ", desc).strip()[:240],
        gtin=clean_gtin(gtin_raw), gtin_raw=gtin_raw, gtin_tax=clean_gtin(gtin_raw), ncm=ncm, cest="", cfop=cfop,
        commercial_unit=unit, quantity=qty,
        unit_value=unit_value, tax_unit=unit, tax_quantity=None, total_cents=total, ipi_cents=ipi,
        taxes={"source": "pdf"}, lots=lots,
    )


def _spread(items: list[ParsedItem], field_name: str, header_cents: int) -> bool:
    """Reparte a diferença entre o total do cabeçalho e a soma dos itens pelo valor de cada item."""
    current = sum(getattr(i, field_name) for i in items)
    diff = header_cents - current
    if diff <= 0 or not items:  # valor por item maior que o cabeçalho: fica o dos itens (cabeçalho não lido)
        return False
    weights = [i.total_cents for i in items]
    base = sum(weights) or 1
    raw = [Decimal(diff) * w / base for w in weights]
    parts = [int(r) for r in raw]
    for k in sorted(range(len(raw)), key=lambda k: raw[k] - parts[k], reverse=True)[:diff - sum(parts)]:
        parts[k] += 1
    for item, p in zip(items, parts):
        setattr(item, field_name, getattr(item, field_name) + p)
    return True


# ---------------------------------------------------------------- nota


def parse_pdf(data: bytes) -> ParsedInvoice:
    lines = extract_text(data)
    text = "\n".join(lines)
    key = ""
    for m in KEY_RE.finditer(text):
        candidate = digits(m.group(0))
        if len(candidate) == 44 and access_key_is_valid(candidate):
            key = candidate
            break
    if not key:
        raise NFeXMLError("Não achei a chave de acesso (44 dígitos) neste PDF. Confira se é o DANFE de uma NF-e.")
    model = key[20:22]
    if model != "55":
        raise NFeXMLError(f"A chave é de um documento modelo {model}: só NF-e (modelo 55) entra aqui.")
    supplier_cnpj = key[6:20]

    # Fornecedor: canhoto ("RECEBEMOS DE ... OS PRODUTOS") ou o quadro do emitente, à esquerda de "DANFE".
    name = ""
    m = re.search(r"RECEBEMOS DE\s+(.+?)\s+OS PRODUTOS", text, flags=re.S | re.I)
    if m:
        name = re.sub(r"\s+", " ", m.group(1)).strip()
    if not name:
        for line in lines:
            if re.search(r"\bDANFE\b", line) and line.split("DANFE")[0].strip():
                name = re.sub(r"\s{2,}.*$", "", line.split("DANFE")[0].strip())
                break
    supplier = {"cnpj": supplier_cnpj, "cpf": "", "legal_name": name[:160], "trade_name": "",
                "state_registration": "", "crt": "", "street": "", "number": "", "complement": "", "district": "",
                "city": "", "state": "", "zip_code": "", "phone": ""}
    emit_ie = _labeled(lines, "INSCRIÇÃO ESTADUAL", r"\d[\d./-]{3,}")
    if emit_ie:
        supplier["state_registration"] = digits(emit_ie)

    dest = _section(lines, "DESTINATARIO / REMETENTE", ("FATURA", "CALCULO DO IMPOSTO", "TOTAL DOS PRODUTOS",
                                                        "TRANSPORTADOR", "DADOS DO PRODUTO"))
    dest_text = "\n".join(dest)
    doc = CNPJ_RE.search(dest_text) or CPF_RE.search(dest_text)
    recipient = digits(doc.group(0)) if doc else ""
    recipient_name = ""
    for line in dest:
        if doc and doc.group(0) in line:
            recipient_name = line.split(doc.group(0))[0].strip()
            break
    issued_at = None
    em = re.search(r"EMISS[ÃA]O:?\s*(\d{2}/\d{2}/\d{4})", text) or DATE_RE.search(dest_text)
    if em:
        d = DATE_RE.search(em.group(0))
        issued_at = timezone.make_aware(datetime(int(d.group(3)), int(d.group(2)), int(d.group(1)), 12, 0))

    protocol, authorized_at = "", None
    pm = re.search(r"(\d{15})\s*-?\s*(\d{2})/(\d{2})/(\d{4})(?:\s+(\d{2}):(\d{2}))?", text)
    if pm:
        protocol = pm.group(1)
        authorized_at = timezone.make_aware(datetime(int(pm.group(4)), int(pm.group(3)), int(pm.group(2)),
                                                     int(pm.group(5) or 12), int(pm.group(6) or 0)))
    nature = ""
    for i, line in enumerate(lines):
        if "NATUREZA DA OPERA" in _norm(line):
            below = next((x for x in lines[i + 1:i + 3] if x.strip()), "")
            nature = re.split(r"\s{3,}", below.strip())[0] if below else ""
            break

    def money(label: str) -> int:
        v = _labeled(lines, label)
        return _cents(v) if v else 0

    totals = {
        "products_cents": money("VALOR TOTAL DOS PRODUTOS"), "discount_cents": money("DESCONTO"),
        "freight_cents": money("VALOR DO FRETE"), "insurance_cents": money("VALOR DO SEGURO"),
        "other_cents": money("OUTRAS DESPESAS ACESSÓRIAS") or money("OUTRAS DESPESAS"),
        "ipi_cents": money("VALOR DO IPI") or money("VALOR TOTAL DO IPI"),
        "icms_st_cents": money("VALOR DO ICMS ST") or money("VALOR DO ICMS SUBSTITUIÇÃO") or money("V. ICMS SUBST."),
        "fcp_st_cents": money("VALOR DO FCP ST") or money("VALOR TOTAL DO FCP ST") or money("V. FCP ST"),
        "icms_cents": money("VALOR DO ICMS"), "pis_cents": money("VALOR DO PIS") or money("V. PIS"),
        "cofins_cents": money("VALOR DA COFINS") or money("V. COFINS"),
        "ii_cents": money("VALOR DO II") or money("V. IMP. IMPORTAÇÃO"),
        "ipi_devol_cents": 0, "total_cents": money("VALOR TOTAL DA NOTA"),
    }

    items: list[ParsedItem] = []
    skipped = 0
    for line, extra, col in _item_groups(lines):
        item = _parse_item(len(items) + 1, line, extra, col)
        if item is None:
            skipped += 1
            continue
        items.append(item)
    if not items:
        raise NFeXMLError("Não consegui ler os itens deste PDF. Envie o XML da nota (o fornecedor manda junto).")

    warnings = [PDF_WARNING]
    if skipped:
        warnings.append(f"{skipped} linha(s) da tabela de produtos não foram lidas: compare a quantidade de itens com o PDF.")
    items_sum = sum(i.total_cents for i in items)
    if not totals["products_cents"]:
        totals["products_cents"] = items_sum
        warnings.append("Valor total dos produtos não encontrado no PDF: usei a soma dos itens.")
    elif items_sum != totals["products_cents"]:
        warnings.append(f"A soma dos itens lidos ({items_sum / 100:.2f}) não bate com o valor dos produtos do PDF "
                        f"({totals['products_cents'] / 100:.2f}): falta item ou algum valor foi lido errado.")
    if not totals["total_cents"]:
        raise NFeXMLError("Não achei o valor total da nota neste PDF. Envie o XML.")
    for field_name in ("ipi_cents", "icms_st_cents"):
        totals[field_name] = max(totals[field_name], sum(getattr(i, field_name) for i in items))
    if _spread(items, "ipi_cents", totals["ipi_cents"]):
        warnings.append("O IPI do PDF não estava separado por item: a diferença foi repartida pelo valor de cada item.")
    if _spread(items, "icms_st_cents", totals["icms_st_cents"]):
        warnings.append("O ICMS ST do PDF foi repartido pelo valor de cada item (o PDF não traz o valor por item).")
    if "SEM VALOR FISCAL" in _norm(text) or "HOMOLOGACAO" in _norm(text):
        warnings.append("Nota emitida em homologação (sem valor fiscal).")
    if not name:
        warnings.append("Nome do fornecedor não encontrado no PDF: confira no cadastro do fornecedor.")

    duplicates = []
    fat = "\n".join(_section(lines, "FATURA", ("CALCULO DO IMPOSTO", "TOTAL DOS PRODUTOS", "TRANSPORTADOR",
                                               "DADOS DO PRODUTO", "TOTAL DO ICMS")))
    for dm in re.finditer(rf"(?<!\S)([0-9A-Za-z/-]{{1,15}})\s+(\d{{2}})/(\d{{2}})/(\d{{4}})\s+({NUM})", fat):
        try:
            duplicates.append({"number": dm.group(1), "due_date": f"{dm.group(4)}-{dm.group(3)}-{dm.group(2)}",
                               "amount_cents": _cents(dm.group(5))})
        except InvalidOperation:
            continue

    return ParsedInvoice(
        access_key=key, number=str(int(key[25:34])), series=str(int(key[22:25])), model=model, issued_at=issued_at,
        nature_of_operation=nature[:120], operation_type="1", environment="2" if "SEM VALOR FISCAL" in _norm(text) else "1",
        purpose="1", supplier=supplier, recipient_document=recipient, recipient_name=recipient_name[:160],
        totals=totals, payment={"duplicates": duplicates, "methods": [], "invoice_number": ""}, items=items,
        protocol=protocol, authorized_at=authorized_at, status_code="100" if protocol else "", additional_info="",
        warnings=warnings,
    )
