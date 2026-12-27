"""Formato e envio para a Conversions API da Meta (POST /{pixel_id}/events).

Regras seguidas: em, ph e country normalizados e com SHA-256; IP, navegador, fbp e fbc em texto; event_time de no
máximo 7 dias (um evento mais velho derruba o lote inteiro); mesma dupla event_name + event_id do Pixel.
"""

from __future__ import annotations

import hashlib
import logging
import re
from dataclasses import dataclass

import requests
from django.conf import settings

from . import crypto
from .models import MetaConfig

logger = logging.getLogger(__name__)
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
# Código da Meta que é da credencial ou da permissão, não do evento.
_AUTH_CODES = {10, 102, 104, 190, 200, 294}
_TRANSIENT_CODES = {1, 2, 4, 17, 32, 341, 613, 80004}


@dataclass(repr=False)  # o token não aparece nem se o objeto for parar num log
class Credentials:
    pixel_id: str
    token: str
    test_event_code: str = ""
    test: bool = False

    @property
    def ready(self) -> bool:
        """No modo Teste, sem o código, o envio pararia nos números reais: não sai."""
        return bool(self.pixel_id and self.token and (self.test_event_code or not self.test))


def credentials(cfg: MetaConfig) -> Credentials:
    """As variáveis de ambiente valem mais que o painel. O código de teste só existe no modo Teste: em produção ele
    nem é lido, então não há como ir junto de uma conversão real."""
    test = cfg.mode == MetaConfig.Mode.TEST
    return Credentials(
        pixel_id=settings.META_PIXEL_ID or cfg.pixel_id,
        token=settings.META_CAPI_ACCESS_TOKEN or crypto.decrypt(cfg.token_cipher),
        test_event_code=(settings.META_TEST_EVENT_CODE or cfg.test_event_code) if test else "", test=test)


def live_allowed() -> bool:
    """Produção da Meta só com cobrança real: loja de teste nunca manda conversão para o Pixel de verdade."""
    return not settings.PAYMENTS_FAKE_MODE and settings.ASAAS_ENV == "production"


def sha256(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def hashed_email(email: str) -> str:
    email = (email or "").strip().lower()
    return sha256(email) if _EMAIL_RE.match(email) else ""


def hashed_phone(phone: str) -> str:
    """Só dígitos, com o código do país. Números brasileiros são guardados sem o 55."""
    digits = re.sub(r"\D", "", phone or "").lstrip("0")
    if len(digits) in (10, 11):
        digits = "55" + digits
    return sha256(digits) if 12 <= len(digits) <= 15 else ""


def user_data(*, email: str = "", phone: str = "", user_id=None, visitor: str = "", client_ip: str = "",
              user_agent: str = "", fbp: str = "", fbc: str = "") -> dict:
    """Só o necessário para a correspondência. CPF, endereço, nome e dados do cão nunca entram aqui."""
    ids = [sha256(f"user:{user_id}")] if user_id else []
    ids += [sha256(f"visitor:{visitor}")] if visitor else []
    raw = {"em": [h for h in [hashed_email(email)] if h], "ph": [h for h in [hashed_phone(phone)] if h],
           "country": [sha256("br")], "external_id": ids, "client_ip_address": client_ip,
           "client_user_agent": user_agent, "fbp": fbp, "fbc": fbc}
    return {k: v for k, v in raw.items() if v}


def payload(event, matching: dict) -> dict:
    custom = dict(event.data)
    if event.value_cents is not None:
        custom.update(value=round(event.value_cents / 100, 2), currency="BRL")
    return {
        "event_name": event.name, "event_time": int(event.occurred_at.timestamp()), "event_id": event.event_id,
        "user_data": matching, "custom_data": custom, **_source(event),
    }


def _source(event) -> dict:
    """Renovação é cobrada sozinha pelo provedor: não aconteceu numa página do site."""
    if event.purchase_type == "subscription_renewal":
        return {"action_source": "system_generated"}
    return {"action_source": "website", "event_source_url": settings.FRONTEND_URL.rstrip("/") + (event.page or "/")}


class MetaError(Exception):
    """kind: "auth" (token ou permissão), "transient" (tentar de novo) ou "invalid" (o evento não serve)."""

    def __init__(self, kind: str, message: str, trace_id: str = ""):
        super().__init__(message)
        self.kind, self.message, self.trace_id = kind, message[:300], trace_id[:60]


def send(creds: Credentials, events: list[dict]) -> str:
    """Envia o lote e devolve o fbtrace_id. O token vai no corpo, nunca no endereço, para não parar em logs."""
    body = {"data": events, "access_token": creds.token}
    if creds.test_event_code:
        body["test_event_code"] = creds.test_event_code
    url = f"https://graph.facebook.com/{settings.META_GRAPH_VERSION}/{creds.pixel_id}/events"
    try:
        res = requests.post(url, json=body, timeout=settings.META_TIMEOUT_SECONDS, allow_redirects=False)
    except requests.RequestException as exc:
        raise MetaError("transient", f"A Meta não respondeu ({exc.__class__.__name__}).") from None
    try:
        data = res.json()
    except ValueError:
        data = {}
    data = data if isinstance(data, dict) else {}
    if res.status_code == 200 and data.get("events_received") == len(events):
        return str(data.get("fbtrace_id") or "")
    error = data.get("error") if isinstance(data.get("error"), dict) else {}
    code = error.get("code")
    text = str(error.get("error_user_msg") or error.get("message") or f"Resposta {res.status_code} da Meta")
    if creds.token:
        text = text.replace(creds.token, "***")
    if code is not None:
        text = f"{text} (código {code})"
    if code in _AUTH_CODES or res.status_code in (401, 403):
        kind = "auth"
    elif error.get("is_transient") or code in _TRANSIENT_CODES or res.status_code == 429 or res.status_code != 400:
        kind = "transient"
    else:
        kind = "invalid"
    raise MetaError(kind, text, str(error.get("fbtrace_id") or ""))
