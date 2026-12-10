"""Clientes, atendimento e avaliações no painel de gestão (antes só no /painel/)."""
from __future__ import annotations

from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Count, Q, Sum
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers
from rest_framework.decorators import api_view
from rest_framework.response import Response

from apps.core.exceptions import DomainError
from apps.core.services import Roles, audit, has_role, require_role
from apps.orders.models import Order, StoreCreditEntry
from apps.reviews.models import Review
from apps.support.models import Ticket, TicketMessage

from .billing import PAYMENT_READ, payment_row

User = get_user_model()

CUSTOMER_READ = (Roles.GESTOR, Roles.ATENDIMENTO, Roles.FINANCEIRO, Roles.OPERACAO, Roles.CURADOR)
CUSTOMER_EDIT = (Roles.GESTOR, Roles.ATENDIMENTO)
CREDIT_EDIT = (Roles.GESTOR, Roles.FINANCEIRO)
CUSTOMER_DELETE = (Roles.GESTOR,)
SUPPORT = (Roles.GESTOR, Roles.ATENDIMENTO)
SUPPORT_READ = (Roles.GESTOR, Roles.ATENDIMENTO, Roles.FINANCEIRO)
REVIEWS = (Roles.GESTOR, Roles.ATENDIMENTO, Roles.CURADOR)
OPEN_TICKET = (Ticket.Status.RECEIVED, Ticket.Status.IN_PROGRESS, Ticket.Status.WAITING_CUSTOMER)


def _name(user) -> str:
    return (user.full_name or user.email) if user else "—"


def _customers():
    """Clientes da loja: sem papel da equipe e sem superusuário."""
    return User.objects.filter(is_superuser=False).exclude(groups__name__in=Roles.ALL)


# ---------------------------------------------------------------- clientes


@api_view(["GET"])
def customers_list(request):
    require_role(request.user, *CUSTOMER_READ)
    qs = _customers().annotate(
        active_subs=Count("subscriptions", filter=Q(subscriptions__status__in=("active", "past_due", "paused")), distinct=True),
        orders_count=Count("orders", distinct=True),
        dogs_count=Count("dogs", filter=Q(dogs__is_active=True), distinct=True),
        open_tickets=Count("tickets", filter=Q(tickets__status__in=OPEN_TICKET), distinct=True),
    ).order_by("-date_joined")
    q = (request.query_params.get("q") or "").strip()
    if q:
        digits = "".join(ch for ch in q if ch.isdigit())
        cond = Q(full_name__icontains=q) | Q(email__icontains=q) | Q(dogs__name__icontains=q)
        if len(digits) >= 4:
            cond |= Q(phone__contains=digits) | Q(cpf__contains=digits)
        qs = qs.filter(cond).distinct()
    if request.query_params.get("filter") == "subscribers":
        qs = qs.filter(active_subs__gt=0)
    elif request.query_params.get("filter") == "tickets":
        qs = qs.filter(open_tickets__gt=0)
    credits = dict(StoreCreditEntry.objects.values("user").annotate(s=Sum("amount_cents")).values_list("user", "s"))
    return Response([
        {"id": u.pk, "name": u.full_name or u.email, "email": u.email, "phone": u.phone, "date_joined": u.date_joined,
         "is_active": u.is_active, "active_subscriptions": u.active_subs, "orders": u.orders_count, "dogs": u.dogs_count,
         "open_tickets": u.open_tickets, "credit_cents": credits.get(u.pk, 0) or 0, "marketing_opt_in": u.marketing_opt_in}
        for u in qs[:300]
    ])


def _dog(d) -> dict:
    return {"id": d.pk, "name": d.name, "breed": d.breed, "size": d.get_size_display() if d.size else "",
            "birth_date": d.birth_date, "estimated_age_years": d.estimated_age_years,
            "weight_kg": str(d.weight_kg) if d.weight_kg is not None else None,
            "temperament": d.get_temperament_display() if d.temperament else "",
            "bite_intensity": d.get_bite_intensity_display() if d.bite_intensity else "",
            "preferences": [t.name for t in d.preferences.all()], "restrictions": [t.name for t in d.restrictions.all()],
            "health_conditions": [t.name for t in d.health_conditions.all()], "notes": d.notes, "is_active": d.is_active,
            "missing": d.missing_required_fields(), "profile_version": d.profile_version}


