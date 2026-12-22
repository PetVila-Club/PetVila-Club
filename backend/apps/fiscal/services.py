"""
Emissão de NF-e de produto (modelo 55) pela Focus NFe a partir da expedição.

Uma NF-e por expedição (cada pacote que sai): pedido avulso, box do Club ou ração recorrente.
Valores:
- pedido avulso: preço cobrado de cada item, frete e descontos do pedido (crédito PetVila é forma de pagamento,
  não desconto);
- box do Club: valor do ciclo rateado entre os itens pelo critério de Configurações › Fiscal, mais o frete do ciclo;
- ração recorrente: valor do ciclo e frete do ciclo.
O cálculo e o registro de cada tentativa ficam em calculation.py.
Reenvio (troca em garantia) não é venda: fica com registro manual, decidido com o contador.
"""

from __future__ import annotations

import logging
from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction
from django.utils import timezone

from apps.core.exceptions import DomainError
from apps.core.models import OperationalAlert
from apps.core.services import Roles, audit, format_brl, raise_alert, require_role

from . import calculation, cycle_payment, danfe_layout, focusnfe
from .calculation import allocate, is_cycle  # noqa: F401 (allocate segue disponível aqui)
from .danfe_label import fit_to_label
from .models import BoxSplit, FiscalDocument, FiscalEvent, FiscalSettings

logger = logging.getLogger(__name__)

ISSUE_ROLES = (Roles.GESTOR, Roles.FINANCEIRO, Roles.OPERACAO)
CANCEL_ROLES = (Roles.GESTOR, Roles.FINANCEIRO)
HOMOLOG_NAME = "NF-E EMITIDA EM AMBIENTE DE HOMOLOGACAO - SEM VALOR FISCAL"


def _digits(value) -> str:
    return "".join(ch for ch in str(value or "") if ch.isdigit())


def _money(cents: int) -> float:
    return float((Decimal(int(cents)) / 100).quantize(Decimal("0.01")))


# ---------------------------------------------------------------- montagem da nota


def problems(doc: FiscalDocument) -> list[str]:
    """O que falta para emitir: aparece no /admin antes do botão."""
    issues: list[str] = []
    if not focusnfe.configured():
        issues.append("Emissor não configurado no servidor (FOCUS_NFE_TOKEN no .env).")
    cfg = FiscalSettings.load()
    if len(_digits(cfg.cnpj)) != 14:
        issues.append("CNPJ do emitente nas regras da NF-e (Configurações › Fiscal).")
    shipment = doc.shipment
    if shipment.kind == "resend":
        issues.append("Reenvio não é venda: registre a nota à mão, como o contador orientar.")
        return issues
    a = shipment.shipping_address or {}
    missing = [label for key, label in (("street", "rua"), ("district", "bairro"), ("city", "cidade"), ("state", "UF"),
                                        ("cep", "CEP")) if not str(a.get(key) or "").strip()]
    if missing:
        issues.append("Endereço de entrega sem " + ", ".join(missing) + ".")
    if len(_digits(shipment.user.cpf)) != 11:
        issues.append(f"CPF do cliente ({shipment.user.email}).")
    no_ncm = sorted({line.sku.code for line in shipment.lines.select_related("sku") if len(_digits(line.sku.ncm)) != 8})
    if no_ncm:
        issues.append("NCM (8 dígitos) nos produtos: " + ", ".join(no_ncm) + ".")
    if is_cycle(shipment):
        payment = cycle_payment.resolve(shipment.cycle, doc.payment_form_override)
        if payment.problem:
            issues.append(payment.problem)
    if shipment.kind == "kit":
        issues += _split_problems(doc)
    return issues


def _split_problems(doc: FiscalDocument) -> list[str]:
    data, _, _ = calculation.for_issue(doc, focusnfe.environment())
    if data["missing"]:
        return ["Preço de referência dos produtos: " + ", ".join(data["missing"]) + ". O rateio do box está por preço "
                "de referência e eles não têm preço público na loja. O gestor cadastra o valor aprovado pela contadora "
                "em Configurações › Fiscal."]
    if data["price_cents"] and any(row["cents"] == 0 for row in data["lines"]):
        return ["Há item do box com valor zero no rateio. Confira a referência ou o custo dos produtos."]
    return []


