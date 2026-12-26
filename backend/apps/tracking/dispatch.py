"""Fila de envio para a Conversions API. Roda no serviço de rotinas, fora de qualquer pedido do cliente."""

from __future__ import annotations

import logging
import uuid
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.core.models import OperationalAlert
from apps.core.services import raise_alert

from . import meta, services
from .models import Delivery, Event, MetaConfig

logger = logging.getLogger(__name__)

BATCH = 50
LEASE = timedelta(minutes=5)
BACKOFF_MINUTES = (1, 5, 15, 60, 180, 360)
# A Meta recusa o lote inteiro se um evento tiver mais de 7 dias, e só junta Pixel e servidor dentro de 48 h.
EXPIRES_AFTER = timedelta(days=6, hours=12)
DEDUP_WINDOW = timedelta(hours=47)
Status = Delivery.Status
OPEN = (Status.PENDING, Status.SENDING)


def _too_old(now) -> Q:
    return Q(event__occurred_at__lt=now - EXPIRES_AFTER) | Q(event__browser_at__lt=now - DEDUP_WINDOW)


def expire(now=None) -> int:
    """O que passou do prazo não vai mais. Vale também com a integração desligada, para apagar os dados guardados.

    Roda a cada meio minuto: olha só o que está na fila, pelo índice parcial."""
    late = Delivery.objects.filter(_too_old(now or timezone.now()), status__in=OPEN)
    return late.update(status=Status.FAILED, user_data={}, next_attempt_at=None, lease_until=None,
                       message="Passou do prazo aceito pela Meta sem conseguir enviar.")


def forget_failed() -> None:
    """Falha que não dá mais para reenviar perde os dados de correspondência. Na rotina de hora em hora."""
    Delivery.objects.filter(_too_old(timezone.now()), status=Status.FAILED).exclude(user_data={}).update(user_data={})


@transaction.atomic
def _claim(test: bool, now) -> list[Delivery]:
    due = Q(status=Status.PENDING, next_attempt_at__lte=now) | Q(status=Status.SENDING, lease_until__lt=now)
    rows = list(Delivery.objects.select_for_update(skip_locked=True, of=("self",)).filter(due, test=test)
                .exclude(_too_old(now)).select_related("event__order", "event__payment", "event__subscription")
                .order_by("next_attempt_at", "pk")[:BATCH])
    for row in rows:
        row.status, row.lease_until = Status.SENDING, now + LEASE
        row.last_attempt_at, row.attempts = now, row.attempts + 1
    Delivery.objects.bulk_update(rows, ["status", "lease_until", "last_attempt_at", "attempts"])
    return rows


def _finish(rows, **fields) -> None:
    # Só mexe no que ainda é deste envio: se o cliente retirou o aceite no meio, o cancelamento dele fica.
    Delivery.objects.filter(pk__in=[r.pk for r in rows], status=Status.SENDING).update(lease_until=None, **fields)


def _retry(rows, message: str, now) -> None:
    for row in rows:
        wait = BACKOFF_MINUTES[min(row.attempts, len(BACKOFF_MINUTES)) - 1]
        _finish([row], status=Status.PENDING, message=message, next_attempt_at=now + timedelta(minutes=wait))


def _alert(kind: str, title: str, detail: str) -> None:
    raise_alert(OperationalAlert.Kind.INTEGRATION, title, detail=detail,
                dedupe_key=f"meta-{kind}:{timezone.localdate():%Y-%m-%d}")


