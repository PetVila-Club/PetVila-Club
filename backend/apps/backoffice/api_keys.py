"""Chaves de API dos agentes de IA (Paperclip) para a API do painel.

Como funciona:
- O administrador principal cria a chave na tela Equipe do /admin, escolhendo os papéis (os mesmos da equipe) e se a
  chave pode propor alterações. A chave aparece uma única vez; guardamos só o hash.
- O agente chama a API do painel (/api/v1/admin/...) com `Authorization: Api-Key pvk_<id>_<segredo>`.
- A chave age como uma conta de serviço sem senha, com aqueles papéis: as leituras seguem as regras de papel do painel.
- Escrita: nunca é aplicada direto. Vira um pedido de alteração (agent_auth.AgentChangeRequestMiddleware) que o
  administrador principal aprova ou recusa em /admin → Aprovações. Ao aprovar, a chamada é executada em nome da conta
  de serviço, com os papéis dela, e o resultado fica no pedido e no log de auditoria.
- Revogar é imediato e recusa os pedidos pendentes da chave.
"""

from __future__ import annotations

import json
import secrets

from django.contrib.auth.models import Group
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import transaction
from django.urls import Resolver404, resolve
from django.utils import timezone
from django.utils.text import slugify
from rest_framework import serializers, status
from rest_framework.decorators import api_view
from rest_framework.response import Response

from apps.accounts.models import User
from apps.core.exceptions import DomainError
from apps.core.services import Roles, audit

from .agent_auth import SERVICE_EMAIL_DOMAIN, _hash, admin_subpath, request_agent_key
from .models import AgentApiKey, AgentChangeRequest
from .team import ROLE_INFO, require_principal

# ------------------------------------------------------------------ gestão (só o administrador principal)


def key_payload(k: AgentApiKey) -> dict:
    return {"id": k.pk, "name": k.name, "key_hint": f"{AgentApiKey.PREFIX}_{k.key_id}_…",
            "roles": sorted(k.user.groups.filter(name__in=Roles.ALL).values_list("name", flat=True)),
            "can_request_changes": k.can_request_changes, "is_active": k.is_active and not k.revoked_at,
            "created_at": k.created_at, "last_used_at": k.last_used_at, "revoked_at": k.revoked_at,
            "created_by": (k.created_by.full_name or k.created_by.email) if k.created_by else None}


class AgentKeySerializer(serializers.Serializer):
    name = serializers.CharField(max_length=80)
    roles = serializers.ListField(child=serializers.ChoiceField(choices=Roles.ALL), allow_empty=False)
    can_request_changes = serializers.BooleanField(default=False)


def _service_email(name: str) -> str:
    base = slugify(name)[:40] or "agente"
    email, i = f"{base}@{SERVICE_EMAIL_DOMAIN}", 2
    while User.objects.filter(email__iexact=email).exists():
        email, i = f"{base}-{i}@{SERVICE_EMAIL_DOMAIN}", i + 1
    return email


@api_view(["GET", "POST"])
def api_keys(request):
    require_principal(request.user)
    if request.method == "GET":
        keys = AgentApiKey.objects.select_related("user", "created_by").prefetch_related("user__groups")
        return Response({"keys": [key_payload(k) for k in keys], "roles": ROLE_INFO})

    ser = AgentKeySerializer(data=request.data)
    ser.is_valid(raise_exception=True)
    data = ser.validated_data
    name = data["name"].strip()
    if AgentApiKey.objects.filter(name__iexact=name, is_active=True, revoked_at__isnull=True).exists():
        raise DomainError("Já existe uma chave ativa com esse nome. Revogue a antiga antes.")
    key_id = secrets.token_hex(6)
    secret = secrets.token_urlsafe(32)
    with transaction.atomic():
        user = User.objects.create_user(email=_service_email(name), password=None, full_name=f"Agente {name}")
        user.set_unusable_password()
        user.save(update_fields=["password"])
        user.groups.set(Group.objects.filter(name__in=data["roles"]))
        key = AgentApiKey.objects.create(name=name, user=user, key_id=key_id, key_hash=_hash(secret),
                                         can_request_changes=data["can_request_changes"], created_by=request.user)
    audit(request.user, "agent_api_key_created", key,
          changes={"roles": data["roles"], "can_request_changes": data["can_request_changes"]})
    return Response({"key": key_payload(key), "api_key": f"{AgentApiKey.PREFIX}_{key_id}_{secret}"},
                    status=status.HTTP_201_CREATED)


@api_view(["POST"])
def api_key_revoke(request, pk: int):
    require_principal(request.user)
    key = AgentApiKey.objects.select_related("user").filter(pk=pk).first()
    if key is None:
        raise DomainError("Chave não encontrada.")
    if key.revoked_at is None:
        key.is_active = False
        key.revoked_at = timezone.now()
        key.save(update_fields=["is_active", "revoked_at", "updated_at"])
        key.user.is_active = False
        key.user.save(update_fields=["is_active"])
        key.change_requests.filter(status=AgentChangeRequest.Status.PENDING).update(
            status=AgentChangeRequest.Status.REJECTED, decided_by=request.user, decided_at=timezone.now(),
            decision_note="Chave revogada.")
        audit(request.user, "agent_api_key_revoked", key)
    return Response({"key": key_payload(key)})