def review_reasons(doc: FiscalDocument) -> list[str]:
    """Situações em que o valor pago pode não ser o da nota: a emissão automática para e alguém confere antes."""
    from apps.subscriptions.models import BoxChange

    shipment = doc.shipment
    if not is_cycle(shipment):
        return []
    out: list[str] = []
    cycle = shipment.cycle
    found = cycle_payment.resolve(cycle, doc.payment_form_override)
    expected = cycle.price_cents + cycle.shipping_cents
    if found.paid_cents is not None and found.paid_cents != expected:
        out.append(f"O Asaas confirmou {format_brl(found.paid_cents)}, mas o ciclo (mensalidade e frete) soma {format_brl(expected)}. "
                   "A nota sai com o valor do ciclo. Confira se houve juros, desconto ou mudança de valor.")
    change = BoxChange.objects.filter(subscription_id=cycle.subscription_id, effective_cycle_number=cycle.number,
                                      status=BoxChange.Status.APPLIED, adjustment_cents__gt=0).first()
    if change:
        out.append(f"Este ciclo teve troca de box com diferença de {format_brl(change.adjustment_cents)} "
                   f"({change.get_adjustment_display().lower()}), que não está no valor da nota. Confirme com a contadora.")
    elif found.payment and found.payment.refunded_cents:
        out.append(f"A cobrança deste ciclo teve estorno parcial de {format_brl(found.payment.refunded_cents)}, que não está no "
                   "valor da nota. Confirme com a contadora.")
    if cycle.shipping_cents and FiscalSettings.load().freight_mode == 9:
        out.append("O ciclo tem frete cobrado, mas a regra da NF-e está como \"Sem frete\".")
    return out


def notices(doc: FiscalDocument) -> list[str]:
    """Avisos que não bloqueiam a emissão, mas pedem conferência (compras via NF-e, 13/12/2026)."""
    out: list[str] = review_reasons(doc)
    lines = list(doc.shipment.lines.select_related("sku"))
    non_sale = sorted({line.sku.code for line in lines if line.sku.purpose in ("promo", "internal", "operational")})
    if non_sale:
        out.append("Itens de brinde ou uso interno no envio (" + ", ".join(non_sale) + "): eles entram na nota como os "
                   "demais. Se forem bonificação, confirme o CFOP com o contador antes de emitir.")
    divergent = sorted({line.sku.code for line in lines if line.sku.ncm_status == "divergent"})
    if divergent:
        out.append("NCM diferente do informado pelo fornecedor em: " + ", ".join(divergent) + ". Confira o cadastro.")
    unchecked = sorted({line.sku.code for line in lines if line.sku.ncm_status == "supplier"})
    if unchecked:
        out.append("NCM ainda não validado (veio da nota do fornecedor): " + ", ".join(unchecked) + ".")
    return out


SPLIT_TEXT = {BoxSplit.COST: "ao custo de cada um", BoxSplit.REFERENCE: "ao preço de referência de cada um"}


def box_info(shipment, criterion: str) -> str:
    """Texto do box nas informações complementares, com o critério usado no rateio desta nota."""
    if shipment.kind != "kit" or not shipment.cycle_id:
        return ""
    cycle = shipment.cycle
    plan = cycle.plan or getattr(cycle.subscription, "plan", None)
    name = plan.name if plan else "PetVila Club"
    return (f"Box {name} da assinatura PetVila Club: o valor do ciclo foi distribuído entre os produtos enviados "
            f"proporcionalmente {SPLIT_TEXT[criterion]}.")


