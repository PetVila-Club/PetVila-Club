"""Cotação de frete pelo Melhor Envio para o checkout da loja e para a compra de etiqueta no /admin."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from decimal import Decimal

from django.core.cache import cache
from django.utils import timezone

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
    quoted_at: str = ""  # quando o Melhor Envio respondeu (a cotação pode vir do cache)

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
    products = ([box_product_payload(box, items)] if box is not None
                else [product_payload(sku, qty, price) for sku, qty, price in items])
    return _options(cep, products, use_cache=use_cache)


def _options(cep: str, products: list[dict], *, use_cache: bool) -> list[ShippingOption]:
    destination = "".join(ch for ch in cep if ch.isdigit())
    origin = origin_cep()
    if len(origin) != 8:
        raise me.MelhorEnvioError("Cadastre o endereço de postagem (CEP de origem) em Configurações › Integrações.")
    body = {"from": {"postal_code": origin}, "to": {"postal_code": destination},
            "products": products,
            "options": {"receipt": False, "own_hand": False}}
    key = "me-quote2:" + hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
    cached = cache.get(key) if use_cache else None
    if cached is None:
        cached = {"at": timezone.now().isoformat(), "rows": me.get_client().calculate(body)}
        cache.set(key, cached, QUOTE_CACHE_SECONDS)
    handling = int(get_setting("melhorenvio_handling_days") or 0)
    options = []
    for row in cached["rows"]:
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
            company_id=_int((row.get("company") or {}).get("id")), quoted_at=cached["at"],
            packages=row.get("packages") or ([row["volumes"]] if isinstance(row.get("volumes"), dict) else row.get("volumes") or []),
        ))
    options.sort(key=lambda o: (o.price_cents, o.eta_days or 99))
    return options


def insurance_cents(items: list[dict], prices: dict[int, int]) -> int:
    return sum(prices.get(i["sku_id"], 0) * i["quantity"] for i in items) or 100


def quote_volumes(cep: str, volumes: list[dict], prices: dict[int, int], *, use_cache: bool = True) -> list[ShippingOption]:
    """Cota os volumes já fechados (peso bruto e medidas externas de cada um), um envio por volume.

    volumes: dicionários de packing.Volume.as_dict() ou da conferência; prices: preço unitário em centavos por SKU.
    Cada volume vai como um produto só, o mesmo formato já usado na caixa do box. Correios, J&T e Loggi não aceitam
    vários volumes numa etiqueta, então cada volume tem a sua: o preço é a soma e o prazo, o do mais lento. Só
    aparecem serviços que atendem todos os volumes. Volumes iguais custam uma consulta só.
    """
    groups: dict[tuple, int] = {}
    for v in volumes:
        key = (float(v["length_cm"]), float(v["width_cm"]), float(v["height_cm"]), int(v["gross_weight_g"]),
               insurance_cents(v["items"], prices))
        groups[key] = groups.get(key, 0) + 1
    total: list[ShippingOption] | None = None
    for (length, width, height, weight, insurance), count in groups.items():
        options = _options(cep, [{"id": "VOLUME", "width": width, "height": height, "length": length,
                                  "weight": float(Decimal(weight) / 1000), "insurance_value": me.cents_to_money(insurance),
                                  "quantity": 1}], use_cache=use_cache)
        for o in options:
            o.price_cents *= count
            o.full_price_cents *= count
        if not options:
            return []
        if total is None:
            total = options
            continue
        by_id = {o.id: o for o in options}
        total = [o for o in total if o.id in by_id]
        for o in total:
            other = by_id[o.id]
            o.price_cents += other.price_cents
            o.full_price_cents += other.full_price_cents
            o.eta_days = max(o.eta_days, other.eta_days) if o.eta_days and other.eta_days else None
            o.quoted_at = min(o.quoted_at, other.quoted_at)
    return sorted(total or [], key=lambda o: (o.price_cents, o.eta_days or 99))


def quote_best(cep: str, plans: list, prices: dict[int, int]) -> tuple[list[ShippingOption], object]:
    """Cota as primeiras composições do motor e fica com a de menor frete + embalagem. Devolve (opções, composição)."""
    limit = max(1, int(get_setting("packing_quote_alternatives") or 1))
    best = None
    for index, plan in enumerate(plans):
        if index >= limit and best is not None:
            break
        if index >= limit + 3:
            break  # nenhuma das primeiras tem transportadora: não insiste indefinidamente
        try:
            options = quote_volumes(cep, [v.as_dict() for v in plan.volumes], prices)
        except me.MelhorEnvioError:
            if best is None:
                raise
            break
        if options:
            cost = options[0].price_cents + plan.packaging_cost_cents
            if best is None or cost < best[0]:
                best = (cost, options, plan)
    return (best[1], best[2]) if best else ([], plans[0])


def pick(options: list[ShippingOption], service_id) -> ShippingOption | None:
    if not options:
        return None
    try:
        wanted = int(service_id) if service_id not in (None, "") else None
    except (TypeError, ValueError):
        wanted = None
    return next((o for o in options if o.id == wanted), options[0])
