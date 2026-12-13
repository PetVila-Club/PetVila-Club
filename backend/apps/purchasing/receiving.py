"""Recebimento físico da nota: a única etapa que mexe em estoque e custo (D4).

- Recebimento parcial: cada linha recebe até o que falta da quantidade faturada (em unidades vendáveis).
- Entrada pelo serviço de estoque existente, com chave de idempotência por recebimento e item: repetir o mesmo
  recebimento (mesma chave enviada pela tela) não dá entrada duas vezes.
- Custo médio ponderado móvel (D1): novo médio = (saldo × médio atual + recebido × custo efetivo) ÷ (saldo + recebido).
  O médio vira SKU.cost_cents, o custo que o sistema inteiro já usa (pedidos e kits congelam esse valor ao fechar).
- Estorno: movimento inverso e recálculo do médio, preservando o histórico original.
"""

from __future__ import annotations

from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_date

from apps.catalog.models import SKU
from apps.core.exceptions import DomainError
from apps.core.services import audit, get_setting, raise_alert, require_role
from apps.inventory import services as stock
from apps.inventory.models import StockLevel

from .models import GoodsReceipt, GoodsReceiptLine, PurchaseInvoice, PurchaseInvoiceItem, SkuCostChange
from .services import RECEIVE_ROLES, whole_units

Status = PurchaseInvoice.Status