def build_payload(doc: FiscalDocument, data: dict | None = None) -> dict:
    """Corpo da NF-e. `data` é o cálculo dos valores (calculation.compute ou o registro de uma tentativa anterior)."""
    cfg = FiscalSettings.load()
    shipment = doc.shipment
    user = shipment.user
    a = shipment.shipping_address or {}
    state = str(a.get("state", "")).strip().upper()
    interstate = state != cfg.state.upper()
    cfop = cfg.cfop_interstate if interstate else cfg.cfop_internal
    if data is None:
        data = calculation.for_issue(doc, focusnfe.environment())[0]
    if data["missing"]:
        raise DomainError("Produtos sem preço de referência: " + ", ".join(data["missing"]) + ".", code="fiscal_incomplete")
    form = data["payment"]["form"]
    items = []
    for n, (line, row) in enumerate(zip(calculation.shipment_lines(shipment), data["lines"], strict=True), start=1):
        cents, item_freight, item_discount = row["cents"], row["freight_cents"], row["discount_cents"]
        unit = (Decimal(cents) / 100 / line.quantity).quantize(Decimal("0.0000000001"), rounding=ROUND_HALF_UP)
        origin = line.sku.icms_origin if line.sku.icms_origin is not None else cfg.default_origin
        item = {
            "numero_item": n, "codigo_produto": line.sku_code, "descricao": line.product_name[:120],
            "cfop": cfop, "codigo_ncm": _digits(line.sku.ncm), "unidade_comercial": cfg.commercial_unit,
            "quantidade_comercial": line.quantity, "valor_unitario_comercial": float(unit),
            "unidade_tributavel": cfg.commercial_unit, "quantidade_tributavel": line.quantity,
            "valor_unitario_tributavel": float(unit), "valor_bruto": _money(cents), "inclui_no_total": 1,
            "icms_origem": origin, "icms_situacao_tributaria": cfg.icms_cst,
            "pis_situacao_tributaria": cfg.pis_cst, "cofins_situacao_tributaria": cfg.cofins_cst,
        }
        if item_freight:
            item["valor_frete"] = _money(item_freight)
        if item_discount:
            item["valor_desconto"] = _money(item_discount)
        items.append(item)
    total = data["total_cents"]
    name = (a.get("recipient") or user.full_name or user.email)[:60]
    if focusnfe.environment() != "producao":
        name = HOMOLOG_NAME
    reference = shipment.order.number if shipment.order_id else (shipment.cycle.code if shipment.cycle_id else "")
    info = " ".join(part for part in [cfg.additional_info.strip(), box_info(shipment, data["criterion"]),
                                      f"Pedido {reference} · {shipment.number}."] if part)
    payment = {"forma_pagamento": form, "valor_pagamento": _money(total)}
    if form in cycle_payment.CARD_FORMS:
        payment["tipo_integracao"] = 2  # pagamento não integrado ao emissor (cartão processado pelo Asaas)
    now = timezone.localtime()
    return {
        "natureza_operacao": cfg.nature_of_operation, "data_emissao": now.isoformat(timespec="seconds"),
        "data_entrada_saida": now.isoformat(timespec="seconds"), "tipo_documento": 1, "finalidade_emissao": 1,
        "local_destino": 2 if interstate else 1, "consumidor_final": 1, "presenca_comprador": 2,
        "cnpj_emitente": _digits(cfg.cnpj), "regime_tributario_emitente": cfg.tax_regime,
        "nome_destinatario": name, "cpf_destinatario": _digits(user.cpf),
        "indicador_inscricao_estadual_destinatario": 9,
        "logradouro_destinatario": str(a.get("street", "")).strip()[:60],
        "numero_destinatario": str(a.get("number", "")).strip()[:60] or "S/N",
        "complemento_destinatario": str(a.get("complement", "")).strip()[:60],
        "bairro_destinatario": str(a.get("district", "")).strip()[:60],
        "municipio_destinatario": str(a.get("city", "")).strip()[:60], "uf_destinatario": state,
        "cep_destinatario": _digits(a.get("cep")), "pais_destinatario": "Brasil",
        "telefone_destinatario": _digits(user.phone) or None, "email_destinatario": user.email,
        "modalidade_frete": cfg.freight_mode, "items": items, "formas_pagamento": [payment],
        "informacoes_adicionais_contribuinte": info[:2000],
    }


# ---------------------------------------------------------------- emissão, consulta e cancelamento


def _reset_for_new_environment(doc: FiscalDocument) -> None:
    """Nota de teste (homologação) não vale em produção: a expedição recebe uma nota nova."""
    doc.status = FiscalDocument.Status.PENDING
    doc.number = doc.series = doc.access_key = doc.file_url = doc.xml_url = ""
    doc.provider_status = doc.provider_message = doc.rejection_reason = ""
    doc.issued_at = None


def make_ref(doc: FiscalDocument) -> str:
    return f"pv{doc.pk}" if doc.attempts <= 1 else f"pv{doc.pk}n{doc.attempts}"


