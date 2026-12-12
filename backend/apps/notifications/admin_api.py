"""API do /admin para os e-mails: modelos (assunto, texto, liga/desliga), prévia, teste e histórico de envios."""

from __future__ import annotations

from datetime import timedelta

from django.db import transaction
from django.db.models import Count, Q
from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import api_view, parser_classes
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.response import Response

from apps.core import contacts
from apps.core.exceptions import DomainError
from apps.core.services import Roles, audit, has_role, require_role

from . import brand as brand_mod
from . import services
from .models import EmailBrand, EmailTemplate, OutboundEmail

VIEW = (Roles.GESTOR, Roles.ATENDIMENTO, Roles.FINANCEIRO, Roles.OPERACAO)
EDIT = (Roles.GESTOR,)
RESEND = (Roles.GESTOR, Roles.ATENDIMENTO)
PAGE = 50


def _kind(kind: str) -> str:
    if kind not in services.CATALOG:
        raise DomainError("Aviso desconhecido.", status_code=404)
    return kind


def _template_payload(kind: str, tpl: EmailTemplate | None, stats: dict) -> dict:
    base = services.CATALOG[kind]
    enabled, subject, intro = services.effective_texts(kind, tpl)
    return {
        "kind": kind, "label": OutboundEmail.Kind(kind).label, "trigger": base["trigger"],
        "required": bool(base.get("required")), "enabled": enabled,
        "subject": subject, "intro": intro, "default_subject": base["subject"], "default_intro": base["intro"],
        "customized": bool(tpl and (tpl.subject.strip() or tpl.intro.strip())),
        "variables": [{"key": k, "label": services.PLACEHOLDERS[k][1]} for k in base["vars"]],
        "updated_at": tpl.updated_at if tpl else None,
        "updated_by": (tpl.updated_by.full_name or tpl.updated_by.email) if tpl and tpl.updated_by else None,
        "reply_to": contacts.reply_to_for(kind),
        "sent_30d": stats.get((kind, "sent"), 0), "failed_30d": stats.get((kind, "failed"), 0),
    }


def _stats() -> dict:
    since = timezone.now() - timedelta(days=30)
    rows = OutboundEmail.objects.filter(created_at__gte=since).values("kind", "status").annotate(n=Count("id"))
    return {(r["kind"], r["status"]): r["n"] for r in rows}


@api_view(["GET"])
def templates(request):
    require_role(request.user, *VIEW)
    saved = {t.kind: t for t in EmailTemplate.objects.select_related("updated_by")}
    stats = _stats()
    return Response({
        "templates": [_template_payload(k, saved.get(k), stats) for k in services.CATALOG],
        "can_edit": has_role(request.user, *EDIT),
        "provider": services.provider_name(),
        "from_email": services.settings.DEFAULT_FROM_EMAIL,
        "reply_to": "por assunto",
    })


def _validate_texts(data) -> dict:
    out = {}
    for field, limit in (("subject", 200), ("intro", 2000)):
        if field in data:
            value = (data.get(field) or "").strip()
            if len(value) > limit:
                raise DomainError(f"Texto muito longo (máximo de {limit} caracteres).")
            bad = services.unknown_placeholders(value)
            if bad:
                raise DomainError("Variável desconhecida: " + ", ".join("{" + b + "}" for b in bad)
                                  + ". Use só as variáveis listadas.")
            out[field] = value
    return out


@api_view(["PATCH"])
def template_detail(request, kind: str):
    require_role(request.user, *EDIT)
    kind = _kind(kind)
    texts = _validate_texts(request.data)
    tpl, _ = EmailTemplate.objects.get_or_create(kind=kind)
    before = {"enabled": tpl.enabled, "subject": tpl.subject, "intro": tpl.intro}
    for field, value in texts.items():
        # igual ao padrão = sem personalização (assim o padrão pode evoluir no código)
        setattr(tpl, field, "" if value == services.CATALOG[kind][field] else value)
    if "enabled" in request.data:
        if services.CATALOG[kind].get("required") and not request.data["enabled"]:
            raise DomainError("A recuperação de senha não pode ser desligada.")
        tpl.enabled = bool(request.data["enabled"])
    tpl.updated_by = request.user
    tpl.save()
    audit(request.user, "email_template_changed", tpl, changes={"before": before,
          "after": {"enabled": tpl.enabled, "subject": tpl.subject, "intro": tpl.intro}})
    return Response(_template_payload(kind, tpl, _stats()))


