"""
Configuração do backend PetVila Club.

Tudo que muda entre ambientes vem de variáveis de ambiente (veja backend/.env.example).
Valores monetários são sempre centavos inteiros em BRL; datas em UTC no banco e
apresentadas em America/Sao_Paulo.
"""

from datetime import timedelta
from pathlib import Path
import os

import dj_database_url

BASE_DIR = Path(__file__).resolve().parent.parent


def env(name: str, default: str = "") -> str:
    return os.environ.get(name, default)


def env_bool(name: str, default: bool = False) -> bool:
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def env_list(name: str, default: str = "") -> list[str]:
    return [item.strip() for item in env(name, default).split(",") if item.strip()]


DEBUG = env_bool("DJANGO_DEBUG", False)
SECRET_KEY = env("DJANGO_SECRET_KEY")
if not SECRET_KEY:
    if not DEBUG:
        raise RuntimeError("DJANGO_SECRET_KEY é obrigatório fora do modo DEBUG.")
    SECRET_KEY = "dev-only-insecure-key-change-me-please-0123456789"

ALLOWED_HOSTS = env_list("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1,backend")
CSRF_TRUSTED_ORIGINS = env_list("DJANGO_CSRF_TRUSTED_ORIGINS", "http://localhost:8080,http://localhost:5173")

# Painel de gestão num subdomínio próprio (ex.: gestao.petvilaclub.com.br), isolado da loja no navegador.
ADMIN_DOMAIN = env("ADMIN_DOMAIN", "").strip()
if ADMIN_DOMAIN:
    if ADMIN_DOMAIN not in ALLOWED_HOSTS:
        ALLOWED_HOSTS.append(ADMIN_DOMAIN)
    if f"https://{ADMIN_DOMAIN}" not in CSRF_TRUSTED_ORIGINS:
        CSRF_TRUSTED_ORIGINS.append(f"https://{ADMIN_DOMAIN}")

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "corsheaders",
    "apps.core",
    "apps.accounts",
    "apps.catalog",
    "apps.pets",
    "apps.inventory",
    "apps.plans",
    "apps.subscriptions",
    "apps.curation",
    "apps.orders",
    "apps.payments",
    "apps.logistics",
    "apps.fiscal",
    "apps.reviews",
    "apps.support",
    "apps.notifications",
    "apps.backoffice",
    "apps.purchasing",
    "apps.community",
    "apps.marketing",
    "apps.whatsapp",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    # Escrita com chave de agente vira pedido de alteração (aprovação no /admin), antes de chegar à view.
    "apps.backoffice.agent_auth.AgentChangeRequestMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

DATABASES = {
    "default": dj_database_url.config(
        default=env("DATABASE_URL", "postgres://petvila:petvila@localhost:5432/petvila"),
        conn_max_age=60,
    )
}

AUTH_USER_MODEL = "accounts.User"
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 8}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "pt-br"
TIME_ZONE = "America/Sao_Paulo"
USE_I18N = True
USE_TZ = True

STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
MEDIA_URL = "/media/"
MEDIA_ROOT = Path(env("DJANGO_MEDIA_ROOT", str(BASE_DIR / "media")))
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"
                    if not DEBUG else "django.contrib.staticfiles.storage.StaticFilesStorage"},
}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "apps.core.jwt.ScopedJWTAuthentication",
        "apps.backoffice.agent_auth.AgentApiKeyAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "DEFAULT_PAGINATION_CLASS": None,
    "DEFAULT_THROTTLE_CLASSES": [
        "rest_framework.throttling.AnonRateThrottle",
        "rest_framework.throttling.UserRateThrottle",
    ],
    "DEFAULT_THROTTLE_RATES": {
        "anon": env("API_THROTTLE_ANON", "120/min"),
        "user": env("API_THROTTLE_USER", "600/min"),
        "auth": env("API_THROTTLE_AUTH", "10/min"),
    },
    "EXCEPTION_HANDLER": "apps.core.exceptions.api_exception_handler",
}

SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": timedelta(minutes=int(env("JWT_ACCESS_MINUTES", "30"))),
    "REFRESH_TOKEN_LIFETIME": timedelta(days=int(env("JWT_REFRESH_DAYS", "14"))),
    "ROTATE_REFRESH_TOKENS": True,
    "UPDATE_LAST_LOGIN": True,
}

CORS_ALLOWED_ORIGINS = env_list("CORS_ALLOWED_ORIGINS", "http://localhost:5173,http://localhost:8080,http://localhost:8081")
# X-PV-Ref: visitante + campanha (QR Code / UTM) para atribuir cadastro, pedido e assinatura.
from corsheaders.defaults import default_headers  # noqa: E402

CORS_ALLOW_HEADERS = (*default_headers, "idempotency-key", "x-pv-ref")

