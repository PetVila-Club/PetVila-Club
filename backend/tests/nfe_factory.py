"""Gera XMLs de NF-e de compra para os testes (estrutura do leiaute 4.00, sem dados reais de fornecedor)."""

from decimal import Decimal

PETVILA = "69194320000126"
SUPPLIER = "11222333000181"


def access_key(cnpj: str, number: int, series: int = 1) -> str:
    body = f"35{2612}{cnpj}55{series:03d}{number:09d}1{number:08d}"
    total, weight = 0, 2
    for ch in reversed(body):
        total += int(ch) * weight
        weight = 2 if weight == 9 else weight + 1
    dv = 11 - (total % 11)
    return body + str(0 if dv >= 10 else dv)


def money(v) -> str:
    return f"{Decimal(v):.2f}"


def item_xml(n, it):
    qty = Decimal(str(it.get("qty", 1)))
    unit = Decimal(str(it.get("unit", "10.00")))
    total = (qty * unit).quantize(Decimal("0.01"))
    extra = ""
    for tag, key in (("vFrete", "freight"), ("vSeg", "insurance"), ("vDesc", "discount"), ("vOutro", "other")):
        if it.get(key):
            extra += f"<{tag}>{money(it[key])}</{tag}>"
    cest = f"<CEST>{it['cest']}</CEST>" if it.get("cest") else ""
    rastro = "".join(f"<rastro><nLote>{lot}</nLote><qLote>{qty}</qLote><dFab>2026-11-01</dFab><dVal>{val}</dVal></rastro>"
                     for lot, val in it.get("lots", []))
    ipi = (f"<IPI><cEnq>999</cEnq><IPITrib><CST>50</CST><vBC>{money(total)}</vBC><pIPI>10.00</pIPI>"
           f"<vIPI>{money(it['ipi'])}</vIPI></IPITrib></IPI>") if it.get("ipi") else ""
    st = f"<vBCST>0.00</vBCST><pICMSST>0</pICMSST><vICMSST>{money(it['st'])}</vICMSST>" if it.get("st") else ""
    return f"""<det nItem="{n}"><prod><cProd>{it.get('code', f'C{n}')}</cProd><cEAN>{it.get('ean', 'SEM GTIN')}</cEAN>
<xProd>{it['name']}</xProd><NCM>{it.get('ncm', '42010090')}</NCM>{cest}<CFOP>{it.get('cfop', '5102')}</CFOP>
<uCom>{it.get('unit_name', 'UN')}</uCom><qCom>{qty}</qCom><vUnCom>{unit}</vUnCom><vProd>{money(total)}</vProd>
<cEANTrib>{it.get('ean_trib', it.get('ean', 'SEM GTIN'))}</cEANTrib><uTrib>{it.get('tax_unit', 'UN')}</uTrib>
<qTrib>{it.get('qtrib', qty)}</qTrib><vUnTrib>{unit}</vUnTrib>{extra}<indTot>1</indTot>{rastro}</prod>
<imposto><ICMS><ICMSSN202><orig>{it.get('orig', 0)}</orig><CSOSN>202</CSOSN>{st}</ICMSSN202></ICMS>{ipi}
<PIS><PISNT><CST>07</CST></PISNT></PIS><COFINS><COFINSNT><CST>07</CST></COFINSNT></COFINS></imposto></det>"""


def build(items, *, number=101, supplier=SUPPLIER, recipient=PETVILA, header_freight=None, dups=None,
          protocol=True, total_adjust=0):
    lines = "".join(item_xml(i + 1, it) for i, it in enumerate(items))
    vprod = sum((Decimal(str(it.get("qty", 1))) * Decimal(str(it.get("unit", "10.00")))).quantize(Decimal("0.01"))
                for it in items)
    freight = sum(Decimal(str(it.get("freight", 0))) for it in items)
    disc = sum(Decimal(str(it.get("discount", 0))) for it in items)
    other = sum(Decimal(str(it.get("other", 0))) for it in items)
    ins = sum(Decimal(str(it.get("insurance", 0))) for it in items)
    ipi = sum(Decimal(str(it.get("ipi", 0))) for it in items)
    st = sum(Decimal(str(it.get("st", 0))) for it in items)
    hf = Decimal(str(header_freight)) if header_freight is not None else freight
    vnf = vprod - disc + hf + ins + other + ipi + st + Decimal(str(total_adjust))
    key = access_key(supplier, number)
    cobr = ""
    if dups:
        cobr = "<cobr><fat><nFat>{}</nFat></fat>{}</cobr>".format(number, "".join(
            f"<dup><nDup>{i + 1:03d}</nDup><dVenc>{d}</dVenc><vDup>{money(v)}</vDup></dup>" for i, (d, v) in enumerate(dups)))
    nfe = f"""<NFe xmlns="http://www.portalfiscal.inf.br/nfe"><infNFe Id="NFe{key}" versao="4.00">
<ide><cUF>35</cUF><natOp>Venda de mercadoria</natOp><mod>55</mod><serie>1</serie><nNF>{number}</nNF>
<dhEmi>2026-12-10T10:00:00-03:00</dhEmi><tpNF>1</tpNF><tpAmb>1</tpAmb><finNFe>1</finNFe></ide>
<emit><CNPJ>{supplier}</CNPJ><xNome>Distribuidora Teste de Pet LTDA</xNome><xFant>Pet Teste</xFant>
<enderEmit><xLgr>Rua A</xLgr><nro>10</nro><xBairro>Centro</xBairro><xMun>Campinas</xMun><UF>SP</UF><CEP>13010000</CEP>
<fone>1933330000</fone></enderEmit><IE>123456789</IE><CRT>1</CRT></emit>
<dest><CNPJ>{recipient}</CNPJ><xNome>PETVILA CLUB LTDA</xNome></dest>{lines}
<total><ICMSTot><vBC>0.00</vBC><vICMS>0.00</vICMS><vST>{money(st)}</vST><vProd>{money(vprod)}</vProd>
<vFrete>{money(hf)}</vFrete><vSeg>{money(ins)}</vSeg><vDesc>{money(disc)}</vDesc><vII>0.00</vII><vIPI>{money(ipi)}</vIPI>
<vPIS>0.00</vPIS><vCOFINS>0.00</vCOFINS><vOutro>{money(other)}</vOutro><vNF>{money(vnf)}</vNF></ICMSTot></total>
{cobr}<pag><detPag><indPag>1</indPag><tPag>15</tPag><vPag>{money(vnf)}</vPag></detPag></pag></infNFe></NFe>"""
    if not protocol:
        return nfe.encode()
    return (f'<?xml version="1.0" encoding="UTF-8"?><nfeProc xmlns="http://www.portalfiscal.inf.br/nfe" versao="4.00">'
            f'{nfe}<protNFe versao="4.00"><infProt><tpAmb>1</tpAmb><chNFe>{key}</chNFe>'
            f'<dhRecbto>2026-12-10T10:01:00-03:00</dhRecbto><nProt>135260000000001</nProt><cStat>100</cStat>'
            f'</infProt></protNFe></nfeProc>').encode()


def ean13(body12: str) -> str:
    total = sum(int(d) * (3 if i % 2 else 1) for i, d in enumerate(body12))
    return body12 + str((10 - total % 10) % 10)
