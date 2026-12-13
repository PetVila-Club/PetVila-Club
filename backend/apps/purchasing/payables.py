"""Contas a pagar (D10). Nascem das duplicatas da nota; pagar é sempre manual.

Separação contábil: a compra vira estoque (não é despesa no resultado); a conta a pagar é só o compromisso de caixa.
Pagar não lança nada no DRE. O custo aparece no resultado quando a mercadoria sai (CMV congelado na venda ou no box),
quando o insumo é consumido ou quando há perda.
"""

from __future__ import annotations

from datetime import date

from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_date

from apps.core.exceptions import DomainError
from apps.core.services import Roles, audit, require_role

from .models import NON_COMMERCIAL_DESTINATIONS, Payable, PurchaseInvoice

PAYABLE_ROLES = (Roles.GESTOR, Roles.FINANCEIRO)
OPERATIONS = ("all", "subscriptions", "store", "corporate")


def _kind_for(invoice: PurchaseInvoice) -> str:
    items = list(invoice.items.exclude(action="ignore").values_list("destination", "effective_total_cents"))
    supplies = sum(v for d, v in items if d in NON_COMMERCIAL_DESTINATIONS)
    total = sum(v for _, v in items) or 1
    return Payable.Kind.SUPPLIES if supplies * 2 > total else Payable.Kind.STOCK


def create_from_invoice(invoice: PurchaseInvoice, user) -> list[Payable]:
    """Uma conta por duplicata. Sem duplicata, uma conta única no valor da nota com vencimento na emissão.

    Evita duplicidade: se já existir conta lançada à mão para o mesmo fornecedor com o mesmo documento e valor, ela é
    vinculada à nota em vez de criar outra. Repetir a chamada não cria nada de novo.
    """
    if invoice.supplier_id is None:
        return []
    dups = (invoice.payment or {}).get("duplicates") or []
    if not dups:
        due = invoice.issued_at.date() if invoice.issued_at else timezone.localdate()
        dups = [{"number": "única", "due_date": due.isoformat(), "amount_cents": invoice.total_cents}]
    kind = _kind_for(invoice)
    out = []
    for i, dup in enumerate(dups, start=1):
        doc = f"{invoice.number}/{dup.get('number') or i}"[:60]
        existing = Payable.objects.filter(invoice=invoice, document=doc).first()
        if existing:
            out.append(existing)
            continue
        manual = Payable.objects.filter(invoice__isnull=True, supplier_id=invoice.supplier_id, status=Payable.Status.OPEN,
                                        amount_cents=dup["amount_cents"], document__in=[doc, invoice.number]).first()
        if manual:
            manual.invoice, manual.document = invoice, doc
            manual.save(update_fields=["invoice", "document", "updated_at"])
            out.append(manual)
            continue
        due = parse_date(dup.get("due_date") or "") or (invoice.issued_at.date() if invoice.issued_at else timezone.localdate())
        out.append(Payable.objects.create(
            supplier_id=invoice.supplier_id, invoice=invoice, document=doc, kind=kind,
            description=f"NF-e {invoice.number} · {invoice.supplier} · parcela {i}/{len(dups)}"[:200],
            due_date=due, amount_cents=dup["amount_cents"], created_by=user if user.is_authenticated else None))
    return out


def create_manual(data: dict, user) -> Payable:
    require_role(user, *PAYABLE_ROLES)
    from .models import Supplier

    try:
        amount = int(data.get("amount_cents") or 0)
    except (TypeError, ValueError) as exc:
        raise DomainError("Valor inválido.") from exc
    due = parse_date(str(data.get("due_date") or ""))
    if amount <= 0 or due is None:
        raise DomainError("Informe valor e vencimento.")
    if not str(data.get("description") or "").strip():
        raise DomainError("Informe a descrição.")
    if data.get("kind") and data["kind"] not in Payable.Kind.values:
        raise DomainError("Classificação inválida.")
    if data.get("operation") and data["operation"] not in OPERATIONS:
        raise DomainError("Centro de resultado inválido.")
    supplier = Supplier.objects.filter(pk=data.get("supplier")).first() if data.get("supplier") else None
    p = Payable.objects.create(supplier=supplier, document=str(data.get("document") or "")[:60],
                               description=str(data["description"]).strip()[:200], kind=data.get("kind") or "expense",
                               operation=data.get("operation") or "all", due_date=due, amount_cents=amount,
                               created_by=user)
    audit(user, "payable_created", p, changes={"valor": amount, "vencimento": due.isoformat()})
    return p