# ---------- Asaas ----------
# Sem ASAAS_API_KEY o backend usa um provedor simulado (somente desenvolvimento),
# que permite testar o fluxo completo localmente sem chamar a API real.
ASAAS_API_KEY = env("ASAAS_API_KEY")
ASAAS_ENV = env("ASAAS_ENV", "sandbox")  # sandbox | production
ASAAS_BASE_URL = env(
    "ASAAS_BASE_URL",
    "https://api.asaas.com/v3" if ASAAS_ENV == "production" else "https://api-sandbox.asaas.com/v3",
)
ASAAS_WEBHOOK_TOKEN = env("ASAAS_WEBHOOK_TOKEN")
ASAAS_TIMEOUT_SECONDS = float(env("ASAAS_TIMEOUT_SECONDS", "15"))
# Depois de pagar na fatura do Asaas, o cliente volta sozinho para a loja (callback successUrl).
# O domínio precisa ser o cadastrado em Asaas > Minha Conta > Informações; se o Asaas recusar, a cobrança
# sai sem a volta e um alerta aparece no /admin. "0" desliga.
ASAAS_RETURN_REDIRECT = env("ASAAS_RETURN_REDIRECT", "1") != "0"
# Assinatura no cartão (19/12/2026): o cliente paga na página de assinatura do Asaas (Checkout RECURRENT), que
# guarda o cartão lá para as próximas mensalidades. "0" volta ao fluxo antigo (1ª mensalidade na fatura do Asaas).
ASAAS_CARD_CHECKOUT = env("ASAAS_CARD_CHECKOUT", "1") != "0"
PAYMENTS_FAKE_MODE = not ASAAS_API_KEY
if PAYMENTS_FAKE_MODE and not DEBUG and not env_bool("ALLOW_FAKE_PAYMENTS", False):
    raise RuntimeError("ASAAS_API_KEY é obrigatório fora do modo DEBUG.")

FRONTEND_URL = env("FRONTEND_URL", "http://localhost:8080")
# Endereço do painel /admin: o subdomínio, se houver; senão, o mesmo site da loja.
ADMIN_URL = f"https://{ADMIN_DOMAIN}" if ADMIN_DOMAIN else FRONTEND_URL

# ---------- Melhor Envio (frete, etiqueta e rastreio) ----------
# Conexão por aplicativo OAuth (Integrações > Área Dev. no painel do Melhor Envio). O /admin guarda os tokens
# e renova sozinho. MELHOR_ENVIO_TOKEN (token gerado no painel) é alternativa para testes rápidos.
# Sem aplicativo nem token, a loja segue usando as regiões de frete por CEP.
MELHOR_ENVIO_ENV = env("MELHOR_ENVIO_ENV", "sandbox")  # sandbox | production
MELHOR_ENVIO_BASE_URL = env(
    "MELHOR_ENVIO_BASE_URL",
    "https://melhorenvio.com.br" if MELHOR_ENVIO_ENV == "production" else "https://sandbox.melhorenvio.com.br",
)
MELHOR_ENVIO_CLIENT_ID = env("MELHOR_ENVIO_CLIENT_ID")
MELHOR_ENVIO_CLIENT_SECRET = env("MELHOR_ENVIO_CLIENT_SECRET")
MELHOR_ENVIO_TOKEN = env("MELHOR_ENVIO_TOKEN")
# O Melhor Envio exige User-Agent com nome da aplicação e e-mail de contato técnico.
MELHOR_ENVIO_CONTACT_EMAIL = env("MELHOR_ENVIO_CONTACT_EMAIL", "tecnologia@petvilaclub.com")
MELHOR_ENVIO_TIMEOUT_SECONDS = float(env("MELHOR_ENVIO_TIMEOUT_SECONDS", "12"))
# Endereço público do backend, usado no retorno do OAuth (precisa ser igual ao cadastrado no aplicativo).
BACKEND_PUBLIC_URL = env("BACKEND_PUBLIC_URL", "")

# ---------- Nota fiscal (NF-e de produto pela Focus NFe) ----------
# Token da empresa no painel da Focus NFe (cada ambiente tem o seu). Sem token, a nota segue registrada à mão.
# homologacao = notas de teste sem valor fiscal; producao = notas reais.
FOCUS_NFE_TOKEN = env("FOCUS_NFE_TOKEN")
FOCUS_NFE_ENV = env("FOCUS_NFE_ENV", "homologacao")  # homologacao | producao
FOCUS_NFE_BASE_URL = env(
    "FOCUS_NFE_BASE_URL",
    "https://api.focusnfe.com.br" if FOCUS_NFE_ENV == "producao" else "https://homologacao.focusnfe.com.br",
)
# Segredo que a Focus manda no cabeçalho Authorization de cada aviso (webhook) cadastrado pelo /admin.
FOCUS_NFE_WEBHOOK_TOKEN = env("FOCUS_NFE_WEBHOOK_TOKEN")
FOCUS_NFE_TIMEOUT_SECONDS = float(env("FOCUS_NFE_TIMEOUT_SECONDS", "20"))

