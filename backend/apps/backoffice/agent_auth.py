"""Chaves de agente na API do painel: autenticação (leitura) e captura das escritas como pedidos de alteração.

- `Authorization: Api-Key pvk_<id>_<segredo>`, aceita só em /api/v1/admin/.
- Leitura (GET/HEAD/OPTIONS): passa pela view normal, com a conta de serviço da chave e os papéis dela.
- Escrita (POST/PUT/PATCH/DELETE): nunca chega à view. O middleware guarda a chamada como `AgentChangeRequest`
  pendente e responde 202. Só depois da aprovação do administrador principal a chamada é executada
  (apps/backoffice/api_keys.py).

Módulo leve, carregado pelas configurações do DRF e pelo middleware: não importa views do DRF nem models no topo.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re

from django.http import JsonResponse
from django.utils import timezone
from rest_framework.authentication import BaseAuthentication
from rest_framework.exceptions import AuthenticationFailed, PermissionDenied

from apps.core.jwt import ADMIN_API_PREFIX, is_admin_path

HEADER_PREFIX = "Api-Key "
SERVICE_EMAIL_DOMAIN = "agentes.petvilaclub.com.br"
_KEY_RE = re.compile(r"^pvk_([a-z0-9]{12})_([A-Za-z0-9_-]{20,})$")
SAFE_METHODS = ("GET", "HEAD", "OPTIONS")
WRITE_METHODS = ("POST", "PUT", "PATCH", "DELETE")
# Áreas que uma chave nunca acessa, nem para ler.
_BLOCKED_READ = re.compile(r"^(auth/|team/|api-keys/)")
# Áreas em que uma chave nunca pede escrita (a aprovação é de uma pessoa).
_BLOCKED_WRITE = re.compile(r"^(auth/|team/|api-keys/|change-requests/|products/purge|meta-ads/|customers/\d+/(delete|anonymize))")
MAX_REASON = 500


class AgentKeyError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status, self.message = status, message


def _hash(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def admin_subpath(path: str) -> str:
    return path[len(ADMIN_API_PREFIX):]


def has_key_header(request) -> bool:
    return request.META.get("HTTP_AUTHORIZATION", "").startswith(HEADER_PREFIX)


def resolve_key(request):
    """Valida a chave do cabeçalho. Levanta AgentKeyError com o status HTTP certo."""
    from .models import AgentApiKey

    if not is_admin_path(request.path):
        raise AgentKeyError(401, "Chave de agente só vale na API do painel.")
    match = _KEY_RE.match(request.META.get("HTTP_AUTHORIZATION", "")[len(HEADER_PREFIX):].strip())
    if not match:
        raise AgentKeyError(401, "Chave de API inválida.")
    key = AgentApiKey.objects.select_related("user").filter(key_id=match.group(1)).first()
    if (key is None or not key.is_active or key.revoked_at or not key.user.is_active
            or not hmac.compare_digest(key.key_hash, _hash(match.group(2)))):
        raise AgentKeyError(401, "Chave de API inválida ou revogada.")
    now = timezone.now()
    if not key.last_used_at or (now - key.last_used_at).total_seconds() > 60:
        AgentApiKey.objects.filter(pk=key.pk).update(last_used_at=now)
    return key


def request_agent_key(request):
    from .models import AgentApiKey

    auth = getattr(request, "auth", None)
    return auth if isinstance(auth, AgentApiKey) else None


class AgentApiKeyAuthentication(BaseAuthentication):
    """Leituras com chave de agente. Escritas são capturadas antes pelo middleware; se chegarem aqui, são negadas."""

    def authenticate(self, request):
        if not has_key_header(request):
            return None
        try:
            key = resolve_key(request)
        except AgentKeyError as exc:
            raise AuthenticationFailed(exc.message)
        if _BLOCKED_READ.match(admin_subpath(request.path)):
            raise PermissionDenied("Chave de agente não acessa esta área do painel.")
        if request.method not in SAFE_METHODS:
            raise PermissionDenied("Escrita por chave de agente só por pedido de alteração aprovado.")
        return key.user, key

    def authenticate_header(self, request):
        return "Api-Key"


class AgentChangeRequestMiddleware:
    """Escrita com chave de agente vira pedido de alteração pendente (202), sem tocar na view."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.method in WRITE_METHODS and has_key_header(request) and is_admin_path(request.path):
            return self._capture(request)
        return self.get_response(request)

    def _capture(self, request):
        from .models import AgentChangeFile, AgentChangeRequest

        try:
            key = resolve_key(request)
        except AgentKeyError as exc:
            return JsonResponse({"detail": exc.message}, status=exc.status)
        sub = admin_subpath(request.path)
        if _BLOCKED_WRITE.match(sub):
            return JsonResponse({"detail": "Chave de agente não pede alterações nesta área do painel."}, status=403)
        if not key.can_request_changes:
            return JsonResponse({"detail": "Esta chave só lê o painel."}, status=403)

        ctype = (request.content_type or "").lower()
        files = []
        if ctype.startswith("multipart/") or ctype == "application/x-www-form-urlencoded":
            payload = {k: v if len(v) > 1 else v[0] for k, v in request.POST.lists()}
            files = [(field, f) for field, lst in request.FILES.lists() for f in lst]
            fmt = "multipart"
        else:
            raw = request.body or b""
            try:
                payload = json.loads(raw) if raw.strip() else {}
            except ValueError:
                return JsonResponse({"detail": "Envie JSON válido."}, status=400)
            fmt = "json"
        reason = (request.META.get("HTTP_X_CHANGE_REASON", "") or "")[:MAX_REASON]
        cr = AgentChangeRequest.objects.create(
            key=key, method=request.method, path=request.path, query_string=request.META.get("QUERY_STRING", "")[:500],
            content_type=fmt, payload=payload, reason=reason)
        for field, f in files:
            AgentChangeFile.objects.create(change_request=cr, field=field, file=f, original_name=f.name[:200])
        return JsonResponse({
            "change_request": cr.pk, "status": cr.status,
            "detail": "Pedido de alteração registrado. Só será aplicado depois da aprovação do administrador.",
        }, status=202)
