"""Melhor Envio no /admin: conexão da conta, remetente, saldo, opções de frete e etiqueta de cada expedição."""

from __future__ import annotations

from django.conf import settings
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers
from rest_framework.decorators import api_view
from rest_framework.response import Response

from apps.core.exceptions import DomainError
from apps.core.services import Roles, audit, get_setting, has_role, require_role

CONFIG_ROLES = (Roles.GESTOR, Roles.FINANCEIRO)
READ_ROLES = (Roles.GESTOR, Roles.FINANCEIRO, Roles.OPERACAO)


class SenderInput(serializers.Serializer):
    name = serializers.CharField(max_length=100)
    company_document = serializers.CharField(max_length=20, required=False, allow_blank=True, default="")
    document = serializers.CharField(max_length=20, required=False, allow_blank=True, default="")
    state_register = serializers.CharField(max_length=30, required=False, allow_blank=True, default="")
    phone = serializers.CharField(max_length=20)
    email = serializers.EmailField()
    postal_code = serializers.CharField(max_length=9)
    address = serializers.CharField(max_length=200)
    number = serializers.CharField(max_length=20)
    complement = serializers.CharField(max_length=100, required=False, allow_blank=True, default="")
    district = serializers.CharField(max_length=100)
    city = serializers.CharField(max_length=100)
    state_abbr = serializers.CharField(max_length=2, min_length=2)

    def validate_postal_code(self, value):
        digits = "".join(ch for ch in value if ch.isdigit())
        if len(digits) != 8:
            raise serializers.ValidationError("CEP com 8 dígitos.")
        return digits

    def validate(self, attrs):
        cnpj = "".join(ch for ch in attrs.get("company_document", "") if ch.isdigit())
        cpf = "".join(ch for ch in attrs.get("document", "") if ch.isdigit())
        if not cnpj and not cpf:
            raise serializers.ValidationError("Informe o CNPJ da empresa (ou CPF).")
        if cnpj and len(cnpj) != 14:
            raise serializers.ValidationError("CNPJ com 14 dígitos.")
        if cpf and not cnpj and len(cpf) != 11:
            raise serializers.ValidationError("CPF com 11 dígitos.")
        if cnpj:
            cpf = ""  # com CNPJ a etiqueta sai pela empresa
        attrs["company_document"], attrs["document"] = cnpj, cpf
        attrs["state_abbr"] = attrs["state_abbr"].upper()
        return attrs


def status_payload() -> dict:
    from apps.logistics import labels
    from apps.logistics import melhorenvio as me
    from apps.logistics.models import MelhorEnvioConfig, TrackingEvent

    config = MelhorEnvioConfig.load()
    oauth = bool(config.access_token) and config.environment == settings.MELHOR_ENVIO_ENV
    connected = me.is_connected()
    balance = None
    balance_error = ""
    if connected:
        try:
            raw = me.get_client().balance()
            balance = me.money_to_cents(raw.get("balance", 0))
        except me.MelhorEnvioError as exc:
            balance_error = exc.message
    last_event = TrackingEvent.objects.order_by("-received_at").first()
    since = timezone.now() - timezone.timedelta(days=7)
    return {
        "environment": settings.MELHOR_ENVIO_ENV,
        "app_configured": me.app_configured(),
        "connected": connected,
        "connection": "oauth" if oauth else ("token" if settings.MELHOR_ENVIO_TOKEN else None),
        "account_name": config.account_name if oauth else "",
        "account_email": config.account_email if oauth else "",
        "connected_at": config.connected_at if oauth else None,
        "expires_at": config.expires_at if oauth else None,
        "last_error": config.last_error,
        "balance_cents": balance, "balance_error": balance_error,
        "callback_url": me.callback_url(), "webhook_url": me.webhook_url(),
        "sender": config.sender or {}, "sender_missing": labels.sender_problems(config.sender or {}),
        "quote_enabled": bool(get_setting("melhorenvio_quote_enabled")),
        "events_7d": TrackingEvent.objects.filter(received_at__gte=since).count(),
        "event_errors": TrackingEvent.objects.exclude(error="").count(),
        "last_event_at": last_event.received_at if last_event else None,
        "last_event": last_event.event if last_event else None,
    }


