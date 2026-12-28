from rest_framework import serializers, viewsets

from .models import Shipment, ShipmentLine


class DeliveryLineSerializer(serializers.ModelSerializer):
    dog_name = serializers.CharField(source="dog.name", default=None, read_only=True)
    review = serializers.SerializerMethodField()
    replaced_sku = serializers.SerializerMethodField()

    class Meta:
        model = ShipmentLine
        fields = ["id", "sku_code", "product_name", "quantity", "dog", "dog_name", "replaced_sku", "review"]

    def get_review(self, obj):
        review = getattr(obj, "review", None)
        if review is None:
            return None
        return {"id": review.pk, "rating": review.rating, "comment": review.comment, "dog_reaction": review.dog_reaction,
                "allow_public": review.allow_public, "updated_at": review.updated_at}

    def get_replaced_sku(self, obj):
        if obj.kit_line_id and obj.kit_line.replaces_id:
            return {"sku_code": obj.kit_line.replaces.sku.code, "product_name": obj.kit_line.replaces.sku.display_name,
                    "justification": obj.kit_line.justification}
        return None


class DeliverySerializer(serializers.ModelSerializer):
    """VIL-02: só o conteúdo realmente expedido aparece como entregue."""

    number = serializers.CharField(read_only=True)
    status_label = serializers.CharField(source="get_status_display", read_only=True)
    kind_label = serializers.CharField(source="get_kind_display", read_only=True)
    reference = serializers.SerializerMethodField()
    content_status = serializers.SerializerMethodField()
    lines = DeliveryLineSerializer(many=True, read_only=True)
    can_review = serializers.SerializerMethodField()
    trackings = serializers.SerializerMethodField()

    class Meta:
        model = Shipment
        fields = ["id", "number", "kind", "kind_label", "status", "status_label", "reference", "content_status",
                  "carrier", "tracking_code", "tracking_url", "trackings", "shipped_at", "delivered_at", "lines", "can_review",
                  "created_at"]

    def get_reference(self, obj):
        if obj.cycle_id:
            return obj.cycle.code
        if obj.order_id:
            return obj.order.number
        return ""

    def get_content_status(self, obj) -> str:
        if obj.status in (Shipment.Status.SHIPPED, Shipment.Status.DELIVERED, Shipment.Status.EXCEPTION):
            return "confirmado"
        return "previsto"

    def get_trackings(self, obj) -> list[dict]:
        return obj.trackings()

    def get_can_review(self, obj) -> bool:
        return obj.status == Shipment.Status.DELIVERED


class DeliveryViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = DeliverySerializer

    def get_queryset(self):
        return (
            Shipment.objects.filter(user=self.request.user)
            .exclude(status=Shipment.Status.CANCELED)
            .select_related("cycle__subscription", "order")
            .prefetch_related("labels", "lines__dog", "lines__review", "lines__kit_line__replaces__sku__product")
            .order_by("-created_at")
        )


# ---------------------------------------------------------------- Melhor Envio: retorno do OAuth e webhook

import json  # noqa: E402
import logging  # noqa: E402
from urllib.parse import urlencode  # noqa: E402

from django.conf import settings  # noqa: E402
from django.core import signing  # noqa: E402
from django.http import HttpResponseRedirect, JsonResponse  # noqa: E402
from django.views.decorators.csrf import csrf_exempt  # noqa: E402
from django.views.decorators.http import require_GET, require_POST  # noqa: E402

logger = logging.getLogger(__name__)
OAUTH_STATE_SALT = "melhorenvio-oauth"


def make_oauth_state(user) -> str:
    return signing.dumps({"u": user.pk}, salt=OAUTH_STATE_SALT)


def _back_to_admin(**params) -> HttpResponseRedirect:
    return HttpResponseRedirect(f"{settings.ADMIN_URL.rstrip('/')}/admin/configuracoes?{urlencode({'aba': 'integracoes', **params})}")


@require_GET
def melhorenvio_callback(request):
    """O Melhor Envio devolve a pessoa para cá depois que ela autoriza a PetVila na conta dela."""
    from apps.accounts.models import User

    from . import melhorenvio as me

    if request.GET.get("error"):
        return _back_to_admin(melhorenvio="recusado")
    try:
        state = signing.loads(request.GET.get("state", ""), salt=OAUTH_STATE_SALT, max_age=1800)
    except signing.BadSignature:
        return _back_to_admin(melhorenvio="erro", motivo="Link de autorização expirado. Tente conectar de novo.")
    actor = User.objects.filter(pk=state.get("u")).first()
    try:
        me.exchange_code(request.GET.get("code", ""), actor=actor)
    except me.MelhorEnvioError as exc:
        return _back_to_admin(melhorenvio="erro", motivo=exc.message[:200])
    from apps.core.services import audit
    from .models import MelhorEnvioConfig

    audit(actor, "melhorenvio_connected", MelhorEnvioConfig.load(), changes={"environment": settings.MELHOR_ENVIO_ENV})
    return _back_to_admin(melhorenvio="conectado")


@csrf_exempt
@require_POST
def melhorenvio_webhook(request):
    """Avisos do ciclo de vida da etiqueta. Autenticidade pela assinatura X-ME-Signature (HMAC do secret do app)."""
    from . import labels
    from . import melhorenvio as me

    body = request.body
    if not me.verify_signature(body, request.headers.get("X-ME-Signature", "")):
        logger.warning("Webhook Melhor Envio rejeitado: assinatura inválida")
        return JsonResponse({"detail": "unauthorized"}, status=401)
    try:
        payload = json.loads(body or b"{}")
    except ValueError:
        return JsonResponse({"detail": "invalid json"}, status=400)
    if not isinstance(payload, dict):
        return JsonResponse({"detail": "invalid payload"}, status=400)
    event = labels.handle_webhook(payload)
    return JsonResponse({"received": True, "matched": bool(event.shipment_id)})
