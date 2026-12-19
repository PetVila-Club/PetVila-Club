"""Vagas do Club para novas assinaturas de box (PDR pré-lançamento, 19/12/2026).

Regras:
- Conta por box: cada cão assinado ocupa uma vaga (decisão do Felipe, 19/12/2026).
- Cada box (Happy, Essential, Care) tem o seu limite (PlanAdmission, pedido do Felipe em 19/12/2026). Quando as
  confirmadas de um box chegam ao limite, só ele fica esgotado e mostra a lista de espera; os outros seguem abertos.
  O modo (sem controle, pré-lançamento, aberto, pausado) continua valendo para o Club inteiro.
- A vaga é reservada no checkout, na mesma transação que cria a assinatura, com a linha de configuração travada
  (select_for_update). Sem vaga, nenhuma assinatura nem cobrança é criada.
- A vaga é confirmada no 1º pagamento do box (webhook do Asaas), uma vez só. Webhook repetido não conta de novo.
- Reserva vencida: o job confere a cobrança no Asaas antes de liberar. Pagamento que chega depois de liberada a
  reserva só ativa se ainda houver vaga; se não houver, a assinatura fica parada e abre alerta para o gestor decidir
  (vaga extra ou estorno). Nada de estorno automático.
- A contagem é acumulada (vaga confirmada continua ocupada se a assinatura for cancelada depois). Para abrir mais
  vagas num box esgotado, o gestor aumenta o limite dele.
- O modo "Sem controle" (padrão no primeiro deploy) mantém a venda livre como antes, mas já registra as vagas.
"""

from __future__ import annotations

from datetime import timedelta

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.core.exceptions import DomainError
from apps.core.models import OperationalAlert
from apps.core.services import audit, raise_alert

from apps.plans.models import Plan

from .models import AdmissionSlot, ClubAdmission, PlanAdmission, Subscription

# Estado público (o que a loja mostra). Nunca expõe números.
PRE_LAUNCH = "pre_launch"
OPEN = "open"
WAITLIST = "waitlist"

# Motivo do bloqueio, visível só no /admin.
REASON_LABELS = {
    "prelaunch": "Pré-lançamento: só cadastro de interesse",
    "paused": "Pausa manual",
    "sold_out": "Esgotado: todas as vagas do box confirmadas",
    "reserved": "Vagas restantes presas em pagamentos em andamento",
    "": "",
}

PUBLIC_COPY = {
    PRE_LAUNCH: {"cta": "Quero ser um dos primeiros membros",
                 "message": "O Club ainda não abriu. Deixe seu contato e avisamos quando as assinaturas começarem."},
    OPEN: {"cta": "Escolher meu plano", "message": ""},
    WAITLIST: {"cta": "Entrar na lista de espera",
               "message": "As vagas do Club estão preenchidas no momento. Entre na lista de espera e avisamos "
                          "sobre novas vagas conforme suas preferências de comunicação."},
}
PLAN_WAITLIST_MESSAGE = ("As vagas do {name} estão preenchidas no momento. Entre na lista de espera e avisamos "
                         "sobre novas vagas conforme suas preferências de comunicação.")
DEFAULT_PLAN_LIMIT = 50

OPEN_SUB_STATUSES = (Subscription.Status.ACTIVE, Subscription.Status.PAST_DUE, Subscription.Status.PAUSED)


def get_config(*, lock: bool = False) -> ClubAdmission:
    """A linha única de configuração. Com lock=True, trava até o fim da transação (precisa estar em atomic)."""
    cfg, _ = ClubAdmission.objects.get_or_create(pk=1)
    if lock:
        cfg = ClubAdmission.objects.select_for_update().get(pk=1)
    return cfg


def plan_config(plan: Plan) -> PlanAdmission:
    """Limite do box. Box novo começa com o padrão (o gestor ajusta no /admin)."""
    pa, _ = PlanAdmission.objects.get_or_create(plan=plan, defaults={"limit": DEFAULT_PLAN_LIMIT})
    return pa


def club_plans():
    """Boxes que aparecem no Club, na ordem da loja."""
    return list(Plan.objects.filter(is_active=True).order_by("pk"))


