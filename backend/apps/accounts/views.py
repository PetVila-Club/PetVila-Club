from django.core import signing
from django.contrib.auth import password_validation
from django.contrib.auth.tokens import default_token_generator
from django.db import transaction
from django.utils.encoding import force_bytes, force_str
from django.utils.http import urlsafe_base64_decode, urlsafe_base64_encode
from rest_framework import generics, permissions, serializers, status, viewsets
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework.throttling import ScopedRateThrottle
from rest_framework_simplejwt.exceptions import InvalidToken
from rest_framework_simplejwt.serializers import TokenRefreshSerializer
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView

from apps.core.services import audit
from apps.marketing.models import Conversion
from apps.marketing.services import attribute

from apps.notifications import services as emails
from apps.notifications.models import OutboundEmail

from .models import Address, User
from .serializers import AddressSerializer, CheckoutAccountSerializer, MeSerializer, RegisterSerializer


class AuthThrottleMixin:
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "auth"


class LoginView(AuthThrottleMixin, TokenObtainPairView):
    pass


class StoreRefreshSerializer(TokenRefreshSerializer):
    """A renovação da loja não aceita a sessão do painel (ela tem a própria, em /admin/auth/refresh/)."""

    def validate(self, attrs):
        if RefreshToken(attrs["refresh"]).get("scope"):
            raise InvalidToken("Sessão inválida para a loja. Entre de novo.")
        return super().validate(attrs)


class RefreshView(AuthThrottleMixin, TokenRefreshView):
    serializer_class = StoreRefreshSerializer


class RegisterView(AuthThrottleMixin, generics.CreateAPIView):
    serializer_class = RegisterSerializer
    permission_classes = [permissions.AllowAny]
    authentication_classes = []

    def perform_create(self, serializer):
        user = serializer.save()
        send_confirmation(user)
        attribute(self.request, Conversion.Kind.SIGNUP, user=user)


def _track_registration(user) -> None:
    from apps.tracking.services import registration  # aqui dentro: evita importação circular com o login da equipe

    registration(user)


CONFIRMATION_SALT = "petvila.email-confirmation"


def send_confirmation(user):
    token = signing.dumps({"id": user.pk, "email": user.email}, salt=CONFIRMATION_SALT)
    link = emails.site_url(f"/confirmar-email?token={token}")
    emails.notify(OutboundEmail.Kind.EMAIL_CONFIRMATION, user, secret_context={"confirm_url": link})


class ConfirmEmailView(AuthThrottleMixin, APIView):
    permission_classes = [permissions.AllowAny]
    authentication_classes = []

    @transaction.atomic
    def post(self, request):
        token = serializers.CharField(max_length=2048).run_validation(request.data.get("token"))
        password = serializers.CharField(max_length=1024, trim_whitespace=False).run_validation(request.data.get("password"))
        try:
            data = signing.loads(token, salt=CONFIRMATION_SALT, max_age=24 * 3600)
            user = User.objects.select_for_update().get(pk=data["id"], email=data["email"],
                                                       email_confirmation_pending=True, is_active=False)
        except (signing.BadSignature, User.DoesNotExist):
            return Response({"detail": "Link inválido, expirado ou já utilizado."}, status=400)
        if not user.check_password(password):
            return Response({"detail": "Informe a senha escolhida no cadastro."}, status=400)
        user.is_active = True
        user.email_confirmation_pending = False
        user.save(update_fields=["is_active", "email_confirmation_pending"])
        emails.notify(OutboundEmail.Kind.WELCOME, user, dedupe_key=f"welcome:{user.pk}",
                      url=emails.site_url("/minha-vila"), plans_url=emails.site_url("/planos"))
        _track_registration(user)
        return Response({"detail": "E-mail confirmado. Você já pode entrar."})


# ---------------- Conta criada no checkout ----------------

SET_PASSWORD_SALT = "petvila.set-password"
SET_PASSWORD_DAYS = 7