def _ticket_row(t: Ticket) -> dict:
    return {"id": t.pk, "protocol": t.protocol, "kind": t.kind, "kind_label": t.get_kind_display(), "status": t.status,
            "status_label": t.get_status_display(), "subject": t.subject, "reference": t.reference,
            "customer": {"id": t.user_id, "name": _name(t.user), "email": t.user.email},
            "assigned_to": t.assigned_to_id, "assigned_name": _name(t.assigned_to) if t.assigned_to_id else None,
            "due_at": t.due_at, "overdue": bool(t.due_at and t.due_at < timezone.now() and t.status in OPEN_TICKET),
            "created_at": t.created_at, "updated_at": t.updated_at, "resolved_at": t.resolved_at}


def _customer_payload(u, viewer) -> dict:
    from apps.subscriptions.models import Subscription

    subs = Subscription.objects.filter(user=u).select_related("plan", "dog", "sku__product").order_by("-created_at")
    orders = Order.objects.filter(user=u).order_by("-created_at")[:50]
    entries = StoreCreditEntry.objects.filter(user=u).select_related("created_by", "order").order_by("-created_at")[:100]
    payments = u.payments.select_related("user", "order", "subscription", "cycle").order_by("-created_at")[:50] \
        if has_role(viewer, *PAYMENT_READ) else None
    return {
        "id": u.pk, "name": u.full_name, "email": u.email, "phone": u.phone, "cpf": u.cpf, "is_active": u.is_active,
        "date_joined": u.date_joined, "last_login": u.last_login, "marketing_opt_in": u.marketing_opt_in,
        "terms_version": u.terms_version, "terms_accepted_at": u.terms_accepted_at,
        "asaas_customer_id": u.asaas_customer_id,
        "addresses": [{"id": a.pk, "label": a.label, "recipient": a.recipient, "cep": a.cep, "street": a.street,
                       "number": a.number, "complement": a.complement, "district": a.district, "city": a.city,
                       "state": a.state, "is_default": a.is_default} for a in u.addresses.order_by("-is_default", "pk")],
        "dogs": [_dog(d) for d in u.dogs.prefetch_related("preferences", "restrictions", "health_conditions").order_by("-is_active", "name")],
        "subscriptions": [{"id": s.pk, "number": s.number, "kind": s.kind, "status": s.status,
                           "status_label": s.get_status_display(), "dog": s.dog.name if s.dog else None,
                           "plan": s.plan.name if s.plan else (s.sku.display_name if s.sku else ""),
                           "price_cents": s.price_cents, "next_billing_date": s.next_billing_date} for s in subs],
        "orders": [{"id": o.pk, "number": o.number, "status": o.status, "status_label": o.get_status_display(),
                    "total_cents": o.total_cents, "created_at": o.created_at} for o in orders],
        "payments": [payment_row(p) for p in payments] if payments is not None else None,
        "credit_cents": StoreCreditEntry.balance_for(u),
        "credit_entries": [{"id": e.pk, "kind_label": e.get_kind_display(), "amount_cents": e.amount_cents, "note": e.note,
                            "order": e.order.number if e.order_id else None, "created_by": _name(e.created_by) if e.created_by_id else "Sistema",
                            "created_at": e.created_at} for e in entries],
        "tickets": [_ticket_row(t) for t in u.tickets.select_related("user", "assigned_to").order_by("-created_at")],
        "reviews": [{"id": r.pk, "product": r.sku.product.name, "rating": r.rating, "comment": r.comment,
                     "is_published": r.is_published} for r in u.reviews.select_related("sku__product").order_by("-created_at")[:30]],
        "can": {"edit": has_role(viewer, *CUSTOMER_EDIT), "credit": has_role(viewer, *CREDIT_EDIT),
                "delete": has_role(viewer, *CUSTOMER_DELETE)},
    }