def _counted(cfg: ClubAdmission, plan: Plan):
    qs = AdmissionSlot.objects.filter(subscription__plan=plan)
    if not cfg.include_preexisting:
        qs = qs.filter(preexisting=False)
    return qs


def counts(cfg: ClubAdmission, plan: Plan, *, now=None) -> dict:
    now = now or timezone.now()
    limit = plan_config(plan).limit
    qs = _counted(cfg, plan)
    confirmed = qs.filter(status=AdmissionSlot.Status.CONFIRMED).count()
    reserved = qs.filter(status=AdmissionSlot.Status.RESERVED).filter(
        Q(expires_at__isnull=True) | Q(expires_at__gt=now)).count()
    expired_waiting = qs.filter(status=AdmissionSlot.Status.RESERVED, expires_at__lte=now).count()
    exceptions = AdmissionSlot.objects.filter(subscription__plan=plan, status=AdmissionSlot.Status.EXCEPTION).count()
    return {
        "limit": limit,
        "confirmed": confirmed,
        "reserved": reserved,
        "expired_waiting": expired_waiting,
        "available": max(0, limit - confirmed - reserved),
        "exceptions": exceptions,
    }


def effective_state(cfg: ClubAdmission, plan: Plan, *, now=None) -> dict:
    """Estado efetivo de um box: modo do Club + capacidade do box. `reason` é interno (admin)."""
    c = counts(cfg, plan, now=now)
    mode = cfg.mode
    if mode == ClubAdmission.Mode.OFF:
        state, reason = OPEN, ""
    elif mode == ClubAdmission.Mode.PRE_LAUNCH:
        state, reason = PRE_LAUNCH, "prelaunch"
    elif mode == ClubAdmission.Mode.PAUSED:
        state, reason = WAITLIST, "paused"
    elif c["confirmed"] >= c["limit"]:
        state, reason = WAITLIST, "sold_out"
    elif c["available"] <= 0:
        state, reason = WAITLIST, "reserved"
    else:
        state, reason = OPEN, ""
    return {"state": state, "accepting": state == OPEN, "reason": reason,
            "reason_label": REASON_LABELS.get(reason, ""), "counts": c}


def club_state(cfg: ClubAdmission | None = None, *, now=None) -> dict:
    """Estado do Club inteiro e de cada box. O Club está aberto se algum box aceita assinatura."""
    cfg = cfg or get_config()
    plans = {p.code: (p, effective_state(cfg, p, now=now)) for p in club_plans()}
    if cfg.mode == ClubAdmission.Mode.PRE_LAUNCH:
        state = PRE_LAUNCH
    elif cfg.mode == ClubAdmission.Mode.OFF or any(e["accepting"] for _, e in plans.values()):
        state = OPEN
    else:
        state = WAITLIST
    return {"state": state, "accepting": state == OPEN, "plans": plans}


def _public_copy(state: str, plan: Plan | None = None) -> dict:
    copy = dict(PUBLIC_COPY[state])
    if plan is not None and state == WAITLIST:
        copy["message"] = PLAN_WAITLIST_MESSAGE.format(name=plan.name)
    return copy


def public_state() -> dict:
    """O que a loja mostra: estado do Club e de cada box (pelo código do box). Nunca expõe números."""
    st = club_state()
    return {"state": st["state"], "accepting": st["accepting"], **_public_copy(st["state"]),
            "plans": {code: {"state": e["state"], "accepting": e["accepting"], **_public_copy(e["state"], plan)}
                      for code, (plan, e) in st["plans"].items()}}


def _expiry(cfg: ClubAdmission, billing_type: str):
    now = timezone.now()
    if billing_type == Subscription.BillingType.CREDIT_CARD:
        return now + timedelta(minutes=cfg.card_reservation_minutes)
    return now + timedelta(hours=cfg.pix_reservation_hours)