def session_for(user) -> dict:
    refresh = RefreshToken.for_user(user)
    return {"access": str(refresh.access_token), "refresh": str(refresh)}


def send_set_password(user) -> None:
    """E-mail com o link para criar a senha da conta nascida no checkout (vale 7 dias, uso único)."""
    token = signing.dumps({"id": user.pk, "email": user.email}, salt=SET_PASSWORD_SALT)
    emails.notify(OutboundEmail.Kind.ACCOUNT_CREATED, user,
                  secret_context={"password_url": emails.site_url(f"/criar-senha?token={token}")},
                  valid_days=SET_PASSWORD_DAYS)


class CheckoutAccountView(AuthThrottleMixin, APIView):
    """Compra sem cadastro: cria a conta com os dados do checkout e já devolve a sessão.

    Sem senha e sem confirmar e-mail antes de pagar. A senha é criada depois, pelo link do e-mail.
    E-mail que já tem conta ativa nunca ganha sessão aqui: o cliente entra com a senha (ou pede o link).
    """

    permission_classes = [permissions.AllowAny]
    authentication_classes = []

    @transaction.atomic
    def post(self, request):
        data = CheckoutAccountSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        values = data.validated_data
        email = values["email"]
        user = User.objects.select_for_update().filter(email__iexact=email).first()
        if user is not None and not self._reusable(user):
            return Response({"detail": "Este e-mail já tem conta na PetVila. Entre com a sua senha para continuar.",
                             "code": "account_exists", "password_pending": user.password_pending}, status=409)
        if user is None:
            user = User(email=email)
        user.full_name = values["full_name"]
        user.cpf = values["cpf"]
        user.phone = values.get("phone", "")
        user.is_active = True
        user.email_confirmation_pending = False
        user.password_pending = True
        user.set_unusable_password()
        user.terms_version = values["terms_version"]
        user.terms_accepted_at = values["terms_accepted_at"]
        user.set_marketing(values.get("marketing_opt_in", False))
        user.asaas_customer_id = ""
        user.save()
        audit(user, "account_created_at_checkout", user)
        send_set_password(user)
        attribute(request, Conversion.Kind.SIGNUP, user=user)
        _track_registration(user)
        return Response({**session_for(user), "created": True}, status=201)

    @staticmethod
    def _reusable(user) -> bool:
        """Cadastro que nunca foi confirmado (não tem login nem dados): os dados novos substituem os antigos."""
        if user.is_staff or user.is_active or not user.email_confirmation_pending:
            return False
        return not (user.addresses.exists() or user.orders.exists() or user.subscriptions.exists())


class SetPasswordView(AuthThrottleMixin, APIView):
    """Cria a senha da conta nascida no checkout e já entra na Minha Vila."""

    permission_classes = [permissions.AllowAny]
    authentication_classes = []

    @transaction.atomic
    def post(self, request):
        token = serializers.CharField(max_length=2048).run_validation(request.data.get("token"))
        password = serializers.CharField(min_length=8, max_length=1024, trim_whitespace=False).run_validation(
            request.data.get("password"))
        try:
            info = signing.loads(token, salt=SET_PASSWORD_SALT, max_age=SET_PASSWORD_DAYS * 24 * 3600)
            user = User.objects.select_for_update().get(pk=info["id"], email=info["email"], is_active=True,
                                                       password_pending=True)
        except (signing.BadSignature, User.DoesNotExist):
            return Response({"detail": "Este link expirou ou já foi usado. Use Esqueci minha senha para receber outro."},
                            status=400)
        try:
            password_validation.validate_password(password, user)
        except Exception as exc:  # ValidationError do Django
            return Response({"password": list(getattr(exc, "messages", [str(exc)]))}, status=400)
        user.set_password(password)
        user.password_pending = False
        user.save(update_fields=["password", "password_pending"])
        audit(user, "password_created", user)
        return Response({**session_for(user), "detail": "Senha criada. Bem-vindo à Minha Vila!"})


class ForgotPasswordSerializer(serializers.Serializer):
    email = serializers.EmailField()


