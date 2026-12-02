"""Sessões separadas: loja e painel de gestão usam tokens diferentes.

O token do painel leva `scope=admin` e só é aceito em /api/v1/admin/. O token da loja (sem scope) não abre o
painel, e o do painel não vale na loja. Assim, estar logado como cliente na loja não tem relação com o painel.
"""

from rest_framework.exceptions import AuthenticationFailed
from rest_framework_simplejwt.authentication import JWTAuthentication

ADMIN_SCOPE = "admin"
ADMIN_API_PREFIX = "/api/v1/admin/"


def is_admin_path(path: str) -> bool:
    return path.startswith(ADMIN_API_PREFIX)


def check_scope(path: str, token) -> None:
    scope = token.get("scope")
    if is_admin_path(path):
        if scope != ADMIN_SCOPE:
            raise AuthenticationFailed("Entre no painel com o seu login de gestão.", code="admin_login_required")
    elif scope == ADMIN_SCOPE:
        raise AuthenticationFailed("A sessão do painel não vale na loja.", code="store_login_required")


class ScopedJWTAuthentication(JWTAuthentication):
    def authenticate(self, request):
        result = super().authenticate(request)
        if result is not None:
            check_scope(request.path, result[1])
        return result