def _round(v: Decimal) -> int:
    return int(v.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def remaining_units(item: PurchaseInvoiceItem) -> int:
    return max(0, (whole_units(item) or 0) - item.received_units)


def _apply_average(sku: SKU, units: int, unit_cost: int, *, physical_before: int, actor, invoice, line,
                   source=SkuCostChange.Source.RECEIPT, reason: str = "") -> SkuCostChange:
    before = sku.cost_cents
    if units > 0:
        base = max(0, physical_before)
        new = unit_cost if base == 0 or not before else _round(
            (Decimal(base) * before + Decimal(units) * unit_cost) / (base + units))
    else:  # estorno: tira as unidades daquele custo
        out = -units
        rest = physical_before - out
        new = before if rest <= 0 else max(0, _round((Decimal(physical_before) * before - Decimal(out) * unit_cost) / rest))
    fields = ["cost_cents", "updated_at"]
    sku.cost_cents = new
    if source == SkuCostChange.Source.RECEIPT:
        sku.last_cost_cents = unit_cost
        fields.append("last_cost_cents")
    sku.save(update_fields=fields)
    return SkuCostChange.objects.create(
        sku=sku, source=source, supplier_id=invoice.supplier_id, invoice=invoice, receipt_line=line, quantity=units,
        unit_cost_cents=unit_cost, stock_before=physical_before, avg_before_cents=before, avg_after_cents=new,
        actor=actor if getattr(actor, "is_authenticated", False) else None, reason=reason[:255])


def _cost_alert(sku: SKU, previous: int | None, new: int, invoice) -> None:
    if not previous:
        return
    limit = float(get_setting("purchase_alert_cost_increase", 0.10) or 0.10)
    change = (new - previous) / previous
    if change > limit:
        raise_alert("purchase_cost_increase", f"Custo de {sku.code} subiu {change:.0%}",
                    detail=f"Última compra {previous / 100:.2f}, NF-e {invoice.number} ({invoice.supplier}) "
                           f"{new / 100:.2f}. Revise o preço em Financeiro › Preço dos produtos.",
                    obj=sku, dedupe_key=f"cost-increase-{sku.pk}-{invoice.pk}")


def receive(invoice: PurchaseInvoice, lines: list[dict], user, *, key: str, received_on: date | None = None,
            notes: str = "") -> GoodsReceipt:
    """Registra o recebimento físico. `lines`: [{item, units, lot_code?, expires_on?, divergence_note?}]."""
    require_role(user, *RECEIVE_ROLES)
    key = (key or "").strip()[:80]
    if not key:
        raise DomainError("Recebimento sem chave de idempotência.")
    existing = GoodsReceipt.objects.filter(idempotency_key=key).first()
    if existing:
        if existing.invoice_id != invoice.pk:
            raise DomainError("Chave de recebimento já usada em outra nota.")
        return existing
    received_on = received_on or timezone.localdate()
    if received_on > timezone.localdate():
        raise DomainError("A data de recebimento não pode ser no futuro.")
    with transaction.atomic():
        invoice = PurchaseInvoice.objects.select_for_update().get(pk=invoice.pk)
        if invoice.status not in (Status.APPROVED, Status.PARTIAL):
            raise DomainError("Aprove a nota antes de registrar o recebimento." if invoice.status in (
                Status.IN_REVIEW, Status.IMPORTED) else f"Nota {invoice.get_status_display().lower()}: sem recebimento.")
        items = {i.pk: i for i in invoice.items.select_for_update(of=("self",)).select_related("sku")}
        clean = []
        for raw in lines:
            item = items.get(int(raw.get("item") or 0))
            if item is None:
                raise DomainError("Item não pertence a esta nota.")
            units = int(raw.get("units") or 0)
            if units <= 0:
                continue
            if item.action == "ignore" or item.sku_id is None:
                raise DomainError(f"Item {item.line} não tem entrada em estoque.")
            if units > remaining_units(item):
                raise DomainError(f"Item {item.line}: {units} un. é mais do que falta receber ({remaining_units(item)}). "
                                  "Unidades a mais que a nota precisam de nota complementar ou ajuste de estoque.")
            lot = str(raw.get("lot_code") or "").strip()[:60]
            expires = raw.get("expires_on")
            expires = expires if isinstance(expires, date) else parse_date(str(expires or ""))
            if item.sku.tracks_lots and not (lot and expires):
                raise DomainError(f"Item {item.line} ({item.sku.code}) controla lote: informe lote e validade.")
            if expires and expires <= received_on:
                raise DomainError(f"Item {item.line}: produto já vencido na entrada.")
            clean.append((item, units, lot, expires, str(raw.get("divergence_note") or "")[:255]))
        if not clean:
            raise DomainError("Informe as unidades recebidas de pelo menos um item.")
        receipt = GoodsReceipt.objects.create(invoice=invoice, idempotency_key=key, received_on=received_on,
                                              notes=notes[:500], actor=user)
        for item, units, lot, expires, note in clean:
            sku = SKU.objects.select_for_update().get(pk=item.sku_id)
            level, _ = StockLevel.objects.get_or_create(sku=sku)
            physical_before = StockLevel.objects.select_for_update().get(pk=level.pk).physical
            previous_last = sku.last_cost_cents
            line = GoodsReceiptLine.objects.create(receipt=receipt, item=item, sku=sku, units=units,
                                                   unit_cost_cents=item.effective_unit_cents, lot_code=lot,
                                                   expires_on=expires, divergence_note=note)
            movement = stock.receive(sku, units, actor=user, lot_code=lot, expires_on=expires,
                                     reason=f"NF-e {invoice.number} · {invoice.supplier}"[:255],
                                     key=f"nfe:{invoice.access_key}:item:{item.line}:rec:{receipt.pk}",
                                     unit_cost_cents=item.effective_unit_cents, reference=receipt)
            line.movement = movement
            line.save(update_fields=["movement"])
            _apply_average(sku, units, item.effective_unit_cents, physical_before=physical_before, actor=user,
                           invoice=invoice, line=line, reason=f"Recebimento NF-e {invoice.number}")
            _cost_alert(sku, previous_last, item.effective_unit_cents, invoice)
            item.received_units += units
            item.save(update_fields=["received_units"])
        _refresh_status(invoice)
        if not invoice.entry_date:
            invoice.entry_date = received_on
        invoice.save(update_fields=["status", "entry_date", "updated_at"])
        audit(user, "purchase_received", invoice, reason=notes[:500],
              changes={"recebimento": receipt.pk, "itens": {i.line: u for i, u, *_ in clean}})
    return receipt


def _refresh_status(invoice: PurchaseInvoice) -> None:
    items = [i for i in invoice.items.all() if i.action != "ignore"]
    got = sum(i.received_units for i in items)
    left = sum(remaining_units(i) for i in items)
    if left == 0 and got > 0:
        invoice.status = Status.RECEIVED
    elif got > 0:
        invoice.status = Status.PARTIAL
    else:
        invoice.status = Status.APPROVED


def reverse(receipt: GoodsReceipt, user, reason: str) -> GoodsReceipt:
    """Estorna um recebimento inteiro: tira as unidades do estoque e refaz o custo médio. Histórico preservado."""
    require_role(user, *RECEIVE_ROLES)
    reason = (reason or "").strip()
    if not reason:
        raise DomainError("Informe o motivo do estorno.")
    with transaction.atomic():
        receipt = GoodsReceipt.objects.select_for_update().get(pk=receipt.pk)
        if receipt.status == GoodsReceipt.Status.REVERSED:
            return receipt
        invoice = PurchaseInvoice.objects.select_for_update().get(pk=receipt.invoice_id)
        for line in receipt.lines.select_related("item", "movement", "sku"):
            sku = SKU.objects.select_for_update().get(pk=line.sku_id)
            level = StockLevel.objects.select_for_update().get(sku=sku)
            physical_before = level.physical
            mv = stock.reverse_entry(line.movement, actor=user, reason=f"Estorno NF-e {invoice.number}: {reason}",
                                     key=f"nfe:{invoice.access_key}:rec:{receipt.pk}:line:{line.pk}:reversal")
            line.reversal_movement = mv
            line.save(update_fields=["reversal_movement"])
            _apply_average(sku, -line.units, line.unit_cost_cents, physical_before=physical_before, actor=user,
                           invoice=invoice, line=line, source=SkuCostChange.Source.REVERSAL, reason=reason)
            item = line.item
            item.received_units = max(0, item.received_units - line.units)
            item.save(update_fields=["received_units"])
        receipt.status, receipt.reversed_at, receipt.reversed_by = GoodsReceipt.Status.REVERSED, timezone.now(), user
        receipt.reversal_reason = reason[:500]
        receipt.save(update_fields=["status", "reversed_at", "reversed_by", "reversal_reason"])
        _refresh_status(invoice)
        invoice.save(update_fields=["status", "updated_at"])
        audit(user, "purchase_receipt_reversed", invoice, reason=reason[:500], changes={"recebimento": receipt.pk})
    return receipt
