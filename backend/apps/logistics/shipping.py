"""Cotação de frete pelo Melhor Envio para o checkout da loja e para a compra de etiqueta no /admin."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from decimal import Decimal

from django.core.cache import cache

from apps.core.services import get_setting

from . import melhorenvio as me

QUOTE_CACHE_SECONDS = 600


@dataclass
class ShippingOption:
    id: int
    name: str
    company: str
    picture: str
    price_cents: int
    eta_days: int | None
    packages: list[dict] = field(default_factory=list)
    free: bool = False
    full_price_cents: int = 0
    company_id: int | None = None
    free_rule: str = ""

    @property
    def label(self) -> str:
        return f"{self.company} {self.name}".strip()

    def as_dict(self) -> dict:
        return {"id": self.id, "name": self.name, "company": self.company, "picture": self.picture,
                "label": self.label, "price_cents": self.price_cents, "full_price_cents": self.full_price_cents,
                "eta_days": self.eta_days, "free": self.free, "free_rule": self.free_rule}


def _int(value) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def enabled() -> bool:
    """Cotação no checkout ligada no /admin e conta conectada."""
    return bool(get_setting("melhorenvio_quote_enabled")) and me.is_connected()


def origin_cep() -> str:
    from .models import MelhorEnvioConfig

    sender = MelhorEnvioConfig.load().sender or {}
    return "".join(ch for ch in str(sender.get("postal_code", "")) if ch.isdigit())


def _cm(value, fallback) -> float:
    return float(value) if value else float(fallback)


def product_payload(sku, quantity: int, unit_price_cents: int) -> dict:
    length, width, height = me.FALLBACK_DIMENSIONS_CM
    weight_g = sku.weight_g or me.FALLBACK_WEIGHT_G
    return {"id": sku.code, "width": _cm(sku.width_cm, width), "height": _cm(sku.height_cm, height),
            "length": _cm(sku.length_cm, length), "weight": float(Decimal(weight_g) / 1000),
            "insurance_value": me.cents_to_money(unit_price_cents), "quantity": int(quantity)}


# Caixa do box sem medidas cadastradas em Boxes e preços › Editar box (comprimento, largura, altura).
DEFAULT_BOX_DIMENSIONS_CM = (30, 22, 12)


def box_package(plan, items: list[tuple]) -> dict:
    """Volume único do box do Club: caixa vazia + peso com embalagem de cada item, nas medidas da caixa.

    items: (sku, quantidade, preço unitário em centavos). Item sem peso cadastrado entra com o peso padrão
    (FALLBACK_WEIGHT_G) e aparece em items_without_weight, para o time completar o cadastro.
    """
    items_g, missing = 0, []
    for sku, qty, _ in items:
        weight = sku.weight_g
        if not weight:
            missing.append(sku.display_name)
            weight = me.FALLBACK_WEIGHT_G
        items_g += weight * int(qty)
    box_g = plan.box_weight_g or 0
    dims = (plan.box_length_cm, plan.box_width_cm, plan.box_height_cm)
    has_dims = all(dims)
    length, width, height = (float(v) for v in dims) if has_dims else DEFAULT_BOX_DIMENSIONS_CM
    return {"plan": plan.name, "box_weight_g": box_g, "box_weight_missing": not plan.box_weight_g,
            "items_weight_g": items_g, "total_weight_g": box_g + items_g, "items_without_weight": missing,
            "length_cm": length, "width_cm": width, "height_cm": height, "dimensions_missing": not has_dims,
            "insurance_cents": sum(int(price) * int(qty) for _, qty, price in items)}


def box_product_payload(plan, items: list[tuple]) -> dict:
    """O box vai para o Melhor Envio como um produto só (a caixa fechada), com o peso somado."""
    pkg = box_package(plan, items)
    return {"id": f"BOX-{plan.code}".upper()[:40], "width": pkg["width_cm"], "height": pkg["height_cm"],
            "length": pkg["length_cm"], "weight": float(Decimal(pkg["total_weight_g"]) / 1000),
            "insurance_value": me.cents_to_money(pkg["insurance_cents"] or 100), "quantity": 1}


def quote(cep: str, items: list[tuple], *, use_cache: bool = True, box=None) -> list[ShippingOption]:
    """items: (sku, quantidade, preço unitário em centavos). Devolve as opções válidas, da mais barata à mais cara.

    box: plano (Plan) quando o envio é um box do Club: os itens vão dentro da caixa, num volume só, com o peso
    da caixa vazia somado ao dos itens. Levanta MelhorEnvioError se a API falhar ou se faltar o CEP de origem.
    """
    destination = "".join(ch for ch in cep if ch.isdigit())
    origin = origin_cep()
    if len(origin) != 8:
        raise me.MelhorEnvioError("Cadastre o endereço de postagem (CEP de origem) em Configurações › Integrações.")
    products = ([box_product_payload(box, items)] if box is not None
                else [product_payload(sku, qty, price) for sku, qty, price in items])
    body = {"from": {"postal_code": origin}, "to": {"postal_code": destination},
            "products": products,
            "options": {"receipt": False, "own_hand": False}}
    key = "me-quote:" + hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
    raw = cache.get(key) if use_cache else None
    if raw is None:
        raw = me.get_client().calculate(body)
        cache.set(key, raw, QUOTE_CACHE_SECONDS)
    handling = int(get_setting("melhorenvio_handling_days") or 0)
    options = []
    for row in raw:
        if not isinstance(row, dict) or row.get("error") or not row.get("id"):
            continue
        price = row.get("custom_price") or row.get("price")
        if price in (None, ""):
            continue
        days = row.get("custom_delivery_time") or row.get("delivery_time")
        cents = me.money_to_cents(price)
        options.append(ShippingOption(
            id=int(row["id"]), name=str(row.get("name", "")), company=str((row.get("company") or {}).get("name", "")),
            picture=str((row.get("company") or {}).get("picture", "")), price_cents=cents, full_price_cents=cents,
            eta_days=(int(days) + handling) if days not in (None, "") else None,
            company_id=_int((row.get("company") or {}).get("id")),
            packages=row.get("packages") or ([row["volumes"]] if isinstance(row.get("volumes"), dict) else row.get("volumes") or []),
        ))
    options.sort(key=lambda o: (o.price_cents, o.eta_days or 99))
    return options


def pick(options: list[ShippingOption], service_id) -> ShippingOption | None:
    if not options:
        return None
    try:
        wanted = int(service_id) if service_id not in (None, "") else None
    except (TypeError, ValueError):
        wanted = None
    return next((o for o in options if o.id == wanted), options[0])