def _closed_error(state: str, plan: Plan) -> DomainError:
    if state == PRE_LAUNCH:
        msg = "O Club ainda não abriu para novas assinaturas. Deixe seu contato para ser avisado."
        code = "club_prelaunch"
    else:
        msg = (f"As vagas do {plan.name} estão preenchidas no momento. Nada foi cobrado. "
               "Entre na lista de espera para ser avisado sobre novas vagas.")
        code = "club_full"
    return DomainError(msg, code=code, status_code=409, data={"club_state": state, "plan": plan.code})


def reserve_for_checkout(cfg: ClubAdmission, subs: list[Subscription]) -> None:
    """Reserva uma vaga para cada assinatura de box nova desta contratação.

    Precisa ser chamada dentro de transaction.atomic(), com `cfg` travado (get_config(lock=True)), na mesma
    transação que criou as assinaturas. Assinatura que já tem vaga reservada/confirmada (retomada do mesmo
    checkout) não pega outra. Sem vaga suficiente para todas: DomainError e a transação inteira volta.
    """
    now = timezone.now()
    need = []
    for sub in subs:
        slot = AdmissionSlot.objects.filter(subscription=sub).first()
        if slot and (slot.status == AdmissionSlot.Status.CONFIRMED
                     or (slot.status == AdmissionSlot.Status.RESERVED
                         and (slot.expires_at is None or slot.expires_at > now))):
            continue
        need.append((sub, slot))
    if not need:
        return
    off = cfg.mode == ClubAdmission.Mode.OFF
    if not off:
        by_plan: dict[int, list] = {}
        for sub, _slot in need:
            by_plan.setdefault(sub.plan_id, []).append(sub)
        for subs_of_plan in by_plan.values():
            plan = subs_of_plan[0].plan
            eff = effective_state(cfg, plan, now=now)
            if not eff["accepting"]:
                raise _closed_error(eff["state"], plan)
            if eff["counts"]["available"] < len(subs_of_plan):
                raise _closed_error(WAITLIST, plan)
    for sub, slot in need:
        expires = _expiry(cfg, sub.billing_type)
        if slot is None:
            AdmissionSlot.objects.create(subscription=sub, status=AdmissionSlot.Status.RESERVED,
                                         expires_at=expires, preexisting=off)
        else:
            slot.status, slot.expires_at, slot.released_at, slot.release_reason = (
                AdmissionSlot.Status.RESERVED, expires, None, "")
            slot.save(update_fields=["status", "expires_at", "released_at", "release_reason", "updated_at"])


def release(sub: Subscription, reason: str) -> bool:
    """Libera a reserva de uma assinatura (ex.: o Asaas recusou criar a cobrança). Confirmada não é liberada."""
    with transaction.atomic():
        get_config(lock=True)
        slot = AdmissionSlot.objects.select_for_update().filter(subscription=sub).first()
        if slot is None or slot.status != AdmissionSlot.Status.RESERVED:
            return False
        slot.status, slot.released_at, slot.release_reason = AdmissionSlot.Status.RELEASED, timezone.now(), reason[:120]
        slot.save(update_fields=["status", "released_at", "release_reason", "updated_at"])
    return True


def _confirm(slot: AdmissionSlot, *, extra: bool = False) -> None:
    slot.status, slot.confirmed_at = AdmissionSlot.Status.CONFIRMED, timezone.now()
    slot.extra = slot.extra or extra
    slot.save(update_fields=["status", "confirmed_at", "extra", "updated_at"])


def _mark_sold_out(cfg: ClubAdmission, plan: Plan) -> None:
    """Registra (histórico) quando um box esgota. O estado vem da contagem; isto é só o registro."""
    if cfg.mode != ClubAdmission.Mode.OPEN:
        return
    pa = plan_config(plan)
    if pa.sold_out_at is not None:
        return
    if counts(cfg, plan)["confirmed"] >= pa.limit:
        pa.sold_out_at = timezone.now()
        pa.save(update_fields=["sold_out_at", "updated_at"])
        audit(None, "club_admission_sold_out", pa, changes={"plan": plan.name, "limit": pa.limit})


