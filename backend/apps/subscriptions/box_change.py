"""Troca de box (regra do Felipe, 01/12/2026).

O cliente é assinante do Club, não de um box. A cada três meses ele pode mudar de box:
- o trimestre conta a partir do 1º ciclo pago: as trocas valem nos ciclos 4, 7, 10...;
- a troca vale no próximo início de trimestre e não reinicia a fidelidade (commitment_ends_on não muda);
- o novo valor é o do novo box na mesma modalidade contratada, congelado no pedido;
- a troca é aplicada no corte do ciclo de início: o valor da assinatura no Asaas é atualizado antes da
  cobrança, então em regra não há diferença a acertar;
- se a cobrança do ciclo de início já tiver sido paga no valor antigo, a diferença vira cobrança complementar
  (upgrade) ou crédito na loja / estorno parcial, à escolha do assinante (downgrade);
- sem pedido, o box atual continua.

Travas contra duplicidade: uma troca aberta por assinatura (constraint), aplicação sob select_for_update e
idempotente pelo status, um crédito por troca (constraint) e cobrança complementar com external_reference única.
"""

from __future__ import annotations

from datetime import date

from django.db import transaction
from django.utils import timezone

from apps.core.exceptions import DomainError
from apps.core.models import OperationalAlert
from apps.core.services import audit, raise_alert
from apps.marketing.models import SubscriptionPromo
from apps.marketing.services import discounted
from apps.payments.asaas import AsaasError, get_client
from apps.plans.models import Plan

from .models import BoxChange, Cycle, Subscription
from .services import add_months, cutoff_for, cycle_offer_snapshot, log_event

QUARTER = 3


def _is_quarter_start(number: int) -> bool:
    return (number - 1) % QUARTER == 0


def next_window(sub: Subscription, today: date | None = None) -> tuple[int, date] | None:
    """Próximo ciclo (nº e data de cobrança) em que uma troca pedida hoje passa a valer."""
    today = today or date.today()
    if sub.next_billing_date is None or sub.started_at is None:
        return None
    last = sub.cycles.order_by("-number").values_list("number", flat=True).first() or 0
    number, billing = last + 1, sub.next_billing_date
    # Depois do corte, a próxima cobrança já está fechada: a troca vai para o trimestre seguinte.
    if today >= cutoff_for(billing):
        number, billing = number + 1, add_months(billing, 1)
    while not _is_quarter_start(number):
        number, billing = number + 1, add_months(billing, 1)
    return number, billing


def open_change(sub: Subscription) -> BoxChange | None:
    return sub.box_changes.filter(status__in=[BoxChange.Status.SCHEDULED, BoxChange.Status.PROVIDER_PENDING]).first()


def _continuous_promo(sub):
    return SubscriptionPromo.objects.filter(subscription=sub, months=0, ended_at__isnull=True)


def options_for(sub: Subscription) -> list[dict]:
    """Boxes para os quais o assinante pode trocar, com o valor na modalidade dele."""
    window = next_window(sub)
    promo = _continuous_promo(sub).first()
    result = []
    for plan in Plan.objects.filter(is_active=True).exclude(pk=sub.plan_id).order_by("sort"):
        offer = plan.current_offer()
        price = offer.price_for(sub.commitment_months) if offer else None
        if not price:
            continue
        result.append({"plan": plan.code, "name": plan.name, "tagline": plan.tagline,
                       "price_cents": discounted(price, promo.percent_bp) if promo else price})
    return [{**r, "effective_on": window[1] if window else None} for r in result]


def request_change(sub: Subscription, plan_code: str, *, actor) -> BoxChange:
    if sub.kind != Subscription.Kind.KIT or sub.plan_id is None:
        raise DomainError("Só assinaturas do Club têm troca de box.")
    if sub.status != Subscription.Status.ACTIVE:
        raise DomainError("A troca de box fica disponível com a assinatura ativa e em dia.", code="box_change_unavailable")
    if sub.cancel_requested_at:
        raise DomainError("Esta assinatura tem cancelamento registrado.", code="box_change_unavailable")
    plan = Plan.objects.filter(code=plan_code, is_active=True).first()
    if plan is None:
        raise DomainError("Box não encontrado.")
    if plan.pk == sub.plan_id:
        raise DomainError(f"Você já assina o {plan.name}.")
    offer = plan.current_offer()
    price = offer.price_for(sub.commitment_months) if offer else None
    if not price:
        raise DomainError(f"O {plan.name} não está disponível para troca agora.", code="offer_unavailable")
    window = next_window(sub)
    if window is None:
        raise DomainError("A troca fica disponível depois da primeira cobrança confirmada.", code="box_change_unavailable")
    number, effective_on = window
    if sub.commitment_ends_on is None and sub.cancel_effective_date and effective_on >= sub.cancel_effective_date:
        raise DomainError("A assinatura termina antes da próxima janela de troca.")
    with transaction.atomic():
        locked = Subscription.objects.select_for_update().get(pk=sub.pk)
        previous = open_change(locked)
        if previous and previous.status == BoxChange.Status.PROVIDER_PENDING:
            raise DomainError("Há uma troca sendo confirmada com o provedor de pagamento. Tente mais tarde.")
        if previous:
            previous.status = BoxChange.Status.CANCELED
            previous.note = "Substituída por um novo pedido de troca."
            previous.save(update_fields=["status", "note", "updated_at"])
        promo = _continuous_promo(locked).first()
        full_price = price
        if promo:
            price = discounted(full_price, promo.percent_bp)
        change = BoxChange.objects.create(
            to_full_price_cents=full_price,
            subscription=locked, from_plan_id=locked.plan_id, to_plan=plan, to_offer=offer,
            commitment_months=locked.commitment_months, from_price_cents=locked.price_cents, to_price_cents=price,
            effective_cycle_number=number, effective_on=effective_on, requested_by=actor,
        )
        log_event(locked, "box_change_requested", actor=actor, to=plan.code, effective_on=str(effective_on),
                  price_cents=price)
    audit(actor, "box_change_requested", change, changes={"to": plan.code, "effective_on": str(effective_on)})
    return change


