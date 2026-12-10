import hmac
import json
import logging

from django.conf import settings
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

logger = logging.getLogger(__name__)


@csrf_exempt
@require_POST
def focusnfe_webhook(request):
    """Aviso da Focus NFe de que uma NF-e mudou de situação. Autenticado pelo segredo no cabeçalho Authorization."""
    from . import services

    expected = settings.FOCUS_NFE_WEBHOOK_TOKEN
    received = request.headers.get("Authorization", "")
    if not expected or not hmac.compare_digest(received.strip(), expected):
        logger.warning("Webhook Focus NFe rejeitado: segredo inválido")
        return JsonResponse({"detail": "unauthorized"}, status=401)
    try:
        payload = json.loads(request.body or b"{}")
    except ValueError:
        return JsonResponse({"detail": "invalid json"}, status=400)
    if not isinstance(payload, dict):
        return JsonResponse({"detail": "invalid payload"}, status=400)
    event = services.handle_webhook(payload)
    return JsonResponse({"received": True, "matched": bool(event.document_id)})
