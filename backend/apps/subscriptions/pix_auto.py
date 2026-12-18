"""Pix Automático nas assinaturas por Pix (18/12/2026).

Como funciona no Asaas (oferta automática em assinaturas, "Jornada 4" do Pix):
- toda assinatura criada por Pix, mensal (ou semanal, trimestral, semestral, anual) e sem desconto configurado no
  Asaas ganha uma autorização de Pix Automático com status CREATED;
- o QR Code da cobrança em aberto vem "composto": ao pagar, o app do banco oferece autorizar o débito automático;
- autorizada (ACTIVE), as mensalidades seguintes são debitadas sozinhas no vencimento;
- sem autorização, cada mensalidade chega como um Pix comum, e a oferta volta no QR Code da próxima.

Os eventos PIX_AUTOMATIC_RECURRING_* chegam pelo mesmo webhook das cobranças (precisam estar marcados no Asaas).
A confirmação do dinheiro continua vindo por PAYMENT_CONFIRMED/RECEIVED, tratada em apps.payments.

Atenção: mudar valor, ciclo, vencimento ou meio de pagamento da assinatura no Asaas cancela a autorização
(ex.: troca de box, fim do desconto de campanha). O cliente volta a receber um Pix por mês até autorizar de novo.
"""

from __future__ import annotations

import logging

from django.db import transaction
from django.utils import timezone

from apps.core.models import OperationalAlert
from apps.core.services import raise_alert
from apps.payments.asaas import AsaasError, get_client

from .models import Subscription

logger = logging.getLogger(__name__)

PREFIX = "PIX_AUTOMATIC_RECURRING_"
AUTH_EVENTS = {
    "PIX_AUTOMATIC_RECURRING_AUTHORIZATION_CREATED": Subscription.PixAuto.CREATED,
    "PIX_AUTOMATIC_RECURRING_AUTHORIZATION_ACTIVATED": Subscription.PixAuto.ACTIVE,
    "PIX_AUTOMATIC_RECURRING_AUTHORIZATION_CANCELLED": Subscription.PixAuto.CANCELLED,
    "PIX_AUTOMATIC_RECURRING_AUTHORIZATION_EXPIRED": Subscription.PixAuto.EXPIRED,
    "PIX_AUTOMATIC_RECURRING_AUTHORIZATION_REFUSED": Subscription.PixAuto.REFUSED,
}
PROVIDER_STATUS = {
    "CREATED": Subscription.PixAuto.CREATED,
    "ACTIVE": Subscription.PixAuto.ACTIVE,
    "CANCELLED": Subscription.PixAuto.CANCELLED,
    "EXPIRED": Subscription.PixAuto.EXPIRED,
    "REFUSED": Subscription.PixAuto.REFUSED,
}
TERMINAL = {Subscription.PixAuto.CANCELLED, Subscription.PixAuto.EXPIRED, Subscription.PixAuto.REFUSED}
# Os eventos podem chegar fora de ordem (ex.: ACTIVATED antes de CREATED): nunca voltar de um estado mais adiante.
RANK = {"": 0, Subscription.PixAuto.CREATED: 1, Subscription.PixAuto.ACTIVE: 2,
        Subscription.PixAuto.CANCELLED: 3, Subscription.PixAuto.EXPIRED: 3, Subscription.PixAuto.REFUSED: 3}
# Motivos de cancelamento que partem do próprio cliente (não pedem atenção da equipe).
PAYER_REASONS = {"REQUESTED_BY_PAYER_USER", "REQUESTED_BY_PAYER", "PAYER_REQUEST"}


def is_pix_auto_event(event_type: str) -> bool:
    return event_type.startswith(PREFIX)


def payment_id_of(payload: dict) -> str:
    """Cobrança ligada ao evento (só as instruções de pagamento trazem)."""
    return str((payload.get("paymentInstruction") or {}).get("paymentId") or "")


