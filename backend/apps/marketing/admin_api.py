"""/admin: relatório da campanha (funil) e a lista de leads."""

from __future__ import annotations

from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.decorators import api_view
from rest_framework.response import Response

from apps.backoffice.models import Campaign
from apps.core.services import Roles, audit, require_role

from . import services
from .models import Lead

MARKETING_VIEW = (Roles.GESTOR, Roles.FINANCEIRO, Roles.ATENDIMENTO)
# Quem fala com o cliente (atendimento) também marca o lead como contatado.
LEAD_EDIT = (Roles.GESTOR, Roles.ATENDIMENTO)


@api_view(["GET"])
def campaign_report(request, pk: int):
    require_role(request.user, *MARKETING_VIEW)
    campaign = get_object_or_404(Campaign, pk=pk)
    return Response({"campaign": {"id": campaign.pk, "name": campaign.name}, "funnel": services.funnel(campaign)})


def _filtered(request):
    qs = Lead.objects.select_related("campaign")
    p = request.query_params
    if p.get("campaign"):
        qs = qs.filter(campaign_id=p["campaign"])
    if p.get("q"):
        q = p["q"].strip()
        qs = qs.filter(Q(name__icontains=q) | Q(email__icontains=q) | Q(phone__icontains=q))
    if p.get("opt_in") == "whatsapp":
        qs = qs.filter(whatsapp_opt_in=True)
    elif p.get("opt_in") == "email":
        qs = qs.filter(email_opt_in=True)
    if p.get("contacted") == "no":
        qs = qs.filter(contacted_at__isnull=True)
    return qs


@api_view(["GET"])
def leads(request):
    require_role(request.user, *MARKETING_VIEW)
    rows = list(_filtered(request)[:5000])
    statuses = services.lead_statuses(rows)
    out = [services.lead_row(lead, statuses[lead.pk]) for lead in rows]
    status = request.query_params.get("status")
    if status == "not_bought":
        out = [r for r in out if r["status"] in ("lead", "account")]
    elif status == "bought":
        out = [r for r in out if r["status"] in ("bought", "subscribed")]
    elif status == "gift":
        out = [r for r in out if r["status"] == "subscribed" and r["gift"] and not r["gift_delivered_at"]]
    counts = {"all": len(rows),
              "not_bought": sum(1 for s in statuses.values() if s["status"] in ("lead", "account")),
              "bought": sum(1 for s in statuses.values() if s["status"] in ("bought", "subscribed")),
              "gift": sum(1 for r in rows if statuses[r.pk]["status"] == "subscribed" and r.gift
                          and not r.gift_delivered_at)}
    return Response({"results": out, "counts": counts})


@api_view(["PATCH", "DELETE"])
def lead_detail(request, pk: int):
    require_role(request.user, *LEAD_EDIT)
    lead = get_object_or_404(Lead.objects.select_related("campaign"), pk=pk)
    if request.method == "DELETE":
        require_role(request.user, Roles.GESTOR)
        audit(request.user, "lead_deleted", lead, reason="Exclusão do lead (LGPD)")
        lead.delete()
        return Response(status=204)
    now = timezone.now()
    data = request.data
    fields = []
    if "contacted" in data:
        lead.contacted_at = now if data.get("contacted") else None
        fields.append("contacted_at")
    if "gift_delivered" in data:
        lead.gift_delivered_at = now if data.get("gift_delivered") else None
        fields.append("gift_delivered_at")
    if "notes" in data:
        lead.notes = str(data.get("notes") or "")[:2000]
        fields.append("notes")
    if "email_opt_in" in data:  # o cliente pediu para sair
        lead.email_opt_in = bool(data.get("email_opt_in")) and lead.email_opt_in
        fields.append("email_opt_in")
    if "whatsapp_opt_in" in data:
        lead.whatsapp_opt_in = bool(data.get("whatsapp_opt_in")) and lead.whatsapp_opt_in
        fields.append("whatsapp_opt_in")
    if fields:
        lead.save(update_fields=[*fields, "updated_at"])
    status = services.lead_statuses([lead])[lead.pk]
    return Response(services.lead_row(lead, status))
