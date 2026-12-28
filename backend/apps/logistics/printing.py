"""Etiqueta na impressora térmica da expedição pelo QZ Tray.

Fluxo (Felipe, 13/12/2026): a NF-e é autorizada → (opcional) a etiqueta do Melhor Envio é comprada sozinha →
a etiqueta entra na fila de impressão → o /admin aberto no computador da expedição (com o QZ Tray instalado)
busca a fila, baixa o arquivo 10x15 e manda direto para a impressora. Se o computador estiver desligado, a
etiqueta espera na fila e sai quando o /admin abrir de novo; dá para reimprimir a qualquer momento.
Desde 22/12/2026 a DANFE simplificada da NF-e (PDF da Focus NFe) entra na mesma fila, logo depois da etiqueta.

O QZ Tray só imprime sem perguntar quando cada pedido vem assinado por um certificado em que ele confia
(override.crt no computador da expedição). Este módulo guarda esse certificado e assina os pedidos; a chave
privada nunca sai do servidor.
"""

from __future__ import annotations

import base64
import hashlib
import logging
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.core.exceptions import DomainError
from apps.core.models import OperationalAlert
from apps.core.services import audit, raise_alert
from apps.fiscal.services import danfe_label, danfe_label_document

from . import melhorenvio as me
from .models import LabelPrintJob, LabelPrintSettings, Shipment, ShipmentLabel

logger = logging.getLogger(__name__)

OPEN = (LabelPrintJob.Status.PENDING, LabelPrintJob.Status.PRINTING)
# Etiqueta "imprimindo" há mais que isso volta para a fila (o navegador fechou no meio).
STALE_PRINTING = timedelta(minutes=3)


# ---------------------------------------------------------------- certificado e assinatura


def _keys() -> tuple[str, str, str]:
    """(certificado, chave privada, origem). Variáveis do servidor têm prioridade sobre o par gerado no /admin."""
    if settings.QZ_TRAY_CERTIFICATE.strip() and settings.QZ_TRAY_PRIVATE_KEY.strip():
        return settings.QZ_TRAY_CERTIFICATE.strip() + "\n", settings.QZ_TRAY_PRIVATE_KEY.strip() + "\n", "server"
    cfg = LabelPrintSettings.load()
    if cfg.certificate_pem and cfg.private_key_pem:
        return cfg.certificate_pem, cfg.private_key_pem, "admin"
    return "", "", ""


def certificate() -> str:
    return _keys()[0]


def certificate_info() -> dict:
    cert, _, source = _keys()
    if not cert:
        return {"ready": False, "source": "", "fingerprint": "", "expires_at": None, "created_at": None}
    from cryptography import x509

    try:
        parsed = x509.load_pem_x509_certificate(cert.encode())
    except ValueError:
        return {"ready": False, "source": source, "fingerprint": "", "expires_at": None, "created_at": None,
                "error": "Certificado inválido. Gere outro."}
    digest = hashlib.sha256(parsed.public_bytes(encoding=_pem_encoding())).hexdigest().upper()
    cfg = LabelPrintSettings.load()
    return {"ready": True, "source": source, "fingerprint": ":".join(digest[i:i + 2] for i in range(0, 16, 2)),
            "expires_at": parsed.not_valid_after_utc,
            "created_at": cfg.certificate_created_at if source == "admin" else None}


def _pem_encoding():
    from cryptography.hazmat.primitives.serialization import Encoding

    return Encoding.PEM