def _find_subscription(auth: dict) -> Subscription | None:
    auth_id = str(auth.get("id") or "")
    if auth_id:
        sub = Subscription.objects.select_for_update().filter(pix_auto_authorization_id=auth_id).first()
        if sub:
            return sub
    provider_sub = auth.get("subscriptionId")
    if provider_sub:
        return Subscription.objects.select_for_update().filter(asaas_subscription_id=provider_sub).first()
    return None


def apply_authorization(sub: Subscription, auth: dict, status: str, *, source: str) -> str:
    """Grava o estado da autorização na assinatura. Devolve o resultado para o registro do evento."""
    from .services import log_event

    auth_id = str(auth.get("id") or "")
    current = sub.pix_auto_status or ""
    if auth_id and sub.pix_auto_authorization_id and auth_id != sub.pix_auto_authorization_id:
        # Autorização nova para a mesma assinatura: só substitui a antiga se esta já acabou.
        if current not in TERMINAL:
            return "ignored:other_authorization"
        current = ""
    if current == status and (not auth_id or auth_id == sub.pix_auto_authorization_id):
        return "noop"
    if RANK.get(status, 0) < RANK.get(current, 0):
        if auth_id and not sub.pix_auto_authorization_id:
            sub.pix_auto_authorization_id = auth_id
            sub.save(update_fields=["pix_auto_authorization_id", "updated_at"])
        return f"ignored:late_event({status}<{current})"
    was_active = current == Subscription.PixAuto.ACTIVE
    sub.pix_auto_status = status
    if auth_id:
        sub.pix_auto_authorization_id = auth_id
    sub.pix_auto_updated_at = timezone.now()
    sub.save(update_fields=["pix_auto_status", "pix_auto_authorization_id", "pix_auto_updated_at", "updated_at"])
    reason = auth.get("cancellationReason") or ""
    log_event(sub, f"pix_auto_{status}", authorization=auth_id, reason=reason, source=source)
    if status == Subscription.PixAuto.CANCELLED and was_active and reason not in PAYER_REASONS \
            and sub.status not in (Subscription.Status.CANCELED, Subscription.Status.ENDED):
        raise_alert(OperationalAlert.Kind.PAYMENT, f"Pix Automático cancelado: {sub.number}",
                    detail=(f"A autorização de débito automático foi cancelada ({reason or 'sem motivo informado'}). "
                            "As próximas mensalidades chegam ao cliente como Pix comum até ele autorizar de novo. "
                            "Isso acontece quando o valor, o vencimento ou o meio de pagamento da assinatura muda."),
                    obj=sub, dedupe_key=f"pix-auto-cancelled:{auth_id or sub.pk}")
    return f"pix_auto:{status}"


@transaction.atomic
def apply_event(event_type: str, payload: dict) -> str:
    if event_type == "PIX_AUTOMATIC_RECURRING_ELIGIBILITY_UPDATED":
        eligibility = payload.get("eligibility") or {}
        if eligibility.get("status") == "INELIGIBLE":
            reasons = ", ".join(str(r) for r in eligibility.get("ineligibleReasons") or []) or "sem motivo informado"
            raise_alert(OperationalAlert.Kind.INTEGRATION, "Conta do Asaas sem Pix Automático",
                        detail=f"O Asaas informou que a conta ficou inelegível ao Pix Automático ({reasons}). "
                               "As assinaturas por Pix continuam, mas sem a oferta de débito automático.",
                        dedupe_key=f"pix-auto-ineligible:{payload.get('id') or timezone.now().date()}")
        elif eligibility.get("status") == "ELIGIBLE":
            raise_alert(OperationalAlert.Kind.INTEGRATION, "Conta do Asaas liberada para o Pix Automático",
                        detail="Marque todos os eventos PIX_AUTOMATIC_RECURRING_ no webhook \"Loja PetVila\" do Asaas "
                               "(Integrações › Webhooks). Assinaturas por Pix criadas daqui em diante recebem a oferta "
                               "de débito automático.",
                        dedupe_key=f"pix-auto-eligible:{payload.get('id') or timezone.now().date()}")
        return f"eligibility:{eligibility.get('status', '')}"

    if event_type in AUTH_EVENTS:
        auth = payload.get("authorization") or {}
        sub = _find_subscription(auth)
        if sub is None:
            # Autorização avulsa (não criada por assinatura da loja) ou assinatura de outra origem.
            return "ignored:unknown_authorization"
        return apply_authorization(sub, auth, AUTH_EVENTS[event_type], source="webhook")

    if event_type.startswith(PREFIX + "PAYMENT_INSTRUCTION_"):
        return _apply_instruction(event_type, payload.get("paymentInstruction") or {})
    return "ignored:pix_auto_event"


