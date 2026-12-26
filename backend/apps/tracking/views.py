"""Endpoints públicos da medição de conversões. Um erro aqui nunca aparece para o cliente nem interrompe a loja."""

from __future__ import annotations

import hmac
import logging
from functools import wraps

from django.db import connection, transaction
from django.http import Http404, HttpResponse
from rest_framework import permissions
from rest_framework.decorators import api_view, authentication_classes, permission_classes, throttle_classes
from rest_framework.response import Response
from rest_framework.throttling import SimpleRateThrottle

from apps.catalog.views import OptionalJWTAuthentication

from . import catalog as feed
from . import services
from .models import MetaConfig

logger = logging.getLogger(__name__)


class TrackingThrottle(SimpleRateThrottle):
    """Limite próprio: a medição não gasta o limite que a pessoa usa para navegar e comprar."""

    scope = "tracking"
    rate = "180/min"

    def get_cache_key(self, request, view):
        return self.cache_format % {"scope": self.scope, "ident": self.get_ident(request)}


class FeedThrottle(TrackingThrottle):
    """A Meta busca o arquivo de hora em hora, no máximo. Cada busca lê o catálogo inteiro."""

    scope = "tracking_feed"
    rate = "20/min"


def quiet(empty):
    """Em erro, responde `empty` com 200: a loja trata como "nada a fazer"."""

    def decorator(fn):
        @wraps(fn)
        def wrapper(request, *args, **kwargs):
            try:
                with transaction.atomic():
                    with connection.cursor() as cursor:
                        cursor.execute("SET LOCAL statement_timeout = '2s'")
                    return Response(fn(request, *args, **kwargs))
            except Exception:  # noqa: BLE001
                logger.warning("Medição de conversões: %s falhou", fn.__name__, exc_info=True)
                return Response(empty)

        return wrapper

    return decorator


def public(*methods):
    def decorator(fn):
        view = throttle_classes([TrackingThrottle])(fn)
        view = permission_classes([permissions.AllowAny])(view)
        return api_view(methods)(authentication_classes([OptionalJWTAuthentication])(view))

    return decorator


@public("POST")
@quiet({"tracking": False, "active": False, "pixel_id": "", "test": False, "consent_version": services.CONSENT_VERSION})
def config(request):
    data = request.data if isinstance(request.data, dict) else {}
    return services.browser_config(data.get("test_key"))


@public("POST")
@quiet({"ok": False})
def touch(request):
    services.save_touch(request)
    return {"ok": True}


@public("POST")
@quiet({"event": None})
def events(request):
    event = services.browser_event(request) if services.enabled() else None
    return {"event": services.pixel_payload(event) if event else None}


@public("POST")
@quiet({"events": [], "claimed": []})
def conversions(request):
    """Sem `ids`: lista as conversões que esperam o Pixel. Com `ids`: reserva as que este navegador vai disparar."""
    data = request.data if isinstance(request.data, dict) else {}
    if not services.enabled():
        return {"events": [], "claimed": []}
    if data.get("ids") is not None:
        return {"events": [], "claimed": services.claim_conversions(data.get("visitor"), data["ids"])}
    return {"events": services.waiting_conversions(data.get("visitor")), "claimed": []}


@api_view(["GET"])
@authentication_classes([])
@permission_classes([permissions.AllowAny])
@throttle_classes([FeedThrottle])
def catalog_feed(request):
    cfg = MetaConfig.load()
    key = request.query_params.get("key") or ""
    if not cfg.catalog_enabled or not cfg.catalog_key or not hmac.compare_digest(cfg.catalog_key.encode(), key.encode()):
        raise Http404
    response = HttpResponse(feed.csv_text(), content_type="text/csv; charset=utf-8")
    response["Cache-Control"] = "no-store"
    response["X-Robots-Tag"] = "noindex"
    return response