@api_view(["POST"])
def template_preview(request, kind: str):
    require_role(request.user, *VIEW)
    kind = _kind(kind)
    texts = _validate_texts(request.data)
    return Response(services.preview(kind, subject=texts.get("subject"), intro=texts.get("intro")))


@api_view(["POST"])
def template_test(request, kind: str):
    require_role(request.user, *EDIT)
    kind = _kind(kind)
    texts = _validate_texts(request.data)
    data = services.preview(kind, subject=texts.get("subject"), intro=texts.get("intro"),
                            context={"first_name": services.first_name(request.user)})
    try:
        services.send_raw(request.user.email, "[Teste] " + data["subject"], data["text"], data["html"], kind)
    except Exception as exc:  # noqa: BLE001
        raise DomainError(f"O provedor recusou o envio: {exc}", status_code=502) from exc
    return Response({"detail": f"Teste enviado para {request.user.email}."})


def _row(e: OutboundEmail) -> dict:
    return {"id": e.pk, "kind": e.kind, "kind_label": e.get_kind_display(), "to_email": e.to_email,
            "customer": (e.user.full_name if e.user_id else "") or e.to_email, "user_id": e.user_id,
            "subject": e.subject, "status": e.status, "status_label": e.get_status_display(), "attempts": e.attempts,
            "error": e.error, "created_at": e.created_at, "sent_at": e.sent_at, "retryable": e.retryable}