def generate_certificate(*, actor) -> LabelPrintSettings:
    """Cria o par de chaves (RSA 2048) e um certificado autoassinado da PetVila válido por 20 anos."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID

    if settings.QZ_TRAY_CERTIFICATE.strip() and settings.QZ_TRAY_PRIVATE_KEY.strip():
        raise DomainError("O certificado está configurado no servidor (variáveis QZ_TRAY_*). Troque por lá.")
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([
        x509.NameAttribute(NameOID.COUNTRY_NAME, "BR"),
        x509.NameAttribute(NameOID.STATE_OR_PROVINCE_NAME, "SP"),
        x509.NameAttribute(NameOID.ORGANIZATION_NAME, "PetVila Club"),
        x509.NameAttribute(NameOID.ORGANIZATIONAL_UNIT_NAME, "Expedição"),
        x509.NameAttribute(NameOID.COMMON_NAME, "PetVila Club · impressão de etiquetas"),
    ])
    now = timezone.now()
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(days=1)).not_valid_after(now + timedelta(days=365 * 20))
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
            .sign(key, hashes.SHA256()))
    cfg = LabelPrintSettings.load()
    cfg.certificate_pem = cert.public_bytes(serialization.Encoding.PEM).decode()
    cfg.private_key_pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                            serialization.NoEncryption()).decode()
    cfg.certificate_created_at = now
    cfg.save()
    audit(actor, "qz_certificate_generated", cfg)
    return cfg


def sign(message: str) -> str:
    """Assinatura (RSA, SHA-512, base64) que o QZ Tray confere com o override.crt antes de imprimir."""
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding

    _, key_pem, _ = _keys()
    if not key_pem:
        raise DomainError("Gere o certificado da PetVila na aba Impressora antes de imprimir.")
    key = serialization.load_pem_private_key(key_pem.encode(), password=None)
    signature = key.sign(message.encode(), padding.PKCS1v15(), hashes.SHA512())
    return base64.b64encode(signature).decode()


# ---------------------------------------------------------------- fila


def enqueue(shipment: Shipment, *, source: str, actor=None, kind: str = LabelPrintJob.Kind.LABEL,
            label: ShipmentLabel | None = None) -> LabelPrintJob:
    """Põe a etiqueta (ou a DANFE simplificada) na fila; com vários volumes, uma etiqueta por volume, ou só `label`.
    Se já houver uma esperando, devolve a mesma (nunca imprime duas vezes por engano)."""
    targets: list[ShipmentLabel | None] = [None]
    if kind == LabelPrintJob.Kind.DANFE:
        if danfe_label_document(shipment) is None:
            raise DomainError("Esta expedição não tem NF-e autorizada pela Focus NFe para imprimir a DANFE simplificada.")
    elif label is not None and label.canceled_at:
        raise DomainError("Esta etiqueta foi cancelada.")
    elif not (shipment.label_provider == "melhorenvio" and shipment.label_registered_at):
        raise DomainError("Esta expedição não tem etiqueta comprada pelo Melhor Envio para imprimir.")
    else:
        targets = [label] if label is not None else list(
            shipment.labels.filter(canceled_at__isnull=True).order_by("volume_position"))
        if not targets:
            raise DomainError("A etiqueta desta expedição foi cancelada.")
    jobs, created = [], []
    with transaction.atomic():
        Shipment.objects.select_for_update().filter(pk=shipment.pk).first()
        for target in targets:
            job = LabelPrintJob.objects.filter(shipment=shipment, kind=kind, label=target, status__in=OPEN).first()
            if job is None:
                job = LabelPrintJob.objects.create(
                    shipment=shipment, kind=kind, source=source, label=target,
                    requested_by=actor if actor is not None and getattr(actor, "is_authenticated", False) else None)
                created.append(job)
            jobs.append(job)
    for job in created:
        audit(actor, "label_print_queued", shipment, changes={"job": job.pk, "source": source, "kind": kind})
    return jobs[0]


def queue() -> list[LabelPrintJob]:
    """O que o computador da expedição deve imprimir agora (mais antigas primeiro)."""
    stale = timezone.now() - STALE_PRINTING
    LabelPrintJob.objects.filter(status=LabelPrintJob.Status.PRINTING, claimed_at__lt=stale).update(
        status=LabelPrintJob.Status.PENDING, claimed_at=None)
    return list(LabelPrintJob.objects.filter(status=LabelPrintJob.Status.PENDING)
                .select_related("shipment", "label").order_by("created_at", "pk")[:20])


def claim(job: LabelPrintJob, *, actor, printer: str = "") -> bool:
    """Marca como "imprimindo". False se outra aba/computador já pegou (evita etiqueta dobrada)."""
    taken = LabelPrintJob.objects.filter(pk=job.pk, status=LabelPrintJob.Status.PENDING).update(
        status=LabelPrintJob.Status.PRINTING, claimed_at=timezone.now(), attempts=job.attempts + 1,
        printer=(printer or "")[:200], printed_by=actor, updated_at=timezone.now())
    return bool(taken)


def finish(job: LabelPrintJob, *, actor, ok: bool, error: str = "") -> LabelPrintJob:
    job.refresh_from_db()
    if job.status != LabelPrintJob.Status.PRINTING:
        raise DomainError("Esta etiqueta não está sendo impressa agora.")
    if ok:
        job.status, job.printed_at, job.error = LabelPrintJob.Status.PRINTED, timezone.now(), ""
        job.save(update_fields=["status", "printed_at", "error", "updated_at"])
        audit(actor, "label_printed", job.shipment, changes={"job": job.pk, "printer": job.printer})
        return job
    what = "DANFE simplificada" if job.kind == LabelPrintJob.Kind.DANFE else "Etiqueta"
    job.error = (error or "Falha sem detalhe")[:500]
    job.status = LabelPrintJob.Status.FAILED
    job.save(update_fields=["status", "error", "updated_at"])
    raise_alert(OperationalAlert.Kind.LOGISTICS, f"{what} de {job.shipment.number} não imprimiu",
                detail=f"{job.error} Confira a impressora e use Reimprimir na aba Expedição › Impressora.",
                obj=job.shipment, dedupe_key=f"label-print:{job.pk}:{job.attempts}")
    return job


def reprint(job: LabelPrintJob, *, actor) -> LabelPrintJob:
    return enqueue(job.shipment, source=LabelPrintJob.Source.MANUAL, actor=actor, kind=job.kind, label=job.label)


def cancel(job: LabelPrintJob, *, actor) -> LabelPrintJob:
    if job.status not in OPEN and job.status != LabelPrintJob.Status.FAILED:
        raise DomainError("Só dá para tirar da fila uma etiqueta que ainda não saiu.")
    job.status = LabelPrintJob.Status.CANCELED
    job.save(update_fields=["status", "updated_at"])
    audit(actor, "label_print_canceled", job.shipment, changes={"job": job.pk})
    return job


def label_file(job: LabelPrintJob) -> tuple[str, bytes]:
    """(formato, arquivo) da etiqueta no formato escolhido (PDF ou ZPL). A DANFE simplificada é sempre PDF."""
    if job.kind == LabelPrintJob.Kind.DANFE:
        doc = danfe_label_document(job.shipment)
        if doc is None:
            raise DomainError("A NF-e desta expedição não está mais autorizada.")
        return "pdf", danfe_label(doc)
    fmt = LabelPrintSettings.load().file_format
    label = job.label or job.shipment.labels.filter(canceled_at__isnull=True).order_by("volume_position").first()
    if label is None or label.canceled_at:
        raise DomainError("A etiqueta desta expedição foi cancelada.")
    try:
        content = me.get_client().label_file(fmt, label.external_id)
    except me.MelhorEnvioError as exc:
        raise DomainError(f"Melhor Envio não entregou o arquivo da etiqueta: {exc.message}", status_code=502) from exc
    if fmt == "pdf" and not content.lstrip().startswith(b"%PDF"):
        raise DomainError("O Melhor Envio não devolveu um PDF para esta etiqueta. Tente de novo em instantes.",
                          status_code=502)
    if fmt == "zpl" and b"^XA" not in content[:4000]:
        raise DomainError("O Melhor Envio não devolveu ZPL para esta etiqueta. Use o formato PDF.", status_code=502)
    return fmt, content


# ---------------------------------------------------------------- automático


def after_label_registered(shipment_id: int) -> None:
    """Etiqueta comprada: entra na fila se a impressão automática estiver ligada, com a DANFE simplificada em seguida."""
    cfg = LabelPrintSettings.load()
    if not cfg.auto_print:
        return
    shipment = Shipment.objects.filter(pk=shipment_id).first()
    if shipment is None:
        return
    try:
        enqueue(shipment, source=LabelPrintJob.Source.AUTO)
    except DomainError:
        logger.info("Etiqueta de %s não entrou na fila de impressão", shipment.number)
        return
    if not cfg.auto_print_danfe:
        return
    doc = danfe_label_document(shipment)
    if doc is not None and not doc.is_test:  # nota de teste não acompanha pacote
        enqueue(shipment, source=LabelPrintJob.Source.AUTO, kind=LabelPrintJob.Kind.DANFE)


def after_invoice_authorized(shipment_id: int) -> None:
    """NF-e autorizada: compra a etiqueta sozinha (se ligado) com o serviço que o cliente escolheu."""
    from . import labels

    if not LabelPrintSettings.load().auto_buy_on_invoice or not me.is_connected():
        return
    shipment = Shipment.objects.filter(pk=shipment_id).first()
    if shipment is None or shipment.status != Shipment.Status.CHECKED:
        return
    if shipment.label_registered_at or labels.fiscal_mode(shipment)[0] != "invoice":
        return  # já tem etiqueta, ou a nota não vale para etiqueta (ex.: homologação)
    if labels.needs_conference(shipment) and not shipment.packing_confirmed_at:
        return  # espera a Conferência de expedição, que chama esta função ao confirmar
    if shipment.labels.filter(canceled_at__isnull=False).exists():
        return  # reemissão depois de cancelar é sempre pelo operador
    try:
        labels.buy_label(shipment, actor=None, system=True)
    except DomainError as exc:
        raise_alert(OperationalAlert.Kind.LOGISTICS, f"Etiqueta de {shipment.number} não foi comprada sozinha",
                    detail=f"{exc.message} Compre pela Expedição depois de resolver.", obj=shipment,
                    dedupe_key=f"label-auto-buy:{shipment.pk}:{timezone.now():%Y%m%d%H}")
    except Exception:  # nunca derruba o aviso da nota
        logger.exception("Falha inesperada na compra automática da etiqueta")
