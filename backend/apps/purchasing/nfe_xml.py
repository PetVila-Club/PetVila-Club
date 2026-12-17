"""Leitura segura do XML da NF-e de compra (modelo 55, leiaute 4.00).

Segurança: o XML vem de fora. A leitura usa defusedxml, que recusa DTD, entidades (XXE, "billion laughs") e
referências externas; o arquivo tem limite de tamanho e precisa ser uma NF-e (com ou sem o envelope nfeProc).
Valores monetários viram centavos inteiros com arredondamento comercial; quantidades e valores unitários ficam em
Decimal, sem float em nenhum ponto.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from defusedxml import ElementTree as SafeET
from defusedxml.common import DefusedXmlException

NS = "http://www.portalfiscal.inf.br/nfe"
MAX_XML_BYTES = 3 * 1024 * 1024
SEM_GTIN = {"", "SEM GTIN", "SEMGTIN"}


class NFeXMLError(ValueError):
    """XML recusado. A mensagem é para a pessoa que importou."""


def _q(tag: str) -> str:
    return "/".join(f"{{{NS}}}{t}" for t in tag.split("/"))


def _text(node, path: str) -> str:
    if node is None:
        return ""
    found = node.find(_q(path))
    return (found.text or "").strip() if found is not None and found.text else ""


def to_decimal(value: str) -> Decimal:
    if value in (None, ""):
        return Decimal(0)
    try:
        return Decimal(value)
    except (InvalidOperation, TypeError) as exc:
        raise NFeXMLError(f"Valor numérico inválido no XML: {value!r}.") from exc


def to_cents(value: str | Decimal) -> int:
    d = value if isinstance(value, Decimal) else to_decimal(value)
    return int((d * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def digits(value: str) -> str:
    return "".join(ch for ch in (value or "") if ch.isdigit())


def access_key_is_valid(key: str) -> bool:
    """Dígito verificador da chave (módulo 11, pesos 2 a 9 da direita para a esquerda)."""
    if len(key) != 44 or not key.isdigit():
        return False
    total, weight = 0, 2
    for ch in reversed(key[:43]):
        total += int(ch) * weight
        weight = 2 if weight == 9 else weight + 1
    dv = 11 - (total % 11)
    return int(key[43]) == (0 if dv >= 10 else dv)


def gtin_is_valid(code: str) -> bool:
    """EAN-8/12/13/14 com dígito verificador. "SEM GTIN" e vazio não são GTIN."""
    code = (code or "").strip().upper()
    if code in SEM_GTIN or not code.isdigit() or len(code) not in (8, 12, 13, 14):
        return False
    body, check = code[:-1], int(code[-1])
    total = sum(int(d) * (3 if i % 2 == 0 else 1) for i, d in enumerate(reversed(body)))
    return (10 - total % 10) % 10 == check


def clean_gtin(code: str) -> str:
    code = (code or "").strip().upper()
    return code if gtin_is_valid(code) else ""


def _parse_dt(value: str) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


@dataclass
class ParsedItem:
    line: int
    supplier_code: str
    description: str
    gtin: str
    gtin_raw: str
    gtin_tax: str
    ncm: str
    cest: str
    cfop: str
    commercial_unit: str
    quantity: Decimal
    unit_value: Decimal
    tax_unit: str
    tax_quantity: Decimal | None
    total_cents: int
    discount_cents: int = 0
    freight_cents: int = 0
    insurance_cents: int = 0
    other_cents: int = 0
    origin: int | None = None
    ipi_cents: int = 0
    icms_st_cents: int = 0
    fcp_st_cents: int = 0
    icms_cents: int = 0
    pis_cents: int = 0
    cofins_cents: int = 0
    ii_cents: int = 0
    ipi_devol_cents: int = 0
    icms_deson_cents: int = 0
    taxes: dict = field(default_factory=dict)
    lots: list = field(default_factory=list)
    additional_info: str = ""
    in_total: bool = True


@dataclass
class ParsedInvoice:
    access_key: str
    number: str
    series: str
    model: str
    issued_at: datetime | None
    nature_of_operation: str
    operation_type: str  # tpNF: 0 entrada, 1 saída (do ponto de vista do emitente)
    environment: str
    purpose: str  # finNFe: 1 normal, 2 complementar, 3 ajuste, 4 devolução
    supplier: dict
    recipient_document: str
    recipient_name: str
    totals: dict
    payment: dict
    items: list[ParsedItem]
    protocol: str = ""
    authorized_at: datetime | None = None
    status_code: str = ""
    additional_info: str = ""
    warnings: list[str] = field(default_factory=list)


def _tax_block(imposto) -> tuple[dict, dict]:
    """Extrai a tributação do item. Devolve (valores em centavos, detalhes brutos para conferência)."""
    out = {"ipi_cents": 0, "icms_st_cents": 0, "fcp_st_cents": 0, "icms_cents": 0, "pis_cents": 0, "cofins_cents": 0,
           "ii_cents": 0, "icms_deson_cents": 0, "origin": None}
    raw: dict = {}
    if imposto is None:
        return out, raw
    icms = imposto.find(_q("ICMS"))
    if icms is not None and len(icms):
        group = icms[0]
        raw["icms_group"] = group.tag.split("}")[-1]
        for key in ("CST", "CSOSN", "orig", "pICMS", "pICMSST", "modBC", "pCredSN"):
            v = _text(group, key)
            if v:
                raw[key] = v
        orig = _text(group, "orig")
        out["origin"] = int(orig) if orig.isdigit() else None
        out["icms_cents"] = to_cents(_text(group, "vICMS"))
        out["icms_st_cents"] = to_cents(_text(group, "vICMSST"))
        out["fcp_st_cents"] = to_cents(_text(group, "vFCPST"))
        deson = to_cents(_text(group, "vICMSDeson"))
        if deson:
            # Desoneração: abate do total da nota, salvo quando indDeduzDeson = 0 (NT 2023.004).
            raw["vICMSDeson_cents"] = deson
            raw["indDeduzDeson"] = _text(group, "indDeduzDeson")
            if raw["indDeduzDeson"] != "0":
                out["icms_deson_cents"] = deson
        cred = _text(group, "vCredICMSSN")
        if cred:
            raw["vCredICMSSN_cents"] = to_cents(cred)
    ipi = imposto.find(_q("IPI"))
    if ipi is not None:
        trib = ipi.find(_q("IPITrib"))
        if trib is not None:
            out["ipi_cents"] = to_cents(_text(trib, "vIPI"))
            raw["IPI_CST"] = _text(trib, "CST")
        else:
            nt = ipi.find(_q("IPINT"))
            raw["IPI_CST"] = _text(nt, "CST") if nt is not None else ""
    for name, key in (("PIS", "pis_cents"), ("COFINS", "cofins_cents")):
        block = imposto.find(_q(name))
        if block is not None and len(block):
            group = block[0]
            out[key] = to_cents(_text(group, f"v{name}"))
            raw[f"{name}_CST"] = _text(group, "CST")
    ii = imposto.find(_q("II"))
    if ii is not None:
        out["ii_cents"] = to_cents(_text(ii, "vII"))
    return out, raw


def parse(data: bytes) -> ParsedInvoice:
    if not data:
        raise NFeXMLError("O arquivo está vazio.")
    if len(data) > MAX_XML_BYTES:
        raise NFeXMLError("Arquivo grande demais para uma NF-e (limite de 3 MB).")
    try:
        root = SafeET.fromstring(data, forbid_dtd=True, forbid_entities=True, forbid_external=True)
    except DefusedXmlException as exc:
        raise NFeXMLError("XML recusado por segurança: DTD, entidades ou referências externas não são aceitos.") from exc
    except SafeET.ParseError as exc:
        raise NFeXMLError("O arquivo não é um XML válido.") from exc

    tag = root.tag.split("}")[-1]
    if tag == "nfeProc":
        nfe = root.find(_q("NFe"))
        prot = root.find(_q("protNFe/infProt"))
    elif tag == "NFe":
        nfe, prot = root, None
    else:
        raise NFeXMLError("O XML não é de uma NF-e (esperado nfeProc ou NFe do portal fiscal).")
    if nfe is None:
        raise NFeXMLError("O XML não traz a NF-e.")
    inf = nfe.find(_q("infNFe"))
    if inf is None:
        raise NFeXMLError("O XML não traz o grupo infNFe.")

    key = digits(inf.get("Id", ""))
    if not access_key_is_valid(key):
        raise NFeXMLError("Chave de acesso ausente ou com dígito verificador inválido.")
    version = inf.get("versao", "")
    ide = inf.find(_q("ide"))
    model = _text(ide, "mod")
    if model != "55":
        raise NFeXMLError(f"Só NF-e modelo 55 é aceita (este documento é modelo {model or 'desconhecido'}).")

    emit = inf.find(_q("emit"))
    if emit is None:
        raise NFeXMLError("O XML não traz o emitente (fornecedor).")
    addr = emit.find(_q("enderEmit"))
    supplier = {
        "cnpj": digits(_text(emit, "CNPJ")), "cpf": digits(_text(emit, "CPF")),
        "legal_name": _text(emit, "xNome"), "trade_name": _text(emit, "xFant"),
        "state_registration": _text(emit, "IE"), "crt": _text(emit, "CRT"),
        "street": _text(addr, "xLgr"), "number": _text(addr, "nro"), "complement": _text(addr, "xCpl"),
        "district": _text(addr, "xBairro"), "city": _text(addr, "xMun"), "state": _text(addr, "UF"),
        "zip_code": digits(_text(addr, "CEP")), "phone": digits(_text(addr, "fone")),
    }
    if not supplier["legal_name"] or not (supplier["cnpj"] or supplier["cpf"]):
        raise NFeXMLError("Emitente sem nome ou sem CNPJ/CPF.")
    if supplier["cnpj"] and supplier["cnpj"] != key[6:20]:
        raise NFeXMLError("O CNPJ do emitente não confere com a chave de acesso.")

    dest = inf.find(_q("dest"))
    recipient = digits(_text(dest, "CNPJ") or _text(dest, "CPF"))

    tot = inf.find(_q("total/ICMSTot"))
    if tot is None:
        raise NFeXMLError("O XML não traz os totais da nota (ICMSTot).")
    totals = {
        "products_cents": to_cents(_text(tot, "vProd")), "discount_cents": to_cents(_text(tot, "vDesc")),
        "freight_cents": to_cents(_text(tot, "vFrete")), "insurance_cents": to_cents(_text(tot, "vSeg")),
        "other_cents": to_cents(_text(tot, "vOutro")), "ipi_cents": to_cents(_text(tot, "vIPI")),
        "icms_st_cents": to_cents(_text(tot, "vST")), "fcp_st_cents": to_cents(_text(tot, "vFCPST")),
        "icms_cents": to_cents(_text(tot, "vICMS")), "pis_cents": to_cents(_text(tot, "vPIS")),
        "cofins_cents": to_cents(_text(tot, "vCOFINS")), "ii_cents": to_cents(_text(tot, "vII")),
        "ipi_devol_cents": to_cents(_text(tot, "vIPIDevol")), "icms_deson_cents": to_cents(_text(tot, "vICMSDeson")),
        "total_cents": to_cents(_text(tot, "vNF")),
    }

    items: list[ParsedItem] = []
    for det in inf.findall(_q("det")):
        prod = det.find(_q("prod"))
        if prod is None:
            raise NFeXMLError("Item sem o grupo prod.")
        n = det.get("nItem", "")
        if not n.isdigit():
            raise NFeXMLError("Item sem número (nItem).")
        taxes, raw = _tax_block(det.find(_q("imposto")))
        devol = det.find(_q("impostoDevol/IPI"))
        taxes["ipi_devol_cents"] = to_cents(_text(devol, "vIPIDevol")) if devol is not None else 0
        lots = []
        for rastro in prod.findall(_q("rastro")):
            lots.append({"code": _text(rastro, "nLote"), "quantity": _text(rastro, "qLote"),
                         "manufactured_on": _text(rastro, "dFab"), "expires_on": _text(rastro, "dVal")})
        gtin_raw = _text(prod, "cEAN")
        qty = to_decimal(_text(prod, "qCom"))
        if qty <= 0:
            raise NFeXMLError(f"Item {n}: quantidade inválida.")
        qtrib = _text(prod, "qTrib")
        items.append(ParsedItem(
            line=int(n), supplier_code=_text(prod, "cProd")[:60], description=_text(prod, "xProd")[:255],
            gtin=clean_gtin(gtin_raw), gtin_raw=gtin_raw, gtin_tax=clean_gtin(_text(prod, "cEANTrib")),
            ncm=digits(_text(prod, "NCM"))[:8], cest=digits(_text(prod, "CEST"))[:7], cfop=_text(prod, "CFOP")[:4],
            commercial_unit=_text(prod, "uCom")[:6], quantity=qty, unit_value=to_decimal(_text(prod, "vUnCom")),
            tax_unit=_text(prod, "uTrib")[:6], tax_quantity=to_decimal(qtrib) if qtrib else None,
            total_cents=to_cents(_text(prod, "vProd")), discount_cents=to_cents(_text(prod, "vDesc")),
            freight_cents=to_cents(_text(prod, "vFrete")), insurance_cents=to_cents(_text(prod, "vSeg")),
            other_cents=to_cents(_text(prod, "vOutro")), origin=taxes.pop("origin"), taxes=raw, lots=lots,
            additional_info=_text(det, "infAdProd")[:500], in_total=_text(prod, "indTot") != "0", **taxes,
        ))
    if not items:
        raise NFeXMLError("A nota não tem itens.")
    if any("vICMSDeson_cents" in i.taxes for i in items):
        # O total do cabeçalho soma todo desonerado; só conta o que a nota de fato abateu do valor.
        totals["icms_deson_cents"] = sum(i.icms_deson_cents for i in items)

    cobr = inf.find(_q("cobr"))
    duplicates = []
    if cobr is not None:
        for dup in cobr.findall(_q("dup")):
            duplicates.append({"number": _text(dup, "nDup"), "due_date": _text(dup, "dVenc"),
                               "amount_cents": to_cents(_text(dup, "vDup"))})
    methods = []
    pag = inf.find(_q("pag"))
    if pag is not None:
        for det in pag.findall(_q("detPag")):
            methods.append({"indicator": _text(det, "indPag"), "method": _text(det, "tPag"),
                            "amount_cents": to_cents(_text(det, "vPag"))})
    invoice_number = _text(cobr.find(_q("fat")), "nFat") if cobr is not None and cobr.find(_q("fat")) is not None else ""

    warnings = []
    if version and not version.startswith("4."):
        warnings.append(f"Leiaute {version}: a leitura foi feita para o leiaute 4.00.")
    items_sum = sum(i.total_cents for i in items if i.in_total)
    if items_sum != totals["products_cents"]:
        warnings.append("A soma dos itens não bate com o valor dos produtos da nota.")
    status_code = _text(prot, "cStat") if prot is not None else ""
    if prot is None:
        warnings.append("XML sem protocolo de autorização (nfeProc): confira se a nota foi autorizada.")
    elif status_code not in ("100", "150"):
        warnings.append(f"Protocolo com situação {status_code}: a nota pode não estar autorizada.")
    tp_amb = _text(ide, "tpAmb")
    if tp_amb == "2":
        warnings.append("Nota emitida em homologação (sem valor fiscal).")
    fin = _text(ide, "finNFe")
    if fin and fin != "1":
        warnings.append("Finalidade da nota não é normal (complementar, ajuste ou devolução).")

    return ParsedInvoice(
        access_key=key, number=_text(ide, "nNF"), series=_text(ide, "serie"), model=model,
        issued_at=_parse_dt(_text(ide, "dhEmi") or _text(ide, "dEmi")), nature_of_operation=_text(ide, "natOp")[:120],
        operation_type=_text(ide, "tpNF"), environment=tp_amb, purpose=fin, supplier=supplier,
        recipient_document=recipient, recipient_name=_text(dest, "xNome"), totals=totals,
        payment={"duplicates": duplicates, "methods": methods, "invoice_number": invoice_number}, items=items,
        protocol=_text(prot, "nProt") if prot is not None else "",
        authorized_at=_parse_dt(_text(prot, "dhRecbto")) if prot is not None else None, status_code=status_code,
        additional_info=_text(inf, "infAdic/infCpl")[:4000], warnings=warnings,
    )


def dec(value) -> str:
    """Decimal sem notação científica e sem zeros à direita (10, 2.5), para telas e mensagens."""
    if value is None:
        return ""
    text = format(Decimal(value).normalize(), "f")
    return text
