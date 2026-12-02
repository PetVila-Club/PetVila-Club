"""Login próprio do painel (/admin): só contas da equipe, token com scope=admin."""

from rest_framework import permissions
from rest_framework.exceptions import PermissionDenied
from rest_framework_simplejwt.exceptions import InvalidToken
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer, TokenRefreshSerializer
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView

from apps.accounts.views import AuthThrottleMixin
from apps.core.jwt import ADMIN_SCOPE
from apps.core.services import Roles


def is_team_member(user) -> bool:
    return bool(user.is_superuser or user.groups.filter(name__in=Roles.ALL).exists())


class AdminLoginSerializer(TokenObtainPairSerializer):
    @classmethod
    def get_token(cls, user):
        token = super().get_token(user)
        token["scope"] = ADMIN_SCOPE
        return token

    def validate(self, attrs):
        data = super().validate(attrs)
        if not is_team_member(self.user):
            raise PermissionDenied("Esta conta não tem acesso ao painel de gestão.")
        return data


class AdminRefreshSerializer(TokenRefreshSerializer):
    def validate(self, attrs):
        if RefreshToken(attrs["refresh"]).get("scope") != ADMIN_SCOPE:
            raise InvalidToken("Sessão do painel inválida. Entre de novo.")
        return super().validate(attrs)


class AdminLoginView(AuthThrottleMixin, TokenObtainPairView):
    serializer_class = AdminLoginSerializer
    authentication_classes = []
    permission_classes = [permissions.AllowAny]


class AdminRefreshView(AuthThrottleMixin, TokenRefreshView):
    serializer_class = AdminRefreshSerializer
    authentication_classes = []
    permission_classes = [permissions.AllowAny]