@api_view(["GET", "PATCH"])
def melhorenvio_status(request):
    require_role(request.user, *READ_ROLES)
    if request.method == "PATCH":
        from apps.logistics.models import MelhorEnvioConfig

        require_role(request.user, *CONFIG_ROLES)
        data = SenderInput(data=request.data.get("sender") or {})
        data.is_valid(raise_exception=True)
        config = MelhorEnvioConfig.load()
        config.sender = {k: (v.strip() if isinstance(v, str) else v) for k, v in data.validated_data.items()}
        config.save(update_fields=["sender", "updated_at"])
        audit(request.user, "melhorenvio_sender_changed", config)
    return Response({**status_payload(), "can_edit": has_role(request.user, *CONFIG_ROLES)})


@api_view(["POST"])
def melhorenvio_connect(request):
    """Devolve o endereço de autorização do Melhor Envio; o /admin abre e a pessoa autoriza na conta dela."""
    from apps.logistics import melhorenvio as me
    from apps.logistics.views import make_oauth_state

    require_role(request.user, *CONFIG_ROLES)
    if not me.app_configured():
        raise DomainError("Falta configurar o aplicativo do Melhor Envio no servidor (MELHOR_ENVIO_CLIENT_ID e "
                          "MELHOR_ENVIO_CLIENT_SECRET no .env).")
    return Response({"url": me.authorize_url(make_oauth_state(request.user))})


@api_view(["POST"])
def melhorenvio_disconnect(request):
    from apps.logistics.models import MelhorEnvioConfig

    require_role(request.user, *CONFIG_ROLES)
    config = MelhorEnvioConfig.load()
    config.access_token = config.refresh_token = ""
    config.expires_at = None
    config.account_name = config.account_email = ""
    config.save()
    audit(request.user, "melhorenvio_disconnected", config)
    return Response({"ok": True})


@api_view(["GET"])
def shipment_shipping_options(request, pk: int):
    from apps.logistics import labels
    from apps.logistics.models import Shipment

    require_role(request.user, Roles.GESTOR, Roles.OPERACAO)
    shipment = get_object_or_404(Shipment.objects.select_related("order", "user", "cycle__subscription"), pk=pk)
    mode, detail = labels.fiscal_mode(shipment)
    options = labels.options_for(shipment)
    return Response({"options": [o.as_dict() for o in options],
                     "chosen_service_id": labels.default_service_id(shipment, options),
                     "fiscal_mode": mode, "fiscal_detail": "" if mode != "blocked" else detail})


def label_data(shipment) -> dict:
    from apps.logistics import labels
    from apps.logistics import melhorenvio as me

    from .label_printing import last_job

    mode, detail = labels.fiscal_mode(shipment)
    active = labels.active_labels(shipment)
    return {
        "enabled": me.is_connected(),
        "provider": shipment.label_provider,
        "external_id": shipment.label_external_id,
        "external_status": shipment.label_external_status,
        "service_id": shipment.label_service_id,
        "cost_cents": shipment.label_cost_cents,
        "count": len(active),
        "cancel_pending": any(x.cancel_requested_at for x in active),
        "print_url": shipment.label_print_url,
        "commercial": shipment.label_commercial,
        "fiscal_mode": mode,
        "fiscal_detail": detail if mode == "blocked" else "",
        "pending_purchase": bool(shipment.label_external_id) and not shipment.label_registered_at,
        "can_print": shipment.label_provider == "melhorenvio" and bool(shipment.label_registered_at)
        and shipment.label_external_status not in ("canceled", "cancelled"),
        "last_print": last_job(shipment),
        "package": labels.package_summary(shipment),
    }
