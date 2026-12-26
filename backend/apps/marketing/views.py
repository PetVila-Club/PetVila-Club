"""Endpoints públicos da loja: leitura do QR, visita com UTM e o convite para deixar o contato."""

from __future__ import annotations

import re

from django.utils import timezone
from rest_framework import permissions, serializers
from rest_framework.decorators import api_view, authentication_classes, permission_classes, throttle_classes
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle

from apps.catalog.views import OptionalJWTAuthentication

from apps.orders.views import client_ip
from apps.tracking.services import lead as track_lead

from . import services


class LeadThrottle(ScopedRateThrottle):
    scope = "auth"


def _utm(path: str, campaign) -> str:
    """Links do e-mail do lead levam a campanha junto: quem assina depois pelo e-mail continua atribuído."""
    if campaign is None:
        return path
    return f"{path}?utm_source=email&utm_medium=email&utm_campaign={campaign.utm_campaign or services.campaign_code(campaign)}"


def _offer_payload(campaign) -> dict:
    return {"campaign": campaign.utm_campaign or services.campaign_code(campaign), "name": campaign.name,
            "offer": services.lead_offer(campaign)}


@api_view(["POST"])
@authentication_classes([])
@permission_classes([permissions.AllowAny])
def scan(request, code: str):
    """O QR impresso abre /q/<código>; a loja chama este endpoint, que registra a leitura e devolve o destino."""
    campaign = services.find_campaign(code)
    if campaign is None:
        return Response({"destination": "/planos"}, status=404)
    services.record_visit(campaign, visitor=services.clean_visitor(request.data.get("visitor")), via_qr=True,
                          landing=services.safe_destination(campaign.destination), device=services.device_of(request))
    return Response({**_offer_payload(campaign), "destination": services.destination_url(campaign, "qr")})


@api_view(["POST"])
@authentication_classes([])
@permission_classes([permissions.AllowAny])
def visit(request):
    """Chegada por link com utm_campaign (sem passar pelo /q/). Uma vez por sessão do navegador."""
    campaign = services.find_campaign(request.data.get("campaign"))
    if campaign is None:
        return Response({"offer": None})
    services.record_visit(campaign, visitor=services.clean_visitor(request.data.get("visitor")), via_qr=False,
                          landing=str(request.data.get("landing") or "")[:200], device=services.device_of(request))
    return Response(_offer_payload(campaign))


class LeadSerializer(serializers.Serializer):
    campaign = serializers.CharField(max_length=80, required=False, allow_blank=True)
    visitor = serializers.CharField(max_length=40, required=False, allow_blank=True)
    name = serializers.CharField(max_length=160)
    email = serializers.EmailField(max_length=254)
    phone = serializers.CharField(max_length=30, required=False, allow_blank=True)
    email_opt_in = serializers.BooleanField(default=False)
    whatsapp_opt_in = serializers.BooleanField(default=False)
    accept_privacy = serializers.BooleanField()

    def validate_name(self, value):
        value = " ".join(value.split())
        if len(value) < 2:
            raise serializers.ValidationError("Conte como podemos te chamar.")
        return value

    def validate_phone(self, value):
        digits = re.sub(r"\D", "", value or "")
        if digits.startswith("55") and len(digits) in (12, 13):
            digits = digits[2:]
        if digits and len(digits) not in (10, 11):
            raise serializers.ValidationError("Informe o WhatsApp com DDD.")
        return digits

    def validate(self, attrs):
        if not attrs.get("accept_privacy"):
            raise serializers.ValidationError({"accept_privacy": "Precisamos do seu aceite para guardar o contato."})
        if attrs.get("whatsapp_opt_in") and not attrs.get("phone"):
            raise serializers.ValidationError({"phone": "Informe o WhatsApp para receber por lá."})
        return attrs


