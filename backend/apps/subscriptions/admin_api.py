"""/admin › Club › Adesões: vagas do Club (estado, limite, reservas, exceções e histórico)."""

from __future__ import annotations

from django.shortcuts import get_object_or_404
from rest_framework.decorators import api_view
from rest_framework.response import Response

from apps.core.models import AuditLog
from apps.core.services import Roles, require_role

from . import admission
from .models import AdmissionSlot, ClubAdmission

VIEW = (Roles.GESTOR, Roles.FINANCEIRO, Roles.ATENDIMENTO, Roles.OPERACAO)
EDIT = (Roles.GESTOR,)

ACTIONS = {
    "club_admission_updated": "Configuração alterada",
    "club_admission_sold_out": "Box esgotado",
    "club_admission_extra": "Vaga extra liberada",
    "club_admission_released": "Reserva liberada",
}


def _config(cfg: ClubAdmission) -> dict:
    st = admission.club_state(cfg)
    plans = []
    total = {"limit": 0, "confirmed": 0, "reserved": 0, "expired_waiting": 0, "available": 0, "exceptions": 0}
    for code, (plan, eff) in st["plans"].items():
        pa = admission.plan_config(plan)
        plans.append({"id": plan.pk, "code": code, "name": plan.name, "limit": pa.limit,
                      "sold_out_at": pa.sold_out_at, "state": eff["state"], "accepting": eff["accepting"],
                      "block_reason": eff["reason"], "block_reason_label": eff["reason_label"],
                      "counts": eff["counts"]})
        for k in total:
            total[k] += eff["counts"][k]
    reasons = {p["block_reason"] for p in plans}
    block = "" if st["accepting"] and cfg.mode != ClubAdmission.Mode.PRE_LAUNCH else (
        "prelaunch" if cfg.mode == ClubAdmission.Mode.PRE_LAUNCH else "paused" if cfg.mode == ClubAdmission.Mode.PAUSED
        else "sold_out" if reasons == {"sold_out"} else "reserved")
    return {
        "mode": cfg.mode,
        "mode_label": cfg.get_mode_display(),
        "modes": [{"value": v, "label": label} for v, label in ClubAdmission.Mode.choices],
        "include_preexisting": cfg.include_preexisting,
        "card_reservation_minutes": cfg.card_reservation_minutes,
        "pix_reservation_hours": cfg.pix_reservation_hours,
        "reason": cfg.reason,
        "updated_at": cfg.updated_at,
        "updated_by": cfg.updated_by.get_full_name() or cfg.updated_by.email if cfg.updated_by else "",
        "state": st["state"],
        "accepting": st["accepting"],
        "block_reason": block,
        "block_reason_label": admission.REASON_LABELS.get(block, "") if block != "sold_out" else "Todos os boxes esgotados",
        "counts": total,
        "plans": plans,
    }


def _slot(slot: AdmissionSlot) -> dict:
    sub = slot.subscription
    user = sub.user
    return {
        "id": slot.pk,
        "status": slot.status,
        "status_label": slot.get_status_display(),
        "subscription": {"id": sub.pk, "number": sub.number, "status": sub.status,
                         "status_label": sub.get_status_display(), "billing_type": sub.billing_type,
                         "plan": sub.plan.name if sub.plan_id else "", "dog": sub.dog.name if sub.dog_id else ""},
        "customer": {"id": user.pk, "name": user.get_full_name() or user.email, "email": user.email},
        "created_at": slot.created_at,
        "expires_at": slot.expires_at,
        "confirmed_at": slot.confirmed_at,
        "released_at": slot.released_at,
        "release_reason": slot.release_reason,
        "preexisting": slot.preexisting,
        "extra": slot.extra,
    }


@api_view(["GET", "PATCH"])
def club_admission(request):
    if request.method == "GET":
        require_role(request.user, *VIEW)
        return Response(_config(admission.get_config()))
    require_role(request.user, *EDIT)
    d = request.data
    cfg = admission.update_config(
        request.user, reason=d.get("reason", ""), mode=d.get("mode"), limits=d.get("limits"),
        include_preexisting=d.get("include_preexisting"),
        card_reservation_minutes=d.get("card_reservation_minutes"),
        pix_reservation_hours=d.get("pix_reservation_hours"),
    )
    return Response(_config(cfg))


@api_view(["GET"])
def club_admission_slots(request):
    require_role(request.user, *VIEW)
    qs = AdmissionSlot.objects.select_related("subscription__user", "subscription__plan", "subscription__dog")
    status = request.query_params.get("status")
    if status in AdmissionSlot.Status.values:
        qs = qs.filter(status=status)
    else:
        qs = qs.exclude(status=AdmissionSlot.Status.RELEASED)
    return Response({"results": [_slot(s) for s in qs[:500]]})


@api_view(["POST"])
def club_admission_slot_action(request, pk: int, verb: str):
    require_role(request.user, *EDIT)
    slot = get_object_or_404(AdmissionSlot.objects.select_related("subscription"), pk=pk)
    reason = request.data.get("reason", "")
    if verb == "grant":
        admission.grant_extra(request.user, slot, reason=reason)
    elif verb == "release":
        admission.release_manual(request.user, slot, reason=reason)
    else:
        return Response({"detail": "Ação desconhecida."}, status=404)
    slot.refresh_from_db()
    return Response(_slot(slot))


@api_view(["GET"])
def club_admission_history(request):
    require_role(request.user, *VIEW)
    logs = AuditLog.objects.filter(action__in=list(ACTIONS)).select_related("actor")[:200]
    return Response({"results": [{
        "id": log.pk, "action": log.action, "action_label": ACTIONS[log.action],
        "actor": (log.actor.get_full_name() or log.actor.email) if log.actor else "Sistema",
        "reason": log.reason, "changes": log.changes, "object": log.object_repr, "created_at": log.created_at,
    } for log in logs]})
