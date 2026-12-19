"""E-mails de contato da PetVila por departamento (todos em @petvilaclub.com, domínio com caixa de entrada).

Os envios automáticos saem de nao-responda@petvilaclub.com.br (domínio verificado no Resend); a resposta do cliente
(reply-to) vai para o departamento responsável pelo assunto de cada aviso. Tudo editável no /admin em
Configurações › E-mails de contato; no banco fica só o que difere do padrão abaixo.
"""

from __future__ import annotations

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import validate_email

from .exceptions import DomainError

DOMAIN = "petvilaclub.com"

# chave, departamento, responsabilidade, endereço padrão
DEPARTMENTS: list[tuple[str, str, str, str]] = [
    ("contato", "Institucional", "Contatos gerais e assuntos sem departamento definido.", f"contato@{DOMAIN}"),
    ("felipe", "Diretoria", "Comunicação executiva, decisões estratégicas e relacionamento institucional.", f"felipe@{DOMAIN}"),
    ("financeiro", "Financeiro", "Pagamentos, cobranças, contabilidade, notas fiscais e certificados digitais.", f"financeiro@{DOMAIN}"),
    ("comercial", "Comercial", "Vendas, oportunidades B2B e negociações com clientes.", f"comercial@{DOMAIN}"),
    ("compras", "Compras", "Fornecedores, fabricantes, cotações, pedidos e aquisição de produtos.", f"compras@{DOMAIN}"),
    ("atendimento", "Atendimento", "Dúvidas sobre produtos, assinaturas, pedidos, entregas, trocas e cancelamentos.", f"atendimento@{DOMAIN}"),
    ("suporte", "Suporte", "Dificuldades de acesso, erros no checkout, problemas na conta e utilização da plataforma.", f"suporte@{DOMAIN}"),
    ("parcerias", "Parcerias", "Influenciadores, embaixadores, colaborações e parcerias estratégicas.", f"parcerias@{DOMAIN}"),
    ("marketing", "Marketing", "Campanhas, publicidade, conteúdo, agências e comunicação de marca.", f"marketing@{DOMAIN}"),
    ("operacoes", "Operações", "Estoque, curadoria, montagem dos boxes, logística e transportadoras.", f"operacoes@{DOMAIN}"),
    ("tecnologia", "Tecnologia", "Infraestrutura, desenvolvimento, integrações, APIs e fornecedores tecnológicos.", f"tecnologia@{DOMAIN}"),
]
DEPT = {d[0]: d for d in DEPARTMENTS}

# Departamentos que aparecem para o cliente na loja (Ajuda, rodapé). Diretoria, Compras e Tecnologia ficam internos.
PUBLIC = ["atendimento", "suporte", "financeiro", "comercial", "parcerias", "marketing", "contato"]

# Para onde vai a resposta do cliente em cada aviso automático (chaves de OutboundEmail.Kind).
REPLY_TO_DEFAULTS: dict[str, str] = {
    "email_confirmation": "suporte",
    "account_created": "suporte",
    "password_reset": "suporte",
    "welcome": "atendimento",
    "order_paid": "atendimento",
    "order_canceled": "atendimento",
    "subscription_started": "atendimento",
    "shipped": "atendimento",
    "subscription_canceled": "atendimento",
    "cycle_paid": "financeiro",
    "payment_failed": "financeiro",
    "card_refused": "financeiro",
    "subscription_pix_due": "financeiro",
    "community_approved": "marketing",
    "community_rejected": "marketing",
    "lead_welcome": "marketing",
}
FALLBACK = "atendimento"


def _row():
    from .models import ContactDirectory

    return ContactDirectory.current()


def emails(row=None) -> dict[str, str]:
    """Endereço vigente de cada departamento."""
    row = row or _row()
    saved = row.emails or {}
    return {key: (saved.get(key) or default) for key, _l, _r, default in DEPARTMENTS}


def email(key: str) -> str:
    return emails().get(key) or DEPT[FALLBACK][3]


def reply_to_map(row=None) -> dict[str, str]:
    row = row or _row()
    saved = row.reply_to or {}
    return {kind: (saved.get(kind) if saved.get(kind) in DEPT else dept) for kind, dept in REPLY_TO_DEFAULTS.items()}


def reply_to_for(kind: str | None) -> str:
    """Endereço que recebe a resposta do cliente a este aviso. Sem aviso (teste), vai para o atendimento."""
    row = _row()
    dept = reply_to_map(row).get(kind or "", FALLBACK)
    return emails(row).get(dept) or getattr(settings, "EMAIL_REPLY_TO", "") or DEPT[FALLBACK][3]


def public() -> list[dict]:
    current = emails()
    return [{"key": k, "label": DEPT[k][1], "description": DEPT[k][2], "email": current[k]} for k in PUBLIC]


def payload(row=None) -> dict:
    from apps.notifications.models import OutboundEmail

    row = row or _row()
    current = emails(row)
    labels = dict(OutboundEmail.Kind.choices)
    return {
        "departments": [{"key": k, "label": label, "description": resp, "email": current[k], "default": default,
                         "customized": bool((row.emails or {}).get(k)) and current[k] != default,
                         "public": k in PUBLIC} for k, label, resp, default in DEPARTMENTS],
        "reply_to": [{"kind": kind, "label": labels.get(kind, kind), "department": dept,
                      "default": REPLY_TO_DEFAULTS[kind], "email": current[dept]}
                     for kind, dept in reply_to_map(row).items()],
        "sender": settings.DEFAULT_FROM_EMAIL,
        "updated_at": row.updated_at if row.pk and row.updated_at else None,
        "updated_by": (row.updated_by.full_name or row.updated_by.email) if row.pk and row.updated_by_id else None,
    }


def clean(data: dict) -> tuple[dict, dict]:
    """Confere o que veio da tela. Devolve só o que difere do padrão (e-mails, respostas)."""
    out_emails: dict[str, str] = {}
    for key, value in (data.get("emails") or {}).items():
        if key not in DEPT:
            continue
        value = (value or "").strip().lower()
        if not value:
            continue  # em branco = volta ao padrão
        try:
            validate_email(value)
        except ValidationError:
            raise DomainError(f"E-mail inválido em {DEPT[key][1]}: {value}") from None
        if value.endswith("@petvilaclub.com.br"):
            raise DomainError(f"{DEPT[key][1]}: o domínio petvilaclub.com.br não recebe e-mail. Use @petvilaclub.com.")
        if value != DEPT[key][3]:
            out_emails[key] = value
    out_reply: dict[str, str] = {}
    for kind, dept in (data.get("reply_to") or {}).items():
        if kind not in REPLY_TO_DEFAULTS:
            continue
        if dept not in DEPT:
            raise DomainError("Departamento desconhecido.")
        if dept != REPLY_TO_DEFAULTS[kind]:
            out_reply[kind] = dept
    return out_emails, out_reply