class ForgotPasswordView(AuthThrottleMixin, APIView):
    """Sempre responde igual, exista a conta ou não (não revela quais e-mails estão cadastrados)."""

    permission_classes = [permissions.AllowAny]
    authentication_classes = []

    def post(self, request):
        data = ForgotPasswordSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        user = User.objects.filter(email__iexact=data.validated_data["email"].strip(), is_active=True).first()
        if user and user.password_pending:
            send_set_password(user)  # conta do checkout sem senha: manda de novo o link de criar senha
            audit(user, "password_link_resent", user)
        elif user and user.has_usable_password():
            uid = urlsafe_base64_encode(force_bytes(user.pk))
            token = default_token_generator.make_token(user)
            link = emails.site_url(f"/redefinir-senha?uid={uid}&token={token}")
            emails.notify(OutboundEmail.Kind.PASSWORD_RESET, user, secret_context={"reset_url": link},
                          valid_hours=2)
            audit(user, "password_reset_requested", user)
        return Response({"detail": "Se houver uma conta com este e-mail, enviamos um link para criar uma nova senha."})


class ResendConfirmationView(AuthThrottleMixin, APIView):
    permission_classes = [permissions.AllowAny]
    authentication_classes = []

    def post(self, request):
        data = ForgotPasswordSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        user = User.objects.filter(email__iexact=data.validated_data["email"], is_active=False,
                                   email_confirmation_pending=True).first()
        if user:
            send_confirmation(user)
        return Response({"detail": "Se houver um cadastro pendente, enviaremos um novo link."})


class ResetPasswordSerializer(serializers.Serializer):
    uid = serializers.CharField()
    token = serializers.CharField()
    password = serializers.CharField(min_length=8)


class ResetPasswordView(AuthThrottleMixin, APIView):
    permission_classes = [permissions.AllowAny]
    authentication_classes = []

    def post(self, request):
        data = ResetPasswordSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        try:
            pk = force_str(urlsafe_base64_decode(data.validated_data["uid"]))
            user = User.objects.get(pk=pk, is_active=True)
        except (ValueError, TypeError, OverflowError, User.DoesNotExist):
            user = None
        if user is None or not default_token_generator.check_token(user, data.validated_data["token"]):
            return Response({"detail": "Este link expirou ou já foi usado. Peça um novo."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            password_validation.validate_password(data.validated_data["password"], user)
        except Exception as exc:  # ValidationError do Django
            return Response({"password": list(getattr(exc, "messages", [str(exc)]))}, status=status.HTTP_400_BAD_REQUEST)
        user.set_password(data.validated_data["password"])
        user.save(update_fields=["password"])
        audit(user, "password_reset_done", user)
        return Response({"detail": "Senha alterada. Entre com a nova senha."})


class MeView(generics.RetrieveUpdateAPIView):
    serializer_class = MeSerializer

    def get_object(self):
        return self.request.user

    def perform_update(self, serializer):
        before = {"marketing_opt_in": self.request.user.marketing_opt_in}
        user = serializer.save()
        if before["marketing_opt_in"] != user.marketing_opt_in:
            audit(user, "marketing_preference_changed", user, changes={"marketing_opt_in": user.marketing_opt_in})


class AddressViewSet(viewsets.ModelViewSet):
    serializer_class = AddressSerializer

    def get_queryset(self):
        return Address.objects.filter(user=self.request.user)

    @transaction.atomic
    def perform_create(self, serializer):
        has_any = Address.objects.filter(user=self.request.user).exists()
        is_default = serializer.validated_data.get("is_default") or not has_any
        if is_default:
            Address.objects.filter(user=self.request.user).update(is_default=False)
        serializer.save(user=self.request.user, is_default=is_default)

    @transaction.atomic
    def perform_update(self, serializer):
        if serializer.validated_data.get("is_default"):
            Address.objects.filter(user=self.request.user).exclude(pk=serializer.instance.pk).update(is_default=False)
        serializer.save()
