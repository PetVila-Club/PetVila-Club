"""NF-e no /admin: regras fiscais e conexão com a Focus NFe (Configurações › Fiscal) e emitir/atualizar/cancelar na Expedição."""

from __future__ import annotations

from django.conf import settings
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers
from rest_framework.decorators import api_view
from rest_framework.response import Response

from apps.core.exceptions import DomainError
from apps.core.services import Roles, audit, has_role, require_role

CONFIG_ROLES = (Roles.GESTOR, Roles.FINANCEIRO)
READ_ROLES = (Roles.GESTOR, Roles.FINANCEIRO, Roles.OPERACAO)

SETTINGS_FIELDS = ("cnpj", "state", "nature_of_operation", "tax_regime", "cfop_internal", "cfop_interstate", "icms_cst",
                   "pis_cst", "cofins_cst", "default_origin", "commercial_unit", "freight_mode", "additional_info",
                   "auto_issue", "reviewed_with_accountant")


class SettingsInput(serializers.Serializer):
    cnpj = serializers.CharField(max_length=20, allow_blank=True)
    state = serializers.CharField(max_length=2, min_length=2)
    nature_of_operation = serializers.CharField(max_length=60)
    tax_regime = serializers.ChoiceField(choices=[1, 2, 3])
    cfop_internal = serializers.RegexField(r"^\d{4}$", error_messages={"invalid": "CFOP com 4 dígitos."})
    cfop_interstate = serializers.RegexField(r"^\d{4}$", error_messages={"invalid": "CFOP com 4 dígitos."})
    icms_cst = serializers.RegexField(r"^\d{2,3}$", error_messages={"invalid": "CSOSN/CST com 2 ou 3 dígitos."})
    pis_cst = serializers.RegexField(r"^\d{2}$", error_messages={"invalid": "CST com 2 dígitos."})
    cofins_cst = serializers.RegexField(r"^\d{2}$", error_messages={"invalid": "CST com 2 dígitos."})
    default_origin = serializers.IntegerField(min_value=0, max_value=8)
    commercial_unit = serializers.CharField(max_length=6)
    freight_mode = serializers.ChoiceField(choices=[0, 1, 2, 9])
    additional_info = serializers.CharField(allow_blank=True, max_length=2000)
    auto_issue = serializers.BooleanField()
    reviewed_with_accountant = serializers.BooleanField()

    def validate_cnpj(self, value):
        digits = "".join(ch for ch in value if ch.isdigit())
        if digits and len(digits) != 14:
            raise serializers.ValidationError("CNPJ com 14 dígitos.")
        return digits

    def validate_state(self, value):
        return value.upper()


def status_payload() -> dict:
    from apps.fiscal import focusnfe
    from apps.fiscal.models import FiscalDocument, FiscalEvent, FiscalSettings

    cfg = FiscalSettings.load()
    since = timezone.now() - timezone.timedelta(days=30)
    docs = FiscalDocument.objects.filter(procedure=FiscalDocument.Procedure.PROVIDER, updated_at__gte=since)
    last_event = FiscalEvent.objects.order_by("-received_at").first()
    return {
        "provider": "Focus NFe",
        "configured": focusnfe.configured(),
        "environment": focusnfe.environment(),
        "webhook_url": focusnfe.webhook_url(),
        "webhook_secret_set": bool(settings.FOCUS_NFE_WEBHOOK_TOKEN),
        "settings": {k: getattr(cfg, k) for k in SETTINGS_FIELDS},
        "updated_at": cfg.updated_at,
        "counts_30d": {
            "authorized": docs.filter(status=FiscalDocument.Status.AUTHORIZED).count(),
            "rejected": docs.filter(status=FiscalDocument.Status.REJECTED).count(),
            "processing": docs.filter(status=FiscalDocument.Status.PROCESSING).count(),
        },
        "last_event_at": last_event.received_at if last_event else None,
    }