def issue(doc: FiscalDocument, *, actor=None, system: bool = False) -> FiscalDocument:
    if not system:
        require_role(actor, *ISSUE_ROLES)
    env = focusnfe.environment()
    with transaction.atomic():
        doc = FiscalDocument.objects.select_for_update().select_related("shipment__user").get(pk=doc.pk)
        if doc.provider_environment and doc.provider_environment != env:
            _reset_for_new_environment(doc)
            doc.attempts += 1  # outro token, mas uma referência nova evita confusão nos registros
        if doc.status == FiscalDocument.Status.AUTHORIZED:
            raise DomainError("Esta NF-e já está autorizada.")
        if doc.status == FiscalDocument.Status.PROCESSING:
            raise DomainError("Esta NF-e já está em processamento. Use Atualizar para ver o resultado.")
        if doc.status in (FiscalDocument.Status.CANCELED, FiscalDocument.Status.NOT_REQUIRED):
            raise DomainError("Documento cancelado ou dispensado não é reemitido. Crie um novo documento fiscal.")
        issues = problems(doc)
        if issues:
            raise DomainError("Antes de emitir, falta: " + " ".join(issues), code="fiscal_incomplete")
        if doc.shipment.status in ("shipped", "delivered", "canceled"):
            raise DomainError("Expedição já enviada ou cancelada: registre a nota à mão.")
        data, sig, base = calculation.for_issue(doc, env)
        payload = build_payload(doc, data)
        if not doc.provider_ref or doc.provider_environment != env:
            doc.attempts = max(doc.attempts, 1)
            doc.provider_ref = make_ref(doc)
        doc.procedure = FiscalDocument.Procedure.PROVIDER
        doc.document_type = "NF-e"
        doc.provider_environment = env
        doc.amount_cents = int(round(sum(i["valor_bruto"] + i.get("valor_frete", 0) - i.get("valor_desconto", 0)
                                         for i in payload["items"]) * 100))
        doc.updated_by = actor if actor and getattr(actor, "is_authenticated", False) else None
        doc.save()
        calculation.record(doc, data=data, sig=sig, base=base, environment=env, payload=payload, actor=actor)
    try:
        response = focusnfe.get_client().issue(doc.provider_ref, payload)
    except focusnfe.FocusNFeError as exc:
        if exc.status == 422 and isinstance(exc.payload, dict) and exc.payload.get("codigo") in (
                "already_processed", "pending_operation"):
            return sync(doc)
        doc.provider_message = exc.message
        doc.save(update_fields=["provider_message", "updated_at"])
        raise DomainError(f"Focus NFe: {exc.message}", status_code=502) from exc
    apply_status(doc, response)
    audit(actor if not system else None, "nfe_issue_requested", doc,
          changes={"ref": doc.provider_ref, "environment": env, "status": doc.status})
    return doc


def set_payment_form(doc: FiscalDocument, *, actor, form: str, note: str) -> FiscalDocument:
    """Registra o meio de pagamento conferido à mão, quando a cobrança do ciclo não o identifica com segurança."""
    require_role(actor, *CANCEL_ROLES)
    form, note = str(form or "").strip(), str(note or "").strip()
    if form not in cycle_payment.MANUAL_FORMS:
        raise DomainError("Escolha o meio de pagamento conferido.")
    if not 10 <= len(note) <= 255:
        raise DomainError("Escreva como o meio foi conferido (10 a 255 caracteres).")
    with transaction.atomic():
        doc = FiscalDocument.objects.select_for_update().get(pk=doc.pk)
        if not is_cycle(doc.shipment) or doc.status not in (FiscalDocument.Status.PENDING, FiscalDocument.Status.REJECTED):
            raise DomainError("O meio de pagamento só é registrado em nota de box ou ração recorrente ainda não emitida.")
        found = cycle_payment.resolve(doc.shipment.cycle)
        if not found.can_override:
            raise DomainError(found.problem or f"A cobrança do ciclo já identifica o meio: {found.label}.")
        before = doc.payment_form_override
        doc.payment_form_override, doc.payment_form_note, doc.updated_by = form, note, actor
        doc.save(update_fields=["payment_form_override", "payment_form_note", "updated_by", "updated_at"])
        audit(actor, "nfe_payment_form_set", doc, reason=note, changes={"payment_form": [before, form]})
    return doc


