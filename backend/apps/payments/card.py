"""Cartão digitado na loja e enviado direto ao Asaas (18/12/2026, decisão do Felipe).

Usado na 1ª mensalidade das assinaturas (box e ração) e na troca de cartão da assinatura. O cartão passa pelo
servidor só durante o pedido: não é guardado no banco, não entra em histórico, auditoria nem log, e as
mensagens de erro nunca repetem o que foi digitado. O Asaas guarda o cartão e cobra os meses seguintes.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from django.utils import timezone

from apps.core.exceptions import DomainError


def _digits(value) -> str:
    return re.sub(r"\D", "", str(value or ""))


def clean_card(data: dict) -> dict:
    """Valida o formato do cartão (o Asaas valida de verdade) e devolve no formato da API do Asaas."""
    data = data or {}
    number = _digits(data.get("number"))
    holder = " ".join(str(data.get("holder_name") or "").split())
    month = _digits(data.get("expiry_month")).zfill(2)
    year = _digits(data.get("expiry_year"))
    ccv = _digits(data.get("ccv"))
    if len(year) == 2:
        year = f"20{year}"
    problems = []
    if not 13 <= len(number) <= 19:
        problems.append("número do cartão")
    if len(holder) < 3:
        problems.append("nome impresso no cartão")
    if not (month.isdigit() and 1 <= int(month) <= 12) or len(year) != 4:
        problems.append("validade")
    elif (int(year), int(month)) < (timezone.localdate().year, timezone.localdate().month):
        raise DomainError("Este cartão está vencido.", code="card_invalid")
    if not 3 <= len(ccv) <= 4:
        problems.append("código de segurança")
    if problems:
        raise DomainError(f"Confira {', '.join(problems)}.", code="card_invalid")
    return {"holderName": holder, "number": number, "expiryMonth": month, "expiryYear": year, "ccv": ccv}


def holder_info(user, address: dict | None, data: dict | None = None) -> dict:
    """Titular do cartão para o Asaas: CPF, celular e endereço da conta, a menos que o formulário traga outros."""
    data = data or {}
    address = address or {}
    cpf = _digits(data.get("cpf_cnpj") or user.cpf)
    if len(cpf) not in (11, 14):
        raise DomainError("Informe o CPF do titular do cartão.", code="card_invalid")
    postal = _digits(data.get("postal_code") or address.get("cep"))
    number = str(data.get("address_number") or address.get("number") or "").strip()
    if len(postal) != 8 or not number:
        raise DomainError("Informe o CEP e o número do endereço da fatura do cartão.", code="card_invalid")
    phone = _digits(data.get("phone") or user.phone)
    if len(phone) < 10:
        raise DomainError("Informe o celular do titular do cartão.", code="card_invalid")
    return {"name": " ".join(str(data.get("name") or user.full_name).split())[:100], "email": user.email,
            "cpfCnpj": cpf, "postalCode": postal, "addressNumber": number[:20], "phone": phone,
            "mobilePhone": phone}


@dataclass
class CardPayment:
    """Cartão digitado no checkout, já validado, pronto para ir ao Asaas. Vive só durante o pedido."""

    card: dict = field(repr=False)
    holder_input: dict = field(repr=False)
    ip: str = ""

    def __repr__(self) -> str:  # nunca mostra o cartão, nem em erro ou depuração
        return "CardPayment(****)"

    def holder_for(self, user, address: dict | None) -> dict:
        return holder_info(user, address, self.holder_input)


def from_request(data, ip: str) -> CardPayment | None:
    """Monta o cartão a partir do corpo do pedido, se veio um. Sem cartão, segue o fluxo da página do Asaas."""
    raw = data.get("card") if hasattr(data, "get") else None
    if not raw:
        return None
    if not ip:
        raise DomainError("Não conseguimos identificar sua conexão. Recarregue a página e tente de novo.",
                          code="card_invalid")
    holder = data.get("holder") or {}
    if not holder.get("name"):
        holder = {**holder, "name": (raw or {}).get("holder_name") or ""}
    return CardPayment(card=clean_card(raw), holder_input=holder, ip=ip)
