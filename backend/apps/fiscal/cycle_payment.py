"""Meio de pagamento da NF-e de box e ração recorrente (22/12/2026).

Vale a cobrança confirmada DO CICLO, nunca a configuração atual da assinatura: o assinante pode ter trocado de cartão
para Pix (ou o contrário) depois de pagar. Quando a cobrança não identifica o meio com segurança, a nota não sai
sozinha: a equipe confere no Asaas e registra o meio no documento fiscal.
"""

from __future__ import annotations

from dataclasses import dataclass

from apps.payments.asaas import value_to_cents
from apps.payments.models import PAID_STATUSES, Payment, PaymentEvent

# Tabela de meios de pagamento da NF-e (tPag). Pix segue como 17, o mesmo código da loja avulsa.
FORMS = {"PIX": "17", "CREDIT_CARD": "03", "DEBIT_CARD": "04", "BOLETO": "15"}
FORM_LABELS = {"17": "Pix", "03": "Cartão de crédito", "04": "Cartão de débito", "15": "Boleto", "01": "Dinheiro",
               "99": "Outros"}
# Meios que a equipe pode registrar depois de conferir. "Outros" exige descrição na nota e fica para o registro à mão.
MANUAL_FORMS = ("17", "03", "04", "15", "01")
CARD_FORMS = ("03", "04")

_REVERSED = {"REFUNDED": "estornada", "REFUND_REQUESTED": "com estorno solicitado",
             "REFUND_IN_PROGRESS": "com estorno em andamento", "CHARGEBACK_REQUESTED": "com contestação aberta",
             "CHARGEBACK_DISPUTE": "com contestação em disputa",
             "AWAITING_CHARGEBACK_REVERSAL": "com contestação em análise"}


@dataclass(frozen=True)
class CyclePayment:
    form: str = ""  # código tPag; vazio = não identificado
    payment: Payment | None = None
    source: str = ""  # confirmation (dado da confirmação), charge (registro da cobrança) ou manual (conferido à mão)
    paid_cents: int | None = None  # valor informado pelo Asaas na confirmação, quando existe
    problem: str = ""
    can_override: bool = False

    @property
    def label(self) -> str:
        return FORM_LABELS.get(self.form, "Não identificado")


def _confirmation(payment: Payment) -> tuple[str, int | None]:
    """Meio e valor informados pelo Asaas na confirmação. Cobranças antigas não têm os campos: lê o aviso guardado."""
    method, value = payment.paid_billing_type, payment.paid_value_cents
    if method and value is not None:
        return method, value
    for event in PaymentEvent.objects.filter(payment_external_id=payment.external_id,
                                             event_type__in=("PAYMENT_CONFIRMED", "PAYMENT_RECEIVED")).order_by("pk"):
        data = event.payload.get("payment") or {}
        method = method or str(data.get("billingType") or "")
        if value is None and data.get("value") is not None:
            value = value_to_cents(data["value"])
    return method, value


def resolve(cycle, override: str = "") -> CyclePayment:
    payments = list(cycle.payments.exclude(status="DELETED").order_by("pk"))
    reversed_ = next((p for p in payments if p.confirmed_at and p.status in _REVERSED), None)
    paid = [p for p in payments if p.status in PAID_STATUSES]
    if reversed_ and not paid:
        return CyclePayment(payment=reversed_, problem=f"A cobrança {reversed_.external_id} deste ciclo está "
                            f"{_REVERSED[reversed_.status]}. Confira antes de emitir a nota.")
    payment = paid[0] if len(paid) == 1 else None
    paid_method, paid_cents = _confirmation(payment) if payment else ("", None)
    if override:
        return CyclePayment(form=override, payment=payment, source="manual", paid_cents=paid_cents, can_override=True)

    def review(why: str) -> CyclePayment:
        return CyclePayment(payment=payment, paid_cents=paid_cents, can_override=True,
                            problem=f"Meio de pagamento do ciclo não identificado: {why} Confira no Asaas e registre o "
                                    "meio neste documento fiscal.")

    if not paid:
        return review("não há cobrança confirmada ligada a ele.")
    if payment is None:
        return review("há mais de uma cobrança confirmada (" + ", ".join(p.external_id for p in paid) + ").")
    if payment.status == "RECEIVED_IN_CASH":
        return review(f"a cobrança {payment.external_id} foi marcada como recebida fora do Asaas.")
    method = paid_method or payment.billing_type
    if method not in FORMS:
        return review(f"a cobrança {payment.external_id} veio com o meio \"{method or 'vazio'}\".")
    return CyclePayment(form=FORMS[method], payment=payment, source="confirmation" if paid_method else "charge",
                        paid_cents=paid_cents)
