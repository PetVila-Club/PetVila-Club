"""
Cliente da API do Melhor Envio (v2): cotação, carrinho, compra, geração, impressão, cancelamento e rastreio.

Documentação: https://docs.melhorenvio.com.br/reference. Sandbox e produção são contas separadas.
A conexão é por aplicativo OAuth: o /admin redireciona para o Melhor Envio, recebe o código no callback e
guarda os tokens em MelhorEnvioConfig. O access_token vale 30 dias e o refresh_token 45; renovamos sozinhos
quando faltam menos de 7 dias (na hora de usar e na rotina diária).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal
from urllib.parse import urlencode

import requests
from django.conf import settings
from django.utils import timezone

logger = logging.getLogger(__name__)

# Permissões pedidas ao conectar a conta. Além do fluxo de etiqueta, o carrinho grava os produtos da
# declaração de conteúdo (DC-e) e os dados da empresa remetente, por isso products-*, companies-read e
# ecommerce-shipping entram também.
SCOPES = (
    "cart-read cart-write companies-read orders-read products-read products-write purchases-read "
    "shipping-calculate shipping-cancel shipping-checkout shipping-companies shipping-generate "
    "shipping-preview shipping-print shipping-share shipping-tracking ecommerce-shipping users-read"
)
REFRESH_MARGIN = timedelta(days=7)
CALLBACK_PATH = "/api/v1/logistics/melhorenvio/callback/"
WEBHOOK_PATH = "/api/v1/logistics/melhorenvio/webhook/"

# Medidas usadas quando o SKU ainda não tem peso e dimensões cadastrados (pacote pequeno dos Correios).
FALLBACK_WEIGHT_G = 300
FALLBACK_DIMENSIONS_CM = (16, 11, 6)  # comprimento, largura, altura


class MelhorEnvioError(Exception):
    def __init__(self, message: str, status: int | None = None, payload=None):
        super().__init__(message)
        self.message = message
        self.status = status
        self.payload = payload


def money_to_cents(value) -> int:
    return int((Decimal(str(value or 0)) * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def cents_to_money(cents: int) -> float:
    return float((Decimal(int(cents)) / 100).quantize(Decimal("0.01")))


def public_base_url() -> str:
    return (getattr(settings, "BACKEND_PUBLIC_URL", "") or settings.FRONTEND_URL).rstrip("/")


def callback_url() -> str:
    return public_base_url() + CALLBACK_PATH


def webhook_url() -> str:
    return public_base_url() + WEBHOOK_PATH


def app_configured() -> bool:
    return bool(settings.MELHOR_ENVIO_CLIENT_ID and settings.MELHOR_ENVIO_CLIENT_SECRET)


def authorize_url(state: str) -> str:
    query = urlencode({"client_id": settings.MELHOR_ENVIO_CLIENT_ID, "redirect_uri": callback_url(),
                       "response_type": "code", "state": state, "scope": SCOPES})
    return f"{settings.MELHOR_ENVIO_BASE_URL.rstrip('/')}/oauth/authorize?{query}"


def _user_agent() -> str:
    return f"PetVila Club ({settings.MELHOR_ENVIO_CONTACT_EMAIL})"


def verify_signature(body: bytes, signature: str) -> bool:
    """Webhook: X-ME-Signature = HMAC-SHA256 do corpo com o secret do aplicativo (base64; aceitamos hex também)."""
    secret = settings.MELHOR_ENVIO_CLIENT_SECRET
    if not secret or not signature:
        return False
    digest = hmac.new(secret.encode(), body, hashlib.sha256).digest()
    expected = (base64.b64encode(digest).decode(), digest.hex())
    return any(hmac.compare_digest(signature.strip(), candidate) for candidate in expected)


def _token_request(data: dict) -> dict:
    try:
        response = requests.post(f"{settings.MELHOR_ENVIO_BASE_URL.rstrip('/')}/oauth/token", data=data,
                                 headers={"Accept": "application/json", "User-Agent": _user_agent()},
                                 timeout=settings.MELHOR_ENVIO_TIMEOUT_SECONDS)
    except requests.RequestException as exc:
        raise MelhorEnvioError(f"Falha de comunicação com o Melhor Envio: {exc.__class__.__name__}") from exc
    try:
        payload = response.json()
    except ValueError:
        payload = {}
    if response.status_code >= 400 or "access_token" not in payload:
        message = payload.get("message") or payload.get("error_description") or payload.get("error") or f"HTTP {response.status_code}"
        raise MelhorEnvioError(f"Melhor Envio recusou a autorização: {message}", status=response.status_code)
    return payload


def _store_tokens(config, payload: dict) -> None:
    config.access_token = payload["access_token"]
    config.refresh_token = payload.get("refresh_token", config.refresh_token)
    config.expires_at = timezone.now() + timedelta(seconds=int(payload.get("expires_in") or 30 * 24 * 3600))
    config.environment = settings.MELHOR_ENVIO_ENV
    config.last_error = ""


def exchange_code(code: str, *, actor=None):
    """Troca o código do OAuth por tokens e guarda quem conectou."""
    from .models import MelhorEnvioConfig

    payload = _token_request({"grant_type": "authorization_code", "client_id": settings.MELHOR_ENVIO_CLIENT_ID,
                              "client_secret": settings.MELHOR_ENVIO_CLIENT_SECRET, "redirect_uri": callback_url(),
                              "code": code})
    config = MelhorEnvioConfig.load()
    _store_tokens(config, payload)
    config.connected_at = timezone.now()
    config.connected_by = actor if getattr(actor, "is_authenticated", False) else None
    config.save()
    try:
        me = MelhorEnvioClient(config.access_token).me()
        config.account_name = (f"{me.get('firstname', '')} {me.get('lastname', '')}".strip() or me.get("company_name") or "")[:160]
        config.account_email = (me.get("email") or "")[:160]
        config.save(update_fields=["account_name", "account_email", "updated_at"])
    except MelhorEnvioError:
        logger.warning("Melhor Envio conectado, mas não foi possível ler os dados da conta")
    return config


def refresh_if_needed(config=None, *, force: bool = False):
    from .models import MelhorEnvioConfig

    config = config or MelhorEnvioConfig.load()
    if not config.refresh_token or not app_configured():
        return config
    if not force and config.expires_at and config.expires_at - timezone.now() > REFRESH_MARGIN:
        return config
    try:
        payload = _token_request({"grant_type": "refresh_token", "client_id": settings.MELHOR_ENVIO_CLIENT_ID,
                                  "client_secret": settings.MELHOR_ENVIO_CLIENT_SECRET,
                                  "refresh_token": config.refresh_token})
    except MelhorEnvioError as exc:
        config.last_error = exc.message[:255]
        config.save(update_fields=["last_error", "updated_at"])
        raise
    _store_tokens(config, payload)
    config.save()
    return config


def access_token() -> str:
    """Token em uso: o do OAuth (renovado se preciso) ou, na falta, o token fixo do .env."""
    from .models import MelhorEnvioConfig

    config = MelhorEnvioConfig.load()
    if config.access_token and config.environment == settings.MELHOR_ENVIO_ENV:
        if config.expires_at and config.expires_at <= timezone.now() and not config.refresh_token:
            return settings.MELHOR_ENVIO_TOKEN
        try:
            config = refresh_if_needed(config)
        except MelhorEnvioError:
            if config.expires_at and config.expires_at <= timezone.now():
                return settings.MELHOR_ENVIO_TOKEN
        return config.access_token
    return settings.MELHOR_ENVIO_TOKEN


def is_connected() -> bool:
    return bool(access_token())


def get_client() -> "MelhorEnvioClient":
    token = access_token()
    if not token:
        raise MelhorEnvioError("Conta do Melhor Envio não conectada. Conecte em Configurações › Integrações.")
    return MelhorEnvioClient(token)


class MelhorEnvioClient:
    def __init__(self, token: str, base_url: str | None = None, timeout: float | None = None):
        self.base_url = (base_url or settings.MELHOR_ENVIO_BASE_URL).rstrip("/")
        self.timeout = timeout or settings.MELHOR_ENVIO_TIMEOUT_SECONDS
        self.session = requests.Session()
        self.session.headers.update({
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
            "Content-Type": "application/json",
            "User-Agent": _user_agent(),
        })

    def _request(self, method: str, path: str, **kwargs):
        url = f"{self.base_url}/api/v2/me{path}"
        try:
            response = self.session.request(method, url, timeout=self.timeout, **kwargs)
        except requests.RequestException as exc:
            raise MelhorEnvioError(f"Falha de comunicação com o Melhor Envio: {exc.__class__.__name__}") from exc
        try:
            data = response.json() if response.content else {}
        except ValueError:
            data = {"raw": response.text[:500]}
        if response.status_code >= 400:
            logger.warning("Melhor Envio %s %s -> %s: %s", method, path, response.status_code, str(data)[:2000])
            raise MelhorEnvioError(_error_message(data, response.status_code), status=response.status_code, payload=data)
        return data

    # Conta
    def me(self) -> dict:
        return self._request("GET", "")

    def balance(self) -> dict:
        return self._request("GET", "/balance")

    # Cotação
    def calculate(self, body: dict) -> list[dict]:
        data = self._request("POST", "/shipment/calculate", json=body)
        return data if isinstance(data, list) else [data]

    # Etiqueta: carrinho → compra → geração → impressão
    def add_to_cart(self, body: dict) -> dict:
        return self._request("POST", "/cart", json=body)

    def agencies(self, company_id: int, state: str, city: str) -> list[dict]:
        data = self._request("GET", "/shipment/agencies",
                             params={"company": company_id, "country": "BR", "state": state, "city": city})
        if isinstance(data, dict):
            data = data.get("data") or list(data.values())
        return [a for a in (data or []) if isinstance(a, dict) and a.get("id")]

    def remove_from_cart(self, order_id: str) -> None:
        self._request("DELETE", f"/cart/{order_id}")

    def checkout(self, order_ids: list[str]) -> dict:
        return self._request("POST", "/shipment/checkout", json={"orders": order_ids})

    def generate(self, order_ids: list[str]) -> dict:
        return self._request("POST", "/shipment/generate", json={"orders": order_ids})

    def print_url(self, order_ids: list[str]) -> str:
        data = self._request("POST", "/shipment/print", json={"mode": "public", "orders": order_ids})
        return data.get("url", "") if isinstance(data, dict) else ""

    def label_file(self, file_format: str, order_id: str) -> bytes:
        """Arquivo de uma etiqueta gerada (pdf, zpl ou jpeg). O Melhor Envio responde com o link do arquivo
        (num armazenamento temporário) ou, às vezes, com o próprio arquivo."""
        url = f"{self.base_url}/api/v2/me/imprimir/{file_format}/{order_id}"
        try:
            response = self.session.get(url, timeout=self.timeout)
        except requests.RequestException as exc:
            raise MelhorEnvioError(f"Falha de comunicação com o Melhor Envio: {exc.__class__.__name__}") from exc
        if response.status_code >= 400:
            try:
                data = response.json()
            except ValueError:
                data = {"raw": response.text[:500]}
            logger.warning("Melhor Envio imprimir/%s/%s -> %s: %s", file_format, order_id, response.status_code,
                           str(data)[:1000])
            raise MelhorEnvioError(_error_message(data, response.status_code), status=response.status_code, payload=data)
        link = file_link(response)
        if link is None:
            return response.content
        try:
            download = requests.get(link, timeout=self.timeout * 2)
        except requests.RequestException as exc:
            raise MelhorEnvioError(f"Falha ao baixar o arquivo da etiqueta: {exc.__class__.__name__}") from exc
        if download.status_code >= 400 or not download.content:
            raise MelhorEnvioError(f"O arquivo da etiqueta não pôde ser baixado (HTTP {download.status_code}).",
                                   status=download.status_code)
        return download.content

    def order(self, order_id: str) -> dict:
        return self._request("GET", f"/orders/{order_id}")

    def tracking(self, order_ids: list[str]) -> dict:
        return self._request("POST", "/shipment/tracking", json={"orders": order_ids})

    def cancel(self, order_id: str, description: str) -> dict:
        return self._request("POST", "/shipment/cancel", json={
            "order": {"id": order_id, "reason_id": "2", "description": description[:255]}})


def file_link(response) -> str | None:
    """Link do arquivo na resposta de /imprimir: JSON com a URL (texto, lista ou objeto). None = o corpo já é o arquivo."""
    kind = (response.headers.get("Content-Type") or "").lower()
    body = response.content or b""
    if "json" not in kind and not body.lstrip()[:1] in (b"{", b"[", b'"'):
        text = body.strip()[:2000].decode("utf-8", "ignore")
        return text if text.startswith("http") and len(text.split()) == 1 else None
    try:
        data = response.json()
    except ValueError:
        return None

    def find(value):
        if isinstance(value, str):
            return value if value.startswith("http") else None
        items = [*value.values(), *value.keys()] if isinstance(value, dict) else value if isinstance(value, list) else []
        for item in items:
            found = find(item)
            if found:
                return found
        return None

    link = find(data)
    if not link:
        raise MelhorEnvioError("O Melhor Envio não devolveu o arquivo da etiqueta.", payload=data)
    return link


def _flatten(value) -> list[str]:
    if isinstance(value, dict):
        return [m for v in value.values() for m in _flatten(v)]
    if isinstance(value, (list, tuple)):
        return [m for v in value for m in _flatten(v)]
    return [str(value)] if value not in (None, "") else []


def _error_message(data, status: int) -> str:
    """Mensagem do Melhor Envio com todos os detalhes que ele mandar (errors, error, message)."""
    if isinstance(data, dict):
        parts = []
        for key in ("message", "error"):
            if data.get(key) and str(data[key]) not in parts:
                parts.append(str(data[key]))
        for detail in _flatten(data.get("errors")):
            if detail not in parts:
                parts.append(detail)
        if parts:
            return " ".join(p if p.endswith((".", "!", "?")) else p + "." for p in parts)[:600]
        if data.get("raw"):
            return f"HTTP {status}: {str(data['raw'])[:300]}"
    return f"HTTP {status}"


def tracking_link(code: str) -> str:
    return f"https://melhorrastreio.com.br/rastreio/{code}" if code else ""
