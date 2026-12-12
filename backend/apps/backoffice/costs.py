"""Estrutura de custos: histórico de alterações, novo valor com vigência e custos iniciais sugeridos."""

from __future__ import annotations

from datetime import date, timedelta

from django.db import transaction
from django.utils import timezone

from apps.core.exceptions import DomainError
from apps.core.services import audit

from .models import CostItem, CostItemChange

Kind, Cat, Op, Fmt = CostItem.Kind, CostItem.Category, CostItem.Operation, CostItem.ValueFormat


def record(actor, item: CostItem | None, action: str, *, before=None, after=None, reason: str = "",
           effective_from: date | None = None, name: str = "") -> CostItemChange:
    return CostItemChange.objects.create(
        cost_item=item, cost_name=(item.name if item else name)[:120], action=action, before=before, after=after,
        reason=(reason or "")[:500], effective_from=effective_from, actor=actor if getattr(actor, "pk", None) else None)


def log_create(actor, item: CostItem, reason: str = "") -> None:
    record(actor, item, CostItemChange.Action.CREATED, after=item.snapshot(), reason=reason,
           effective_from=item.starts_on)
    audit(actor, "cost_item_created", item, reason=reason)


def log_update(actor, item: CostItem, before: dict, reason: str = "") -> None:
    after = item.snapshot()
    if after == before:
        return
    action = CostItemChange.Action.CHANGED
    if before.get("is_active") and not after.get("is_active"):
        action = CostItemChange.Action.DEACTIVATED
    elif not before.get("is_active") and after.get("is_active"):
        action = CostItemChange.Action.REACTIVATED
    changes = {k: {"de": before.get(k), "para": after.get(k)} for k in after if before.get(k) != after.get(k)}
    record(actor, item, action, before=before, after=after, reason=reason, effective_from=item.starts_on)
    audit(actor, "cost_item_changed", item, reason=reason, changes=changes)


def log_delete(actor, item: CostItem, reason: str = "") -> None:
    record(actor, None, CostItemChange.Action.DELETED, before=item.snapshot(), reason=reason, name=item.name)
    audit(actor, "cost_item_deleted", item, reason=reason)


@transaction.atomic
def new_value(actor, item: CostItem, *, starts_on: date, amount_cents: int | None = None, rate_bp: int | None = None,
              reason: str = "") -> CostItem:
    """Troca o valor de um custo a partir de uma data, sem reescrever os meses anteriores.

    O custo atual passa a terminar na véspera e nasce uma cópia com o novo valor, ligada à anterior.
    """
    if starts_on <= item.starts_on:
        raise DomainError("A nova vigência precisa começar depois do início do valor atual.")
    if item.ends_on and starts_on > item.ends_on + timedelta(days=1):
        raise DomainError("Este custo já termina antes dessa data. Reative-o ou cadastre um novo.")
    before = item.snapshot()
    old_end = item.ends_on
    item.ends_on = starts_on - timedelta(days=1)
    item.save(update_fields=["ends_on", "updated_at"])
    record(actor, item, CostItemChange.Action.CHANGED, before=before, after=item.snapshot(),
           reason=reason or "Encerrado para dar lugar a um novo valor.", effective_from=item.starts_on)

    new = CostItem.objects.get(pk=item.pk)
    new.pk = None
    new.previous = item
    new.starts_on = starts_on
    new.ends_on = old_end
    if amount_cents is not None:
        new.amount_cents = amount_cents
    if rate_bp is not None:
        new.rate_bp = rate_bp
    new.full_clean(exclude=["previous", "plan"])
    new.save()
    record(actor, new, CostItemChange.Action.NEW_VALUE, before=before, after=new.snapshot(), reason=reason,
           effective_from=starts_on)
    audit(actor, "cost_item_new_value", new, reason=reason,
          changes={"de": {"amount_cents": before["amount_cents"], "rate_bp": before["rate_bp"]},
                   "para": {"amount_cents": new.amount_cents, "rate_bp": new.rate_bp},
                   "a_partir_de": starts_on.isoformat()})
    return new


# ---------------------------------------------------------------- custos iniciais (PDR de 12/12/2026)

ESTIMATE_NOTE = "Valor gerencial de referência para precificação; o realizado usa o valor efetivo quando existe."

