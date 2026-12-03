"""Backend de e-mail do Django que envia pela API HTTP do Resend (https://resend.com/docs/api-reference/emails/send-email).

Usar a API (porta 443) evita depender de SMTP de saída na VPS. Para outro provedor (Brevo, SES, Mailgun),
basta trocar para o backend SMTP do Django com EMAIL_HOST/EMAIL_HOST_USER/EMAIL_HOST_PASSWORD.
"""

from __future__ import annotations

import logging

import requests
from django.conf import settings
from django.core.mail.backends.base import BaseEmailBackend

logger = logging.getLogger(__name__)

RESEND_URL = "https://api.resend.com/emails"


class ResendError(Exception):
    pass


class ResendEmailBackend(BaseEmailBackend):
    def __init__(self, fail_silently=False, api_key=None, timeout=None, **kwargs):
        super().__init__(fail_silently=fail_silently, **kwargs)
        self.api_key = api_key or settings.RESEND_API_KEY
        self.timeout = timeout or settings.EMAIL_TIMEOUT or 10

    def send_messages(self, email_messages):
        sent = 0
        for message in email_messages:
            try:
                message.provider_message_id = self._send(message)
                sent += 1
            except Exception:
                if not self.fail_silently:
                    raise
                logger.exception("Falha ao enviar e-mail pelo Resend")
        return sent

    def _send(self, message) -> str:
        payload = {
            "from": message.from_email,
            "to": list(message.to),
            "subject": message.subject,
            "text": message.body,
        }
        for content, mimetype in getattr(message, "alternatives", []):
            if mimetype == "text/html":
                payload["html"] = content
        if message.cc:
            payload["cc"] = list(message.cc)
        if message.bcc:
            payload["bcc"] = list(message.bcc)
        if message.reply_to:
            payload["reply_to"] = list(message.reply_to)
        headers = {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}
        if message.extra_headers.get("Idempotency-Key"):
            headers["Idempotency-Key"] = message.extra_headers["Idempotency-Key"]
        resp = requests.post(RESEND_URL, json=payload, headers=headers, timeout=self.timeout)
        if resp.status_code >= 400:
            raise ResendError(f"HTTP {resp.status_code}: {resp.text[:300]}")
        return (resp.json() or {}).get("id", "")