def cancel_change(sub: Subscription, *, actor) -> bool:
    with transaction.atomic():
        change = BoxChange.objects.select_for_update().filter(subscription=sub, status=BoxChange.Status.SCHEDULED).first()
        if change is None:
            return False
        if date.today() >= cutoff_for(change.effective_on):
            raise DomainError("A troca já está sendo aplicada e não pode mais ser desfeita neste trimestre.")
        change.status = BoxChange.Status.CANCELED
        change.note = "Desistência do assinante."
        change.save(update_fields=["status", "note", "updated_at"])
        log_event(sub, "box_change_canceled", actor=actor)
    return True


@transaction.atomic
def apply_change(change: BoxChange, *, today: date | None = None) -> str:
    """Aplica uma troca que chegou ao corte. Idempotente: só age sobre troca aberta."""
    today = today or date.today()
    sub = Subscription.objects.select_for_update().get(pk=change.subscription_id)
    change = BoxChange.objects.select_for_update().get(pk=change.pk)
    if change.status not in (BoxChange.Status.SCHEDULED, BoxChange.Status.PROVIDER_PENDING):
        return "noop"
    if today < cutoff_for(change.effective_on):
        return "not_due"
    if sub.status not in (Subscription.Status.ACTIVE, Subscription.Status.PAST_DUE, Subscription.Status.PAUSED) \
            or sub.cancel_requested_at:
        change.status = BoxChange.Status.CANCELED
        change.note = "Assinatura sem continuidade na data da troca."
        change.save(update_fields=["status", "note", "updated_at"])
        return "canceled"

    cycle = Cycle.objects.select_for_update().filter(subscription=sub, number=change.effective_cycle_number).first()
    already_paid = cycle is not None and cycle.paid_at is not None
    curated = cycle is not None and hasattr(cycle, "kit")

    promo = _continuous_promo(sub).select_for_update().first()
    # Pedidos anteriores à migração congelavam apenas o valor de tabela.
    full_price = change.to_full_price_cents if change.to_full_price_cents is not None else change.to_price_cents
    change.to_price_cents = discounted(full_price, promo.percent_bp) if promo else full_price

    # 1) Valor no provedor: cobranças pendentes e futuras passam ao valor do novo box.
    if sub.asaas_subscription_id:
        try:
            get_client().update_subscription(sub.asaas_subscription_id, value=(change.to_price_cents + sub.shipping_cents) / 100,
                                             updatePendingPayments=True)
        except AsaasError as exc:
            change.status = BoxChange.Status.PROVIDER_PENDING
            change.note = f"Provedor recusou a atualização de valor: {exc}"[:255]
            change.save(update_fields=["status", "note", "updated_at"])
            raise_alert(OperationalAlert.Kind.PAYMENT, f"Troca de box pendente no Asaas: {sub.number}",
                        detail="Atualize o valor da assinatura no Asaas; a troca é reaplicada na rotina diária.",
                        obj=sub, dedupe_key=f"boxchange-provider:{change.pk}")
            return "provider_pending"

    # 2) Assinatura local: box, oferta e valor mensal (a fidelidade não muda).
    sub.plan = change.to_plan
    sub.offer = change.to_offer
    sub.price_cents = change.to_price_cents
    sub.save(update_fields=["plan", "offer", "price_cents", "updated_at"])

    if promo:
        promo.full_price_cents = full_price
        promo.discounted_price_cents = change.to_price_cents
        promo.save(update_fields=["full_price_cents", "discounted_price_cents"])

    # 3) Ciclo de início: se ainda não foi pago, já sai no novo box e valor.
    if cycle is not None and not already_paid:
        cycle.plan = change.to_plan
        cycle.price_cents = change.to_price_cents
        cycle.offer_snapshot = cycle_offer_snapshot(sub)
        cycle.save(update_fields=["plan", "price_cents", "offer_snapshot", "updated_at"])
    elif already_paid and not curated:
        # Pago no valor antigo antes da troca ser aplicada (provedor adiantou a cobrança, rotina atrasou).
        cycle.plan = change.to_plan
        cycle.save(update_fields=["plan", "updated_at"])
        diff = change.to_price_cents - cycle.price_cents
        if diff > 0:
            _charge_difference(change, sub, diff)
        elif diff < 0:
            change.adjustment = BoxChange.Adjustment.CREDIT_OFFER
            change.adjustment_cents = -diff
    elif already_paid and curated:
        change.note = "Ciclo de início já em curadoria no box anterior: o novo box vale a partir do ciclo seguinte."

    change.status = BoxChange.Status.APPLIED
    change.applied_at = timezone.now()
    change.save()
    log_event(sub, "box_change_applied", to=change.to_plan.code, adjustment=change.adjustment,
              adjustment_cents=change.adjustment_cents)
    audit(None, "box_change_applied", change, changes={"to": change.to_plan.code, "adjustment": change.adjustment})
    return "applied"


