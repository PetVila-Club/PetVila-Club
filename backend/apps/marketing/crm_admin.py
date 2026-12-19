"""/admin › Marketing › CRM: contatos, lista de espera, histórico, contadores e exportação."""

from __future__ import annotations

import csv
from datetime import datetime, time

from django.db.models import Count, Exists, OuterRef, Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.decorators import api_view
from rest_framework.response import Response

from apps.core.services import Roles, audit, require_role

from . import crm
from .models import Contact, ContactEvent, WaitlistEntry

VIEW = (Roles.GESTOR, Roles.FINANCEIRO, Roles.ATENDIMENTO)
EDIT = (Roles.GESTOR, Roles.ATENDIMENTO)
EXPORT = (Roles.GESTOR,)
ACTIVE = [WaitlistEntry.Status.WAITING, WaitlistEntry.Status.INVITED]
PAGE = 50


def _date(value: str | None, end: bool = False):
    try:
        d = datetime.strptime(value or "", "%Y-%m-%d").date()
    except ValueError:
        return None
    return timezone.make_aware(datetime.combine(d, time.max if end else time.min))


def _filtered(request):
    p = request.query_params
    active_wait = WaitlistEntry.objects.filter(contact=OuterRef("pk"), status__in=ACTIVE)
    qs = Contact.objects.select_related("first_campaign", "user").annotate(on_waitlist=Exists(active_wait))
    if p.get("q"):
        q = p["q"].strip()
        qs = qs.filter(Q(name__icontains=q) | Q(email__icontains=q) | Q(phone__icontains="".join(c for c in q if c.isdigit()) or q))
    if p.get("interest") in crm.INTERESTS:
        qs = qs.filter(interests__contains=[p["interest"]])
    if p.get("plan") in crm.PLANS:
        qs = qs.filter(preferred_plan=p["plan"])
    if p.get("source"):
        qs = qs.filter(first_source=p["source"])
    if p.get("heard_from") in crm.HEARD_FROM:
        qs = qs.filter(heard_from=p["heard_from"])
    if p.get("heard_from_detail"):
        qs = qs.filter(heard_from_detail__icontains=p["heard_from_detail"].strip())
    if p.get("campaign"):
        qs = qs.filter(first_campaign_id=p["campaign"])
    if p.get("waitlist") in {s.value for s in WaitlistEntry.Status}:
        qs = qs.filter(waitlist__status=p["waitlist"]).distinct()
    if p.get("converted") == "1":
        qs = qs.filter(events__kind=ContactEvent.Kind.CONVERTED).distinct()
    if p.get("opt_in") == "email":
        qs = qs.filter(email_opt_in=True)
    elif p.get("opt_in") == "whatsapp":
        qs = qs.filter(whatsapp_opt_in=True)
    start, end = _date(p.get("from")), _date(p.get("to"), end=True)
    if start:
        qs = qs.filter(Q(first_seen_at__gte=start) | Q(first_seen_at__isnull=True, created_at__gte=start))
    if end:
        qs = qs.filter(Q(first_seen_at__lte=end) | Q(first_seen_at__isnull=True, created_at__lte=end))
    return qs


def _row(c: Contact) -> dict:
    return {
        "id": c.pk, "name": c.name, "email": c.email, "phone": c.phone, "interests": c.interests,
        "preferred_plan": c.preferred_plan, "first_seen_at": c.first_seen_at, "first_source": c.first_source,
        "heard_from": c.heard_from, "heard_from_label": crm.HEARD_FROM.get(c.heard_from, ""),
        "heard_from_detail": c.heard_from_detail,
        "campaign": c.first_campaign.name if c.first_campaign_id else "", "last_seen_at": c.last_seen_at,
        "email_opt_in": c.email_opt_in, "whatsapp_opt_in": c.whatsapp_opt_in, "unsubscribed_at": c.unsubscribed_at,
        "on_waitlist": getattr(c, "on_waitlist", None), "customer_id": c.user_id, "created_at": c.created_at,
    }


def _entry(e: WaitlistEntry) -> dict:
    return {"id": e.pk, "status": e.status, "status_label": e.get_status_display(), "preferred_plan": e.preferred_plan,
            "source": e.source, "joined_at": e.joined_at, "invited_at": e.invited_at, "converted_at": e.converted_at,
            "removed_at": e.removed_at, "subscription": e.subscription.number if e.subscription_id else ""}


@api_view(["GET"])
def contacts(request):
    require_role(request.user, *VIEW)
    qs = _filtered(request).order_by("-last_seen_at", "-pk")
    try:
        page = max(1, int(request.query_params.get("page") or 1))
    except ValueError:
        page = 1
    total = qs.count()
    rows = [_row(c) for c in qs[(page - 1) * PAGE: page * PAGE]]
    return Response({"count": total, "page": page, "page_size": PAGE, "results": rows})