DEFAULTS: list[dict] = [
    {"key": "focus_fixed", "name": "Focus NFe (plano mensal)", "category": Cat.FISCAL, "kind": Kind.FIXED,
     "operation": Op.CORPORATE, "value_format": Fmt.MONEY, "amount_cents": 9500,
     "description": "Plano do emissor de notas fiscais, com 100 notas incluídas por mês."},
    {"key": "tech", "name": "Infraestrutura tecnológica", "category": Cat.TECH, "kind": Kind.FIXED,
     "operation": Op.CORPORATE, "value_format": Fmt.MONEY, "amount_cents": 40000,
     "description": "Servidor, domínios e sistemas da operação.", "allocation_method": "manual",
     "allocation_subscriptions_bp": 3000,
     "notes": "Rateio sugerido: Assinaturas 30% (R$ 120), Loja 70% (R$ 280). Editável; não muda preço publicado."},
    {"key": "tax", "name": "Tributação sobre produtos", "category": Cat.TAXES, "kind": Kind.PERCENT_REVENUE,
     "operation": Op.ALL, "value_format": Fmt.PERCENT, "rate_bp": 400,
     "description": "Imposto estimado sobre a receita bruta.",
     "notes": "Estimativa: o box sai com nota de serviço (NFS-e) e o imposto dele pode mudar quando o contador "
              "definir o ISS. Ajuste por operação se for diferente."},
    {"key": "pix", "name": "Asaas — Pix", "category": Cat.FEES, "kind": Kind.PER_CHARGE, "operation": Op.ALL,
     "value_format": Fmt.MONEY, "amount_cents": 79, "payment_method": "PIX",
     "description": "Tarifa por cobrança paga via Pix.", "notes": ESTIMATE_NOTE},
    {"key": "card", "name": "Asaas — cartão de crédito", "category": Cat.FEES, "kind": Kind.PER_CHARGE,
     "operation": Op.ALL, "value_format": Fmt.COMPOSITE, "amount_cents": 49, "rate_bp": 249,
     "payment_method": "CREDIT_CARD", "description": "Média gerencial por cobrança no cartão (2,49% + R$ 0,49).",
     "notes": ESTIMATE_NOTE},
    {"key": "anticipation", "name": "Asaas — antecipação", "category": Cat.FEES, "kind": Kind.PER_CHARGE,
     "operation": Op.ALL, "value_format": Fmt.PERCENT, "rate_bp": 150, "payment_method": "CREDIT_CARD",
     "is_optional": True, "description": "1,50% ao mês, proporcional ao prazo antecipado de cada recebível.",
     "notes": "Opcional: só entra quando a antecipação for ligada na precificação ou no simulador."},
    {"key": "notifications", "name": "Asaas — notificações", "category": Cat.FEES, "kind": Kind.PER_CHARGE,
     "operation": Op.ALL, "value_format": Fmt.MONEY, "amount_cents": 99,
     "description": "Notificações de cobrança enviadas pelo Asaas.", "notes": ESTIMATE_NOTE},
    {"key": "focus_extra", "name": "Focus NFe — nota excedente", "category": Cat.FISCAL, "kind": Kind.PER_INVOICE,
     "operation": Op.ALL, "value_format": Fmt.MONEY, "amount_cents": 11, "included_quantity": 100,
     "description": "R$ 0,11 por nota acima das 100 incluídas no plano do mês."},
    {"key": "box_packaging", "name": "Embalagem do box", "category": Cat.PACKAGING, "kind": Kind.PER_BOX,
     "operation": Op.SUBSCRIPTIONS, "value_format": Fmt.MONEY, "amount_cents": 1100,
     "description": "Caixa e materiais de cada box enviado."},
    {"key": "box_freight", "name": "Subsídio de frete por box", "category": Cat.LOGISTICS, "kind": Kind.PER_SHIPMENT,
     "operation": Op.SUBSCRIPTIONS, "value_format": Fmt.MONEY, "amount_cents": 1590,
     "description": "Até R$ 15,90 por box. No resultado vale o custo real da etiqueta; sem etiqueta, este valor.",
     "notes": "Teto de referência para precificação."},
]


def _similar(spec: dict, items: list[CostItem]) -> CostItem | None:
    """Custo já cadastrado que provavelmente é o mesmo (evita cadastrar duas vezes)."""
    for it in items:
        if it.name.strip().lower() == spec["name"].lower():
            return it
    for it in items:
        if it.kind != spec["kind"] or it.category != spec["category"]:
            continue
        if spec["kind"] == Kind.PER_CHARGE and (it.payment_method or "") != spec.get("payment_method", ""):
            continue
        if spec["kind"] == Kind.FIXED:
            continue  # vários fixos na mesma categoria são normais: só o nome igual conta
        return it
    return None


def defaults_preview() -> list[dict]:
    today = timezone.localdate()
    current = [c for c in CostItem.objects.all() if c.is_active and (not c.ends_on or c.ends_on >= today)]
    out = []
    for spec in DEFAULTS:
        similar = _similar(spec, current)
        out.append({**{k: (str(v) if hasattr(v, "label") else v) for k, v in spec.items()},
                    "similar": {"id": similar.pk, "name": similar.name} if similar else None,
                    "suggested": similar is None})
    return out


@transaction.atomic
def create_defaults(actor, keys: list[str], starts_on: date) -> list[CostItem]:
    chosen = [s for s in DEFAULTS if s["key"] in set(keys)]
    if not chosen:
        raise DomainError("Escolha ao menos um custo.")
    created = []
    for spec in chosen:
        data = {k: v for k, v in spec.items() if k != "key"}
        item = CostItem(starts_on=starts_on, **data)
        item.full_clean(exclude=["previous", "plan"])
        item.save()
        log_create(actor, item, reason="Custos iniciais do PDR Financeiro (12/12/2026).")
        created.append(item)
    return created