def admit_on_first_payment(sub: Subscription) -> bool:
    """Chamado no 1º pagamento de um box. True = pode ativar; False = pago sem vaga (fica parado, alerta aberto).

    Idempotente: webhook repetido encontra a vaga já confirmada (True) ou a exceção já registrada (False).
    """
    with transaction.atomic():
        cfg = get_config(lock=True)
        slot = AdmissionSlot.objects.select_for_update().filter(subscription=sub).first()
        if slot and slot.status == AdmissionSlot.Status.CONFIRMED:
            return True
        if slot and slot.status == AdmissionSlot.Status.RESERVED:
            # Reserva legítima: vale mesmo se o gestor pausou depois (PDR RF-06, item 7).
            _confirm(slot)
            _mark_sold_out(cfg, sub.plan)
            return True
        if slot and slot.status == AdmissionSlot.Status.EXCEPTION:
            return False
        # Sem reserva válida (venceu ou nunca existiu): só entra se ainda houver vaga agora.
        if cfg.mode == ClubAdmission.Mode.OFF:
            if slot is None:
                slot = AdmissionSlot.objects.create(subscription=sub, preexisting=True)
            _confirm(slot)
            return True
        eff = effective_state(cfg, sub.plan)
        if cfg.mode == ClubAdmission.Mode.OPEN and eff["accepting"]:
            if slot is None:
                slot = AdmissionSlot.objects.create(subscription=sub)
            _confirm(slot)
            _mark_sold_out(cfg, sub.plan)
            return True
        if slot is None:
            slot = AdmissionSlot.objects.create(subscription=sub, status=AdmissionSlot.Status.EXCEPTION)
        else:
            slot.status = AdmissionSlot.Status.EXCEPTION
            slot.save(update_fields=["status", "updated_at"])
    raise_alert(
        OperationalAlert.Kind.PAYMENT, f"Pago sem vaga no Club: {sub.number}",
        detail=("O 1º pagamento deste box chegou depois que a reserva venceu e não há vaga livre. A assinatura não "
                "foi ativada. Em Club › Adesões, libere uma vaga extra (ativa o box) ou estorne o pagamento."),
        obj=sub, dedupe_key=f"admission-exception:{sub.pk}")
    return False


def release_expired(*, now=None) -> dict:
    """Job (a cada execução do agendador): confere no Asaas as reservas vencidas antes de liberar."""
    from apps.payments.services import sync_payment

    now = now or timezone.now()
    released = kept = 0
    # Assinatura cancelada antes de pagar: a reserva sai na hora.
    gone = AdmissionSlot.objects.filter(
        status=AdmissionSlot.Status.RESERVED,
        subscription__status__in=[Subscription.Status.CANCELED, Subscription.Status.ENDED])
    for slot in gone.select_related("subscription"):
        released += int(release(slot.subscription, "assinatura cancelada antes do pagamento"))
    for slot in AdmissionSlot.objects.filter(status=AdmissionSlot.Status.RESERVED, expires_at__lte=now).select_related("subscription"):
        sub = slot.subscription
        for payment in sub.payments.filter(status__in=["PENDING", "OVERDUE"]):
            try:
                sync_payment(payment)  # se o dinheiro entrou, isto já confirma a vaga pelo fluxo normal
            except Exception as exc:  # noqa: BLE001 - sem resposta do Asaas não liberamos
                kept += 1
                sub_log(sub, "admission_sync_failed", error=str(exc)[:200])
                break
        else:
            slot.refresh_from_db()
            if slot.status == AdmissionSlot.Status.RESERVED:
                released += int(release(sub, "reserva vencida sem pagamento"))
    return {"released": released, "kept": kept}


def sub_log(sub, kind, **detail):
    from .services import log_event

    log_event(sub, kind, **detail)


# ---- ações do /admin ------------------------------------------------------------------------------------------

