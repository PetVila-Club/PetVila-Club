"""Importação de NF-e de compra: da leitura do XML à aprovação comercial.

Fluxo: importar (valida e guarda) → analisar (identifica produtos, calcula custo efetivo e preços sugeridos pelo
motor do Financeiro) → conferir (a pessoa ajusta) → aprovar (cria rascunhos, vínculos, propostas de preço e contas a
pagar) → receber (ver receiving.py: só aí o estoque e o custo médio mudam).

Idempotência: a chave de acesso é única. Importar de novo uma nota que já existe é recusado; uma nota com erro de
processamento pode ser reprocessada, sempre sobre o mesmo registro. Toda etapa roda dentro de transação: se algo
falha, nada fica pela metade.
"""

from __future__ import annotations

import difflib
import hashlib
import json
import logging
import re
import unicodedata
from decimal import ROUND_HALF_UP, Decimal
from types import SimpleNamespace

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from django.utils.text import slugify

from apps.catalog.models import SKU, STORE_PURPOSES, Category, Product
from apps.core.exceptions import ConflictError, DomainError
from apps.core.services import Roles, audit, get_setting, has_role, raise_alert, require_role

from . import nfe_xml
from .nfe_xml import dec
from .models import (BOX_DESTINATIONS, NON_COMMERCIAL_DESTINATIONS, Allocation, Destination,
                     Payable, PurchaseInvoice, PurchaseInvoiceItem, Supplier, SupplierProductLink)

logger = logging.getLogger(__name__)

IMPORT_ROLES = (Roles.GESTOR, Roles.FINANCEIRO)
READ_ROLES = (Roles.GESTOR, Roles.FINANCEIRO, Roles.OPERACAO, Roles.CURADOR)
RECEIVE_ROLES = (Roles.GESTOR, Roles.OPERACAO)

TAX_CREDIT_KEYS = ("icms", "pis", "cofins", "ipi")
Item = PurchaseInvoiceItem


# ---------------------------------------------------------------- utilidades


def company_document() -> str:
    from apps.fiscal.models import FiscalSettings

    doc = nfe_xml.digits(FiscalSettings.load().cnpj or getattr(settings, "COMPANY_CNPJ", ""))
    return doc


def tax_credits() -> set[str]:
    """Impostos da compra que viram crédito (não entram no custo). D2: Simples Nacional, nenhum."""
    raw = get_setting("purchase_tax_credits", [])
    return {k for k in (raw or []) if k in TAX_CREDIT_KEYS}


def _norm(text: str) -> str:
    text = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def _units(item) -> Decimal:
    return (item.quantity * item.conversion_factor).quantize(Decimal("0.0001"))


def whole_units(item) -> int | None:
    u = _units(item)
    return int(u) if u == u.to_integral_value() and u > 0 else None