def sync(doc: FiscalDocument) -> FiscalDocument:
    if not doc.provider_ref:
        raise DomainError("Esta nota não foi emitida pelo emissor integrado.")
    try:
        data = focusnfe.get_client().get(doc.provider_ref)
    except focusnfe.FocusNFeError as exc:
        raise DomainError(f"Focus NFe: {exc.message}", status_code=502) from exc
    apply_status(doc, data)
    return doc


def cancel(doc: FiscalDocument, *, actor, reason: str) -> FiscalDocument:
    require_role(actor, *CANCEL_ROLES)
    reason = (reason or "").strip()
    if not 15 <= len(reason) <= 255:
        raise DomainError("A justificativa do cancelamento precisa ter de 15 a 255 caracteres (regra da SEFAZ).")
    if doc.status != FiscalDocument.Status.AUTHORIZED or not doc.provider_ref:
        raise DomainError("Só NF-e autorizada pelo emissor integrado pode ser cancelada por aqui.")
    if doc.shipment.status in ("shipped", "delivered"):
        raise DomainError("O pacote já saiu com esta nota. Cancelar agora exige devolução: fale com o contador.")
    if doc.shipment.label_registered_at and doc.shipment.label_provider == "melhorenvio" and \
            doc.shipment.label_external_status not in ("canceled", "cancelled"):
        raise DomainError("Cancele a etiqueta do Melhor Envio antes: ela foi comprada com a chave desta nota.")
    try:
        data = focusnfe.get_client().cancel(doc.provider_ref, reason)
    except focusnfe.FocusNFeError as exc:
        raise DomainError(f"Focus NFe: {exc.message}", status_code=502) from exc
    if data.get("status") != "cancelado":
        raise DomainError(f"SEFAZ não cancelou: {data.get('mensagem_sefaz') or data.get('status') or 'sem resposta'}")
    apply_status(doc, data)
    doc.decision_note = f"Cancelada: {reason}"
    doc.updated_by = actor
    doc.save(update_fields=["decision_note", "updated_by", "updated_at"])
    audit(actor, "nfe_canceled", doc, reason=reason)
    return doc


def apply_status(doc: FiscalDocument, data: dict) -> FiscalDocument:
    was_authorized = doc.status == FiscalDocument.Status.AUTHORIZED
    status = str(data.get("status") or "")
    doc.provider_status = status
    message = data.get("mensagem_sefaz") or ""
    erros = [e.get("mensagem", "") for e in data.get("erros") or [] if isinstance(e, dict)]
    if erros:
        message = "; ".join([m for m in [message, *erros] if m])
    doc.provider_message = message[:2000]
    if status == "processando_autorizacao":
        doc.status = FiscalDocument.Status.PROCESSING
    elif status == "autorizado":
        doc.status = FiscalDocument.Status.AUTHORIZED
        doc.access_key = _digits(data.get("chave_nfe"))
        doc.number = str(data.get("numero") or "")[:20]
        doc.series = str(data.get("serie") or "")[:5]
        doc.file_url = focusnfe.file_url(data.get("caminho_danfe"))[:500]
        doc.xml_url = focusnfe.file_url(data.get("caminho_xml_nota_fiscal"))[:500]
        doc.issued_at = doc.issued_at or timezone.now()
        doc.rejection_reason = ""
    elif status in ("erro_autorizacao", "denegado"):
        doc.status = FiscalDocument.Status.REJECTED
        doc.rejection_reason = (message or status)[:1000]
        raise_alert(OperationalAlert.Kind.INTEGRATION, f"NF-e rejeitada na expedição {doc.shipment.number}",
                    detail=f"{doc.rejection_reason} Corrija e emita de novo na Expedição.", obj=doc.shipment,
                    dedupe_key=f"nfe-rejected:{doc.pk}:{doc.provider_ref}")
    elif status == "cancelado":
        doc.status = FiscalDocument.Status.CANCELED
    doc.save()
    if doc.status == FiscalDocument.Status.AUTHORIZED and not was_authorized:
        # Nota autorizada: compra a etiqueta e manda para a impressora, se a expedição estiver no automático.
        from apps.logistics.printing import after_invoice_authorized

        shipment_id = doc.shipment_id
        transaction.on_commit(lambda: after_invoice_authorized(shipment_id))
    return doc


