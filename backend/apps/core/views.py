from django.conf import settings
from django.db import connection
from django.http import JsonResponse


def _billing() -> dict:
    from apps.payments.methods import all_allowed

    try:
        return all_allowed()
    except Exception:  # pragma: no cover - banco fora do ar: a loja usa o padrão
        return {"store": ["CREDIT_CARD", "PIX"], "recurring": ["CREDIT_CARD", "PIX"]}


def health(request):
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
        db = "ok"
    except Exception:  # pragma: no cover - depende do ambiente
        db = "error"
    return JsonResponse(
        {"status": "ok" if db == "ok" else "degraded", "database": db, "payments_fake_mode": settings.PAYMENTS_FAKE_MODE,
         "billing": _billing(),
         "email_provider": settings.EMAIL_BACKEND.rsplit(".", 1)[-1].replace("EmailBackend", "").lower() or "smtp"},
        status=200 if db == "ok" else 503,
    )