@api_view(["GET"])
def emails(request):
    require_role(request.user, *VIEW)
    qs = OutboundEmail.objects.select_related("user").order_by("-created_at")
    p = request.query_params
    if p.get("status"):
        qs = qs.filter(status=p["status"])
    if p.get("kind"):
        qs = qs.filter(kind=p["kind"])
    if p.get("q"):
        q = p["q"].strip()
        qs = qs.filter(Q(to_email__icontains=q) | Q(subject__icontains=q) | Q(user__full_name__icontains=q))
    page = max(1, int(p.get("page") or 1))
    total = qs.count()
    since = timezone.now() - timedelta(days=30)
    recent = OutboundEmail.objects.filter(created_at__gte=since)
    return Response({
        "results": [_row(e) for e in qs[(page - 1) * PAGE: page * PAGE]],
        "total": total, "page": page, "pages": max(1, -(-total // PAGE)),
        "summary": {"sent_30d": recent.filter(status="sent").count(), "failed_30d": recent.filter(status="failed").count(),
                    "pending": OutboundEmail.objects.filter(status="pending").count()},
        "can_resend": has_role(request.user, *RESEND),
    })


@api_view(["GET"])
def email_detail(request, pk: int):
    require_role(request.user, *VIEW)
    email = OutboundEmail.objects.select_related("user").filter(pk=pk).first()
    if not email:
        return Response({"detail": "E-mail não encontrado."}, status=status.HTTP_404_NOT_FOUND)
    html, text = services.render(email, {"reset_url": "#link-de-uso-unico-nao-fica-salvo"})
    return Response({**_row(email), "html": html, "provider_message_id": email.provider_message_id})


@api_view(["POST"])
def email_resend(request, pk: int):
    require_role(request.user, *RESEND)
    email = OutboundEmail.objects.filter(pk=pk).first()
    if not email:
        return Response({"detail": "E-mail não encontrado."}, status=status.HTTP_404_NOT_FOUND)
    if not email.retryable:
        raise DomainError("Este e-mail tem link de uso único e não pode ser reenviado. Peça ao cliente para pedir de novo.")
    if email.status == OutboundEmail.Status.SENT:
        # reenvio explícito de um aviso já entregue: nova linha, mesmo conteúdo
        email = OutboundEmail.objects.create(user=email.user, to_email=email.to_email, kind=email.kind,
                                             subject=email.subject, context=email.context)
    else:
        email.status = OutboundEmail.Status.PENDING
    ok = services.send(email)
    audit(request.user, "email_resent", email)
    if not ok:
        raise DomainError(f"Não foi possível enviar: {email.error}", status_code=502)
    return Response(_row(email))


# ---------------- visual (logo, cores, rodapé) ----------------



def _brand_response(request) -> Response:
    row = EmailBrand.current()
    return Response({
        **brand_mod.payload(),
        "can_edit": has_role(request.user, *EDIT),
        "kinds": [{"value": k, "label": OutboundEmail.Kind(k).label} for k in services.CATALOG],
        "updated_at": row.updated_at if row.pk else None,
        "updated_by": (row.updated_by.full_name or row.updated_by.email) if row.pk and row.updated_by else None,
    })


@api_view(["GET", "PATCH"])
def brand(request):
    """GET: visual atual e opções. PATCH {options: {...}}: salva (só o que difere do padrão fica gravado)."""
    if request.method == "GET":
        require_role(request.user, *VIEW)
        return _brand_response(request)
    require_role(request.user, *EDIT)
    clean = brand_mod.validate(request.data.get("options") or {})
    row = EmailBrand.current()
    before = dict(row.options or {})
    merged = {**brand_mod.DEFAULTS, **before, **clean}
    if merged.get("logo") == "custom" and not row.logo_image:
        raise DomainError("Envie o arquivo do logo próprio antes de escolher essa opção.")
    row.options = {k: v for k, v in merged.items() if v != brand_mod.DEFAULTS[k]}
    row.updated_by = request.user
    row.save()
    audit(request.user, "email_brand_changed", row, changes={"before": before, "after": row.options})
    return _brand_response(request)


@api_view(["POST"])
def brand_reset(request):
    """Volta tudo ao visual padrão da PetVila (o logo próprio enviado continua guardado)."""
    require_role(request.user, *EDIT)
    row = EmailBrand.current()
    before = dict(row.options or {})
    row.options = {}
    row.updated_by = request.user
    row.save()
    audit(request.user, "email_brand_changed", row, changes={"before": before, "after": {}, "reset": True})
    return _brand_response(request)


@api_view(["POST", "DELETE"])
@parser_classes([MultiPartParser, FormParser, JSONParser])
def brand_logo(request):
    """POST com o arquivo em `image` guarda o logo próprio e passa a usá-lo; DELETE remove e volta ao logo da marca."""
    from apps.backoffice.banners import _check_image

    require_role(request.user, *EDIT)
    row = EmailBrand.current()
    old = row.logo_image.name if row.logo_image else ""
    opts = dict(row.options or {})
    if request.method == "POST":
        f = request.FILES.get("image")
        if not f:
            raise DomainError("Escolha uma imagem.")
        _check_image(f)
        if (getattr(f, "content_type", "") or "").lower() not in ("image/png", "image/jpeg", "image/jpg", "image/gif"):
            raise DomainError("Use PNG ou JPG: muitos programas de e-mail não mostram WebP nem SVG.")
        row.logo_image = f
        opts["logo"] = "custom"
    else:
        row.logo_image = None
        if opts.get("logo") == "custom":
            opts.pop("logo")
    row.options = opts
    row.updated_by = request.user
    row.save()
    new = row.logo_image.name if row.logo_image else ""
    if old and old != new:
        storage = EmailBrand._meta.get_field("logo_image").storage
        transaction.on_commit(lambda: storage.delete(old))
    audit(request.user, "email_brand_logo_changed", row, changes={"removed": request.method == "DELETE"})
    return _brand_response(request)


def _kind_or_default(data) -> str:
    kind = data.get("kind") or OutboundEmail.Kind.ORDER_PAID
    return _kind(kind)


@api_view(["POST"])
def brand_preview(request):
    """Prévia de um aviso com o visual que está sendo editado (ainda sem salvar)."""
    require_role(request.user, *VIEW)
    kind = _kind_or_default(request.data)
    return Response(services.preview(kind, brand_override=request.data.get("options") or {}))


@api_view(["POST"])
def brand_test(request):
    """Manda para o próprio gestor o aviso escolhido com o visual que está na tela."""
    require_role(request.user, *EDIT)
    kind = _kind_or_default(request.data)
    data = services.preview(kind, context={"first_name": services.first_name(request.user)},
                            brand_override=request.data.get("options") or {})
    try:
        services.send_raw(request.user.email, "[Teste] " + data["subject"], data["text"], data["html"], kind)
    except Exception as exc:  # noqa: BLE001
        raise DomainError(f"O provedor recusou o envio: {exc}", status_code=502) from exc
    return Response({"detail": f"Teste enviado para {request.user.email}."})
