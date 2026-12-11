"""Visual dos e-mails: logo, cores, ilustração, assinatura e rodapé, iguais para todos os avisos.

O gestor muda isso em /admin/emails (aba Visual). No banco fica só o que difere do padrão (`EmailBrand.options`),
assim o padrão da marca pode evoluir no código sem apagar o que foi escolhido.
"""

from __future__ import annotations

import re

from django.conf import settings

from apps.core.exceptions import DomainError

# Cores oficiais do brand book (frontend/src/styles/global.css).
PATINHA, CHAMEGO, TERRA, FUCINHO = "#e25d28", "#ffe1bc", "#562a22", "#301f03"
PALETTE = [PATINHA, CHAMEGO, TERRA, FUCINHO, "#ffffff", "#fff6ea"]

# Arquivos em frontend/public/img/email/ (servidos pela loja, por isso precisam de endereço completo no e-mail).
LOGOS = {
    "club-chamego": ("Petvila club. (creme)", "logo-club-chamego.png", 4.0),
    "club-fucinho": ("Petvila club. (escuro)", "logo-club-fucinho.png", 4.0),
    "club-terra": ("Petvila club. (marrom)", "logo-club-terra.png", 4.0),
    "club-patinha": ("Petvila club. (laranja)", "logo-club-patinha.png", 4.0),
    "petvila-chamego": ("Petvila (creme)", "logo-petvila-chamego.png", 3.43),
    "petvila-fucinho": ("Petvila (escuro)", "logo-petvila-fucinho.png", 3.43),
    "petvila-terra": ("Petvila (marrom)", "logo-petvila-terra.png", 3.43),
    "petvila-patinha": ("Petvila (laranja)", "logo-petvila-patinha.png", 3.43),
}
ILLUSTRATIONS = {
    "cao-chamego": ("Cão da PetVila (creme)", "cao-chamego.png"),
    "cao-fucinho": ("Cão da PetVila (escuro)", "cao-fucinho.png"),
    "cao-terra": ("Cão da PetVila (marrom)", "cao-terra.png"),
    "caixas": ("Caixas da PetVila (foto)", "caixas.png"),
    "none": ("Nenhuma", ""),
}
FOOTER_P = {CHAMEGO: "p-chamego.png", FUCINHO: "p-fucinho.png", TERRA: "p-terra.png", PATINHA: "p-patinha.png"}

COLORS = {
    "page_bg": "Fundo da página",
    "header_bg": "Faixa do topo",
    "card_bg": "Fundo do texto",
    "title_color": "Títulos",
    "text_color": "Texto",
    "accent_color": "Botão e links",
    "button_text_color": "Texto do botão",
    "box_bg": "Quadros de resumo",
    "footer_bg": "Rodapé",
    "footer_text": "Texto do rodapé",
}

DEFAULTS = {
    "logo": "club-chamego",
    "logo_width": 190,
    "illustration": "cao-chamego",
    "page_bg": CHAMEGO,
    "header_bg": PATINHA,
    "card_bg": "#fffaf3",
    "title_color": TERRA,
    "text_color": FUCINHO,
    "accent_color": PATINHA,
    "button_text_color": FUCINHO,
    "box_bg": "#ffefdc",
    "footer_bg": TERRA,
    "footer_text": CHAMEGO,
    "signature": "Com carinho,\nEquipe PetVila",
    "tagline": "Todo mês, uma nova surpresa para o seu pet.",
    "instagram": "petvilaclub",
    "tiktok": "",
    "whatsapp": "",
    "company": "Pet Vila Club LTDA · CNPJ 69.194.320/0001-26",
}

TEXT_LIMITS = {"signature": 160, "tagline": 140, "company": 160}
HEX = re.compile(r"#[0-9a-fA-F]{6}")


def _site(path: str) -> str:
    return settings.FRONTEND_URL.rstrip("/") + path


def asset(name: str) -> str:
    return _site(f"/img/email/{name}") if name else ""


