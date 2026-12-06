"""Autenticação por chave de agente na API do painel. Módulo leve (carregado pelas configurações do DRF): não
importa views do DRF nem models no topo. Regras e gestão das chaves: apps/backoffice/api_keys.py."""

from __future__ import annotations

import hashlib
import hmac
import re

from django.utils import timezone
from rest_framework.authentication import BaseAuthentication
from rest_framework.exceptions import AuthenticationFailed, PermissionDenied

from apps.core.jwt import is_admin_path

HEADER_PREFIX = "Api-Key "
SERVICE_EMAIL_DOMAIN = "agentes.petvilaclub.com.br"
_KEY_RE = re.compile(r"^pvk_([a-z0-9]{12})_([A-Za-z0-9_-]{20,})$")

# Escritas permitidas a uma chave com can_write_catalog (método, caminho dentro de /api/v1/admin/).
_CATALOG_WRITES = [
    ("POST", re.compile(r"^products/$")),
    ("PATCH", re.compile(r"^products/\d+/$")),
    ("PUT", re.compile(r"^products/\d+/$")),
    ("POST", re.compile(r"^products/\d+/images/$")),
    ("POST", re.compile(r"^products/\d+/images/order/$")),
    ("DELETE", re.compile(r"^products/\d+/images/\d+/$")),
    ("POST", re.compile(r"^skus/$")),
    ("PATCH", re.compile(r"^skus/\d+/$")),
    ("PUT", re.compile(r"^skus/\d+/$")),
]
# Nunca acessíveis por chave, nem para leitura.
_BLOCKED = re.compile(r"^(auth/|team/|api-keys/|emails/)")
_SAFE = ("GET", "HEAD", "OPTIONS")


def _hash(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def request_agent_key(request):
    from .models import AgentApiKey

    auth = getattr(request, "auth", None)
    return auth if isinstance(auth, AgentApiKey) else None


def _admin_subpath(path: str) -> str:
    return path[len("/api/v1/admin/"):]


def check_request_allowed(key, method: str, path: str) -> None:
    sub = _admin_subpath(path)
    if _BLOCKED.match(sub):
        raise PermissionDenied("Chave de agente não acessa esta área do painel.")
    if method in _SAFE:
        return
    if key.can_write_catalog and any(m == method and rx.match(sub) for m, rx in _CATALOG_WRITES):
        return
    raise PermissionDenied("Chave de agente só lê o painel. Escrita liberada apenas para cadastro de produtos ocultos.")


class AgentApiKeyAuthentication(BaseAuthentication):
    """`Authorization: Api-Key pvk_<id>_<segredo>`, aceita só em /api/v1/admin/."""

    def authenticate(self, request):
        header = request.META.get("HTTP_AUTHORIZATION", "")
        if not header.startswith(HEADER_PREFIX):
            return None
        if not is_admin_path(request.path):
            raise AuthenticationFailed("Chave de agente só vale na API do painel.")
        match = _KEY_RE.match(header[len(HEADER_PREFIX):].strip())
        if not match:
            raise AuthenticationFailed("Chave de API inválida.")
        from .models import AgentApiKey

        key = AgentApiKey.objects.select_related("user").filter(key_id=match.group(1)).first()
        if (key is None or not key.is_active or key.revoked_at or not key.user.is_active
                or not hmac.compare_digest(key.key_hash, _hash(match.group(2)))):
            raise AuthenticationFailed("Chave de API inválida ou revogada.")
        check_request_allowed(key, request.method, request.path)
        now = timezone.now()
        if not key.last_used_at or (now - key.last_used_at).total_seconds() > 60:
            AgentApiKey.objects.filter(pk=key.pk).update(last_used_at=now)
        return key.user, key

    def authenticate_header(self, request):
        return "Api-Key"