def _round(value: Decimal) -> int:
    return int(value.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


# ---------------------------------------------------------------- importação


def import_xml(data: bytes, user, *, filename: str = "") -> PurchaseInvoice:
    """Importa a nota a partir do XML ou do DANFE em PDF. Recusa arquivo inválido, outro destinatário e nota repetida.

    O XML é a fonte preferida. Nota que entrou pelo PDF e ainda não foi aprovada é substituída quando o XML chega; se
    já foi aprovada, o XML só fica guardado junto (os dados aprovados não mudam).
    """
    from . import nfe_pdf

    require_role(user, *IMPORT_ROLES)
    is_pdf = data[:1024].lstrip().startswith(b"%PDF")
    try:
        parsed = nfe_pdf.parse_pdf(data) if is_pdf else nfe_xml.parse(data)
    except nfe_xml.NFeXMLError as exc:
        raise DomainError(str(exc), code="invalid_pdf" if is_pdf else "invalid_xml") from exc
    ours = company_document()
    if not ours:
        raise DomainError("Cadastre o CNPJ da PetVila em Configurações › Operação e integrações › Nota fiscal antes de "
                          "importar notas de compra.", code="company_document_missing")
    if parsed.recipient_document != ours:
        raise DomainError(f"Esta nota foi emitida para outro destinatário ({parsed.recipient_name or 'sem nome'}, "
                          f"{parsed.recipient_document or 'sem documento'}), não para a PetVila.", code="wrong_recipient")
    if parsed.operation_type == "0":
        parsed.warnings.append("Nota de entrada emitida pelo próprio fornecedor (tpNF 0): confira a natureza da operação.")

    existing = PurchaseInvoice.objects.filter(access_key=parsed.access_key).first()
    # Nota lida do PDF e ainda em conferência: o XML (ou o PDF de novo, para reler) substitui a leitura.
    replace = existing is not None and (existing.status == PurchaseInvoice.Status.ERROR or (
        existing.source == "pdf" and existing.status in (PurchaseInvoice.Status.IMPORTED,
                                                         PurchaseInvoice.Status.IN_REVIEW)))
    if existing and not replace:
        if not is_pdf and existing.source == "pdf" and not existing.xml_content:
            existing.xml_content = data.decode("utf-8", errors="replace")
            existing.warnings = [*(existing.warnings or []), "XML recebido depois da aprovação: ficou guardado junto. "
                                 "Os dados aprovados continuam os lidos do PDF."]
            existing.save(update_fields=["xml_content", "warnings", "updated_at"])
            audit(user, "purchase_invoice_xml_attached", existing, reason=filename[:200])
            return existing
        raise ConflictError(f"Esta nota já foi importada (NF-e {existing.number}, situação "
                            f"{existing.get_status_display().lower()}).", code="duplicate_invoice",
                            data={"invoice_id": existing.pk})
    with transaction.atomic():
        invoice = existing or PurchaseInvoice(access_key=parsed.access_key)
        if existing:
            invoice = PurchaseInvoice.objects.select_for_update().get(pk=existing.pk)
            invoice.items.all().delete()
            invoice.attempts += 1
            if existing.source == "pdf" and not is_pdf:
                parsed.warnings.append("XML importado no lugar da leitura do PDF: confira de novo os itens.")
        _fill_header(invoice, parsed, "" if is_pdf else data.decode("utf-8", errors="replace"), data, user)
        invoice.source = "pdf" if is_pdf else "xml"
        invoice.pdf_content = data if is_pdf else b""
        invoice.save()
        for p in parsed.items:
            _create_item(invoice, p)
        audit(user, "purchase_invoice_imported", invoice, reason=filename[:200],
              changes={"chave": invoice.access_key, "itens": len(parsed.items), "total": invoice.total_cents,
                       "origem": invoice.source})
    return analyze_safely(invoice, user)


def _fill_header(invoice: PurchaseInvoice, parsed, xml_text: str, data: bytes, user) -> None:
    sup = parsed.supplier
    supplier = None
    if sup["cnpj"]:
        supplier = Supplier.objects.filter(cnpj=sup["cnpj"]).first()
    elif sup["cpf"]:
        supplier = Supplier.objects.filter(cpf=sup["cpf"]).first()
    invoice.number, invoice.series, invoice.model = parsed.number, parsed.series, parsed.model
    invoice.issued_at, invoice.nature_of_operation = parsed.issued_at, parsed.nature_of_operation
    invoice.protocol, invoice.authorized_at, invoice.environment = parsed.protocol, parsed.authorized_at, parsed.environment
    invoice.supplier, invoice.supplier_data = supplier, sup
    invoice.recipient_document = parsed.recipient_document
    for key, value in parsed.totals.items():
        if hasattr(invoice, key):
            setattr(invoice, key, value)
    invoice.payment = parsed.payment
    invoice.additional_info = parsed.additional_info
    invoice.xml_content = xml_text
    invoice.xml_sha256 = hashlib.sha256(data).hexdigest()
    invoice.xml_size = len(data)
    invoice.warnings = parsed.warnings + ([] if parsed.status_code else [])
    invoice.status = PurchaseInvoice.Status.IMPORTED
    invoice.error = ""
    invoice.imported_by = user if getattr(user, "is_authenticated", False) else None


def _create_item(invoice, p) -> Item:
    return Item.objects.create(
        invoice=invoice, line=p.line, supplier_code=p.supplier_code, description=p.description, gtin=p.gtin,
        gtin_tax=p.gtin_tax, ncm=p.ncm, cest=p.cest, cfop=p.cfop, origin=p.origin, commercial_unit=p.commercial_unit,
        quantity=p.quantity, unit_value=p.unit_value, tax_unit=p.tax_unit, tax_quantity=p.tax_quantity,
        total_cents=p.total_cents, discount_cents=p.discount_cents, freight_cents=p.freight_cents,
        insurance_cents=p.insurance_cents, other_cents=p.other_cents, ipi_cents=p.ipi_cents,
        icms_st_cents=p.icms_st_cents, fcp_st_cents=p.fcp_st_cents, icms_cents=p.icms_cents, pis_cents=p.pis_cents,
        cofins_cents=p.cofins_cents, ii_cents=p.ii_cents, ipi_devol_cents=p.ipi_devol_cents,
        icms_deson_cents=p.icms_deson_cents,
        taxes={**p.taxes, "gtin_raw": p.gtin_raw, "in_total": p.in_total}, lots=p.lots,
        additional_info=p.additional_info,
    )


def analyze_safely(invoice: PurchaseInvoice, user) -> PurchaseInvoice:
    """Roda a análise; se ela falhar, a nota fica "Com erro" (sem nada pela metade) e pode ser reprocessada."""
    try:
        with transaction.atomic():
            analyze(invoice)
            invoice.status = PurchaseInvoice.Status.IN_REVIEW
            invoice.error = ""
            invoice.save(update_fields=["status", "error", "updated_at"])
    except Exception as exc:  # noqa: BLE001 - qualquer falha vira nota reprocessável, com o motivo
        logger.exception("Falha ao analisar a NF-e %s", invoice.access_key)
        invoice.refresh_from_db()
        invoice.status = PurchaseInvoice.Status.ERROR
        invoice.error = f"{type(exc).__name__}: {exc}"[:2000]
        invoice.save(update_fields=["status", "error", "updated_at"])
        audit(user, "purchase_invoice_failed", invoice, reason=invoice.error[:500])
    return invoice


def reprocess(invoice: PurchaseInvoice, user) -> PurchaseInvoice:
    """Reprocessa uma nota com erro ou ainda em conferência, a partir do XML guardado. Nunca duplica registros."""
    require_role(user, *IMPORT_ROLES)
    if invoice.is_locked:
        raise DomainError("Nota aprovada não é reprocessada: use estorno para corrigir.")
    if invoice.source == "pdf" and invoice.pdf_content and invoice.status in (
            PurchaseInvoice.Status.IMPORTED, PurchaseInvoice.Status.IN_REVIEW):
        # Lê o PDF guardado de novo (ex.: depois de uma melhoria na leitura). As escolhas dos itens são refeitas.
        return import_xml(bytes(invoice.pdf_content), user, filename="releitura do PDF")
    if invoice.status == PurchaseInvoice.Status.ERROR:
        if invoice.source == "pdf" and invoice.pdf_content:
            return import_xml(bytes(invoice.pdf_content), user, filename="reprocessamento")
        if not invoice.xml_content:
            raise DomainError("A nota não tem o arquivo guardado: importe o XML ou o PDF de novo.")
        return import_xml(invoice.xml_content.encode("utf-8"), user, filename="reprocessamento")
    with transaction.atomic():
        analyze(invoice, keep_choices=True)
    return invoice


# ---------------------------------------------------------------- identificação dos produtos

CATEGORY_KEYWORDS = [
    # (palavras na descrição, slug da categoria). A primeira que bater vale. Só sugestão: a pessoa confirma.
    (("caixa de papelao", "caixa papelao", "papel seda", "papel de seda", "fita adesiva", "fita durex", "etiqueta",
      "envelope", "plastico bolha", "saco plastico", "embalagem", "lacre", "caixa correio"), "insumos-operacionais"),
    # Materiais sintéticos e brinquedos antes dos naturais: "mordedor nylon osso" é resistente, não natural.
    # Categoria única (14/12/2026): a subcategoria da árvore vem primeiro; as seguintes são o que havia antes.
    (("nylon",), ("mordedor-nylon", "mordedor-resistente")),
    (("kong", "latex", "resistente"), ("mordedor-borracha", "mordedor-resistente")),
    (("pelucia",), ("pelucia", "brinquedos")),
    (("bola", "frisbee"), ("pegar-e-buscar", "brinquedos")),
    (("recheavel",), ("brinquedo-recheavel", "brinquedos")),
    (("interativo",), ("brinquedo-interativo", "brinquedos")),
    (("corda",), ("mordedor-corda", "brinquedos")),
    (("brinquedo",), ("brinquedos",)),
    (("chifre", "casco", "traqueia", "orelha", "osso", "costela", "pizzle", "vergalho", "nervo", "bully", "biobone",
      "tendao", "pe de galinha", "couro", "mordedor natural"), "mordedor-natural"),
    (("borracha",), ("mordedor-borracha", "mordedor-resistente")),
    (("mordedor",), ("mordedores", "mordedor-resistente")),
    (("creme dental", "pasta de dente", "escova de dente", "bucal"), ("higiene-bucal", "higiene")),
    (("lenco umedecido", "saquinho", "tapete higienico"), ("higiene-ambiente", "higiene")),
    (("shampoo", "sabonete", "condicionador", "colonia", "perfume"), ("banho", "higiene")),
    (("higien",), ("higiene-e-cuidado", "higiene")),
    (("escova", "rasqueadeira", "pente"), ("escovacao", "cuidado-bem-estar")),
    (("hidratante", "cortador de unha", "protetor de patas"), ("patas-e-focinho", "cuidado-bem-estar")),
    (("sache", "pate", "molho", "umido", "lata"), "complemento-alimentar"),
    (("racao",), ("racao-seca", "racoes")),
    (("snack natural", "petisco natural", "desidratad", "liofilizad", "chips de"), ("snacks-naturais", "snack-natural")),
    (("bifinho", "snack", "petisco", "biscoito", "palito"), ("snacks", "snack-convencional")),
    (("coleira", "guia", "peitoral"), ("passeio", "acessorios")),
    (("comedouro", "bebedouro"), ("comedouros", "acessorios")),
    (("cama", "caminha", "roupa"), "acessorios"),
]


def suggest_category(description: str) -> Category | None:
    text = _norm(description)
    for words, slugs in CATEGORY_KEYWORDS:
        if any(w in text for w in words):
            for slug in (slugs,) if isinstance(slugs, str) else slugs:
                cat = Category.objects.filter(slug=slug, is_archived=False).first()
                if cat:
                    return cat
    return None


def store_first(destination: str) -> str:
    """Produto que vai para o box também pode ser vendido na loja (Felipe, 13/12/2026): "só box" vira loja e boxes.

    Todo produto comercial nasce com preço de loja; a entrada no box é decidida depois, na composição.
    """
    return Destination.STORE_BOX if destination == Destination.BOX else destination


def default_destination(category: Category | None, sku: SKU | None) -> str:
    if sku is not None:
        return store_first(sku.purpose)
    if category is None:
        return Destination.STORE_BOX
    if category.department.slug == "insumos-operacionais":
        return Destination.OPERATIONAL
    if not category.is_kit_category and not category.box_plans_effective():
        return Destination.STORE
    return Destination.STORE_BOX


# Embalagem de compra na descrição: "(Caixa com 10 Un)", "CX C/12", "Display 24 un", "Pct c/ 6 unid".
_PACK_WORDS = r"(?:caixa|cx|display|disp|dp|pacote|pct|pc|fardo|embalagem|emb|master)"
_UNIT_WORDS = r"(?:un|und|unid|unids|unidade|unidades|pcs|pecas|itens|x)"
_PACK_RES = (
    re.compile(rf"\b{_PACK_WORDS}\.?\s*(?:com|c/|c\.|contendo|de|-)?\s*(\d{{1,4}})\s*{_UNIT_WORDS}?\b"),
    re.compile(rf"\b(?:com|c/|contendo)\s*(\d{{1,4}})\s*{_UNIT_WORDS}\b"),
)
_PACK_PHRASE = re.compile(rf"[\s\-–(]*\b(?:{_PACK_WORDS}\.?\s*)?(?:com|c/|c\.|contendo)\s*\d{{1,4}}\s*{_UNIT_WORDS}\b\.?\)?"
                          rf"|[\s\-–(]*\b{_PACK_WORDS}\.?\s*(?:com|c/|c\.|contendo)?\s*\d{{1,4}}\s*{_UNIT_WORDS}?\b\.?\)?",
                          re.I)
_PACK_ANY = re.compile(rf"\b{_PACK_WORDS}\b")
_COUNT = re.compile(r"\b(\d{1,4})\s*(?:un|und|unid|unids|unidade|unidades)\b")


def pack_size(description: str) -> int | None:
    """Quantas unidades vêm em cada unidade da nota, quando a descrição diz (caixa, display, pacote). Nunca adivinha."""
    text = (description or "").lower().replace("º", "").replace("°", "")
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    for rx in _PACK_RES:
        m = rx.search(text)
        if m:
            n = int(m.group(1))
            if 1 < n <= 1000:
                return n
    # "Caixa sachê 12un": palavra de embalagem em um lugar e a contagem em outro.
    m = _COUNT.search(text)
    if m and _PACK_ANY.search(text) and 1 < int(m.group(1)) <= 1000:
        return int(m.group(1))
    return None


def strip_pack(text: str) -> str:
    """Tira "(Caixa com 10 Un)" do nome: o produto da PetVila é a unidade, não a caixa."""
    out = _PACK_PHRASE.sub("", text or "")
    return re.sub(r"\s+", " ", out).strip(" -–")


def suggest_name(description: str) -> str:
    """Nome comercial sugerido: a descrição do fornecedor arrumada (sem inventar nada além do que está nela)."""
    text = re.sub(r"\s+", " ", strip_pack(description) or description or "").strip()
    small = {"de", "da", "do", "das", "dos", "e", "com", "para", "p/", "c/"}
    words = []
    for i, w in enumerate(text.split(" ")):
        lw = w.lower()
        if any(ch.isdigit() for ch in w):
            words.append(lw)
        elif i and lw in small:
            words.append(lw)
        else:
            words.append(lw[:1].upper() + lw[1:])
    return " ".join(words)[:160]


def suggest_brand(description: str) -> str:
    """Marca só quando ela já existe no catálogo e aparece na descrição (nunca inventada)."""
    text = f" {_norm(description)} "
    brands = sorted({b for b in Product.objects.exclude(brand="").values_list("brand", flat=True)}, key=len, reverse=True)
    for b in brands:
        if f" {_norm(b)} " in text:
            return b
    return ""


def similar_skus(description: str, limit: int = 3) -> list[dict]:
    target = _norm(description)
    if not target:
        return []
    scored = []
    for sku in SKU.objects.select_related("product").filter(is_active=True)[:2000]:
        ratio = difflib.SequenceMatcher(None, target, _norm(sku.display_name)).ratio()
        if ratio >= 0.5:
            scored.append((ratio, sku))
    scored.sort(key=lambda r: -r[0])
    return [{"sku_id": s.pk, "code": s.code, "name": s.display_name, "score": round(r, 2)} for r, s in scored[:limit]]


def _link_for(invoice, item) -> SupplierProductLink | None:
    if not invoice.supplier_id:
        return None
    qs = SupplierProductLink.objects.filter(supplier_id=invoice.supplier_id).select_related("sku")
    if item.supplier_code:
        found = qs.filter(supplier_code=item.supplier_code).first()
        if found:
            return found
    return None


def _previous_link(invoice, item) -> SupplierProductLink | None:
    if not invoice.supplier_id:
        return None
    qs = SupplierProductLink.objects.filter(supplier_id=invoice.supplier_id).select_related("sku")
    if item.gtin:
        found = qs.filter(gtin=item.gtin).first()
        if found:
            return found
    for link in qs.exclude(description=""):
        if _norm(link.description) == _norm(item.description):
            return link
    return None


def match_item(invoice, item) -> None:
    """Identifica o SKU do item: 1) EAN, 2) código do fornecedor, 3) associação anterior. Nome parecido só sugere."""
    item.suggestions = []
    if item.match_method == Item.Match.MANUAL and item.sku_id:
        return
    sku, method, factor = None, "", None
    by_user = bool((item.taxes or {}).get("factor_by_user"))
    link = _link_for(invoice, item)
    if item.gtin:
        found = list(SKU.objects.filter(gtin=item.gtin)[:2])
        if len(found) == 1:
            sku, method = found[0], Item.Match.GTIN
            factor = link.conversion_factor if link and link.sku_id == sku.pk else Decimal(1)
    if sku is None and link is not None:
        sku, method, factor = link.sku, Item.Match.SUPPLIER_CODE, link.conversion_factor
    if sku is None and item.gtin_tax and item.gtin_tax != item.gtin:
        found = list(SKU.objects.filter(gtin=item.gtin_tax)[:2])
        if len(found) == 1:
            sku, method = found[0], Item.Match.GTIN_TAX
            if item.tax_quantity and item.quantity:
                factor = (item.tax_quantity / item.quantity).quantize(Decimal("0.0001"))
    if sku is None:
        prev = _previous_link(invoice, item)
        if prev is not None:
            sku, method, factor = prev.sku, Item.Match.PREVIOUS, prev.conversion_factor
    if sku is not None:
        item.sku, item.match_method, item.action = sku, method, Item.Action.LINK
        if not by_user:
            item.conversion_factor = factor or Decimal(1)
        item.category_id = sku.product.category_id
        item.destination = store_first(sku.purpose)
        item.commercial_name = sku.display_name
        item.brand = sku.product.brand
    else:
        if item.action == Item.Action.LINK:
            item.action = Item.Action.CREATE
        item.sku, item.match_method = None, ""
        item.suggestions = similar_skus(item.description)
        # Caixa na nota e unidade na tributação (ex.: 10 CX e 100 UN): sugere o fator, sempre para conferir.
        if (item.conversion_factor == 1 and not by_user and item.tax_quantity and item.quantity and item.tax_unit
                and _norm(item.tax_unit) != _norm(item.commercial_unit)):
            ratio = item.tax_quantity / item.quantity
            if ratio > 1 and ratio == ratio.to_integral_value():
                item.conversion_factor = ratio
    # Felipe, 17/12/2026: loja e box vendem unidade, nunca a caixa. Se a descrição diz quantas vêm na caixa e
    # nada mais definiu o fator, ele vira esse número (sempre para conferir).
    pack = pack_size(item.description)
    if pack and item.conversion_factor == 1 and not by_user:
        item.conversion_factor = Decimal(pack)


def _issues(invoice, item) -> list[dict]:
    out = []
    if item.action == Item.Action.IGNORE:
        return out
    if item.action == Item.Action.LINK and not item.sku_id:
        out.append({"level": "danger", "key": "no_sku", "text": "Escolha o produto da PetVila ou marque como novo."})
    if item.action == Item.Action.CREATE:
        if not item.category_id:
            out.append({"level": "danger", "key": "no_category", "text": "Escolha a categoria do produto novo."})
        elif item.category.is_archived:
            out.append({"level": "danger", "key": "no_category", "text": "Categoria arquivada: escolha outra."})
        elif not item.category.parent_id and item.category.children.filter(is_archived=False).exists():
            out.append({"level": "warn", "key": "department_only",
                        "text": f"Escolha a subcategoria de {item.category.name}."})
        if not item.commercial_name.strip():
            out.append({"level": "danger", "key": "no_name", "text": "Informe o nome comercial."})
        if not item.gtin and invoice.source != "pdf":
            out.append({"level": "info", "key": "no_gtin",
                        "text": "Sem código de barras (SEM GTIN): a próxima nota será reconhecida pelo código do fornecedor."})
        out.append({"level": "info", "key": "enrichment",
                    "text": "Cadastro nasce como rascunho: faltam descrição, peso, dimensões, porte e fotos."})
    if whole_units(item) is None:
        out.append({"level": "danger", "key": "fraction",
                    "text": f"{_units(item)} unidades vendáveis: ajuste o fator de conversão para um número inteiro."})
    pack = pack_size(item.description)
    if pack and item.conversion_factor == 1:
        out.append({"level": "warn", "key": "pack",
                    "text": f"A nota diz que cada {item.commercial_unit or 'unidade'} traz {pack} unidades, mas está contando "
                            f"1. Loja e box vendem unidade: ajuste o fator para {pack} (ou confirme se não é caixa)."})
    if item.conversion_factor != 1 and item.action != Item.Action.IGNORE:
        suggested = not item.sku_id and item.tax_quantity and item.quantity and \
            item.conversion_factor == item.tax_quantity / item.quantity
        from_pack = not suggested and pack and item.conversion_factor == pack
        note = "."
        if suggested:
            note = f" (sugerido pela unidade tributável {item.tax_unit}: confira)."
        elif from_pack:
            note = " (lido da descrição da nota: confira)."
        out.append({"level": "warn" if suggested or from_pack else "info", "key": "factor",
                    "text": f"1 {item.commercial_unit or 'un'} da nota = {dec(item.conversion_factor)} unidades · "
                            f"{dec(_units(item))} unidades no estoque" + note})
    if item.sku is not None and pack_size(item.sku.display_name):
        out.append({"level": "warn", "key": "sku_is_pack",
                    "text": f"O produto {item.sku.code} está cadastrado como caixa ({item.sku.display_name}). Loja e box "
                            "vendem unidade: renomeie o produto para a unidade e corrija preço e estoque dele."})
    sku = item.sku
    if not item.ncm:
        out.append({"level": "warn", "key": "no_ncm", "text": "Nota sem NCM para este item."})
    elif sku is not None and sku.ncm and nfe_xml.digits(sku.ncm) != item.ncm:
        out.append({"level": "warn", "key": "ncm_divergent",
                    "text": f"NCM diferente do cadastro: cadastro {sku.ncm}, nota {item.ncm}. Confirme com o fiscal."})
    if sku is not None and sku.cest and item.cest and sku.cest != item.cest:
        out.append({"level": "warn", "key": "cest_divergent",
                    "text": f"CEST diferente do cadastro: cadastro {sku.cest}, nota {item.cest}."})
    if item.gtin and sku is not None and sku.gtin and sku.gtin != item.gtin and item.match_method != Item.Match.GTIN:
        out.append({"level": "warn", "key": "gtin_divergent", "text": "Código de barras diferente do cadastro."})
    return out


# ---------------------------------------------------------------- custo efetivo


# Cada valor discriminado na NF-e e como ele mexe no custo (sinal). Ordem = ordem da tela.
COST_COMPONENTS = (
    ("discount_cents", "Descontos", -1),
    ("freight_cents", "Frete", 1),
    ("insurance_cents", "Seguro", 1),
    ("other_cents", "Outras despesas acessórias", 1),
    ("ipi_cents", "IPI", 1),
    ("ipi_devol_cents", "IPI devolvido", 1),
    ("icms_st_cents", "ICMS ST", 1),
    ("fcp_st_cents", "FCP ST", 1),
    ("ii_cents", "Imposto de importação", 1),
    ("icms_deson_cents", "ICMS desonerado (abatido da nota)", -1),
)


def compute_costs(invoice) -> dict:
    """Custo efetivo de cada item. A soma fecha com o total da nota mais os custos de aquisição fora dela.

    Base do item = produtos − desconto + frete + seguro + outras + IPI + IPI devolvido + ICMS ST + FCP ST + II
    − ICMS desonerado (tudo o que já veio no item). O que a nota tem no total e não distribuiu nos itens (frete,
    despesas, descontos E impostos: nota lida do PDF não traz imposto por item), mais o frete/custos fora da nota,
    é rateado pela regra escolhida. Impostos marcados como crédito (D2) saem do custo.
    """
    items = list(invoice.items.all().order_by("line"))
    credits = tax_credits()
    components = []
    residual = 0
    for key, label, sign in COST_COMPONENTS:
        in_items = sum(getattr(i, key) for i in items)
        on_invoice = getattr(invoice, key)
        credited = key in ("ipi_cents", "ipi_devol_cents") and "ipi" in credits
        rest = on_invoice - in_items
        # Valor por item maior que o do cabeçalho: cabeçalho não lido (PDF). Fica o dos itens.
        if rest < 0 and key not in ("freight_cents", "insurance_cents", "other_cents", "discount_cents"):
            rest = 0
        if not credited:
            residual += sign * rest
        if on_invoice or in_items:
            components.append({"key": key, "label": label, "sign": sign, "invoice_cents": on_invoice,
                               "items_cents": in_items, "allocated_cents": rest, "credit": credited})
    shared = residual + invoice.extra_freight_cents + invoice.extra_other_cents
    method = invoice.allocation_method
    warnings = []
    weights: dict[int, Decimal] = {}
    if method == Allocation.QUANTITY:
        weights = {i.pk: _units(i) for i in items}
    elif method == Allocation.WEIGHT:
        weights = {i.pk: (i.weight_kg or Decimal(0)) * i.quantity for i in items}
        if not any(weights.values()):
            warnings.append("Nenhum item tem peso: o rateio usou o valor dos produtos.")
            method = Allocation.VALUE
    if method == Allocation.VALUE:
        weights = {i.pk: Decimal(i.total_cents) for i in items}
    if method == Allocation.MANUAL:
        manual = {i.pk: int(i.manual_allocation_cents or 0) for i in items}
        if sum(manual.values()) != shared:
            warnings.append(f"Rateio manual soma {sum(manual.values()) / 100:.2f} e precisa somar {shared / 100:.2f}.")
        parts = manual
    else:
        from apps.backoffice.fincalc import split_proportional

        parts = (split_proportional(shared, {str(k): v for k, v in weights.items()}) or {}) if shared else {}
        parts = {int(k): v for k, v in parts.items()}
    total_effective = 0
    total_credits = 0
    header_ipi_credit = sum(c["allocated_cents"] for c in components if c["credit"])
    for i in items:
        # indTot = 0: o valor do produto não compõe o total da nota (não foi cobrado), só os acréscimos.
        products = i.total_cents if (i.taxes or {}).get("in_total", True) is not False else 0
        base = (products - i.discount_cents + i.freight_cents + i.insurance_cents + i.other_cents
                + i.icms_st_cents + i.fcp_st_cents + i.ii_cents - i.icms_deson_cents)
        # IPI vem por fora do valor dos produtos: como crédito, simplesmente não entra no custo.
        # ICMS/PIS/COFINS vêm embutidos no valor: como crédito, saem do custo.
        ipi_credit = (i.ipi_cents + i.ipi_devol_cents) if "ipi" in credits else 0
        if not ipi_credit:
            base += i.ipi_cents + i.ipi_devol_cents
        embedded = sum(getattr(i, f"{key}_cents") for key in ("icms", "pis", "cofins") if key in credits)
        credit = ipi_credit + embedded
        i.allocated_cents = parts.get(i.pk, 0)
        i.credit_cents = credit
        i.effective_total_cents = base + i.allocated_cents - embedded
        units = _units(i)
        i.effective_unit_cents = _round(Decimal(i.effective_total_cents) / units) if units > 0 else 0
        i.original_unit_cents = _round(Decimal(i.total_cents) / units) if units > 0 else 0
        total_effective += i.effective_total_cents
        total_credits += credit
        i.save(update_fields=["allocated_cents", "credit_cents", "effective_total_cents", "effective_unit_cents",
                              "original_unit_cents"])
    total_credits += header_ipi_credit
    expected = invoice.total_cents + invoice.extra_freight_cents + invoice.extra_other_cents
    computed = total_effective + total_credits
    reconciles = computed == expected
    if not reconciles:
        warnings.append(f"O custo rateado ({computed / 100:.2f}) não fecha com a nota mais os custos extras "
                        f"({expected / 100:.2f}). Diferença de {(expected - computed) / 100:.2f}: algum valor da nota "
                        "não foi lido (ex.: serviços com ISS na mesma nota) ou foi lido errado do PDF. Confira os "
                        "totais com o DANFE ou envie o XML.")
    taxes_shared = sum(c["sign"] * c["allocated_cents"] for c in components
                       if c["key"] not in ("discount_cents", "freight_cents", "insurance_cents", "other_cents")
                       and not c["credit"])
    return {"method": method, "shared_cents": shared, "residual_cents": residual, "taxes_shared_cents": taxes_shared,
            "components": components, "credits": sorted(credits),
            "credits_cents": total_credits, "effective_cents": total_effective, "expected_cents": expected,
            "reconciles": reconciles, "difference_cents": expected - computed, "warnings": warnings}


# ---------------------------------------------------------------- preços sugeridos (motor do Financeiro)


def pricing_context() -> dict:
    from apps.backoffice import product_pricing as pp

    items = pp._items()
    units, units_note = pp.items_per_order()
    defaults = pp.store_targets()
    version = {"targets": {k: v for k, v in defaults.items() if k != "originals_target_bp"},
               "cost_items": sorted([[i.pk, i.updated_at.isoformat()] for i in items]),
               "items_per_order": units, "tax_credits": sorted(tax_credits())}
    digest = hashlib.sha1(json.dumps(version, sort_keys=True, default=str).encode()).hexdigest()[:12]
    return {"items": items, "units": units, "units_note": units_note, "defaults": defaults,
            "version": {**version, "id": digest, "computed_at": timezone.now().isoformat()}}


def suggest_prices(*, cost_cents: int, category: Category | None, sku: SKU | None, ctx: dict) -> dict:
    """Preços sugeridos com as regras vigentes do Financeiro. Sem regra, devolve a pendência, nunca um número inventado."""
    from apps.backoffice import fincalc
    from apps.backoffice import product_pricing as pp
    from apps.catalog import member_pricing

    pending = []
    if category is None:
        return {"pending": ["categoria não escolhida"], "rule_version": ctx["version"]["id"]}
    fake = SimpleNamespace(product=SimpleNamespace(category=category, is_originals=bool(sku and sku.product.is_originals)))
    targets = pp.targets_for(fake, ctx["defaults"])
    probe = pp.unit_breakdown(price_cents=10000, cost_cents=cost_cents, items=ctx["items"],
                              per_order_units=ctx["units"])
    blocked = False
    if "imposto sobre a receita" in probe["missing"]:
        pending.append("imposto sobre a receita não cadastrado em Financeiro › Custos")
        blocked = True
    if not cost_cents:
        pending.append("sem custo")
        blocked = True
    if probe["estimated"]:
        pending.append("tarifa do meio de pagamento estimada pela taxa média (cadastre a tarifa do cartão em Custos)")
    suggested = None if blocked else pp.price_for(probe, targets["target_bp"])
    floor = pp.price_for(probe, targets["min_bp"]) if suggested else None
    member = None
    discount_bp = category.effective("member_discount_bp")
    rule = member_pricing.load_rule()
    if rule.enabled:
        # Desconto fixo de membro: a mesma conta da loja. Produto com preço de membro à mão fica como está.
        manual = bool(sku and not sku.member_price_auto)
        discount_bp = None if manual else member_pricing.discount_bp(category, rule)
        if suggested and not manual:
            member, _ = member_pricing.member_price(
                price_cents=suggested, cost_cents=cost_cents, min_price_cents=floor, bp=discount_bp,
                recurring=bool(sku and sku.product.is_recurring_food), rule=rule)
    elif suggested and discount_bp is None:
        pending.append("sem regra de preço de assinante para a categoria (Financeiro › Preço dos produtos)")
    elif suggested:
        member = fincalc.round_cents(Decimal(suggested) * (10000 - discount_bp) / 10000)
        if floor and member < floor:
            member = floor
    out = {"suggested_price_cents": suggested, "member_price_cents": member, "min_price_cents": floor,
           "member_discount_bp": discount_bp, "target_bp": targets["target_bp"], "min_bp": targets["min_bp"],
           "target_source": targets["source"], "pending": pending, "rule_version": ctx["version"]["id"]}
    if suggested:
        b = pp.unit_breakdown(price_cents=suggested, cost_cents=cost_cents, items=ctx["items"], per_order_units=ctx["units"])
        out["gross_margin"] = b["gross_margin"]
        out["contribution_margin"] = b["contribution_margin"]
        out["contribution_cents"] = b["contribution_cents"]
    if member:
        b = pp.unit_breakdown(price_cents=member, cost_cents=cost_cents, items=ctx["items"], per_order_units=ctx["units"])
        out["member_gross_margin"] = b["gross_margin"]
        out["member_contribution_margin"] = b["contribution_margin"]
    return out


def _projected_average(sku: SKU, units: int, unit_cost: int) -> int:
    level = getattr(sku, "stock", None)
    physical = max(0, level.physical if level else 0)
    if physical <= 0 or not sku.cost_cents:
        return unit_cost
    return _round((Decimal(physical) * sku.cost_cents + Decimal(units) * unit_cost) / (physical + units))


def comparison(item, ctx: dict) -> dict | None:
    """Produto já cadastrado: custo e margem antes e depois desta compra, ao preço atual e ao sugerido."""
    from apps.backoffice import product_pricing as pp

    sku = item.sku
    if sku is None:
        return None
    units = whole_units(item) or 0
    new_avg = _projected_average(sku, units, item.effective_unit_cents) if units else sku.cost_cents
    out = {"cost_before_cents": sku.cost_cents, "last_cost_cents": sku.last_cost_cents,
           "purchase_cost_cents": item.effective_unit_cents, "cost_after_cents": new_avg,
           "cost_change": (round((new_avg - sku.cost_cents) / sku.cost_cents, 4) if sku.cost_cents else None),
           "purchase_vs_last": (round((item.effective_unit_cents - sku.last_cost_cents) / sku.last_cost_cents, 4)
                                if sku.last_cost_cents else None),
           "price_cents": sku.price_cents, "member_price_cents": sku.member_price_cents}
    if sku.price_cents:
        before = pp.unit_breakdown(price_cents=sku.price_cents, cost_cents=sku.cost_cents, items=ctx["items"],
                                   per_order_units=ctx["units"])
        after = pp.unit_breakdown(price_cents=sku.price_cents, cost_cents=new_avg, items=ctx["items"],
                                  per_order_units=ctx["units"])
        out.update({"gross_margin_before": before["gross_margin"], "gross_margin_after": after["gross_margin"],
                    "contribution_margin_before": before["contribution_margin"],
                    "contribution_margin_after": after["contribution_margin"]})
    return out


def price_item(item, ctx: dict) -> dict:
    if item.action == Item.Action.IGNORE or item.destination in NON_COMMERCIAL_DESTINATIONS:
        return {"applies": False, "reason": "não comercializável"}
    category = item.category or (item.sku.product.category if item.sku else None)
    cost = item.effective_unit_cents
    if item.sku is not None:
        units = whole_units(item) or 0
        cost = _projected_average(item.sku, units, item.effective_unit_cents) if units else item.effective_unit_cents
    # Todo item comercial recebe preço de loja, inclusive o que vai para o box.
    out = {"applies": True, "box": item.destination in BOX_DESTINATIONS,
           "cost_basis_cents": cost}
    if out["applies"]:
        out.update(suggest_prices(cost_cents=cost, category=category, sku=item.sku, ctx=ctx))
    out["comparison"] = comparison(item, ctx)
    return out


# ---------------------------------------------------------------- impacto nos boxes


def box_impact(overrides: dict[int, int]) -> list[dict]:
    """Custo estimado de cada box com os custos novos (mesma base da montagem pelo estoque) e a margem do plano.

    Só calcula: composição, preço do plano e assinaturas não mudam. O teto e a meta vêm do cadastro do plano e do
    Financeiro.
    """
    from apps.backoffice import plan_pricing
    from apps.plans.box_stock import composition_stock, fill_ranges
    from apps.plans.models import Plan

    if not overrides:
        return []
    out = []
    target_bp = plan_pricing.target_margin_bp()
    for plan in Plan.objects.filter(is_active=True).order_by("name"):
        comp = plan.current_composition()
        if comp is None:
            continue
        view = composition_stock(comp)
        before, after, touched = 0, 0, False
        if view["fill"]:  # composição pelo valor: os itens das caixas de hoje, com o custo antigo e o novo
            costs = {r["sku_id"]: r["cost_cents"] for line in view["lines"] for r in line["products"]}
            touched = any(k in overrides for k in costs)
            before = (fill_ranges(view["fill"], costs.get)[0] or {}).get("avg", 0)
            after = (fill_ranges(view["fill"], lambda k: overrides.get(k, costs[k]))[0] or {}).get("avg", 0)
        for line in view["lines"] if not view["fill"] else []:
            qty = line["quantity"]
            if not qty:
                continue
            if line["cost_basis"] == "chosen":
                pool = [r for r in line["products"] if r["chosen"] and r["available"] > 0]
            elif line["cost_basis"] == "stock":
                pool = [r for r in line["products"] if r["available"] > 0]
            else:
                pool = [r for r in line["products"] if r["cost_cents"]]
            if any(r["sku_id"] in overrides for r in line["products"]):
                touched = True
                if not pool:  # produto novo entra no estoque e passa a ser a base da vaga
                    pool = [r for r in line["products"] if r["sku_id"] in overrides]
            if not pool:
                continue
            b = sum(r["cost_cents"] for r in pool) / len(pool)
            a = sum(overrides.get(r["sku_id"], r["cost_cents"]) for r in pool) / len(pool)
            before += _round(Decimal(str(b))) * qty
            after += _round(Decimal(str(a))) * qty
        if not touched:
            continue
        offer = plan.current_offer()
        price = offer.price_for(1) if offer else None
        row = {"plan_id": plan.pk, "plan": plan.name, "budget_cents": plan.max_cost_cents, "cost_before_cents": before,
               "cost_after_cents": after, "price_cents": price, "target_bp": target_bp,
               "over_budget": bool(plan.max_cost_cents and after > plan.max_cost_cents)}
        if price:
            mb = plan_pricing.plan_breakdown(plan, price_cents=price, product_cost_cents=before)
            ma = plan_pricing.plan_breakdown(plan, price_cents=price, product_cost_cents=after)
            row.update({"margin_before": mb["contribution_margin"], "margin_after": ma["contribution_margin"]})
            row["below_target"] = ma["contribution_margin"] is not None and ma["contribution_margin"] * 10000 < target_bp
        row["needs_review"] = row["over_budget"] or row.get("below_target", False)
        out.append(row)
    return out


# ---------------------------------------------------------------- análise completa


def analyze(invoice: PurchaseInvoice, *, keep_choices: bool = False) -> PurchaseInvoice:
    """Identifica produtos, sugere cadastro, calcula custos, preços e impacto nos boxes. Não cria nada no catálogo."""
    if invoice.is_locked:
        raise DomainError("Nota aprovada não é recalculada.")
    if not invoice.supplier_id:
        sup = invoice.supplier_data or {}
        found = None
        if sup.get("cnpj"):
            found = Supplier.objects.filter(cnpj=sup["cnpj"]).first()
        if found:
            invoice.supplier = found
            invoice.save(update_fields=["supplier", "updated_at"])
    items = list(invoice.items.select_related("sku__product__category", "sku__stock", "category").order_by("line"))
    for item in items:
        # Mantendo as escolhas da conferência, só tenta identificar o que ainda não tem produto nem decisão manual.
        if not keep_choices or (item.sku_id is None and item.match_method != Item.Match.MANUAL
                                and item.action != Item.Action.IGNORE):
            match_item(invoice, item)
            if item.sku is None:
                item.category = item.category or suggest_category(item.description)
                if not keep_choices:
                    item.destination = default_destination(item.category, None)
                item.commercial_name = item.commercial_name or suggest_name(item.description)
                item.brand = item.brand or suggest_brand(item.description)
        item.save()
    costing = compute_costs(invoice)
    ctx = pricing_context()
    overrides = {}
    for item in invoice.items.select_related("sku__product__category", "sku__stock", "category").order_by("line"):
        item.issues = _issues(invoice, item)
        item.pricing = price_item(item, ctx)
        for p in item.pricing.get("pending", []) or []:
            item.issues.append({"level": "warn", "key": "pricing", "text": f"Precificação pendente: {p}."})
        if item.sku_id and item.destination in BOX_DESTINATIONS and item.action == Item.Action.LINK:
            overrides[item.sku_id] = item.pricing.get("cost_basis_cents") or item.effective_unit_cents
        item.save(update_fields=["issues", "pricing"])
    costing["pricing_rule"] = ctx["version"]
    costing["boxes"] = box_impact(overrides)
    costing["analyzed_at"] = timezone.now().isoformat()
    invoice.costing = costing
    invoice.save(update_fields=["costing", "updated_at"])
    return invoice


# ---------------------------------------------------------------- conferência


EDITABLE = ("action", "sku", "conversion_factor", "destination", "category", "commercial_name",
            "brand", "manual_allocation_cents")


def update_item(item: Item, data: dict, user) -> Item:
    require_role(user, *IMPORT_ROLES)
    invoice = item.invoice
    if invoice.is_locked:
        raise DomainError("Nota aprovada: os itens não mudam mais.")
    return _apply_item_changes(item, data, user)


def _apply_item_changes(item, data: dict, user):
    changes = {}
    if "action" in data:
        if data["action"] not in Item.Action.values:
            raise DomainError("Ação inválida.")
        item.action = data["action"]
        changes["action"] = item.action
    if "sku" in data:
        if data["sku"] in (None, ""):
            item.sku, item.match_method = None, Item.Match.MANUAL
            if item.action == Item.Action.LINK:
                item.action = Item.Action.CREATE
        else:
            sku = SKU.objects.select_related("product").filter(pk=data["sku"]).first()
            if sku is None:
                raise DomainError("Produto não encontrado.")
            item.sku, item.match_method, item.action = sku, Item.Match.MANUAL, Item.Action.LINK
            item.category_id = sku.product.category_id
            pack = pack_size(item.description)
            if pack and item.conversion_factor == 1 and "conversion_factor" not in data \
                    and not (item.taxes or {}).get("factor_by_user"):
                item.conversion_factor = Decimal(pack)
            if "destination" not in data:
                item.destination = store_first(sku.purpose)
        changes["sku"] = data["sku"]
    if "conversion_factor" in data:
        try:
            factor = Decimal(str(data["conversion_factor"]).replace(",", "."))
        except Exception as exc:  # noqa: BLE001
            raise DomainError("Fator de conversão inválido.") from exc
        if factor <= 0 or factor > 100000:
            raise DomainError("O fator de conversão precisa ser maior que zero.")
        item.conversion_factor = factor
        # Escolha de quem conferiu: a análise não sugere outro fator por cima dela.
        item.taxes = {**(item.taxes or {}), "factor_by_user": True}
        changes["conversion_factor"] = str(factor)
    if "destination" in data:
        if data["destination"] not in Destination.values:
            raise DomainError("Destinação inválida.")
        item.destination = store_first(data["destination"])
        changes["destination"] = item.destination
    if "category" in data:
        item.category = Category.objects.filter(pk=data["category"]).first() if data["category"] else None
        changes["category"] = data["category"]
    if "commercial_name" in data:
        item.commercial_name = str(data["commercial_name"] or "").strip()[:160]
    if "brand" in data:
        item.brand = str(data["brand"] or "").strip()[:80]
    if "manual_allocation_cents" in data:
        v = data["manual_allocation_cents"]
        item.manual_allocation_cents = int(v) if v not in (None, "") else None
    item.save()
    if changes:
        audit(user, "purchase_item_changed", item.invoice, changes={f"item {item.line}": changes})
    return item


def bulk_update(invoice: PurchaseInvoice, item_ids: list[int], data: dict, user) -> PurchaseInvoice:
    require_role(user, *IMPORT_ROLES)
    if invoice.is_locked:
        raise DomainError("Nota aprovada: os itens não mudam mais.")
    allowed = {k: v for k, v in data.items() if k in ("action", "destination", "category", "conversion_factor")}
    if not allowed:
        raise DomainError("Nada para alterar.")
    with transaction.atomic():
        for item in invoice.items.filter(pk__in=item_ids):
            _apply_item_changes(item, allowed, user)
        analyze(invoice, keep_choices=True)
    return invoice


def can_edit_issued_at(invoice: PurchaseInvoice) -> bool:
    """Data de emissão editável quando a leitura não trouxe a data ou veio do PDF (o XML é a fonte oficial)."""
    return invoice.status != PurchaseInvoice.Status.CANCELED and (invoice.issued_at is None or invoice.source == "pdf")


def update_issued_at(invoice: PurchaseInvoice, value, user) -> PurchaseInvoice:
    """Corrige a data de emissão. Só muda relatórios por período (Central de Custos); estoque, custo e contas não mudam."""
    from datetime import datetime, time

    from django.utils.dateparse import parse_date

    require_role(user, *IMPORT_ROLES)
    if not can_edit_issued_at(invoice):
        raise DomainError("A data de emissão desta nota veio do XML e não pode ser alterada.")
    day = parse_date(str(value or ""))
    if not day:
        raise DomainError("Informe a data de emissão no formato AAAA-MM-DD.")
    if day > timezone.localdate():
        raise DomainError("A data de emissão não pode ser no futuro.")
    before = invoice.issued_at
    invoice.issued_at = timezone.make_aware(datetime.combine(day, time(12)))
    invoice.save(update_fields=["issued_at", "updated_at"])
    audit(user, "purchase_invoice_issued_at_changed", invoice,
          changes={"antes": before.isoformat() if before else None, "depois": day.isoformat()})
    return invoice


def update_invoice(invoice: PurchaseInvoice, data: dict, user) -> PurchaseInvoice:
    """Rateio e custos de aquisição fora da nota (frete do CT-e etc.). A data de emissão tem regra própria."""
    require_role(user, *IMPORT_ROLES)
    if "issued_at" in data:
        update_issued_at(invoice, data["issued_at"], user)
        if set(data) == {"issued_at"}:
            return invoice
    if invoice.is_locked:
        raise DomainError("Nota aprovada: o custo só muda por estorno.")
    fields = []
    if "allocation_method" in data:
        if data["allocation_method"] not in Allocation.values:
            raise DomainError("Regra de rateio inválida.")
        invoice.allocation_method = data["allocation_method"]
        fields.append("allocation_method")
    for key in ("extra_freight_cents", "extra_other_cents"):
        if key in data:
            v = int(data[key] or 0)
            if v < 0:
                raise DomainError("Custo de aquisição não pode ser negativo.")
            setattr(invoice, key, v)
            fields.append(key)
    with transaction.atomic():
        if fields:
            invoice.save(update_fields=[*fields, "updated_at"])
            audit(user, "purchase_invoice_costs_changed", invoice, changes={k: getattr(invoice, k) for k in fields})
        analyze(invoice, keep_choices=True)
    return invoice


def create_supplier_from_invoice(invoice: PurchaseInvoice, user) -> Supplier:
    require_role(user, *IMPORT_ROLES)
    if invoice.supplier_id:
        return invoice.supplier
    sup = invoice.supplier_data or {}
    with transaction.atomic():
        supplier = None
        if sup.get("cnpj"):
            supplier = Supplier.objects.filter(cnpj=sup["cnpj"]).first()
        if supplier is None:
            supplier = Supplier.objects.create(
                legal_name=sup.get("legal_name", "")[:160], trade_name=sup.get("trade_name", "")[:160],
                cnpj=sup.get("cnpj") or None, cpf=sup.get("cpf", ""), state_registration=sup.get("state_registration", ""),
                street=sup.get("street", ""), number=sup.get("number", ""), complement=sup.get("complement", "")[:80],
                district=sup.get("district", ""), city=sup.get("city", ""), state=sup.get("state", ""),
                zip_code=sup.get("zip_code", ""), phone=sup.get("phone", "")[:20])
            audit(user, "supplier_created", supplier, reason=f"NF-e {invoice.number}")
        invoice.supplier = supplier
        invoice.save(update_fields=["supplier", "updated_at"])
        analyze(invoice, keep_choices=True)
    return supplier


# ---------------------------------------------------------------- aprovação


DEFAULT_SKU_PREFIXES = {
    "brinquedos": "BRQ", "mordedor-resistente": "MDR", "mordedor-natural": "MDN", "higiene": "HIG",
    "complemento-alimentar": "CPA", "snack-natural": "SNN", "cuidado-bem-estar": "CBE", "snack-convencional": "SNC",
    "racoes": "RAC", "acessorios": "ACS", "insumos-operacionais": "INS", "originals": "ORI",
}


def next_sku_code(category: Category) -> str:
    """Padrão de SKU (D8): PREFIXO-00001, sequência por prefixo. Trava a categoria para não gerar código repetido."""
    cat = Category.objects.select_for_update().get(pk=category.pk)
    inherited = cat.effective("sku_prefix")  # vazio na subcategoria = prefixo do departamento
    prefix = inherited or DEFAULT_SKU_PREFIXES.get(cat.slug) or "".join(w[:1] for w in slugify(cat.name).split("-") if w)[:3].upper() or "PV"
    if len(prefix) < 3:
        prefix = (prefix + slugify(cat.name).replace("-", "").upper())[:3]
    if not inherited:
        cat.sku_prefix = prefix
        cat.save(update_fields=["sku_prefix", "updated_at"])
    numbers = [int(c.split("-")[-1]) for c in SKU.objects.filter(code__regex=rf"^{prefix}-\d+$").values_list("code", flat=True)]
    n = (max(numbers) if numbers else 0) + 1
    code = f"{prefix}-{n:05d}"
    while SKU.objects.filter(code=code).exists():
        n += 1
        code = f"{prefix}-{n:05d}"
    return code


def _unique_slug(name: str) -> str:
    base = slugify(name)[:40] or "produto"
    slug, n = base, 2
    while Product.objects.filter(slug=slug).exists():
        slug, n = f"{base}-{n}", n + 1
    return slug


def _create_product(invoice, item, user) -> SKU:
    supplier = invoice.supplier
    commercial = item.destination not in NON_COMMERCIAL_DESTINATIONS
    product = Product.objects.create(
        name=item.commercial_name or suggest_name(item.description), slug=_unique_slug(item.commercial_name or item.description),
        category=item.category, brand=item.brand,
        supplier=supplier.display_name if supplier else "",
        # Rascunho (D: sem publicação automática). Insumo, brinde e uso interno não vão para a loja de qualquer forma.
        is_active=not commercial,
    )
    factor = item.conversion_factor
    unit = "1 unidade" if factor == 1 else f"1 unidade (caixa com {dec(factor)} na compra)"
    sku = SKU.objects.create(
        product=product, code=next_sku_code(item.category), unit_description=unit[:80],
        gtin=item.gtin if factor == 1 else (item.gtin_tax if item.gtin_tax != item.gtin else ""),
        ncm=item.ncm, cest=item.cest, icms_origin=item.origin, ncm_status="supplier" if item.ncm else "",
        purpose=item.destination, sellable_in_store=item.destination in STORE_PURPOSES,
        tracks_lots=bool(item.lots), cost_cents=0,
    )
    audit(user, "product_created_from_invoice", product, reason=f"NF-e {invoice.number} item {item.line}",
          changes={"sku": sku.code, "destinação": item.destination})
    return sku


def _sync_fiscal(sku: SKU, item, invoice, user) -> None:
    fields = []
    if item.ncm:
        if not sku.ncm:
            sku.ncm, sku.ncm_status = item.ncm, "supplier"
            fields += ["ncm", "ncm_status"]
        elif nfe_xml.digits(sku.ncm) != item.ncm and sku.ncm_status != "divergent":
            sku.ncm_status = "divergent"
            fields.append("ncm_status")
            raise_alert("ncm_divergent", f"NCM divergente em {sku.code}",
                        detail=f"Cadastro {sku.ncm}, NF-e {invoice.number} ({invoice.supplier}) {item.ncm}. "
                               "Confirme com o fiscal antes de emitir notas de venda.", obj=sku,
                        dedupe_key=f"ncm-divergent-{sku.pk}-{item.ncm}")
    if item.cest and not sku.cest:
        sku.cest = item.cest
        fields.append("cest")
    if item.origin is not None and sku.icms_origin is None:
        sku.icms_origin = item.origin
        fields.append("icms_origin")
    if item.gtin and not sku.gtin and item.conversion_factor == 1:
        sku.gtin = item.gtin
        fields.append("gtin")
    if item.destination != sku.purpose:
        sku.purpose = item.destination
        sku.sellable_in_store = item.destination in STORE_PURPOSES
        fields += ["purpose", "sellable_in_store"]
    if fields:
        sku.save(update_fields=[*set(fields), "updated_at"])
        audit(user, "sku_updated_from_invoice", sku, reason=f"NF-e {invoice.number}", changes={"campos": sorted(set(fields))})


def _upsert_link(invoice, item) -> None:
    if not invoice.supplier_id or item.sku_id is None:
        return
    lookup = {"supplier_id": invoice.supplier_id}
    if item.supplier_code:
        lookup["supplier_code"] = item.supplier_code
    else:
        lookup.update({"supplier_code": "", "sku_id": item.sku_id})
    SupplierProductLink.objects.update_or_create(**lookup, defaults={
        "sku_id": item.sku_id, "gtin": item.gtin, "description": item.description[:255],
        "conversion_factor": item.conversion_factor, "last_cost_cents": item.effective_unit_cents,
        "last_invoice": invoice})


def _proposal(invoice, item, user) -> dict | None:
    from apps.backoffice import product_pricing as pp
    from apps.backoffice.models import PriceProposal

    pr = item.pricing or {}
    sku = item.sku
    if not pr.get("applies") or not pr.get("suggested_price_cents") or sku is None:
        return None
    open_p = sku.price_proposals.filter(status__in=["draft", "in_review", "approved"]).first()
    if open_p:
        return {"skipped": f"já há proposta aberta (#{open_p.pk})"}
    data = {"price_cents": pr["suggested_price_cents"], "min_price_cents": pr.get("min_price_cents"),
            "cost_cents": pr.get("cost_basis_cents"), "submit": True,
            "reason": f"NF-e {invoice.number} de {invoice.supplier}: custo efetivo "
                      f"{item.effective_unit_cents / 100:.2f}, custo previsto {pr.get('cost_basis_cents', 0) / 100:.2f}. "
                      f"Regra {pr.get('rule_version')}."}
    if pr.get("member_price_cents"):
        data["member_price_cents"] = pr["member_price_cents"]
    current = {k: getattr(sku, k) for k in ("price_cents", "member_price_cents", "min_price_cents")}
    if all(current.get(k) == data.get(k, current.get(k)) for k in current):
        return {"skipped": "preços sugeridos iguais aos atuais"}
    try:
        p = pp.create_proposal(sku, data, user)
    except DomainError as exc:
        return {"skipped": exc.message}
    p.analysis = {**p.analysis, "rule_version": invoice.costing.get("pricing_rule", {}), "purchase_invoice": invoice.pk,
                  "purchase_item": item.pk}
    p.save(update_fields=["analysis"])
    # D12: desligado por padrão. Ligado pelo gestor, a proposta da nota é aprovada e publicada na hora.
    if get_setting("purchase_auto_publish_prices", False) and has_role(user, Roles.GESTOR):
        pp.act(p, "approve", user, "Atualização automática de preço ligada (Compras).")
        pp.act(p, "publish", user)
        return {"proposal_id": p.pk, "published": True}
    return {"proposal_id": p.pk}


def generate_proposals(invoice: PurchaseInvoice, user) -> dict:
    """Refaz as propostas de preço de uma nota já aprovada (ex.: itens que entraram como "só box" antes da regra nova).

    Recalcula o preço sugerido com as regras vigentes e cria proposta só onde não há outra aberta. Nada é publicado
    (D12), salvo se a publicação automática estiver ligada.
    """
    require_role(user, *IMPORT_ROLES)
    invoice = PurchaseInvoice.objects.get(pk=invoice.pk)
    if invoice.status not in (PurchaseInvoice.Status.APPROVED, PurchaseInvoice.Status.PARTIAL,
                              PurchaseInvoice.Status.RECEIVED):
        raise DomainError("Só nota aprovada gera propostas de preço por aqui: em conferência, elas saem na aprovação.")
    results = {}
    with transaction.atomic():
        ctx = pricing_context()
        for item in invoice.items.select_related("sku__product__category", "sku__stock", "category").exclude(
                action=Item.Action.IGNORE).exclude(sku=None):
            if item.destination == Destination.BOX:
                item.destination = Destination.STORE_BOX
                _sync_fiscal(item.sku, item, invoice, user)
            item.pricing = price_item(item, ctx)
            item.save(update_fields=["pricing", "destination"])
            res = _proposal(invoice, item, user)
            if res:
                results[item.line] = res
        invoice.costing = {**invoice.costing, "proposals": {**(invoice.costing.get("proposals") or {}),
                                                            **{str(k): v for k, v in results.items()}}}
        invoice.save(update_fields=["costing", "updated_at"])
        audit(user, "purchase_invoice_proposals", invoice,
              changes={"propostas": len([r for r in results.values() if "proposal_id" in r])})
    return results


def approve(invoice: PurchaseInvoice, user, *, create_supplier: bool = True) -> PurchaseInvoice:
    """Aprovação comercial e cadastral. Cria rascunhos, vínculos, propostas de preço e contas a pagar.

    Não mexe em estoque nem em custo: isso só acontece no recebimento físico (D4).
    """
    require_role(user, *IMPORT_ROLES)
    with transaction.atomic():
        invoice = PurchaseInvoice.objects.select_for_update().get(pk=invoice.pk)
        if invoice.status not in (PurchaseInvoice.Status.IN_REVIEW, PurchaseInvoice.Status.IMPORTED):
            raise DomainError(f"Nota {invoice.get_status_display().lower()} não pode ser aprovada.")
        if not invoice.supplier_id:
            if not create_supplier:
                raise DomainError("Cadastre o fornecedor antes de aprovar.")
            create_supplier_from_invoice(invoice, user)
            invoice.refresh_from_db()
        analyze(invoice, keep_choices=True)
        items = list(invoice.items.select_related("sku__product", "category").order_by("line"))
        blocking = [(i.line, x["text"]) for i in items for x in i.issues if x["level"] == "danger"]
        if blocking:
            raise DomainError("Resolva antes de aprovar: " + "; ".join(f"item {n}: {t}" for n, t in blocking[:5]),
                              code="invoice_has_blockers", data={"blockers": blocking})
        results = {}
        for item in items:
            if item.action == Item.Action.IGNORE:
                continue
            if item.action == Item.Action.CREATE:
                item.sku = _create_product(invoice, item, user)
                item.action, item.match_method = Item.Action.LINK, Item.Match.MANUAL
                item.save(update_fields=["sku", "action", "match_method"])
            else:
                _sync_fiscal(item.sku, item, invoice, user)
            _upsert_link(invoice, item)
        ctx = pricing_context()
        for item in invoice.items.select_related("sku__product__category", "sku__stock", "category").exclude(
                action=Item.Action.IGNORE):
            item.pricing = price_item(item, ctx)
            item.save(update_fields=["pricing"])
            res = _proposal(invoice, item, user)
            if res:
                results[item.line] = res
        from .payables import create_from_invoice

        payables = create_from_invoice(invoice, user)
        invoice.status = PurchaseInvoice.Status.APPROVED
        invoice.approved_by, invoice.approved_at = user, timezone.now()
        invoice.costing = {**invoice.costing, "proposals": results}
        invoice.save(update_fields=["status", "approved_by", "approved_at", "costing", "updated_at"])
        audit(user, "purchase_invoice_approved", invoice,
              changes={"propostas": len([r for r in results.values() if "proposal_id" in r]),
                       "contas_a_pagar": len(payables)})
    return invoice


def cancel(invoice: PurchaseInvoice, user, reason: str) -> PurchaseInvoice:
    require_role(user, *IMPORT_ROLES)
    reason = (reason or "").strip()
    if not reason:
        raise DomainError("Informe o motivo do cancelamento.")
    with transaction.atomic():
        invoice = PurchaseInvoice.objects.select_for_update().get(pk=invoice.pk)
        if invoice.status == PurchaseInvoice.Status.CANCELED:
            return invoice
        if invoice.receipts.filter(status="posted").exists():
            raise DomainError("Estorne os recebimentos antes de cancelar a nota.")
        if invoice.payables.filter(status=Payable.Status.PAID).exists():
            raise DomainError("A nota tem conta paga: estorne o pagamento no Financeiro antes.")
        invoice.payables.filter(status=Payable.Status.OPEN).update(status=Payable.Status.CANCELED,
                                                                   payment_note=f"Nota cancelada: {reason}"[:200])
        invoice.status = PurchaseInvoice.Status.CANCELED
        invoice.canceled_reason = reason[:500]
        invoice.save(update_fields=["status", "canceled_reason", "updated_at"])
        audit(user, "purchase_invoice_canceled", invoice, reason=reason[:500])
    return invoice


def find_skus(q: str, limit: int = 20) -> list[dict]:
    from django.db.models import Q

    qs = SKU.objects.select_related("product")
    q = (q or "").strip()
    if q:
        qs = qs.filter(Q(code__icontains=q) | Q(product__name__icontains=q) | Q(gtin=q))
    return [{"id": s.pk, "code": s.code, "name": s.display_name, "purpose": s.purpose, "cost_cents": s.cost_cents,
             "category_id": s.product.category_id} for s in qs.order_by("product__name")[:limit]]