@api_view(["POST"])
@authentication_classes([])
@permission_classes([permissions.AllowAny])
@throttle_classes([LeadThrottle])
def create_lead(request):
    data = LeadSerializer(data=request.data)
    data.is_valid(raise_exception=True)
    v = data.validated_data
    campaign = services.find_campaign(v.get("campaign"))
    lead, created = services.save_lead(
        campaign, name=v["name"], email=v["email"], phone=v.get("phone", ""), email_opt_in=v["email_opt_in"],
        whatsapp_opt_in=v["whatsapp_opt_in"], visitor=services.clean_visitor(v.get("visitor")),
        ip=client_ip(request) or None, now=timezone.now(),
    )
    if created:
        track_lead(request, f"offer.{lead.pk}", email=lead.email, phone=lead.phone, interest="convite", page="/")
    coupon_summary = ""
    if lead.coupon_code and campaign and campaign.lead_coupon_id:
        from apps.backoffice.coupons import describe_store

        coupon_summary = describe_store(campaign.lead_coupon)
    if created:
        from apps.notifications import services as emails
        from apps.notifications.models import OutboundEmail

        emails.notify(OutboundEmail.Kind.LEAD_WELCOME, lead.user, to=lead.email,
                      dedupe_key=f"lead_welcome:{lead.pk}", first_name=lead.name.split()[0],
                      coupon_code=lead.coupon_code, coupon_summary=coupon_summary, gift=lead.gift,
                      campaign_name=campaign.name if campaign else "",
                      subscription_promo=services.promo_label(campaign) if campaign else "",
                      url=emails.site_url(_utm("/loja", campaign)), plans_url=emails.site_url(_utm("/planos", campaign)))
    return Response({"ok": True, "coupon_code": lead.coupon_code, "coupon_summary": coupon_summary,
                     "gift": lead.gift}, status=201 if created else 200)


@api_view(["GET"])
@authentication_classes([OptionalJWTAuthentication])
@permission_classes([permissions.AllowAny])
def subscription_promo(request):
    """Desconto da campanha na assinatura do box, para a página de assinar mostrar o valor certo."""
    campaign = services.promo_campaign(request, request.user)
    if campaign is None:
        return Response({"promo": None})
    return Response({"promo": {**services.promo_offer(campaign), "label": services.promo_label(campaign)}})


class SignupSerializer(LeadSerializer):
    """Formulário "Faça parte da Vila" e lista de espera (home e /club)."""

    interests = serializers.ListField(child=serializers.CharField(max_length=20), required=False, max_length=5)
    plan = serializers.CharField(max_length=20, required=False, allow_blank=True)
    waitlist = serializers.BooleanField(default=False)
    source = serializers.CharField(max_length=60, required=False, allow_blank=True)
    page = serializers.CharField(max_length=200, required=False, allow_blank=True)
    utm = serializers.DictField(child=serializers.CharField(max_length=120, allow_blank=True), required=False)
    heard_from = serializers.CharField(max_length=20, required=False, allow_blank=True)
    heard_from_detail = serializers.CharField(max_length=120, required=False, allow_blank=True)
    website = serializers.CharField(max_length=200, required=False, allow_blank=True)  # honeypot

    def validate_heard_from(self, value):
        from .crm import HEARD_FROM

        value = (value or "").strip()
        if value and value not in HEARD_FROM:
            raise serializers.ValidationError("Escolha uma das opções.")
        return value

    def validate(self, attrs):
        attrs = super().validate(attrs)
        if attrs.get("heard_from") == "condominio" and not (attrs.get("heard_from_detail") or "").strip():
            raise serializers.ValidationError({"heard_from_detail": "Qual é o condomínio?"})
        return attrs


@api_view(["POST"])
@authentication_classes([])
@permission_classes([permissions.AllowAny])
@throttle_classes([LeadThrottle])
def crm_signup(request):
    """Cadastro de interesse/novidades/lista de espera. Não cria conta, não cobra, não reserva vaga.

    A resposta é a mesma para e-mail novo ou já conhecido (não revela quem é cliente)."""
    from . import crm

    data = SignupSerializer(data=request.data)
    data.is_valid(raise_exception=True)
    v = data.validated_data
    if (v.get("website") or "").strip():
        return Response({"ok": True, "waitlist": bool(v.get("waitlist"))}, status=201)  # robô: descarta
    campaign = services.find_campaign((v.get("utm") or {}).get("utm_campaign") or v.get("campaign"))
    result = crm.signup(
        email=v["email"], name=v["name"], phone=v.get("phone", ""), interests=v.get("interests") or [],
        plan=v.get("plan", ""), waitlist=v["waitlist"], email_opt_in=v["email_opt_in"],
        whatsapp_opt_in=v["whatsapp_opt_in"], source=(v.get("source") or "site").strip(), page=v.get("page", ""),
        campaign=campaign, utm=v.get("utm") or {},
        heard_from=v.get("heard_from", ""), heard_from_detail=v.get("heard_from_detail", ""),
    )
    kind = "waitlist" if v["waitlist"] else "contact"
    if v["waitlist"] or result["created"]:
        track_lead(request, f"{kind}.{result['contact'].pk}", email=v["email"], phone=v.get("phone", ""),
                   interest="lista de espera" if v["waitlist"] else "novidades", page=v.get("page", ""),
                   plan=v.get("plan", ""))
    return Response({"ok": True, "waitlist": result["waitlist"]}, status=201)