def validate(data: dict) -> dict:
    """Confere o que veio da tela e devolve só as chaves conhecidas, já limpas."""
    out: dict = {}
    for key, value in (data or {}).items():
        if key not in DEFAULTS:
            continue
        if key in COLORS:
            value = (value or "").strip().lower()
            if value and not HEX.fullmatch(value):
                raise DomainError(f"Cor inválida em {COLORS[key]}: use o formato #rrggbb.")
            out[key] = value or DEFAULTS[key]
        elif key == "logo":
            if value not in LOGOS and value != "custom":
                raise DomainError("Logo desconhecido.")
            out[key] = value
        elif key == "illustration":
            if value not in ILLUSTRATIONS:
                raise DomainError("Ilustração desconhecida.")
            out[key] = value
        elif key == "logo_width":
            try:
                value = int(value)
            except (TypeError, ValueError):
                raise DomainError("Largura do logo inválida.") from None
            out[key] = max(100, min(280, value))
        elif key == "instagram" or key == "tiktok":
            value = (value or "").strip()
            value = re.sub(r"^(https?://)?(www\.)?(instagram|tiktok)\.com/@?", "", value).strip("/@ ")
            if value and not re.fullmatch(r"[A-Za-z0-9._]{1,40}", value):
                raise DomainError(f"Perfil do {key.capitalize()} inválido: use só o nome, ex.: petvilaclub.")
            out[key] = value
        elif key == "whatsapp":
            digits = re.sub(r"\D", "", value or "")
            if digits.startswith("55") and len(digits) > 11:
                digits = digits[2:]
            if digits and len(digits) not in (10, 11):
                raise DomainError("WhatsApp inválido: use DDD + número, ex.: 11 91234-5678.")
            out[key] = digits
        else:
            value = (value or "").strip()
            limit = TEXT_LIMITS.get(key, 200)
            if len(value) > limit:
                raise DomainError(f"Texto muito longo (máximo de {limit} caracteres).")
            out[key] = value
    return out


def stored() -> tuple[dict, str]:
    """(ajustes salvos, URL do logo próprio)."""
    from .models import EmailBrand

    row = EmailBrand.current()
    logo_url = _site(row.logo_image.url) if row.pk and row.logo_image else ""
    return dict(row.options or {}), logo_url


def resolve(override: dict | None = None) -> dict:
    """Visual pronto para os templates: padrão + salvo + (na prévia) o que está sendo editado."""
    saved, custom_logo = stored()
    opts = {**DEFAULTS, **saved, **(validate(override) if override else {})}
    if opts["logo"] == "custom" and not custom_logo:
        opts["logo"] = DEFAULTS["logo"]
    if opts["logo"] == "custom":
        logo_url, ratio = custom_logo, 0
    else:
        _, file, ratio = LOGOS[opts["logo"]]
        logo_url = asset(file)
    width = opts["logo_width"]
    illustration = ILLUSTRATIONS[opts["illustration"]][1]
    footer_p = FOOTER_P.get(opts["footer_text"].lower(), "")
    social = []
    if opts["instagram"]:
        social.append({"label": "Instagram", "handle": "@" + opts["instagram"],
                       "url": f"https://instagram.com/{opts['instagram']}"})
    if opts["tiktok"]:
        social.append({"label": "TikTok", "handle": "@" + opts["tiktok"], "url": f"https://www.tiktok.com/@{opts['tiktok']}"})
    if opts["whatsapp"]:
        w = opts["whatsapp"]
        social.append({"label": "WhatsApp", "handle": f"({w[:2]}) {w[2:-4]}-{w[-4:]}", "url": f"https://wa.me/55{w}"})
    return {
        **opts,
        "logo_url": logo_url,
        "logo_height": round(width / ratio) if ratio else 0,
        "illustration_url": asset(illustration),
        "footer_p_url": asset(footer_p),
        "social": social,
        "site_label": settings.FRONTEND_URL.split("://", 1)[-1].rstrip("/"),
    }


def payload() -> dict:
    """O que a tela do /admin precisa para montar o editor."""
    saved, custom_logo = stored()
    return {
        "options": {**DEFAULTS, **saved},
        "defaults": DEFAULTS,
        "custom_logo_url": custom_logo,
        "logos": [{"value": k, "label": v[0], "url": asset(v[1])} for k, v in LOGOS.items()],
        "illustrations": [{"value": k, "label": v[0], "url": asset(v[1])} for k, v in ILLUSTRATIONS.items()],
        "colors": [{"key": k, "label": v} for k, v in COLORS.items()],
        "palette": PALETTE,
    }