def _apply_instruction(event_type: str, instruction: dict) -> str:
    from apps.payments.models import Payment

    from .services import log_event

    payment = Payment.objects.filter(external_id=instruction.get("paymentId") or "").select_related("subscription").first()
    if payment is None or payment.subscription_id is None:
        return "ignored:unknown_payment"
    sub = payment.subscription
    what = event_type.removeprefix(PREFIX + "PAYMENT_INSTRUCTION_").lower()
    log_event(sub, f"pix_auto_debit_{what}", payment=payment.external_id, due_date=instruction.get("dueDate") or "")
    if what == "refused" and not payment.is_paid:
        # Sem saldo/limite ou banco recusou: a cobrança segue em aberto e pode ser paga como Pix comum.
        from apps.notifications import services as emails

        emails.subscription_pix_due(sub, payment, debit_refused=True)
    return f"instruction:{what}"


def sync_authorization(sub: Subscription) -> str:
    """Consulta o Asaas (GET /pix/automatic/authorizations?subscriptionId=) e alinha o estado local.

    Serve para quando os eventos do Pix Automático não estão ligados no webhook, ou um evento se perdeu.
    """
    if sub.billing_type != Subscription.BillingType.PIX or not sub.asaas_subscription_id:
        return "ignored:not_pix"
    try:
        found = get_client().list_pix_automatic_authorizations(sub.asaas_subscription_id)
    except AsaasError as exc:
        logger.info("Pix Automático: consulta falhou para %s: %s", sub.number, exc)
        return "error"
    if not found:
        Subscription.objects.filter(pk=sub.pk).update(pix_auto_updated_at=timezone.now())
        return "none"
    # A mais recente que ainda vale; senão, a última da lista.
    live = [a for a in found if a.get("status") in ("CREATED", "ACTIVE")]
    auth = (live or found)[-1]
    status = PROVIDER_STATUS.get(auth.get("status") or "")
    if not status:
        return "ignored:unknown_status"
    with transaction.atomic():
        locked = Subscription.objects.select_for_update().get(pk=sub.pk)
        result = apply_authorization(locked, auth, status, source="sync")
        if not result.startswith("pix_auto:"):
            Subscription.objects.filter(pk=sub.pk).update(pix_auto_updated_at=timezone.now())
        return result


def sync_open_authorizations(limit: int = 100, every_hours: int = 12) -> dict:
    """Rotina: confere no Asaas, no máximo a cada `every_hours`, as assinaturas por Pix cuja autorização ainda não
    chegou a um estado final (rede de segurança para evento de webhook perdido ou não ligado)."""
    from datetime import timedelta

    from django.db.models import F, Q

    stale = timezone.now() - timedelta(hours=every_hours)
    qs = (Subscription.objects.filter(Q(pix_auto_updated_at__isnull=True) | Q(pix_auto_updated_at__lt=stale),
                                      billing_type=Subscription.BillingType.PIX,
                                      asaas_subscription_id__isnull=False,
                                      status__in=[Subscription.Status.ACTIVE, Subscription.Status.PAST_DUE,
                                                  Subscription.Status.PENDING])
          .exclude(pix_auto_status__in=list(TERMINAL))
          .order_by(F("pix_auto_updated_at").asc(nulls_first=True))[:limit])
    changed = 0
    for sub in qs:
        if sync_authorization(sub).startswith("pix_auto:"):
            changed += 1
    return {"checked": len(qs), "changed": changed}