class CustomerEdit(serializers.Serializer):
    full_name = serializers.CharField(max_length=160, required=False)
    phone = serializers.CharField(max_length=20, required=False, allow_blank=True)
    cpf = serializers.CharField(max_length=14, required=False, allow_blank=True)


@api_view(["GET", "PATCH"])
def customer_detail(request, pk: int):
    require_role(request.user, *CUSTOMER_READ)
    u = get_object_or_404(_customers(), pk=pk)
    if request.method == "PATCH":
        require_role(request.user, *CUSTOMER_EDIT)
        data = CustomerEdit(data=request.data, partial=True)
        data.is_valid(raise_exception=True)
        changes = {k: v.strip() for k, v in data.validated_data.items() if v.strip() != getattr(u, k)}
        if "full_name" in changes and not changes["full_name"]:
            raise DomainError("O nome não pode ficar vazio.")
        if changes:
            for k, v in changes.items():
                setattr(u, k, v)
            u.save(update_fields=list(changes))
            audit(request.user, "customer_updated", u, changes=changes)
    return Response(_customer_payload(u, request.user))


class CreditInput(serializers.Serializer):
    amount_cents = serializers.IntegerField()
    note = serializers.CharField(max_length=255)


@api_view(["POST"])
def customer_credit(request, pk: int):
    """Ajuste manual de créditos PetVila (positivo concede, negativo retira). O saldo nunca fica negativo."""
    require_role(request.user, *CREDIT_EDIT)
    u = get_object_or_404(_customers(), pk=pk)
    data = CreditInput(data=request.data)
    data.is_valid(raise_exception=True)
    amount, note = data.validated_data["amount_cents"], data.validated_data["note"].strip()
    if amount == 0 or not note:
        raise DomainError("Informe um valor diferente de zero e o motivo.")
    with transaction.atomic():
        User.objects.select_for_update().get(pk=u.pk)
        if StoreCreditEntry.balance_for(u) + amount < 0:
            raise DomainError("O ajuste deixaria o saldo de créditos negativo.")
        entry = StoreCreditEntry.objects.create(user=u, kind=StoreCreditEntry.Kind.MANUAL, amount_cents=amount, note=note,
                                                created_by=request.user)
    audit(request.user, "store_credit_adjusted", entry, reason=note, changes={"amount_cents": amount})
    return Response(_customer_payload(u, request.user))


@api_view(["GET"])
def customer_delete_preview(request, pk: int):
    """O que sai junto se o cadastro for excluído, o que impede e se dá para anonimizar. Só gestor."""
    require_role(request.user, *CUSTOMER_DELETE)
    from . import customer_purge

    return Response(customer_purge.preview(get_object_or_404(_customers(), pk=pk)))


@api_view(["POST"])
def customer_delete(request, pk: int):
    """Exclusão definitiva do cadastro: {"confirm": "EXCLUIR"}. Só gestor."""
    require_role(request.user, *CUSTOMER_DELETE)
    from . import customer_purge

    u = get_object_or_404(_customers(), pk=pk)
    return Response(customer_purge.delete_customer(u, request.user, request.data.get("confirm", "")))


@api_view(["POST"])
def customer_anonymize(request, pk: int):
    """Apaga os dados pessoais e bloqueia o login, mantendo pedidos e cobranças: {"confirm": "EXCLUIR"}. Só gestor."""
    require_role(request.user, *CUSTOMER_DELETE)
    from . import customer_purge

    u = get_object_or_404(_customers(), pk=pk)
    result = customer_purge.anonymize_customer(u, request.user, request.data.get("confirm", ""))
    return Response({**result, "customer": _customer_payload(u, request.user)})


# ---------------------------------------------------------------- atendimento