@api_view(["GET", "PATCH"])
def fiscal_settings(request):
    from apps.fiscal.models import FiscalSettings

    require_role(request.user, *READ_ROLES)
    if request.method == "PATCH":
        require_role(request.user, *CONFIG_ROLES)
        data = SettingsInput(data=request.data.get("settings") or {})
        data.is_valid(raise_exception=True)
        cfg = FiscalSettings.load()
        for key, value in data.validated_data.items():
            setattr(cfg, key, value.strip() if isinstance(value, str) else value)
        cfg.updated_by = request.user
        cfg.save()
        audit(request.user, "fiscal_settings_changed", cfg, changes={k: getattr(cfg, k) for k in SETTINGS_FIELDS})
    return Response({**status_payload(), "can_edit": has_role(request.user, *CONFIG_ROLES)})


@api_view(["POST"])
def fiscal_register_webhook(request):
    """Cadastra na Focus NFe o aviso de mudança de situação das notas, com o segredo do servidor."""
    from apps.fiscal import focusnfe
    from apps.fiscal.models import FiscalSettings

    require_role(request.user, *CONFIG_ROLES)
    cfg = FiscalSettings.load()
    if not focusnfe.configured():
        raise DomainError("Coloque o FOCUS_NFE_TOKEN no .env do servidor antes.")
    if not settings.FOCUS_NFE_WEBHOOK_TOKEN:
        raise DomainError("Coloque o FOCUS_NFE_WEBHOOK_TOKEN no .env do servidor antes.")
    if len(cfg.cnpj) != 14:
        raise DomainError("Salve o CNPJ do emitente nas regras da NF-e antes.")
    url = focusnfe.webhook_url()
    client = focusnfe.get_client()
    try:
        existing = [h for h in client.hooks() if isinstance(h, dict) and h.get("url") == url and h.get("event") == "nfe"]
        if not existing:
            client.create_hook(cfg.cnpj, url, settings.FOCUS_NFE_WEBHOOK_TOKEN)
    except focusnfe.FocusNFeError as exc:
        raise DomainError(f"Focus NFe: {exc.message}", status_code=502) from exc
    audit(request.user, "focusnfe_webhook_registered", cfg, changes={"url": url})
    return Response({"ok": True, "already": bool(existing)})


@api_view(["GET"])
def fiscal_danfe_label(request, pk: int):
    """PDF da DANFE Simplificada (modelo etiqueta), buscado na Focus NFe com o token do servidor."""
    from apps.fiscal import services
    from apps.fiscal.models import FiscalDocument

    require_role(request.user, *READ_ROLES)
    doc = get_object_or_404(FiscalDocument, pk=pk)
    response = HttpResponse(services.danfe_label(doc), content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="danfe-simplificada-{doc.number or doc.pk}.pdf"'
    return response


@api_view(["POST"])
def fiscal_action(request, pk: int, verb: str):
    from apps.fiscal import services
    from apps.fiscal.models import FiscalDocument

    doc = get_object_or_404(FiscalDocument.objects.select_related("shipment__user"), pk=pk)
    if verb == "issue":
        services.issue(doc, actor=request.user)
    elif verb == "sync":
        require_role(request.user, *READ_ROLES)
        services.sync(doc)
    elif verb == "print_danfe":
        from apps.logistics import printing
        from apps.logistics.models import LabelPrintJob

        require_role(request.user, Roles.GESTOR, Roles.OPERACAO)
        printing.enqueue(doc.shipment, source=LabelPrintJob.Source.MANUAL, actor=request.user,
                         kind=LabelPrintJob.Kind.DANFE)
    elif verb == "payment_form":
        services.set_payment_form(doc, actor=request.user, form=request.data.get("form"), note=request.data.get("note"))
    elif verb == "cancel":
        services.cancel(doc, actor=request.user, reason=request.data.get("reason") or "")
    else:
        raise DomainError("Ação desconhecida.")
    from .fulfillment import fiscal_row

    doc.refresh_from_db()
    return Response(fiscal_row(doc))
