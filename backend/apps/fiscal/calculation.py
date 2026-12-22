"""Cálculo dos valores da NF-e: rateio do box, frete, desconto e o registro (snapshot) de cada emissão.

Rateio do box: o valor cobrado pela mensalidade é repartido entre os produtos enviados, em centavos inteiros, pelo
critério de Configurações › Fiscal:
- custo de aquisição (o de sempre);
- preço de referência: preço público da loja congelado no fechamento do kit (sem promoção e sem preço de membro) ou,
  para produto sem preço público, a referência fiscal aprovada pela contadora. Sem referência, a nota não sai: não há
  troca silenciosa por zero nem pelo custo.

Cada emissão grava um FiscalCalculation. Uma nova tentativa da mesma nota, com o mesmo conteúdo, repete os valores já
registrados, mesmo que preço, custo ou critério tenham mudado. NCM, CFOP e demais códigos são relidos, porque é neles
que está a correção de uma nota rejeitada.
"""

from __future__ import annotations

import hashlib
import json
from decimal import Decimal

from . import cycle_payment
from .models import BoxSplit, FiscalCalculation, FiscalSettings

VERSION = 1
CONFIG_FIELDS = ("state", "nature_of_operation", "tax_regime", "cfop_internal", "cfop_interstate", "icms_cst", "pis_cst",
                 "cofins_cst", "default_origin", "commercial_unit", "freight_mode")


def allocate(total: int, weights: list[int]) -> list[int]:
    """Reparte `total` centavos proporcionalmente aos pesos, sem sobrar nem faltar centavo."""
    if not weights:
        return []
    if total <= 0:
        return [0] * len(weights)
    weights = [max(int(w), 0) for w in weights]
    if sum(weights) == 0:
        weights = [1] * len(weights)
    base = sum(weights)
    raw = [Decimal(total) * w / base for w in weights]
    parts = [int(r) for r in raw]
    leftover = total - sum(parts)
    for i in sorted(range(len(raw)), key=lambda i: raw[i] - parts[i], reverse=True)[:leftover]:
        parts[i] += 1
    return parts


def is_cycle(shipment) -> bool:
    """Venda recorrente (box ou ração): o valor e o meio de pagamento vêm do ciclo."""
    return shipment.kind in ("kit", "food") and bool(shipment.cycle_id)


def shipment_lines(shipment) -> list:
    return list(shipment.lines.select_related("sku__product", "order_line", "kit_line").order_by("pk"))


def reference_of(line) -> tuple[int | None, str]:
    """Preço de referência congelado na linha do kit e de onde veio: "store" (loja) ou "fiscal" (contadora)."""
    kit_line = line.kit_line
    if kit_line is None:
        return None, ""
    if kit_line.unit_public_cents:
        return kit_line.unit_public_cents, "store"
    if kit_line.unit_fiscal_ref_cents:
        return kit_line.unit_fiscal_ref_cents, "fiscal"
    return None, ""


def _cost_of(line) -> int:
    """Peso por custo, como sempre foi: custo do fechamento, custo atual, preço da loja ou 1."""
    return (line.kit_line.unit_cost_cents if line.kit_line_id else 0) or line.sku.cost_cents or line.sku.price_cents or 1


def signature(doc, lines=None) -> str:
    """Identifica o conteúdo da venda. Mudou item, quantidade, valor ou meio conferido à mão: o cálculo é refeito."""
    shipment = doc.shipment
    lines = shipment_lines(shipment) if lines is None else lines
    sale = ([shipment.cycle.price_cents, shipment.cycle.shipping_cents, doc.payment_form_override]
            if is_cycle(shipment) else
            [shipment.order.total_cents, shipment.order.shipping_cents, shipment.order.billing_type]
            if shipment.order_id else [])
    items = [[line.kit_line_id or line.order_line_id or 0, line.sku_id, line.quantity] for line in lines]
    return hashlib.sha256(json.dumps([VERSION, shipment.kind, sale, items]).encode()).hexdigest()