@api_view(["GET"])
def tickets_list(request):
    require_role(request.user, *SUPPORT_READ)
    qs = Ticket.objects.select_related("user", "assigned_to").order_by("due_at", "-created_at")
    status = request.query_params.get("status") or "open"
    if status == "open":
        qs = qs.filter(status__in=OPEN_TICKET)
    elif status == "mine":
        qs = qs.filter(status__in=OPEN_TICKET, assigned_to=request.user)
    elif status != "all":
        qs = qs.filter(status=status)
    if request.query_params.get("kind"):
        qs = qs.filter(kind=request.query_params["kind"])
    q = (request.query_params.get("q") or "").strip()
    if q:
        cond = Q(subject__icontains=q) | Q(description__icontains=q) | Q(user__email__icontains=q) | \
            Q(user__full_name__icontains=q) | Q(reference__icontains=q)
        tail = q.upper().split("-")[-1]
        if tail.isdigit():
            cond |= Q(pk=int(tail))
        qs = qs.filter(cond)
    counts = {"open": Ticket.objects.filter(status__in=OPEN_TICKET).count(),
              "overdue": Ticket.objects.filter(status__in=OPEN_TICKET, due_at__lt=timezone.now()).count(),
              "waiting_team": Ticket.objects.filter(status__in=(Ticket.Status.RECEIVED, Ticket.Status.IN_PROGRESS)).count()}
    team = User.objects.filter(Q(is_superuser=True) | Q(groups__name__in=SUPPORT), is_active=True).distinct().order_by("full_name")
    return Response({"counts": counts, "tickets": [_ticket_row(t) for t in qs[:300]],
                     "kinds": [{"value": v, "label": label} for v, label in Ticket.Kind.choices],
                     "statuses": [{"value": v, "label": label} for v, label in Ticket.Status.choices],
                     "team": [{"id": u.pk, "name": _name(u)} for u in team]})


def _ticket_payload(t: Ticket, viewer) -> dict:
    return {**_ticket_row(t), "description": t.description, "resolution": t.resolution,
            "messages": [{"id": m.pk, "body": m.body, "internal": m.internal, "author": _name(m.author),
                          "from_team": m.author_id != t.user_id, "created_at": m.created_at}
                         for m in t.messages.select_related("author")],
            "can_edit": has_role(viewer, *SUPPORT)}


class TicketEdit(serializers.Serializer):
    status = serializers.ChoiceField(choices=Ticket.Status.choices, required=False)
    assigned_to = serializers.IntegerField(required=False, allow_null=True)
    resolution = serializers.CharField(required=False, allow_blank=True, max_length=4000)


@api_view(["GET", "PATCH"])
def ticket_detail(request, pk: int):
    require_role(request.user, *SUPPORT_READ)
    t = get_object_or_404(Ticket.objects.select_related("user", "assigned_to"), pk=pk)
    if request.method == "PATCH":
        require_role(request.user, *SUPPORT)
        data = TicketEdit(data=request.data, partial=True)
        data.is_valid(raise_exception=True)
        v = data.validated_data
        fields = []
        if "assigned_to" in v:
            if v["assigned_to"] and not User.objects.filter(pk=v["assigned_to"], is_active=True).filter(
                    Q(is_superuser=True) | Q(groups__name__in=SUPPORT)).exists():
                raise DomainError("Responsável inválido.")
            t.assigned_to_id = v["assigned_to"] or None
            fields.append("assigned_to")
        if "resolution" in v:
            t.resolution = v["resolution"].strip()
            fields.append("resolution")
        if "status" in v and v["status"] != t.status:
            if v["status"] in (Ticket.Status.RESOLVED, Ticket.Status.CLOSED):
                if not (t.resolution or "").strip():
                    raise DomainError("Escreva a resposta final antes de concluir. O tutor vê esse texto na Minha Vila.")
                if t.resolved_at is None:
                    t.resolved_at = timezone.now()
                    fields.append("resolved_at")
            t.status = v["status"]
            fields.append("status")
        if fields:
            t.save(update_fields=[*fields, "updated_at"])
            audit(request.user, "ticket_updated", t, changes={k: str(getattr(t, k)) for k in fields})
    return Response(_ticket_payload(t, request.user))