def update_config(actor, *, reason: str, mode: str | None = None, limits: dict | None = None,
                  include_preexisting: bool | None = None, card_reservation_minutes: int | None = None,
                  pix_reservation_hours: int | None = None) -> ClubAdmission:
    if not (reason or "").strip():
        raise DomainError("Informe o motivo da mudança.", code="reason_required")
    with transaction.atomic():
        cfg = get_config(lock=True)
        before = {"mode": cfg.mode, "include_preexisting": cfg.include_preexisting,
                  "card_reservation_minutes": cfg.card_reservation_minutes,
                  "pix_reservation_hours": cfg.pix_reservation_hours}
        if mode is not None:
            if mode not in ClubAdmission.Mode.values:
                raise DomainError("Modo inválido.")
            cfg.mode = mode
        # {código ou id do box: limite}. Subir o limite de um box esgotado reabre só ele.
        plan_changes = {}
        for key, value in (limits or {}).items():
            plan = Plan.objects.filter(Q(code=str(key)) | Q(pk=int(key) if str(key).isdigit() else None)).first()
            if plan is None:
                raise DomainError("Box desconhecido.")
            try:
                value = int(value)
            except (TypeError, ValueError):
                raise DomainError(f"Limite inválido para o {plan.name}.") from None
            if value < 0 or value > 100000:
                raise DomainError(f"Limite inválido para o {plan.name}.")
            pa = plan_config(plan)
            if pa.limit != value:
                plan_changes[f"limite {plan.name}"] = [pa.limit, value]
                pa.limit = value
                pa.sold_out_at = None
                pa.save(update_fields=["limit", "sold_out_at", "updated_at"])
        if include_preexisting is not None:
            cfg.include_preexisting = bool(include_preexisting)
        for field, value, top in (("card_reservation_minutes", card_reservation_minutes, 7 * 24 * 60),
                                  ("pix_reservation_hours", pix_reservation_hours, 30 * 24)):
            if value is not None:
                try:
                    value = int(value)
                except (TypeError, ValueError):
                    raise DomainError("Prazo de reserva inválido.") from None
                if not 1 <= value <= top:
                    raise DomainError("Prazo de reserva inválido.")
                setattr(cfg, field, value)
        cfg.reason = reason.strip()[:255]
        cfg.updated_by = actor if getattr(actor, "is_authenticated", False) else None
        cfg.save()
        for plan in club_plans():  # box que já abre cheio fica registrado como esgotado
            _mark_sold_out(cfg, plan)
        after = {"mode": cfg.mode, "include_preexisting": cfg.include_preexisting,
                 "card_reservation_minutes": cfg.card_reservation_minutes,
                 "pix_reservation_hours": cfg.pix_reservation_hours}
        changes = {k: [before[k], after[k]] for k in before if before[k] != after[k]}
        changes.update(plan_changes)
    audit(actor, "club_admission_updated", cfg, reason=reason, changes=changes)
    return cfg


def grant_extra(actor, slot: AdmissionSlot, *, reason: str) -> AdmissionSlot:
    """Pago sem vaga: o gestor abre uma vaga extra e o box é ativado pelo fluxo normal do pagamento."""
    from apps.payments.models import Payment

    from .services import on_cycle_paid

    if not (reason or "").strip():
        raise DomainError("Informe o motivo.", code="reason_required")
    with transaction.atomic():
        get_config(lock=True)
        slot = AdmissionSlot.objects.select_for_update().get(pk=slot.pk)
        if slot.status != AdmissionSlot.Status.EXCEPTION:
            raise DomainError("Esta vaga não está aguardando decisão.")
        _confirm(slot, extra=True)
    audit(actor, "club_admission_extra", slot.subscription, reason=reason)
    OperationalAlert.objects.filter(dedupe_key=f"admission-exception:{slot.subscription_id}").update(
        status=OperationalAlert.Status.RESOLVED, resolution=f"Vaga extra liberada: {reason}"[:500])
    paid = (Payment.objects.filter(subscription=slot.subscription, status__in=["CONFIRMED", "RECEIVED"])
            .order_by("created_at").first())
    if paid is not None:
        on_cycle_paid(paid)
    return slot


def release_manual(actor, slot: AdmissionSlot, *, reason: str) -> None:
    if not (reason or "").strip():
        raise DomainError("Informe o motivo.", code="reason_required")
    if slot.status != AdmissionSlot.Status.RESERVED:
        raise DomainError("Só uma reserva em andamento pode ser liberada.")
    release(slot.subscription, f"liberada no /admin: {reason}")
    audit(actor, "club_admission_released", slot.subscription, reason=reason)
