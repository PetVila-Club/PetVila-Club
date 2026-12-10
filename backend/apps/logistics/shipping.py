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

    @property
    def label(self) -> str:
        return f"{self.company} {self.name}".strip()

    def as_dict(self) -> dict:
        return {"id": self.id, "name": self.name, "company": self.company, "picture": self.picture,
                "label": self.label, "price_cents": self.price_cents, "full_price_cents": self.full_price_cents,
                "eta_days": self.eta_days, "free": self.free}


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


def quote(cep: str, items: list[tuple], *, use_cache: bool = True) -> list[ShippingOption]:
    """items: (sku, quantidade, preço unitário em centavos). Devolve as opções válidas, da mais barata à mais cara.

    Levanta MelhorEnvioError se a API falhar ou se faltar o CEP de origem.
    """
    destination = "".join(ch for ch in cep if ch.isdigit())
    origin = origin_cep()
    if len(origin) != 8:
        raise me.MelhorEnvioError("Cadastre o endereço de postagem (CEP de origem) em Configurações › Integrações.")
    body = {"from": {"postal_code": origin}, "to": {"postal_code": destination},
            "products": [product_payload(sku, qty, price) for sku, qty, price in items],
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


def apply_free_shipping(options: list[ShippingOption], merchandise_cents: int) -> None:
    threshold = int(get_setting("melhorenvio_free_shipping_above_cents") or 0)
    if threshold and options and merchandise_cents >= threshold:
        options[0].price_cents = 0
        options[0].free = True


def pick(options: list[ShippingOption], service_id) -> ShippingOption | None:
    if not options:
        return None
    try:
        wanted = int(service_id) if service_id not in (None, "") else None
    except (TypeError, ValueError):
        wanted = None
    return next((o for o in options if o.id == wanted), options[0])