def _send(rows: list[Delivery], creds: meta.Credentials, now) -> dict:
    # O aceite pode ter sido retirado depois de este lote ser separado: confere de novo na hora de sair.
    alive = set(Delivery.objects.filter(pk__in=[r.pk for r in rows], status=Status.SENDING, event__consent=True)
                .values_list("pk", flat=True))
    rows = [r for r in rows if r.pk in alive]
    if not rows:
        return {"sent": 0, "failed": 0, "retry": 0}
    try:
        trace = meta.send(creds, [meta.payload(r.event, r.user_data) for r in rows])
    except meta.MetaError as exc:
        if exc.kind == "invalid" and len(rows) > 1:
            total = {"sent": 0, "failed": 0, "retry": 0}  # um evento ruim não derruba os outros
            for row in rows:
                for key, n in _send([row], creds, now).items():
                    total[key] += n
            return total
        if exc.kind == "invalid":
            _finish(rows, status=Status.FAILED, message=exc.message, trace_id=exc.trace_id, next_attempt_at=None)
            _alert("invalid", "A Meta recusou um evento de conversão",
                   f"{exc.message} Veja em Marketing › Campanhas › Meta Ads.")
            return {"sent": 0, "failed": 1, "retry": 0}
        _retry(rows, exc.message, now)
        if exc.kind == "auth":
            MetaConfig.objects.filter(pk=1).update(check_ok=False, checked_at=now, check_message=exc.message)
            _alert("auth", "A Meta recusou o token da Conversions API",
                   f"{exc.message} Os eventos esperam na fila. Gere outro token e salve em Marketing › Campanhas › "
                   "Meta Ads.")
        return {"sent": 0, "failed": 0, "retry": len(rows)}
    Event.objects.bulk_update([r.event for r in rows], ["value_cents"])  # o histórico mostra o que a Meta recebeu
    _finish(rows, status=Status.SENT, sent_at=timezone.now(), message="Recebido pela Meta", trace_id=trace,
            dataset=creds.pixel_id, user_data={}, next_attempt_at=None)
    return {"sent": len(rows), "failed": 0, "retry": 0}


def run_once() -> dict:
    """Uma rodada: vence o que é velho e envia no máximo um lote."""
    now = timezone.now()
    out = {"sent": 0, "failed": 0, "retry": 0, "expired": expire(now)}
    if out["expired"]:
        _alert("expired", "Eventos de conversão passaram do prazo da Meta",
               f"{out['expired']} evento(s) não foram enviados a tempo. As vendas não foram afetadas; só a medição.")
    cfg = MetaConfig.load()
    creds = meta.credentials(cfg)
    if not (cfg.capi_enabled and services.enabled() and creds.ready and services.channel(cfg, tester=creds.test)):
        return out
    rows = _claim(creds.test, now)
    undone = [r for r in rows if not services.still_counts(r.event)]
    if undone:
        _finish(undone, status=Status.SKIPPED, user_data={}, next_attempt_at=None,
                message="Cancelado ou estornado antes do envio.")
    rows = [r for r in rows if r not in undone]
    if rows:
        out.update(_send(rows, creds, now))
    return out


def drop_tests() -> None:
    """Ao passar para Produção, o que sobrou da validação nunca é enviado."""
    services._cancel(Delivery.objects.filter(test=True), "Evento de teste descartado ao ligar o modo Produção.")


def can_reprocess(row: Delivery, now=None) -> bool:
    """Reenvio só do que falhou, ainda está no prazo e tem os dados. O que a Meta recebeu nunca é reenviado."""
    now = now or timezone.now()
    event = row.event
    return bool(row.status in (Status.FAILED, Status.PENDING) and row.user_data and event.consent
                and event.occurred_at > now - EXPIRES_AFTER
                and (event.browser_at is None or event.browser_at > now - DEDUP_WINDOW))


@transaction.atomic
def reprocess(ids: list[int]) -> int:
    now = timezone.now()
    rows = Delivery.objects.select_for_update(of=("self",)).select_related("event").filter(pk__in=ids)
    chosen = [r.pk for r in rows if can_reprocess(r, now)]
    return Delivery.objects.filter(pk__in=chosen).update(status=Status.PENDING, next_attempt_at=now, attempts=0,
                                                         message="Reenvio pedido no painel.")


def test_connection(cfg: MetaConfig, request) -> tuple[bool, str]:
    """Manda um evento próprio (PetVilaTeste), que não é compra nem conta em campanha nenhuma."""
    creds = meta.credentials(cfg)
    if not creds.ready:
        return False, ("Informe o ID do Pixel, o token e o código de eventos de teste antes de testar." if creds.test
                       else "Informe o ID do Pixel e o token antes de testar.")
    context = services.client_context(request)
    event = {"event_name": "PetVilaTeste", "event_time": int(timezone.now().timestamp()),
             "event_id": f"pv.test.{uuid.uuid4().hex}", "action_source": "website",
             "event_source_url": settings.FRONTEND_URL,
             "user_data": meta.user_data(visitor="petvila-teste", client_ip=context["client_ip"],
                                         user_agent=context["user_agent"])}
    try:
        meta.send(creds, [event])
    except meta.MetaError as exc:
        return False, exc.message
    return True, "A Meta recebeu o evento de teste."
