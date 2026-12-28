"""Impressora de etiquetas no /admin (Expedição › Impressora): fila, certificado do QZ Tray e assinatura."""

from __future__ import annotations

import base64

from django.conf import settings
from django.shortcuts import get_object_or_404
from rest_framework import serializers
from rest_framework.decorators import api_view
from rest_framework.response import Response

from apps.core.exceptions import DomainError
from apps.core.services import Roles, audit, has_role, require_role

PRINT_ROLES = (Roles.GESTOR, Roles.OPERACAO)
CONFIG_ROLES = (Roles.GESTOR,)


def job_row(job) -> dict:
    s = job.shipment
    return {"id": job.pk, "shipment_id": s.pk, "shipment_number": s.number, "kind": job.kind,
            "kind_label": job.get_kind_display(), "status": job.status,
            "status_label": job.get_status_display(), "source": job.source, "source_label": job.get_source_display(),
            "attempts": job.attempts, "printer": job.printer, "error": job.error, "created_at": job.created_at,
            "printed_at": job.printed_at, "carrier": " ".join(x for x in (s.carrier, s.service) if x),
            "tracking_code": job.label.tracking_code if job.label_id else s.tracking_code,
            "volume": job.label.volume_position if job.label_id else None,
            "recipient": (s.shipping_address or {}).get("recipient") or s.user.full_name or s.user.email}


def last_job(shipment, kind: str = "label") -> dict | None:
    job = shipment.print_jobs.filter(kind=kind).order_by("-created_at").first()
    return {"id": job.pk, "status": job.status, "status_label": job.get_status_display(), "error": job.error,
            "printed_at": job.printed_at, "created_at": job.created_at} if job else None


class SettingsInput(serializers.Serializer):
    auto_buy_on_invoice = serializers.BooleanField(required=False)
    auto_print = serializers.BooleanField(required=False)
    auto_print_danfe = serializers.BooleanField(required=False)
    file_format = serializers.ChoiceField(choices=["pdf", "zpl"], required=False)


@api_view(["GET", "PATCH"])
def overview(request):
    from apps.logistics import melhorenvio as me
    from apps.logistics import printing
    from apps.logistics.models import LabelPrintJob, LabelPrintSettings

    require_role(request.user, *PRINT_ROLES)
    cfg = LabelPrintSettings.load()
    if request.method == "PATCH":
        require_role(request.user, *CONFIG_ROLES)
        data = SettingsInput(data=request.data)
        data.is_valid(raise_exception=True)
        for key, value in data.validated_data.items():
            setattr(cfg, key, value)
        cfg.save()
        audit(request.user, "label_print_settings_changed", cfg, changes=dict(data.validated_data))
    jobs = LabelPrintJob.objects.select_related("shipment__user").order_by("-created_at")[:40]
    return Response({
        "settings": {"auto_buy_on_invoice": cfg.auto_buy_on_invoice, "auto_print": cfg.auto_print,
                     "auto_print_danfe": cfg.auto_print_danfe, "file_format": cfg.file_format},
        "formats": [{"value": v, "label": label} for v, label in LabelPrintSettings.FileFormat.choices],
        "certificate": printing.certificate_info(),
        "melhorenvio_connected": me.is_connected(),
        "melhorenvio_env": settings.MELHOR_ENVIO_ENV,
        "pending": LabelPrintJob.objects.filter(status__in=printing.OPEN).count(),
        "jobs": [job_row(j) for j in jobs],
        "can_edit": has_role(request.user, *CONFIG_ROLES),
    })


@api_view(["GET", "POST"])
def certificate(request):
    """GET: o certificado público para o QZ Tray e para baixar como override.crt. POST: gera um novo."""
    from apps.logistics import printing

    require_role(request.user, *PRINT_ROLES)
    if request.method == "POST":
        require_role(request.user, *CONFIG_ROLES)
        if printing.certificate() and not request.data.get("replace"):
            raise DomainError("Já existe um certificado. Gerar outro exige trocar o override.crt no computador "
                              "da expedição.")
        printing.generate_certificate(actor=request.user)
        return Response(printing.certificate_info())
    cert = printing.certificate()
    if not cert:
        raise DomainError("Ainda não há certificado. Gere na aba Expedição › Impressora.", status_code=404)
    return Response({"certificate": cert})


@api_view(["POST"])
def sign(request):
    from apps.logistics import printing

    require_role(request.user, *PRINT_ROLES)
    message = request.data.get("request")
    if not isinstance(message, str) or not message or len(message) > 100_000:
        raise DomainError("Pedido de assinatura inválido.")
    return Response({"signature": printing.sign(message)})


@api_view(["GET"])
def queue(request):
    from apps.logistics import printing

    require_role(request.user, *PRINT_ROLES)
    return Response({"jobs": [job_row(j) for j in printing.queue()]})


@api_view(["POST"])
def job_action(request, pk: int, verb: str):
    from apps.logistics import printing
    from apps.logistics.models import LabelPrintJob

    require_role(request.user, *PRINT_ROLES)
    job = get_object_or_404(LabelPrintJob.objects.select_related("shipment__user"), pk=pk)
    if verb == "claim":
        if not printing.claim(job, actor=request.user, printer=str(request.data.get("printer") or "")):
            return Response({"claimed": False})
        job.refresh_from_db()
        try:
            fmt, content = printing.label_file(job)
        except DomainError as exc:
            printing.finish(job, actor=request.user, ok=False, error=exc.message)
            raise
        data = base64.b64encode(content).decode() if fmt == "pdf" else content.decode("utf-8", "ignore")
        return Response({"claimed": True, "job": job_row(job), "format": fmt, "data": data})
    if verb in ("done", "failed"):
        job = printing.finish(job, actor=request.user, ok=verb == "done", error=str(request.data.get("error") or ""))
    elif verb == "reprint":
        job = printing.reprint(job, actor=request.user)
    elif verb == "cancel":
        job = printing.cancel(job, actor=request.user)
    else:
        raise DomainError("Ação desconhecida.")
    return Response(job_row(job))