def _charge_difference(change: BoxChange, sub: Subscription, diff: int) -> None:
    from apps.payments.models import Payment
    from apps.payments.services import ensure_customer, register_provider_payment

    data = get_client().create_payment(
        customer=ensure_customer(sub.user), billing_type=sub.billing_type, value_cents=diff, due_date=date.today(),
        description=f"PetVila Club · diferença da troca para o {change.to_plan.name}",
        external_reference=f"boxchange:{change.pk}",
    )
    payment = register_provider_payment(data, user=sub.user, purpose=Payment.Purpose.ADJUSTMENT)
    change.adjustment = BoxChange.Adjustment.CHARGE
    change.adjustment_cents = diff
    change.adjustment_payment = payment


def on_adjustment_paid(payment) -> None:
    BoxChange.objects.filter(adjustment_payment=payment, adjustment_paid_at__isnull=True).update(
        adjustment_paid_at=timezone.now())


def settle_credit(change: BoxChange, *, actor, choice: str) -> dict:
    """Downgrade com diferença já paga: o assinante escolhe crédito na loja ou estorno parcial."""
    from apps.orders.models import StoreCreditEntry
    from apps.payments.models import Payment, Refund

    with transaction.atomic():
        change = BoxChange.objects.select_for_update().get(pk=change.pk)
        if change.adjustment != BoxChange.Adjustment.CREDIT_OFFER:
            raise DomainError("Não há diferença a devolver nesta troca.")
        if choice == "credit":
            StoreCreditEntry.objects.create(user=change.subscription.user, kind=StoreCreditEntry.Kind.BOX_CHANGE,
                                            amount_cents=change.adjustment_cents, box_change=change, created_by=actor,
                                            note=f"Diferença da troca para o {change.to_plan.name}")
            change.adjustment = BoxChange.Adjustment.CREDIT
            change.save(update_fields=["adjustment", "updated_at"])
            log_event(change.subscription, "box_change_credit", actor=actor, cents=change.adjustment_cents)
            return {"message": "Crédito adicionado. Use na loja PetVila no checkout."}
        if choice != "refund":
            raise DomainError("Escolha crédito na loja ou estorno.")
        cycle = Cycle.objects.get(subscription=change.subscription, number=change.effective_cycle_number)
        payment = Payment.objects.filter(cycle=cycle, confirmed_at__isnull=False).first()
        if payment is None:
            raise DomainError("Cobrança do ciclo não encontrada. Fale com o atendimento.")
        refund = Refund.objects.create(payment=payment, value_cents=change.adjustment_cents,
                                       reason=f"Diferença da troca de box ({change.pk})",
                                       idempotency_key=f"boxchange:{change.pk}:refund", requested_by=actor)
        change.adjustment = BoxChange.Adjustment.REFUND
        change.save(update_fields=["adjustment", "updated_at"])
    try:
        get_client().refund_payment(payment.external_id, refund.value_cents, refund.reason)
    except AsaasError as exc:
        refund.status = Refund.Status.FAILED
        refund.error = str(exc)
        refund.save(update_fields=["status", "error", "updated_at"])
        raise_alert(OperationalAlert.Kind.RECONCILIATION, f"Estorno da troca de box falhou: {change.subscription.number}",
                    detail=str(exc), obj=refund)
        return {"message": "Pedido de estorno registrado. Nossa equipe vai concluir e avisar você."}
    Payment.objects.filter(pk=payment.pk).update(refunded_cents=payment.refunded_cents + refund.value_cents)
    refund.status = Refund.Status.DONE
    refund.save(update_fields=["status", "updated_at"])
    log_event(change.subscription, "box_change_refund", actor=actor, cents=refund.value_cents)
    return {"message": "Estorno solicitado no cartão usado na cobrança."}


def apply_due_changes(today: date | None = None) -> dict:
    today = today or date.today()
    result = {"applied": 0, "pending": 0}
    for change in BoxChange.objects.filter(status__in=[BoxChange.Status.SCHEDULED, BoxChange.Status.PROVIDER_PENDING]):
        outcome = apply_change(change, today=today)
        if outcome == "applied":
            result["applied"] += 1
        elif outcome == "provider_pending":
            result["pending"] += 1
    return result
