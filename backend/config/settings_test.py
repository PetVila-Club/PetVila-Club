"""Configuração de testes: provedor de pagamento simulado e token de webhook fixo."""

import os

os.environ.setdefault("DJANGO_DEBUG", "1")
os.environ["ASAAS_API_KEY"] = ""
os.environ["ASAAS_WEBHOOK_TOKEN"] = "test-webhook-token"

for _key in ("META_PIXEL_ID", "META_CAPI_ACCESS_TOKEN", "META_TEST_EVENT_CODE", "TRACKING_ENCRYPTION_KEY"):
    os.environ[_key] = ""

from .settings import *  # noqa: E402,F401,F403

PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
