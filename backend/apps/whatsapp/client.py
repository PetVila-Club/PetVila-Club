"""Único ponto que chama a API do WhatsApp (Meta Cloud API)."""

from __future__ import annotations

import requests
from django.conf import settings

GRAPH = "https://graph.facebook.com"


class WhatsAppError(Exception):
    pass


def missing_config(*, template: bool = False) -> list[str]:
    """Variáveis que faltam no servidor para enviar."""
    names = ["WHATSAPP_ACCESS_TOKEN", "WHATSAPP_PHONE_NUMBER_ID", "WHATSAPP_API_VERSION"]
    if template:
        names.append("WHATSAPP_WELCOME_TEMPLATE_NAME")
    return [n for n in names if not getattr(settings, n)]


def can_send(*, template: bool = False) -> bool:
    return settings.WHATSAPP_BOT_ENABLED and not missing_config(template=template)


def _call(path: str, payload: dict) -> dict:
    url = f"{GRAPH}/{settings.WHATSAPP_API_VERSION}/{path}"
    try:
        res = requests.post(url, json=payload, timeout=15,
                            headers={"Authorization": f"Bearer {settings.WHATSAPP_ACCESS_TOKEN}"})
    except requests.RequestException as exc:
        # Só o tipo: a exceção do requests pode trazer o endereço completo da chamada.
        raise WhatsAppError(f"A Meta não respondeu ({type(exc).__name__}).") from None
    try:
        body = res.json()
    except ValueError:
        body = {}
    if not isinstance(body, dict):
        body = {}
    if not res.ok:
        err = body.get("error") or {}
        raise WhatsAppError(f"{err.get('code') or res.status_code}: {err.get('message') or 'erro da Meta'}"[:300])
    return body


def register_number(pin: str) -> None:
    """Ativa o número na API. O PIN de 6 dígitos vira a verificação em duas etapas do número."""
    _call(f"{settings.WHATSAPP_PHONE_NUMBER_ID}/register", {"messaging_product": "whatsapp", "pin": pin})


def subscribe_app() -> None:
    """Liga os avisos (webhook) da conta do WhatsApp ao app da PetVila."""
    _call(f"{settings.WHATSAPP_BUSINESS_ACCOUNT_ID}/subscribed_apps", {})


def _post(payload: dict) -> str:
    if not settings.WHATSAPP_BOT_ENABLED:
        raise WhatsAppError("O envio pelo WhatsApp está desligado no servidor.")
    missing = missing_config()
    if missing:
        raise WhatsAppError("Falta configurar no servidor: " + ", ".join(missing))
    body = _call(f"{settings.WHATSAPP_PHONE_NUMBER_ID}/messages",
                 {"messaging_product": "whatsapp", "recipient_type": "individual", **payload})
    try:
        return body["messages"][0]["id"]
    except (KeyError, IndexError, TypeError):
        raise WhatsAppError("A Meta aceitou a chamada, mas não devolveu o ID da mensagem.") from None


def send_text(to: str, text: str) -> str:
    return _post({"to": to, "type": "text", "text": {"body": text, "preview_url": False}})


def send_welcome(to: str, first_name: str) -> str:
    param = {"type": "text", "text": first_name}
    if settings.WHATSAPP_WELCOME_TEMPLATE_PARAM_NAME:
        param["parameter_name"] = settings.WHATSAPP_WELCOME_TEMPLATE_PARAM_NAME
    return _post({"to": to, "type": "template", "template": {
        "name": settings.WHATSAPP_WELCOME_TEMPLATE_NAME,
        "language": {"code": settings.WHATSAPP_WELCOME_TEMPLATE_LANGUAGE},
        "components": [{"type": "body", "parameters": [param]}],
    }})
