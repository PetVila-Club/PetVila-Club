"""/admin › Atendimento › WhatsApp: conversas, resposta da equipe e configuração do bot."""

from __future__ import annotations

from django.conf import settings
from django.db.models import OuterRef, Q, Subquery
from django.shortcuts import get_object_or_404
from rest_framework.decorators import api_view
from rest_framework.response import Response

from apps.core.exceptions import DomainError
from apps.core.models import OperationalSetting
from apps.core.services import DEFAULT_SETTINGS, Roles, audit, get_setting, has_role, require_role
from apps.marketing.models import Contact

from . import client, services
from .models import Conversation, Message

TEAM = (Roles.GESTOR, Roles.ATENDIMENTO)
CONFIG = (Roles.GESTOR,)
TOGGLES = ("whatsapp_bot_active", "whatsapp_welcome_active")
NOTES_MAX = 6000


def _overview(user) -> dict:
    missing = client.missing_config(template=True)
    missing += [n for n in ("WHATSAPP_APP_SECRET", "WHATSAPP_VERIFY_TOKEN", "ANTHROPIC_API_KEY") if not getattr(settings, n)]
    return {
        "sending_enabled": settings.WHATSAPP_BOT_ENABLED, "missing": missing,
        "bot_active": bool(get_setting("whatsapp_bot_active")),
        "welcome_active": bool(get_setting("whatsapp_welcome_active")),
        "notes": get_setting("whatsapp_bot_notes") or "", "can_config": has_role(user, *CONFIG),
        "waiting": Conversation.objects.filter(waiting_team_since__isnull=False).count(),
        "total": Conversation.objects.count(),
        "opted_in": Contact.objects.filter(whatsapp_opt_in=True).exclude(phone="").count(),
    }


@api_view(["GET", "PATCH"])
def overview(request):
    require_role(request.user, *TEAM)
    if request.method == "PATCH":
        require_role(request.user, *CONFIG)
        values = {}
        for key in TOGGLES:
            field = key.removeprefix("whatsapp_")
            if field in request.data:
                if not isinstance(request.data[field], bool):
                    raise DomainError("Valor inválido.")
                values[key] = request.data[field]
        if "notes" in request.data:
            notes = str(request.data["notes"] or "").strip()
            if len(notes) > NOTES_MAX:
                raise DomainError("As informações para o bot podem ter até 6.000 caracteres.")
            values["whatsapp_bot_notes"] = notes
        for key, value in values.items():
            obj, _ = OperationalSetting.objects.update_or_create(
                key=key, defaults={"value": value, "description": DEFAULT_SETTINGS[key][1]})
            audit(request.user, "whatsapp_config", obj, changes={key: value})
    return Response(_overview(request.user))


def _row(c: Conversation) -> dict:
    return {"id": c.pk, "name": c.name, "phone": c.phone, "contact_id": c.contact_id, "mode": c.mode,
            "mode_label": c.get_mode_display(), "waiting_since": c.waiting_team_since, "waiting_reason": c.waiting_reason,
            "last_message_at": c.last_message_at, "last_text": getattr(c, "last_text", None) or ""}


@api_view(["GET"])
def conversations(request):
    require_role(request.user, *TEAM)
    last = Message.objects.filter(conversation=OuterRef("pk")).order_by("-pk")
    qs = Conversation.objects.annotate(last_text=Subquery(last.values("text")[:1]))
    show = request.query_params.get("show")
    if show == "waiting":
        qs = qs.filter(waiting_team_since__isnull=False).order_by("waiting_team_since")
    elif show in Conversation.Mode.values:
        qs = qs.filter(mode=show)
    q = (request.query_params.get("q") or "").strip()
    if q:
        digits = "".join(ch for ch in q if ch.isdigit())
        qs = qs.filter(Q(name__icontains=q) | (Q(phone__contains=digits) if digits else Q()))
    return Response({"results": [_row(c) for c in qs[:200]]})


def _detail(c: Conversation) -> dict:
    messages = list(c.messages.select_related("sent_by").order_by("-pk")[:200])[::-1]
    return {**_row(c), "window_open": services.window_open(c), "can_send": client.can_send(),
            "whatsapp_opt_in": bool(c.contact and c.contact.whatsapp_opt_in),
            "messages": [{"id": m.pk, "author": m.author, "author_label": m.get_author_display(),
                          "sent_by": (m.sent_by.get_full_name() or m.sent_by.email) if m.sent_by_id else "",
                          "text": m.text, "status": m.status, "status_label": m.get_status_display(), "error": m.error,
                          "created_at": m.created_at} for m in messages]}


@api_view(["GET", "DELETE"])
def conversation(request, pk: int):
    require_role(request.user, *TEAM)
    conv = get_object_or_404(Conversation.objects.select_related("contact"), pk=pk)
    if request.method == "DELETE":  # pedido de exclusão de dados (LGPD)
        require_role(request.user, *CONFIG)
        audit(request.user, "whatsapp_conversation_deleted", conv)
        conv.delete()
        return Response(status=204)
    return Response(_detail(conv))


@api_view(["POST"])
def conversation_action(request, pk: int, verb: str):
    require_role(request.user, *TEAM)
    conv = get_object_or_404(Conversation, pk=pk)
    if verb == "reply":
        services.team_reply(conv, str(request.data.get("text") or ""), request.user)
    elif verb == "take":
        services.take(conv)
    elif verb == "release":
        services.release(conv)
    else:
        return Response({"detail": "Ação desconhecida."}, status=404)
    audit(request.user, f"whatsapp_{verb}", conv)
    return Response(_detail(Conversation.objects.select_related("contact").get(pk=pk)))


@api_view(["POST"])
def welcome(request, contact_id: int):
    """Inicia a conversa com um contato do CRM, um por vez."""
    require_role(request.user, *TEAM)
    contact = get_object_or_404(Contact, pk=contact_id)
    msg = services.send_welcome(contact, sent_by=request.user)
    audit(request.user, "whatsapp_welcome", contact)
    if msg.status == Message.Status.FAILED:
        raise DomainError(f"A mensagem não foi enviada. {msg.error}")
    return Response({"ok": True, "conversation_id": msg.conversation_id})