def compute(doc, *, criterion: str | None = None, lines=None) -> dict:
    """Valores da nota desta expedição (pedido avulso, box ou ração). Não grava nada.

    `missing` lista os produtos sem preço de referência; nesse caso os itens ficam sem valor e a nota não pode sair."""
    shipment = doc.shipment
    lines = shipment_lines(shipment) if lines is None else lines
    missing: list[str] = []
    rows = [{"sku_id": line.sku_id, "sku": line.sku_code, "name": line.product_name, "quantity": line.quantity}
            for line in lines]
    if is_cycle(shipment):
        cycle = shipment.cycle
        freight, discount = cycle.shipping_cents, 0
        payment = cycle_payment.resolve(cycle, doc.payment_form_override)
        paid = {"form": payment.form, "label": payment.label, "source": payment.source, "paid_cents": payment.paid_cents,
                "external_id": payment.payment.external_id if payment.payment else ""}
        if shipment.kind == "kit":
            criterion = criterion or FiscalSettings.load().box_split_criterion
            for row, line in zip(rows, lines):
                row["reference_cents"], row["reference_source"] = reference_of(line)
                row["cost_cents"] = _cost_of(line)
                unit = row["reference_cents"] if criterion == BoxSplit.REFERENCE else row["cost_cents"]
                row["weight"] = unit * line.quantity if unit else None
            missing = sorted({row["sku"] for row in rows if row["weight"] is None})
        else:
            criterion = ""
            for row in rows:
                row["weight"] = row["quantity"]
        values = [None] * len(rows) if missing else allocate(cycle.price_cents, [row["weight"] for row in rows])
        price = cycle.price_cents
    else:
        order = shipment.order
        criterion = ""
        values = [(line.order_line.unit_price_cents if line.order_line_id else 0) * line.quantity for line in lines]
        price, freight = sum(values), order.shipping_cents
        discount = max(price + freight - order.total_cents, 0)
        form = cycle_payment.FORMS.get(order.billing_type, "99")
        paid = {"form": form, "label": cycle_payment.FORM_LABELS[form], "source": "order", "paid_cents": None,
                "external_id": ""}
    weights = [v or 0 for v in values]
    for row, cents, f, d in zip(rows, values, allocate(freight, weights), allocate(discount, weights)):
        row.update(cents=cents, freight_cents=f, discount_cents=d)
    return {"version": VERSION, "kind": shipment.kind, "criterion": criterion, "price_cents": price,
            "freight_cents": freight, "discount_cents": discount, "total_cents": price + freight - discount,
            "payment": paid, "lines": rows, "missing": missing}


def previous(doc, environment: str, sig: str | None = None) -> FiscalCalculation | None:
    """Registro da última tentativa desta nota no mesmo ambiente; com `sig`, só se o conteúdo for o mesmo.

    Nota de teste (homologação) não prende os valores da nota real."""
    found = doc.calculations.filter(environment=environment).order_by("-pk").first()
    return found if found and (sig is None or found.signature == sig) else None


def for_issue(doc, environment: str) -> tuple[dict, str, FiscalCalculation | None]:
    """(cálculo, assinatura do conteúdo, tentativa reaproveitada)."""
    lines = shipment_lines(doc.shipment)
    sig = signature(doc, lines)
    base = previous(doc, environment, sig)
    return (base.data if base else compute(doc, lines=lines)), sig, base


def record(doc, *, data: dict, sig: str, base, environment: str, payload: dict, actor) -> FiscalCalculation:
    cfg = FiscalSettings.load()
    taxes = [{k: item.get(k) for k in ("codigo_produto", "codigo_ncm", "cfop", "icms_origem", "icms_situacao_tributaria",
                                       "pis_situacao_tributaria", "cofins_situacao_tributaria")}
             for item in payload["items"]]
    config = {**{k: getattr(cfg, k) for k in CONFIG_FIELDS}, "box_split_criterion": cfg.box_split_criterion,
              "text": payload["informacoes_adicionais_contribuinte"]}
    return FiscalCalculation.objects.create(
        document=doc, attempt=doc.calculations.count() + 1, environment=environment, provider_ref=doc.provider_ref,
        criterion=data["criterion"], signature=sig, reused_from=base, data=data, config=config, taxes=taxes,
        created_by=actor if actor and getattr(actor, "is_authenticated", False) else None)