# ---------- Impressão de etiquetas (QZ Tray no computador da expedição) ----------
# Certificado e chave privada da PetVila para o QZ Tray imprimir sem pedir confirmação. Opcional: sem estas
# variáveis, o /admin gera o par uma vez e guarda no banco (a chave privada nunca sai do servidor).
# Formato PEM; quebras de linha podem vir como \n.
QZ_TRAY_CERTIFICATE = env("QZ_TRAY_CERTIFICATE").replace("\\n", "\n")
QZ_TRAY_PRIVATE_KEY = env("QZ_TRAY_PRIVATE_KEY").replace("\\n", "\n")

# ---------- E-mails transacionais ----------
# RESEND_API_KEY preenchida → envia pela API do Resend (HTTPS, sem depender de SMTP na VPS).
# EMAIL_HOST preenchido → SMTP de qualquer provedor (Brevo, SES, Mailgun...).
# Nenhum dos dois → os e-mails só aparecem no log do backend (desenvolvimento).
RESEND_API_KEY = env("RESEND_API_KEY")
EMAIL_HOST = env("EMAIL_HOST")
EMAIL_PORT = int(env("EMAIL_PORT", "587"))
EMAIL_HOST_USER = env("EMAIL_HOST_USER")
EMAIL_HOST_PASSWORD = env("EMAIL_HOST_PASSWORD")
EMAIL_USE_TLS = env_bool("EMAIL_USE_TLS", True)
EMAIL_TIMEOUT = int(env("EMAIL_TIMEOUT", "10"))
if RESEND_API_KEY:
    EMAIL_BACKEND = "apps.notifications.backends.ResendEmailBackend"
elif EMAIL_HOST:
    EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"
else:
    EMAIL_BACKEND = "django.core.mail.backends.console.EmailBackend"
DEFAULT_FROM_EMAIL = env("EMAIL_FROM", "PetVila Club <nao-responda@petvilaclub.com.br>")
SERVER_EMAIL = DEFAULT_FROM_EMAIL
EMAIL_REPLY_TO = env("EMAIL_REPLY_TO")
PASSWORD_RESET_TIMEOUT = int(env("PASSWORD_RESET_TIMEOUT", str(2 * 60 * 60)))  # link vale 2 horas

# ---------- IA (importador de fotos de produtos) ----------
# Com ANTHROPIC_API_KEY, o importador de fotos do /admin lê o rótulo da foto para sugerir o produto.
# Sem a chave, as sugestões vêm só do nome do arquivo e do código de barras.
ANTHROPIC_API_KEY = env("ANTHROPIC_API_KEY")
PHOTO_VISION_MODEL = env("PHOTO_VISION_MODEL", "claude-haiku-5-5")

# ---------- WhatsApp (docs/whatsapp-bot.md) ----------
# WHATSAPP_BOT_ENABLED libera os envios. É separado do WHATSAPP_ENABLED da LP antiga, que deve continuar desligado.
WHATSAPP_BOT_ENABLED = env_bool("WHATSAPP_BOT_ENABLED", False)
WHATSAPP_ACCESS_TOKEN = env("WHATSAPP_ACCESS_TOKEN")
WHATSAPP_PHONE_NUMBER_ID = env("WHATSAPP_PHONE_NUMBER_ID")
WHATSAPP_BUSINESS_ACCOUNT_ID = env("WHATSAPP_BUSINESS_ACCOUNT_ID")  # só para o whatsapp_setup
WHATSAPP_API_VERSION = env("WHATSAPP_API_VERSION")
WHATSAPP_VERIFY_TOKEN = env("WHATSAPP_VERIFY_TOKEN")
WHATSAPP_APP_SECRET = env("WHATSAPP_APP_SECRET")
WHATSAPP_WELCOME_TEMPLATE_NAME = env("WHATSAPP_WELCOME_TEMPLATE_NAME")
WHATSAPP_WELCOME_TEMPLATE_LANGUAGE = env("WHATSAPP_WELCOME_TEMPLATE_LANGUAGE", "pt_BR")
WHATSAPP_WELCOME_TEMPLATE_PARAM_NAME = env("WHATSAPP_WELCOME_TEMPLATE_PARAM_NAME")
WHATSAPP_BOT_MODEL = env("WHATSAPP_BOT_MODEL", "claude-opus-5-6")

# ---------- Segurança em produção ----------
SESSION_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_SECURE = not DEBUG
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = "DENY"
if not DEBUG:
    SECURE_HSTS_SECONDS = int(env("DJANGO_HSTS_SECONDS", "0"))
    SECURE_SSL_REDIRECT = env_bool("DJANGO_SSL_REDIRECT", False)

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"plain": {"format": "%(asctime)s %(levelname)s %(name)s %(message)s"}},
    "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "plain"}},
    "root": {"handlers": ["console"], "level": env("LOG_LEVEL", "INFO")},
}