@transaction.atomic
def act(payable: Payable, verb: str, data: dict, user) -> Payable:
    require_role(user, *PAYABLE_ROLES)
    p = Payable.objects.select_for_update().get(pk=payable.pk)
    if verb == "pay":
        if p.status != Payable.Status.OPEN:
            raise DomainError("Só conta em aberto pode ser marcada como paga.")
        paid_on = parse_date(str(data.get("paid_on") or "")) or timezone.localdate()
        if paid_on > timezone.localdate():
            raise DomainError("A data de pagamento não pode ser no futuro.")
        paid = int(data.get("paid_cents") or p.amount_cents)
        if paid <= 0:
            raise DomainError("Valor pago inválido.")
        p.status, p.paid_on, p.paid_cents, p.paid_by = Payable.Status.PAID, paid_on, paid, user
        p.payment_note = str(data.get("note") or "")[:200]
    elif verb == "reopen":
        if p.status != Payable.Status.PAID:
            raise DomainError("Só conta paga pode ser reaberta.")
        if not str(data.get("note") or "").strip():
            raise DomainError("Explique por que a conta foi reaberta.")
        p.status, p.paid_on, p.paid_cents = Payable.Status.OPEN, None, None
        p.payment_note = f"Reaberta: {data['note']}"[:200]
    elif verb == "cancel":
        if p.status != Payable.Status.OPEN:
            raise DomainError("Só conta em aberto pode ser cancelada.")
        if not str(data.get("note") or "").strip():
            raise DomainError("Explique o cancelamento.")
        p.status, p.payment_note = Payable.Status.CANCELED, str(data["note"])[:200]
    elif verb == "edit":
        if p.status != Payable.Status.OPEN:
            raise DomainError("Conta encerrada não muda.")
        if "due_date" in data:
            due = parse_date(str(data["due_date"] or ""))
            if due is None:
                raise DomainError("Vencimento inválido.")
            p.due_date = due
        if "operation" in data:
            if data["operation"] not in OPERATIONS:
                raise DomainError("Centro de resultado inválido.")
            p.operation = data["operation"]
        if "kind" in data:
            if data["kind"] not in Payable.Kind.values:
                raise DomainError("Classificação inválida.")
            p.kind = data["kind"]
    else:
        raise DomainError("Ação desconhecida.")
    p.save()
    audit(user, f"payable_{verb}", p, reason=str(data.get("note") or "")[:500])
    return p


def payable_dict(p: Payable) -> dict:
    today = timezone.localdate()
    return {"id": p.pk, "supplier_id": p.supplier_id, "supplier": str(p.supplier) if p.supplier else "",
            "invoice_id": p.invoice_id, "invoice_number": p.invoice.number if p.invoice_id else "",
            "document": p.document, "description": p.description, "kind": p.kind, "kind_label": p.get_kind_display(),
            "operation": p.operation, "due_date": p.due_date, "amount_cents": p.amount_cents, "status": p.status,
            "status_label": p.get_status_display(), "paid_on": p.paid_on, "paid_cents": p.paid_cents,
            "payment_note": p.payment_note,
            "overdue": p.status == Payable.Status.OPEN and p.due_date < today,
            "days_to_due": (p.due_date - today).days if p.status == Payable.Status.OPEN else None}


def summary(qs) -> dict:
    today = timezone.localdate()
    open_qs = [p for p in qs if p.status == Payable.Status.OPEN]
    month_start = date(today.year, today.month, 1)
    return {"open_cents": sum(p.amount_cents for p in open_qs),
            "overdue_cents": sum(p.amount_cents for p in open_qs if p.due_date < today),
            "next_30_cents": sum(p.amount_cents for p in open_qs if 0 <= (p.due_date - today).days <= 30),
            "paid_month_cents": sum(p.paid_cents or 0 for p in qs if p.status == Payable.Status.PAID and p.paid_on
                                    and p.paid_on >= month_start)}
