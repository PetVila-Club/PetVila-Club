"""Chaves de API dos agentes de IA (Paperclip) para a API do painel.

Como funciona:
- O administrador principal cria a chave na tela Equipe do /admin, escolhendo os papéis (os mesmos da equipe) e se a
  chave pode cadastrar produtos. A chave aparece uma única vez; guardamos só o hash.
- O agente chama a API do painel (/api/v1/admin/...) com `Authorization: Api-Key pvk_<id>_<segredo>`.
- A chave age como uma conta de serviço sem senha, com aqueles papéis: as leituras seguem as regras de papel do painel.
- Escrita: só com `can_write_catalog`, e só criar/editar produtos e SKUs ocultos da loja e as fotos deles. Nada de
  publicar, apagar, mexer em estoque, preço de produto visível, pedidos, pagamentos, cupons, equipe ou configurações.
- Revogar é imediato. Cada uso atualiza `last_used_at`; as alterações ficam no log de auditoria em nome da conta.
"""

from __future__ import annotations

import secrets

from django.contrib.auth.models import Group
from django.db import transaction
from django.utils import timezone
from django.utils.text import slugify
from rest_framework import serializers, status
from rest_framework.decorators import api_view
from rest_framework.response import Response

from apps.accounts.models import User
from apps.core.exceptions import DomainError
from apps.core.services import Roles, audit

from .agent_auth import SERVICE_EMAIL_DOMAIN, _hash
from .models import AgentApiKey
from .team import ROLE_INFO, require_principal

# ------------------------------------------------------------------ gestão (só o administrador principal)


def key_payload(k: AgentApiKey) -> dict:
    return {"id": k.pk, "name": k.name, "key_hint": f"{AgentApiKey.PREFIX}_{k.key_id}_…",
            "roles": sorted(k.user.groups.filter(name__in=Roles.ALL).values_list("name", flat=True)),
            "can_write_catalog": k.can_write_catalog, "is_active": k.is_active and not k.revoked_at,
            "created_at": k.created_at, "last_used_at": k.last_used_at, "revoked_at": k.revoked_at,
            "created_by": (k.created_by.full_name or k.created_by.email) if k.created_by else None}


class AgentKeySerializer(serializers.Serializer):
    name = serializers.CharField(max_length=80)
    roles = serializers.ListField(child=serializers.ChoiceField(choices=Roles.ALL), allow_empty=False)
    can_write_catalog = serializers.BooleanField(default=False)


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
                                         can_write_catalog=data["can_write_catalog"], created_by=request.user)
    audit(request.user, "agent_api_key_created", key,
          changes={"roles": data["roles"], "can_write_catalog": data["can_write_catalog"]})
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
        audit(request.user, "agent_api_key_revoked", key)
    return Response({"key": key_payload(key)})