# ------------------------------------------------------------------ pedidos de alteração


def _short(value, limit=4000):
    text = json.dumps(value, ensure_ascii=False, default=str)
    return value if len(text) <= limit else {"truncated": text[:limit]}


def change_payload(cr: AgentChangeRequest) -> dict:
    return {"id": cr.pk, "agent": cr.key.name, "method": cr.method, "path": admin_subpath(cr.path),
            "query_string": cr.query_string, "content_type": cr.content_type, "payload": cr.payload,
            "files": [{"field": f.field, "name": f.original_name, "url": f.file.url} for f in cr.files.all()],
            "reason": cr.reason, "status": cr.status, "status_label": cr.get_status_display(),
            "created_at": cr.created_at, "decided_at": cr.decided_at,
            "decided_by": (cr.decided_by.full_name or cr.decided_by.email) if cr.decided_by else None,
            "decision_note": cr.decision_note, "result_status": cr.result_status, "result": cr.result}


@api_view(["GET"])
def change_requests(request):
    """Administrador principal: todos os pedidos. Chave de agente: só os pedidos dela (para acompanhar)."""
    qs = AgentChangeRequest.objects.select_related("key", "decided_by").prefetch_related("files")
    key = request_agent_key(request)
    if key:
        qs = qs.filter(key=key)
    else:
        require_principal(request.user)
    st = request.query_params.get("status")
    if st:
        qs = qs.filter(status=st)
    pending = qs.filter(status=AgentChangeRequest.Status.PENDING).count()
    return Response({"pending": pending, "requests": [change_payload(cr) for cr in qs[:200]]})


@api_view(["GET"])
def change_request_detail(request, pk: int):
    qs = AgentChangeRequest.objects.select_related("key", "decided_by").prefetch_related("files")
    key = request_agent_key(request)
    if key:
        qs = qs.filter(key=key)
    else:
        require_principal(request.user)
    cr = qs.filter(pk=pk).first()
    if cr is None:
        raise DomainError("Pedido não encontrado.")
    return Response(change_payload(cr))


def _replay(cr: AgentChangeRequest):
    """Executa a chamada guardada na view do painel, em nome da conta de serviço da chave."""
    from rest_framework.test import APIRequestFactory, force_authenticate

    try:
        match = resolve(cr.path)
    except Resolver404:
        return 404, {"detail": "Endereço não existe mais."}
    path = cr.path + (f"?{cr.query_string}" if cr.query_string else "")
    factory = APIRequestFactory()
    if cr.content_type == "multipart":
        data = dict(cr.payload)
        for f in cr.files.all():
            with f.file.open("rb") as fh:
                upload = SimpleUploadedFile(f.original_name or "arquivo", fh.read())
            current = data.get(f.field)
            data[f.field] = ([] if current is None else current if isinstance(current, list) else [current]) + [upload]
        req = factory.generic(cr.method, path) if not data else getattr(factory, cr.method.lower())(
            path, data, format="multipart")
    else:
        req = factory.generic(cr.method, path, json.dumps(cr.payload), content_type="application/json")
    force_authenticate(req, user=cr.key.user)
    response = match.func(req, *match.args, **match.kwargs)
    if hasattr(response, "render"):
        response.render()
    data = getattr(response, "data", None)
    return response.status_code, _short(data if data is not None else {})


@api_view(["POST"])
def change_request_decide(request, pk: int, verb: str):
    require_principal(request.user)
    if verb not in ("approve", "reject"):
        raise DomainError("Ação inválida.")
    with transaction.atomic():
        cr = AgentChangeRequest.objects.select_for_update().select_related("key__user").filter(pk=pk).first()
        if cr is None:
            raise DomainError("Pedido não encontrado.")
        if cr.status != AgentChangeRequest.Status.PENDING:
            raise DomainError("Este pedido já foi decidido.")
        cr.decided_by, cr.decided_at = request.user, timezone.now()
        cr.decision_note = (request.data.get("note") or "")[:500]
        if verb == "reject":
            cr.status = AgentChangeRequest.Status.REJECTED
            cr.save()
            audit(request.user, "agent_change_rejected", cr)
            return Response(change_payload(cr))
        key = cr.key
        if not key.is_active or key.revoked_at or not key.user.is_active:
            raise DomainError("A chave deste pedido foi revogada.")
    # Executa fora da trava: a view tem as próprias transações e regras de papel.
    try:
        code, result = _replay(cr)
    except Exception as exc:  # erro inesperado da view: registra e mostra, sem aplicar nada a mais
        code, result = 500, {"detail": f"Erro ao aplicar: {type(exc).__name__}"}
    cr.result_status, cr.result = code, result
    cr.status = AgentChangeRequest.Status.APPLIED if 200 <= code < 300 else AgentChangeRequest.Status.FAILED
    cr.save()
    audit(request.user, "agent_change_approved", cr, changes={"result_status": code})
    return Response(change_payload(cr))
