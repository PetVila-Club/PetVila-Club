"""Meios de pagamento que o cliente pode escolher, ligados e desligados pelo gestor no /admin (18/12/2026).

Dois grupos: a loja (pedido avulso) e a recorrência (planos do Club e ração todo mês). Cada grupo tem cartão de
crédito e Pix; ao menos um meio fica ligado por grupo. Desligar um meio vale só para novas compras: o que já foi
contratado continua no meio escolhido.
"""

from __future__ import annotations

from apps.core.exceptions import DomainError
from apps.core.services import get_setting

LABELS = {"CREDIT_CARD": "cartão de crédito", "PIX": "Pix"}
ORDER = ["CREDIT_CARD", "PIX"]
KEYS = {
    "store": {"CREDIT_CARD": "payment_store_card_enabled", "PIX": "payment_store_pix_enabled"},
    "recurring": {"CREDIT_CARD": "payment_recurring_card_enabled", "PIX": "payment_recurring_pix_enabled"},
}
SCOPE_NAME = {"store": "Na loja", "recurring": "Nas assinaturas e na ração todo mês"}


def allowed(scope: str) -> list[str]:
    on = [b for b in ORDER if get_setting(KEYS[scope][b], True)]
    return on or ["CREDIT_CARD"]  # nunca deixa o cliente sem meio de pagamento


def all_allowed() -> dict[str, list[str]]:
    return {scope: allowed(scope) for scope in KEYS}


def check(scope: str, billing_type: str) -> None:
    ok = allowed(scope)
    if billing_type not in ok:
        names = " ou ".join(LABELS[b] for b in ok)
        raise DomainError(f"{SCOPE_NAME[scope]}, o pagamento é por {names}.", code="billing_not_allowed")


def scope_of_setting(key: str) -> tuple[str, str] | None:
    for scope, by_type in KEYS.items():
        for billing, k in by_type.items():
            if k == key:
                return scope, billing
    return None