class ReplyInput(serializers.Serializer):
    body = serializers.CharField(max_length=4000)
    internal = serializers.BooleanField(default=False)


@api_view(["POST"])
def ticket_reply(request, pk: int):
    require_role(request.user, *SUPPORT)
    t = get_object_or_404(Ticket.objects.select_related("user", "assigned_to"), pk=pk)
    data = ReplyInput(data=request.data)
    data.is_valid(raise_exception=True)
    body = data.validated_data["body"].strip()
    if not body:
        raise DomainError("Escreva uma mensagem.")
    internal = data.validated_data["internal"]
    TicketMessage.objects.create(ticket=t, author=request.user, body=body, internal=internal)
    fields = []
    if not internal and t.status in (Ticket.Status.RECEIVED, Ticket.Status.IN_PROGRESS):
        t.status = Ticket.Status.WAITING_CUSTOMER  # resposta ao tutor: a bola está com ele
        fields.append("status")
    if t.assigned_to_id is None:
        t.assigned_to = request.user
        fields.append("assigned_to")
    if fields:
        t.save(update_fields=[*fields, "updated_at"])
    return Response(_ticket_payload(t, request.user))


# ---------------------------------------------------------------- avaliações


def _review_row(r: Review) -> dict:
    return {"id": r.pk, "product": r.sku.product.name, "sku": r.sku.code, "customer": _name(r.user),
            "customer_id": r.user_id, "dog": r.dog.name if r.dog else None, "rating": r.rating, "comment": r.comment,
            "dog_reaction": r.dog_reaction, "dog_reaction_label": r.get_dog_reaction_display() if r.dog_reaction else "",
            "allow_public": r.allow_public, "is_published": r.is_published,
            "flagged_for_curation": r.flagged_for_curation, "edits": r.edits.count(), "updated_at": r.updated_at}


@api_view(["GET"])
def reviews_list(request):
    require_role(request.user, *REVIEWS)
    qs = Review.objects.select_related("sku__product", "user", "dog").order_by("-updated_at")
    f = request.query_params.get("filter") or "pending"
    if f == "pending":
        qs = qs.filter(allow_public=True, is_published=False)
    elif f == "published":
        qs = qs.filter(is_published=True)
    elif f == "flagged":
        qs = qs.filter(flagged_for_curation=True)
    elif f == "low":
        qs = qs.filter(rating__lte=2)
    q = (request.query_params.get("q") or "").strip()
    if q:
        qs = qs.filter(Q(sku__product__name__icontains=q) | Q(sku__code__icontains=q) | Q(comment__icontains=q)
                       | Q(user__email__icontains=q) | Q(dog__name__icontains=q))
    agg = Review.objects.aggregate(n=Count("id"), pending=Count("id", filter=Q(allow_public=True, is_published=False)),
                                   flagged=Count("id", filter=Q(flagged_for_curation=True)))
    from django.db.models import Avg

    agg["average"] = Review.objects.aggregate(a=Avg("rating"))["a"]
    return Response({"summary": agg, "reviews": [_review_row(r) for r in qs[:300]]})


class ReviewEdit(serializers.Serializer):
    is_published = serializers.BooleanField(required=False)
    flagged_for_curation = serializers.BooleanField(required=False)


@api_view(["PATCH"])
def review_detail(request, pk: int):
    require_role(request.user, *REVIEWS)
    r = get_object_or_404(Review.objects.select_related("sku__product", "user", "dog"), pk=pk)
    data = ReviewEdit(data=request.data, partial=True)
    data.is_valid(raise_exception=True)
    v = data.validated_data
    if v.get("is_published") and not r.allow_public:
        raise DomainError("O tutor não autorizou publicar esta avaliação.")
    for k, val in v.items():
        setattr(r, k, val)
    if v:
        r.save(update_fields=[*v, "updated_at"])
        audit(request.user, "review_moderated", r, changes=v)
    return Response(_review_row(r))