def has_danfe_label(doc: FiscalDocument) -> bool:
    """A DANFE Simplificada só existe para NF-e autorizada emitida pela Focus, no ambiente do token atual."""
    return bool(doc.status == FiscalDocument.Status.AUTHORIZED and doc.provider_ref and focusnfe.configured()
                and doc.provider_environment == focusnfe.environment())


def danfe_label_document(shipment) -> FiscalDocument | None:
    """A nota do envio que tem DANFE Simplificada para imprimir (a mais recente)."""
    docs = shipment.fiscal_documents.filter(status=FiscalDocument.Status.AUTHORIZED).order_by("-pk")
    return next((doc for doc in docs if has_danfe_label(doc)), None)


def danfe_label(doc: FiscalDocument) -> bytes:
    """PDF 10x15 da DANFE Simplificada, a partir da nota já autorizada.

    O layout é o nosso, desenhado do XML; se não der (XML fora do ar, por exemplo), usa o PDF da Focus ampliado.
    """
    if not has_danfe_label(doc):
        raise DomainError("A DANFE simplificada só existe para NF-e autorizada e emitida pela Focus NFe.")
    client = focusnfe.get_client()
    try:
        if not doc.xml_url:
            raise danfe_layout.LayoutError("nota sem endereço do XML")
        return danfe_layout.render(client.download(doc.xml_url), access_key=doc.access_key,
                                   reference=f"Envio {doc.shipment.number}")
    except Exception:  # a DANFE da Focus também serve; nunca deixa o pacote sem o documento
        logger.exception("DANFE própria não montada na nota %s; usando a da Focus", doc.pk)
    try:
        content = client.danfe_label(doc.provider_ref)
    except focusnfe.FocusNFeError as exc:
        raise DomainError(f"A Focus NFe não entregou a DANFE simplificada: {exc.message}", status_code=502) from exc
    if not content.lstrip().startswith(b"%PDF"):
        raise DomainError("A Focus NFe não devolveu um PDF para a DANFE simplificada. Tente de novo em instantes.",
                          status_code=502)
    return fit_to_label(content)


def auto_issue(shipment_id: int) -> None:
    """Chamado depois da conferência sem divergência, se a emissão automática estiver ligada."""
    if not focusnfe.configured() or not FiscalSettings.load().auto_issue:
        return
    doc = FiscalDocument.objects.filter(shipment_id=shipment_id, status__in=[FiscalDocument.Status.PENDING]).first()
    if doc is None:
        return
    try:
        reasons = review_reasons(doc)
        if reasons:
            raise DomainError("Confira antes de emitir: " + " ".join(reasons))
        issue(doc, system=True)
    except DomainError as exc:
        raise_alert(OperationalAlert.Kind.INTEGRATION, f"NF-e não emitida sozinha na expedição {doc.shipment.number}",
                    detail=f"{exc.message} Emita pela Expedição depois de corrigir.", obj=doc.shipment,
                    dedupe_key=f"nfe-auto:{doc.pk}")
    except Exception:  # nunca derruba a conferência
        logger.exception("Falha inesperada na emissão automática da NF-e")


def sync_processing() -> dict:
    """Rotina: consulta notas paradas em processamento (webhook perdido)."""
    result = {"checked": 0, "failed": 0}
    if not focusnfe.configured():
        return result
    limit = timezone.now() - timedelta(minutes=2)
    for doc in FiscalDocument.objects.filter(status=FiscalDocument.Status.PROCESSING, updated_at__lte=limit) \
            .exclude(provider_ref="")[:100]:
        result["checked"] += 1
        try:
            sync(doc)
        except DomainError:
            result["failed"] += 1
    return result


def handle_webhook(payload: dict) -> FiscalEvent:
    """O aviso só diz qual nota mudou; a situação vem da consulta à API (não confiamos no corpo)."""
    ref = str(payload.get("ref") or "")[:60]
    event = FiscalEvent.objects.create(ref=ref, status=str(payload.get("status") or "")[:40], payload=payload)
    doc = FiscalDocument.objects.filter(provider_ref=ref).order_by("-pk").first() if ref else None
    if doc is None:
        event.error = "Nota não encontrada"
        event.save(update_fields=["error"])
        return event
    event.document = doc
    try:
        sync(doc)
    except DomainError as exc:
        event.error = exc.message[:255]
    event.save(update_fields=["document", "error"])
    return event
