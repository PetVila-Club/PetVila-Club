"""
Cliente da API da Focus NFe (v2) para NF-e de produto (modelo 55).

Documentação: https://doc.focusnfe.com.br/reference. Autenticação HTTP Basic com o token da empresa como usuário
e senha vazia. Homologação (sem valor fiscal) e produção têm URLs e tokens próprios.
A emissão é assíncrona: POST /v2/nfe?ref=X responde "processando_autorizacao" e o resultado chega pelo
webhook (gatilho) ou pela consulta GET /v2/nfe/X.
"""

from __future__ import annotations

import logging

import requests
from django.conf import settings

logger = logging.getLogger(__name__)

WEBHOOK_PATH = "/api/v1/fiscal/focusnfe/webhook/"


class FocusNFeError(Exception):
    def __init__(self, message: str, status: int | None = None, payload=None):
        super().__init__(message)
        self.message = message
        self.status = status
        self.payload = payload


def configured() -> bool:
    return bool(settings.FOCUS_NFE_TOKEN)


def environment() -> str:
    return settings.FOCUS_NFE_ENV


def base_url() -> str:
    return settings.FOCUS_NFE_BASE_URL.rstrip("/")


def file_url(path: str | None) -> str:
    """A API devolve caminhos relativos (/arquivos/...) para DANFE e XML."""
    if not path:
        return ""
    if path.startswith("http"):
        return path
    return base_url() + path


def webhook_url() -> str:
    from apps.logistics.melhorenvio import public_base_url

    return public_base_url() + WEBHOOK_PATH


def _error_message(payload, status: int) -> str:
    if isinstance(payload, dict):
        details = [e.get("mensagem", "") for e in payload.get("erros") or [] if isinstance(e, dict)]
        base = payload.get("mensagem") or payload.get("mensagem_sefaz") or payload.get("codigo") or f"HTTP {status}"
        return "; ".join([base, *[d for d in details if d and d != base]])[:500]
    return f"HTTP {status}"


class Client:
    def __init__(self, token: str | None = None):
        self.token = token or settings.FOCUS_NFE_TOKEN

    def _request(self, method: str, path: str, *, params=None, json=None, ok=(200, 201, 202)) -> dict:
        try:
            response = requests.request(method, base_url() + "/v2" + path, params=params, json=json,
                                        auth=(self.token, ""), timeout=settings.FOCUS_NFE_TIMEOUT_SECONDS,
                                        headers={"Accept": "application/json"})
        except requests.RequestException as exc:
            raise FocusNFeError(f"Falha de comunicação com a Focus NFe: {exc.__class__.__name__}") from exc
        try:
            payload = response.json()
        except ValueError:
            payload = {}
        if response.status_code not in ok:
            if response.status_code == 401:
                raise FocusNFeError("Token da Focus NFe recusado. Confira FOCUS_NFE_TOKEN e o ambiente no servidor.",
                                    status=401)
            raise FocusNFeError(_error_message(payload, response.status_code), status=response.status_code,
                                payload=payload)
        return payload if isinstance(payload, dict) else {"data": payload}

    def issue(self, ref: str, body: dict) -> dict:
        return self._request("POST", "/nfe", params={"ref": ref}, json=body)

    def get(self, ref: str) -> dict:
        return self._request("GET", f"/nfe/{ref}", params={"completa": 0})

    def download(self, url: str) -> bytes:
        """Arquivo da nota (XML) no endereço informado pela Focus. O token só vai para o domínio da própria API."""
        auth = (self.token, "") if url.startswith(base_url() + "/") else None
        try:
            response = requests.get(url, auth=auth, timeout=settings.FOCUS_NFE_TIMEOUT_SECONDS)
        except requests.RequestException as exc:
            raise FocusNFeError(f"Falha de comunicação com a Focus NFe: {exc.__class__.__name__}") from exc
        if response.status_code != 200:
            raise FocusNFeError(f"HTTP {response.status_code} ao baixar o arquivo", status=response.status_code)
        return response.content

    def danfe_label(self, ref: str) -> bytes:
        """PDF da DANFE Simplificada (modelo etiqueta) de uma NF-e autorizada."""
        try:
            response = requests.get(f"{base_url()}/v2/nfe/{ref}/danfe_etiqueta.pdf", auth=(self.token, ""),
                                    timeout=settings.FOCUS_NFE_TIMEOUT_SECONDS)
        except requests.RequestException as exc:
            raise FocusNFeError(f"Falha de comunicação com a Focus NFe: {exc.__class__.__name__}") from exc
        if response.status_code != 200:
            try:
                payload = response.json()
            except ValueError:
                payload = {}
            raise FocusNFeError(_error_message(payload, response.status_code), status=response.status_code,
                                payload=payload)
        return response.content

    def cancel(self, ref: str, reason: str) -> dict:
        return self._request("DELETE", f"/nfe/{ref}", json={"justificativa": reason})

    def hooks(self) -> list:
        data = self._request("GET", "/hooks")
        return data.get("data", []) if "data" in data else [data]

    def create_hook(self, cnpj: str, url: str, authorization: str) -> dict:
        return self._request("POST", "/hooks", json={"cnpj": cnpj, "event": "nfe", "url": url,
                                                     "authorization": authorization})


def get_client() -> Client:
    return Client()