@api_view(["GET", "PATCH"])
def contact_detail(request, pk: int):
    require_role(request.user, *VIEW)
    contact = get_object_or_404(Contact.objects.select_related("first_campaign", "user"), pk=pk)
    if request.method == "PATCH":
        require_role(request.user, *EDIT)
        if "notes" in request.data:
            contact.notes = str(request.data.get("notes") or "")[:5000]
            contact.save(update_fields=["notes", "updated_at"])
            audit(request.user, "crm_contact_notes", contact)
        if request.data.get("opt_out") in ("all", "email", "whatsapp"):
            crm.opt_out(contact, actor=request.user, channel=request.data["opt_out"],
                        reason=str(request.data.get("reason") or ""))
            audit(request.user, "crm_contact_opt_out", contact, changes={"channel": request.data["opt_out"]})
    user = contact.user
    subs = []
    if user is not None:
        subs = [{"number": s.number, "kind": s.kind, "status": s.status, "status_label": s.get_status_display(),
                 "plan": s.plan.name if s.plan_id else ""}
                for s in user.subscriptions.select_related("plan").order_by("-created_at")[:20]]
    events = contact.events.select_related("campaign", "actor")[:200]
    return Response({
        **_row(contact),
        "first_page": contact.first_page, "first_utm": contact.first_utm, "notes": contact.notes,
        "email_opt_in_at": contact.email_opt_in_at, "whatsapp_opt_in_at": contact.whatsapp_opt_in_at,
        "privacy_version": contact.privacy_version, "privacy_accepted_at": contact.privacy_accepted_at,
        "customer": {"id": user.pk, "name": user.get_full_name() or user.email} if user else None,
        "subscriptions": subs,
        "waitlist": [_entry(e) for e in contact.waitlist.select_related("subscription").order_by("-joined_at")],
        "events": [{"id": e.pk, "kind": e.kind, "kind_label": e.get_kind_display(), "source": e.source,
                    "page": e.page, "campaign": e.campaign.name if e.campaign_id else "", "data": e.data,
                    "actor": (e.actor.get_full_name() or e.actor.email) if e.actor_id else "",
                    "created_at": e.created_at} for e in events],
    })


@api_view(["POST"])
def waitlist_action(request, pk: int, verb: str):
    require_role(request.user, *EDIT)
    entry = get_object_or_404(WaitlistEntry.objects.select_related("contact"), pk=pk)
    if verb == "invite":
        crm.invite(entry, actor=request.user, note=str(request.data.get("note") or ""))
    elif verb == "remove":
        crm.remove_from_waitlist(entry, actor=request.user, reason=str(request.data.get("reason") or ""))
    else:
        return Response({"detail": "Ação desconhecida."}, status=404)
    audit(request.user, f"crm_waitlist_{verb}", entry.contact)
    entry.refresh_from_db()
    return Response(_entry(entry))


@api_view(["GET"])
def waitlist(request):
    """Fila da lista de espera, na ordem de entrada."""
    require_role(request.user, *VIEW)
    status = request.query_params.get("status") or "active"
    qs = WaitlistEntry.objects.select_related("contact", "subscription")
    qs = qs.filter(status__in=ACTIVE) if status == "active" else qs.filter(status=status)
    rows = []
    for position, e in enumerate(qs.order_by("joined_at", "pk")[:1000], start=1):
        rows.append({**_entry(e), "position": position, "contact": {
            "id": e.contact_id, "name": e.contact.name, "email": e.contact.email, "phone": e.contact.phone,
            "email_opt_in": e.contact.email_opt_in, "whatsapp_opt_in": e.contact.whatsapp_opt_in,
            "unsubscribed": e.contact.unsubscribed_at is not None}})
    return Response({"results": rows})


@api_view(["GET"])
def summary(request):
    """Contadores: contatos únicos (pessoas) e eventos (cadastros) são números diferentes de propósito."""
    require_role(request.user, *VIEW)
    start, end = _date(request.query_params.get("from")), _date(request.query_params.get("to"), end=True)
    events = ContactEvent.objects.all()
    if start:
        events = events.filter(created_at__gte=start)
    if end:
        events = events.filter(created_at__lte=end)
    by_kind = dict(events.values_list("kind").annotate(n=Count("pk")))
    wl = dict(WaitlistEntry.objects.values_list("status").annotate(n=Count("pk")))
    from apps.subscriptions import admission

    cfg = admission.get_config()
    confirmed = sum(admission.counts(cfg, plan)["confirmed"] for plan in admission.club_plans())
    return Response({
        "contacts": Contact.objects.count(),
        "contacts_club": Contact.objects.filter(interests__contains=["club"]).count(),
        "contacts_email_opt_in": Contact.objects.filter(email_opt_in=True).count(),
        "contacts_whatsapp_opt_in": Contact.objects.filter(whatsapp_opt_in=True).count(),
        "waitlist_active": wl.get("waiting", 0) + wl.get("invited", 0),
        "waitlist_invited": wl.get("invited", 0),
        "waitlist_converted": wl.get("converted", 0),
        "converted_contacts": Contact.objects.filter(events__kind=ContactEvent.Kind.CONVERTED).distinct().count(),
        "admissions_confirmed": confirmed,
        "events_in_period": {k: by_kind.get(k, 0) for k in ContactEvent.Kind.values},
    })


@api_view(["GET"])
def export(request):
    """CSV dos contatos filtrados. Só gestor; fica registrado na auditoria."""
    require_role(request.user, *EXPORT)
    qs = _filtered(request).order_by("pk")
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = 'attachment; filename="crm-petvila.csv"'
    response.write("\ufeff")
    writer = csv.writer(response, delimiter=";")
    writer.writerow(["nome", "e-mail", "whatsapp", "interesses", "plano", "origem", "como conheceu",
                     "detalhe (condomínio, quem indicou)", "primeiro cadastro",
                     "aceita e-mail", "aceita whatsapp", "descadastrado", "na lista de espera"])
    n = 0
    for c in qs.iterator():
        n += 1
        writer.writerow([c.name, c.email, c.phone, ",".join(c.interests or []), c.preferred_plan, c.first_source,
                         crm.HEARD_FROM.get(c.heard_from, ""), c.heard_from_detail,
                         c.first_seen_at.strftime("%d/%m/%Y") if c.first_seen_at else "",
                         "sim" if c.email_opt_in else "não", "sim" if c.whatsapp_opt_in else "não",
                         "sim" if c.unsubscribed_at else "não", "sim" if c.on_waitlist else "não"])
    audit(request.user, "crm_export", Contact(pk=0), changes={"rows": n, "filters": dict(request.query_params)})
    return response
