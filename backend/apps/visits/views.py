"""Endpoint público da medição. Responde sempre 204: a loja não espera resposta e nunca vê erro daqui."""

from __future__ import annotations

import logging

from django.db import connection, transaction
from rest_framework import permissions
from rest_framework.decorators import api_view, authentication_classes, permission_classes, throttle_classes
from rest_framework.response import Response
from rest_framework.throttling import SimpleRateThrottle

from apps.catalog.views import OptionalJWTAuthentication
from apps.core.services import get_setting

from . import services

logger = logging.getLogger(__name__)


class VisitThrottle(SimpleRateThrottle):
    """Limite próprio: a medição não gasta o limite de chamadas que a pessoa usa para navegar e comprar."""

    scope = "visits"
    rate = "120/min"

    def get_cache_key(self, request, view):
        return self.cache_format % {"scope": self.scope, "ident": self.get_ident(request)}


@api_view(["POST"])
@authentication_classes([OptionalJWTAuthentication])
@permission_classes([permissions.AllowAny])
@throttle_classes([VisitThrottle])
def visit(request):
    try:
        if get_setting("site_metrics_enabled"):
            with transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute("SET LOCAL statement_timeout = '2s'")  # banco ocupado: desiste e libera a vaga
                services.record(request)
    except Exception:  # noqa: BLE001
        logger.warning("Visita não registrada", exc_info=True)
    return Response(status=204)
