"""Produtos sob demanda (rações, 18/12/2026): oferta do fornecedor, disponibilidade, publicação e abastecimento.

Regras:
- SKU sob demanda vende pela disponibilidade comercial confirmada e por um fornecedor disponível com custo. Nunca por
  saldo fictício; o estoque físico da PetVila não é consultado nem baixado na venda.
- Pagamento confirmado gera UMA necessidade de compra por linha do pedido (OneToOne): webhooks repetidos não duplicam.
- O recebimento físico entra no estoque (lote, validade, custo real) e fica reservado ao pedido de origem pela mesma
  chave de reserva da expedição, então não pode ser vendido a outro cliente. A expedição só começa com todos os itens
  sob demanda do pedido liberados.
- Problema com o fornecedor nunca troca fórmula, marca ou peso sozinho: avisa a equipe e oferece fornecedor
  alternativo ou o cancelamento/estorno que já existe.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from hashlib import sha256

from django.db import transaction
from django.db.models import Prefetch
from django.utils import timezone

from apps.catalog.models import SKU, CommercialStatus, Product, SupplyMode
from apps.core.exceptions import DomainError
from apps.core.models import OperationalAlert
from apps.core.services import audit, get_setting, raise_alert
from apps.inventory import services as stock

from .models import LeadUnit, Supplier, SupplierCostChange, SupplierProductLink, SupplyRequest

S = SupplyRequest.Status
DEFAULT_PREP_DAYS = 1


def prep_days() -> int:
    """Dias úteis de preparação na PetVila depois que a ração chega do fornecedor."""
    try:
        return max(0, int(get_setting("on_demand_prep_days", DEFAULT_PREP_DAYS)))
    except (TypeError, ValueError):
        return DEFAULT_PREP_DAYS


def add_business_days(start: datetime, days: int) -> datetime:
    current = start
    added = 0
    while added < days:
        current += timedelta(days=1)
        if current.weekday() < 5:
            added += 1
    return current


def extra_days_for(skus) -> int:
    """Dias úteis que os itens sob demanda somam ao prazo da entrega: maior prazo de fornecedor + preparação.
    Zero quando não há item sob demanda (pedido só de estoque próprio fica igual)."""
    leads = [s.supply_lead_days() for s in skus if s.on_demand]
    leads = [d for d in leads if d is not None]
    if not leads:
        return 0
    return max(leads) + prep_days()


# ---------------------------------------------------------------- oferta do fornecedor


def _int_or_none(value, label: str):
    if value in (None, ""):
        return None
    try:
        v = int(value)
    except (TypeError, ValueError) as exc:
        raise DomainError(f"{label}: valor inválido.") from exc
    if v < 0:
        raise DomainError(f"{label}: não pode ser negativo.")
    return v


def sync_sku_cost(sku: SKU) -> None:
    """Custo do SKU sob demanda = custo efetivo do fornecedor que atende (custo + frete de abastecimento).
    Só vale para vendas novas: a linha do pedido guarda o custo do momento da venda."""
    if not sku.on_demand:
        return
    sku = SKU.objects.prefetch_related("supplier_links").get(pk=sku.pk)
    offer = sku.supply_offer()
    if offer is None or offer.effective_cost_cents is None:
        return
    if sku.cost_cents != offer.effective_cost_cents or sku.last_cost_cents != offer.cost_cents:
        SKU.objects.filter(pk=sku.pk).update(cost_cents=offer.effective_cost_cents, last_cost_cents=offer.cost_cents,
                                             updated_at=timezone.now())
        from apps.catalog.member_pricing import apply_to

        apply_to(SKU.objects.filter(pk=sku.pk), reason="Custo do fornecedor mudou")


@transaction.atomic
def save_offer(sku: SKU, data: dict, actor, link: SupplierProductLink | None = None) -> SupplierProductLink:
    """Cria ou altera o vínculo SKU × fornecedor com a oferta comercial. Custo alterado vai para o histórico."""
    if link is None:
        supplier = Supplier.objects.filter(pk=data.get("supplier_id")).first()
        if supplier is None:
            raise DomainError("Escolha o fornecedor (Compras › Fornecedores).")
        code = (data.get("supplier_code") or "").strip()
        if code:
            existing = SupplierProductLink.objects.filter(supplier=supplier, supplier_code=code).first()
            if existing and existing.sku_id != sku.pk:
                raise DomainError(f"O código {code} deste fornecedor já está ligado ao SKU {existing.sku.code}.")
            link = existing
        if link is None:
            link = SupplierProductLink(supplier=supplier, sku=sku, supplier_code=code)
    elif link.sku_id != sku.pk:
        raise DomainError("Este vínculo é de outro SKU.")
    before = (link.cost_cents, link.inbound_freight_cents) if link.pk else (None, 0)

    if "supplier_code" in data and link.pk:
        code = (data.get("supplier_code") or "").strip()
        clash = SupplierProductLink.objects.filter(supplier=link.supplier, supplier_code=code).exclude(pk=link.pk)
        if code and clash.exists():
            raise DomainError(f"O código {code} deste fornecedor já está em outro SKU.")
        link.supplier_code = code
    if "cost_cents" in data:
        link.cost_cents = _int_or_none(data.get("cost_cents"), "Custo de aquisição")
    if "inbound_freight_cents" in data:
        link.inbound_freight_cents = _int_or_none(data.get("inbound_freight_cents"), "Frete de abastecimento") or 0
    if "lead_time_value" in data:
        lead = _int_or_none(data.get("lead_time_value"), "Prazo de fornecimento")
        if lead is None or lead <= 0:
            raise DomainError("Informe o prazo de fornecimento (ex.: 72 horas).")
        link.lead_time_value = lead
    if "lead_time_unit" in data:
        if data["lead_time_unit"] not in LeadUnit.values:
            raise DomainError("Prazo em horas ou em dias.")
        link.lead_time_unit = data["lead_time_unit"]
    if "lead_time_business" in data:
        link.lead_time_business = bool(data["lead_time_business"])
    for key in ("available", "is_active"):
        if key in data:
            setattr(link, key, bool(data[key]))
    if "min_order_qty" in data:
        link.min_order_qty = _int_or_none(data.get("min_order_qty"), "Pedido mínimo")
    if "commercial_terms" in data:
        link.commercial_terms = (data.get("commercial_terms") or "")[:300]
    if "description" in data:
        link.description = (data.get("description") or "")[:255]
    if "gtin" in data:
        link.gtin = (data.get("gtin") or "")[:14]

    has_primary = SupplierProductLink.objects.filter(sku=sku, is_primary=True, is_active=True).exclude(pk=link.pk).exists()
    wants_primary = bool(data.get("is_primary")) if "is_primary" in data else (link.is_primary or not has_primary)
    if wants_primary and link.is_active:
        SupplierProductLink.objects.filter(sku=sku, is_primary=True).exclude(pk=link.pk).update(is_primary=False)
        link.is_primary = True
    else:
        link.is_primary = False

    cost_changed = (link.cost_cents, link.inbound_freight_cents) != before
    if cost_changed:
        link.cost_updated_at = timezone.now()
        link.cost_updated_by = actor if getattr(actor, "is_authenticated", False) else None
    link.save()
    if cost_changed:
        SupplierCostChange.objects.create(link=link, before_cents=before[0], after_cents=link.cost_cents,
                                          freight_before_cents=before[1] or 0,
                                          freight_after_cents=link.inbound_freight_cents or 0,
                                          reason=(data.get("reason") or "")[:255],
                                          actor=actor if getattr(actor, "is_authenticated", False) else None)
    sync_sku_cost(sku)
    audit(actor, "supplier_offer_saved", sku, changes={"link": link.pk, "supplier": link.supplier_id,
                                                        "cost_cents": link.cost_cents, "primary": link.is_primary,
                                                        "available": link.available})
    return link


@transaction.atomic
def set_commercial_status(skus, status: str, actor, note: str = "") -> int:
    """Atualização manual (um ou vários SKUs) da disponibilidade comercial. Registra data e responsável."""
    if status not in CommercialStatus.values:
        raise DomainError("Disponibilidade inválida.")
    now = timezone.now()
    count = 0
    for sku in skus:
        if not sku.on_demand:
            raise DomainError(f"{sku.code} é de estoque próprio: a disponibilidade dele vem do saldo físico.")
        if status == CommercialStatus.AVAILABLE:
            fresh = SKU.objects.prefetch_related("supplier_links").get(pk=sku.pk)
            if fresh.supply_offer() is None:
                raise DomainError(f"{sku.code}: vincule um fornecedor disponível e com custo antes de liberar a venda.")
        sku.commercial_status = status
        sku.commercial_status_at = now
        sku.commercial_status_by = actor if getattr(actor, "is_authenticated", False) else None
        fields = ["commercial_status", "commercial_status_at", "commercial_status_by", "updated_at"]
        if note:
            sku.supply_notes = note[:300]
            fields.append("supply_notes")
        sku.save(update_fields=fields)
        audit(actor, "sku_commercial_status", sku, reason=note, changes={"status": status})
        count += 1
    return count


# ---------------------------------------------------------------- publicação


def publish_problems(product: Product) -> list[str]:
    """O que falta para publicar um produto sob demanda. Nada aqui é preenchido sozinho (preço, custo, EAN etc.)."""
    problems = []
    if not product.name.strip():
        problems.append("nome")
    if not product.brand.strip():
        problems.append("marca")
    if not product.category.visible_in_store:
        problems.append("categoria exibida na loja")
    skus = [s for s in product.skus.all() if s.is_active]
    if not skus:
        problems.append("pelo menos um peso (variação) ativo")
    ready = 0
    for s in skus:
        missing = []
        if not s.price_cents:
            missing.append("preço de venda")
        if not s.net_weight_g:
            missing.append("peso líquido")
        if not s.weight_g:
            missing.append("peso bruto")
        if s.on_demand:
            offer = s.supply_offer()
            if offer is None:
                missing.append("fornecedor disponível com custo")
        if missing:
            problems.append(f"{s.code}: " + ", ".join(missing))
        else:
            ready += 1
    if skus and not ready:
        problems.append("nenhum peso está pronto para venda")
    return problems


def _product_qs():
    return Product.objects.select_related("category__parent").prefetch_related(
        Prefetch("skus", queryset=SKU.objects.prefetch_related("supplier_links")))


@transaction.atomic
def set_published(product: Product, published: bool, actor) -> Product:
    product = _product_qs().get(pk=product.pk)
    if published:
        problems = publish_problems(product)
        if problems:
            raise DomainError("Antes de publicar, complete: " + "; ".join(problems) + ".", code="publish_blocked",
                              data={"problems": problems})
    product.is_active = published
    product.save(update_fields=["is_active", "updated_at"])
    audit(actor, "product_published" if published else "product_unpublished", product)
    return product


# ---------------------------------------------------------------- necessidade de compra


def _note(req: SupplyRequest, actor, text: str) -> None:
    name = (getattr(actor, "full_name", "") or getattr(actor, "email", "")) if actor else "Sistema"
    req.history = [*(req.history or []), {"at": timezone.now().isoformat(), "by": name, "text": text[:300]}]


def _new_request(*, sku: SKU, quantity: int, reserve_key: str, sold_at, **links) -> SupplyRequest:
    offer = sku.supply_offer()
    due = add_business_days(sold_at, offer.lead_time_days) if offer else None
    req = SupplyRequest(sku=sku, quantity=quantity, reserve_key=reserve_key, sold_at=sold_at, due_at=due,
                        supplier=offer.supplier if offer else None, supplier_link=offer,
                        supplier_code=offer.supplier_code if offer else "",
                        expected_unit_cost_cents=offer.effective_cost_cents if offer else sku.cost_cents or None,
                        **links)
    _note(req, None, "Necessidade de compra criada com o pagamento confirmado.")
    if offer is None:
        req.status = S.PROBLEM
        req.problem = SupplyRequest.Problem.SUPPLIER_OUT
        req.problem_note = "Nenhum fornecedor disponível no momento da venda."
    req.save()
    if offer is None:
        _raise_problem_alert(req)
    return req


def create_for_order(order) -> list[SupplyRequest]:
    """Chamado quando o pagamento do pedido é confirmado. Idempotente: uma necessidade por linha, para sempre."""
    out = []
    lines = order.lines.select_related("sku").prefetch_related("sku__supplier_links")
    for line in lines:
        if not line.sku.on_demand:
            continue
        with transaction.atomic():
            existing = SupplyRequest.objects.select_for_update().filter(order_line=line).first()
            if existing:
                out.append(existing)
                continue
            out.append(_new_request(sku=line.sku, quantity=line.quantity, reserve_key=line.reserve_key,
                                    sold_at=order.paid_at or timezone.now(), order=order, order_line=line))
    return out


def create_for_food_cycle(cycle, sku: SKU, quantity: int, reserve_key: str) -> SupplyRequest:
    """Ração recorrente (assinatura FOOD) de um SKU sob demanda: compra no fornecedor em vez de reservar estoque."""
    with transaction.atomic():
        existing = SupplyRequest.objects.select_for_update().filter(food_cycle=cycle).first()
        if existing:
            return existing
        sku = SKU.objects.prefetch_related("supplier_links").get(pk=sku.pk)
        return _new_request(sku=sku, quantity=quantity, reserve_key=reserve_key,
                            sold_at=cycle.paid_at or timezone.now(), food_cycle=cycle)


def _raise_problem_alert(req: SupplyRequest) -> None:
    ref = req.order.number if req.order_id else (req.food_cycle.code if req.food_cycle_id else "")
    raise_alert(OperationalAlert.Kind.STOCKOUT, f"Problema no abastecimento de {req.sku.code} ({ref})",
                detail=f"{req.get_problem_display()}. {req.problem_note} Procure fornecedor alternativo ou trate com o "
                       "cliente (cancelamento e estorno pelo pedido). Nunca troque fórmula, marca ou peso sem "
                       "autorização do cliente.",
                obj=req, dedupe_key=f"supply-problem:{req.pk}:{req.problem}")


def _lock(req_id: int) -> SupplyRequest:
    return SupplyRequest.objects.select_for_update(of=("self",)).select_related("sku", "order", "food_cycle").get(pk=req_id)


@transaction.atomic
def mark_requested(req: SupplyRequest, *, actor, supplier_order_ref: str = "", expected_at: date | None = None,
                   note: str = "") -> SupplyRequest:
    req = _lock(req.pk)
    if req.status not in (S.AWAITING_PURCHASE, S.REQUESTED, S.AWAITING_RECEIPT, S.PROBLEM):
        raise DomainError("Esta necessidade não está aguardando compra.")
    if req.supplier_id is None:
        raise DomainError("Escolha o fornecedor antes de registrar o pedido de compra.")
    req.requested_at = req.requested_at or timezone.now()
    req.supplier_order_ref = (supplier_order_ref or req.supplier_order_ref)[:80]
    if expected_at:
        req.expected_at = expected_at
    req.status = S.AWAITING_RECEIPT if req.expected_at else S.REQUESTED
    if req.problem and req.problem != SupplyRequest.Problem.PARTIAL:
        req.problem, req.problem_note = "", ""
    _note(req, actor, "Pedido ao fornecedor" + (f" {req.supplier_order_ref}" if req.supplier_order_ref else "")
          + (f", previsão {req.expected_at:%d/%m/%Y}" if req.expected_at else "") + (f". {note}" if note else ""))
    req.save()
    audit(actor, "supply_requested", req, changes={"ref": req.supplier_order_ref,
                                                   "expected_at": str(req.expected_at or "")})
    return req


def _receipt_reserve_key(req: SupplyRequest, receipt_key: str) -> str:
    digest = sha256(receipt_key.encode()).hexdigest()
    return f"supply:{req.pk}:partial:{digest}"


def _release_partial_receipts(req: SupplyRequest, *, actor, reason: str) -> None:
    for receipt in req.history or []:
        if receipt.get("partial_reserve_key"):
            stock.release(receipt["partial_reserve_key"], actor=actor, reason=reason)


@transaction.atomic
def receive(req: SupplyRequest, *, actor, quantity: int, rejected: int = 0, reject_reason: str = "",
            unit_cost_cents: int | None = None, invoice_ref: str = "", lot_code: str = "",
            expires_on: date | None = None, release_now: bool = True, key: str = "") -> SupplyRequest:
    """Recebimento físico (total ou parcial). Unidades boas entram no estoque e, completas, ficam reservadas ao pedido
    de origem. Recusadas (avaria, produto incorreto) não entram e o item volta a aguardar o fornecedor."""
    req = _lock(req.pk)
    if not key:
        raise DomainError("Chave do recebimento ausente.")
    done = [h for h in req.history or [] if h.get("key") == key]
    if done:
        return req  # mesmo envio repetido (duplo clique, rede): não recebe duas vezes
    if req.status in (S.CANCELED, S.RECEIVED, S.RELEASED):
        raise DomainError("Esta necessidade já foi recebida ou cancelada.")
    quantity, rejected = int(quantity or 0), int(rejected or 0)
    if quantity < 0 or rejected < 0 or quantity + rejected <= 0:
        raise DomainError("Informe quantas unidades chegaram.")
    if quantity > req.pending_quantity:
        raise DomainError(f"Faltam só {req.pending_quantity} unidade(s) para este pedido.")
    if rejected and not reject_reason:
        raise DomainError("Diga por que unidades foram recusadas (avaria, produto incorreto…).")
    if req.sku.tracks_lots and quantity and not lot_code:
        raise DomainError("Este produto controla lote e validade: informe o lote.")
    ref = req.order if req.order_id else req.food_cycle
    if quantity:
        stock.receive(req.sku, quantity, actor=actor, lot_code=lot_code, expires_on=expires_on,
                      reason=f"Abastecimento sob demanda de {ref}", key=f"supply:{req.pk}:in:{key}",
                      unit_cost_cents=unit_cost_cents if unit_cost_cents is not None else req.expected_unit_cost_cents,
                      reference=req)
    req.received_quantity += quantity
    req.rejected_quantity += rejected
    req.received_at = timezone.now()
    if unit_cost_cents is not None:
        req.actual_unit_cost_cents = unit_cost_cents
    if invoice_ref:
        req.invoice_ref = invoice_ref[:80]
    if lot_code:
        req.lot_code = lot_code[:60]
    if expires_on:
        req.expires_on = expires_on
    text = f"Recebidas {quantity} un."
    if rejected:
        text += f" Recusadas {rejected} un.: {reject_reason}."
    entry = {"at": timezone.now().isoformat(), "key": key,
             "by": (getattr(actor, "full_name", "") or getattr(actor, "email", "")) if actor else "Sistema",
             "text": text[:300]}
    if quantity and req.pending_quantity > 0:
        partial_key = _receipt_reserve_key(req, key)
        stock.reserve(req.sku, quantity, key=partial_key, reference=ref, actor=actor,
                      reason=f"Recebimento parcial para {ref}")
        entry["partial_reserve_key"] = partial_key
    req.history = [*(req.history or []), entry]
    if req.pending_quantity == 0:
        # Consolida as reservas sob a chave da expedição, na mesma transação da entrada física.
        _release_partial_receipts(req, actor=actor, reason="Consolidação do recebimento na reserva da expedição")
        stock.reserve(req.sku, req.quantity, key=req.reserve_key, reference=ref,
                      reason=f"Abastecimento recebido para {ref}")
        req.status = S.RECEIVED
        req.problem, req.problem_note = "", ""
        if release_now:
            req.status = S.RELEASED
            req.released_at = timezone.now()
            _note(req, actor, "Liberado para preparação e expedição.")
    else:
        req.status = S.PROBLEM if rejected else S.AWAITING_RECEIPT
        req.problem = (SupplyRequest.Problem.DAMAGED if "avari" in reject_reason.lower() else
                       SupplyRequest.Problem.WRONG_PRODUCT if rejected else SupplyRequest.Problem.PARTIAL)
        req.problem_note = (reject_reason or f"Faltam {req.pending_quantity} un.")[:500]
    req.save()
    audit(actor, "supply_received", req, changes={"quantity": quantity, "rejected": rejected, "status": req.status,
                                                  "unit_cost_cents": unit_cost_cents})
    if req.status == S.PROBLEM:
        _raise_problem_alert(req)
    return req


@transaction.atomic
def release(req: SupplyRequest, *, actor) -> SupplyRequest:
    req = _lock(req.pk)
    if req.status != S.RECEIVED:
        raise DomainError("Só um item recebido por completo pode ser liberado para expedição.")
    req.status = S.RELEASED
    req.released_at = timezone.now()
    _note(req, actor, "Liberado para preparação e expedição.")
    req.save()
    audit(actor, "supply_released", req)
    return req


@transaction.atomic
def report_problem(req: SupplyRequest, *, actor, problem: str, note: str, suspend_sales: bool = False) -> SupplyRequest:
    """Fornecedor sem o produto, atraso etc.: alerta imediato, registro e, se pedido, suspende novas vendas do SKU."""
    req = _lock(req.pk)
    if req.status in (S.CANCELED, S.RELEASED):
        raise DomainError("Necessidade já encerrada.")
    if problem not in SupplyRequest.Problem.values or not problem:
        raise DomainError("Escolha o tipo de problema.")
    if not (note or "").strip():
        raise DomainError("Descreva o problema.")
    req.status = S.PROBLEM
    req.problem = problem
    req.problem_note = note.strip()[:500]
    _note(req, actor, f"Problema: {req.get_problem_display()}. {req.problem_note}")
    req.save()
    if suspend_sales:
        set_commercial_status([req.sku], CommercialStatus.UNAVAILABLE, actor,
                              note=f"Suspenso por problema no abastecimento: {req.problem_note}"[:300])
    if problem == SupplyRequest.Problem.SUPPLIER_OUT and req.supplier_link_id:
        SupplierProductLink.objects.filter(pk=req.supplier_link_id).update(available=False)
    audit(actor, "supply_problem", req, reason=note, changes={"problem": problem, "suspend_sales": suspend_sales})
    _raise_problem_alert(req)
    return req


@transaction.atomic
def switch_supplier(req: SupplyRequest, *, actor, link_id: int) -> SupplyRequest:
    """Fornecedor alternativo para o MESMO SKU (mesma fórmula e peso). Outro produto só com o cliente, pelo pedido."""
    req = _lock(req.pk)
    if req.status in (S.CANCELED, S.RECEIVED, S.RELEASED):
        raise DomainError("Necessidade já encerrada.")
    link = SupplierProductLink.objects.select_related("supplier").filter(pk=link_id, sku=req.sku, is_active=True).first()
    if link is None:
        raise DomainError("Escolha um fornecedor vinculado a este mesmo SKU.")
    req.supplier, req.supplier_link, req.supplier_code = link.supplier, link, link.supplier_code
    req.expected_unit_cost_cents = link.effective_cost_cents
    req.due_at = add_business_days(timezone.now(), link.lead_time_days)
    req.requested_at, req.supplier_order_ref, req.expected_at = None, "", None
    req.status = S.AWAITING_PURCHASE
    req.problem, req.problem_note = "", ""
    _note(req, actor, f"Fornecedor trocado para {link.supplier.display_name}.")
    req.save()
    audit(actor, "supply_supplier_switched", req, changes={"supplier": link.supplier_id})
    return req


@transaction.atomic
def cancel(req: SupplyRequest, *, actor, reason: str) -> SupplyRequest:
    req = _lock(req.pk)
    if req.status == S.CANCELED:
        return req
    if req.status == S.RELEASED and req.order_id and req.order.status not in ("canceled", "refunded"):
        raise DomainError("Item já liberado para expedição. Cancele o pedido para desfazer.")
    _release_partial_receipts(req, actor=actor, reason=f"Necessidade de compra cancelada: {reason}")
    req.status = S.CANCELED
    req.canceled_at = timezone.now()
    text = f"Cancelado: {reason}"
    if req.received_quantity:
        text += f" {req.received_quantity} un. recebidas ficaram no estoque (devolver ao fornecedor ou ajustar)."
    _note(req, actor, text)
    req.save()
    audit(actor, "supply_canceled", req, reason=reason)
    return req


def cancel_for_order(order, *, actor, reason: str) -> None:
    """Pedido cancelado: encerra as compras pendentes dele (a reserva já é liberada pelo próprio cancelamento)."""
    for req in order.supply_requests.exclude(status=S.CANCELED):
        cancel(req, actor=actor, reason=f"Pedido {order.number} cancelado: {reason}")


def blocking_requests(*, order=None, cycle=None):
    qs = SupplyRequest.objects.exclude(status=S.RELEASED)
    if order is not None:
        return qs.filter(order=order)
    return qs.filter(food_cycle=cycle)


def check_released(*, order=None, cycle=None) -> None:
    """Envio conjunto: a expedição de um pedido com item sob demanda só começa com todos eles liberados."""
    pending = list(blocking_requests(order=order, cycle=cycle).select_related("sku"))
    if pending:
        names = ", ".join(f"{r.sku.code} ({r.get_status_display().lower()})" for r in pending[:4])
        raise DomainError(f"Aguardando abastecimento: {names}. Libere em Produtos › Rações › Abastecimento.",
                          code="awaiting_supply")
