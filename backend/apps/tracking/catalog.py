"""Catálogo da loja no formato de feed da Meta, gerado na hora a partir dos produtos: preço e estoque sempre atuais.

Só entram produtos físicos vendidos a qualquer pessoa. Os planos do Club ficam de fora: a Meta proíbe assinatura
digital em catálogo e não deixa claro o caso de caixa física por assinatura; a elegibilidade precisa ser confirmada
no Gerenciador de Comércio antes de incluir (docs/meta-ads.md).
"""

from __future__ import annotations

import csv
import io
import re
from collections import Counter, defaultdict
from urllib.parse import urljoin

from django.conf import settings
from django.utils import timezone

from apps.catalog.models import SKU, Category, CommercialStatus, SupplyMode
from apps.catalog.originals import hide_products

from .products import sku_content_id

COLUMNS = ["id", "title", "description", "availability", "condition", "price", "sale_price",
           "sale_price_effective_date", "link", "image_link", "brand", "gtin", "mpn", "item_group_id", "product_type",
           "size", "additional_variant_attribute"]
# "members" fica fora: só assinante compra, e o preço do anúncio precisa valer para quem clica.
OPEN_PURPOSES = ("store", "store_box")


def _site(path: str) -> str:
    return urljoin(settings.FRONTEND_URL.rstrip("/") + "/", path)


def _price(cents: int) -> str:
    return f"{cents / 100:.2f} BRL"


def _skus():
    """O que qualquer pessoa pode comprar na loja. Sem estoque continua no arquivo, como indisponível: tirar e pôr o
    item faria a Meta perder o histórico dele. Sob demanda marcado como Inativo saiu de venda e sai daqui."""
    qs = SKU.objects.filter(Category.store_visible_q("product__category__"), purpose__in=OPEN_PURPOSES, is_active=True,
                            product__is_active=True, sellable_in_store=True)
    qs = qs.exclude(supply_mode=SupplyMode.ON_DEMAND, commercial_status=CommercialStatus.INACTIVE)
    return (hide_products(qs, "product__").select_related("product__category__parent", "stock")
            .prefetch_related("product__images", "supplier_links").order_by("product__name", "pk"))


def _promo_period(sku) -> str:
    if not sku.promo_ends_at:
        return ""
    start = sku.promo_starts_at or timezone.now()
    return "/".join(timezone.localtime(d).isoformat(timespec="minutes") for d in (start, sku.promo_ends_at))


# Peso, volume, medida ou tamanho vão em "size". Sabor, cor e o resto, em "additional_variant_attribute".
_SIZE_RE = re.compile(r"(\d+([.,]\d+)?\s*(kg|g|mg|ml|l|cm|mm|m)\b.*|(tam(anho)?\.?\s*)?(pp|p|m|g|gg|xg|xgg|eg|\d{1,2}|único|"
                      r"unico|mini|pequeno|médio|medio|grande|gigante)(\s*[-/(,].*)?)", re.IGNORECASE)


def _variants(skus) -> dict[int, tuple[str, str]]:
    """(size, additional_variant_attribute) de cada SKU. A Meta pede o mesmo campo preenchido no grupo inteiro."""
    groups = defaultdict(list)
    for sku in skus:
        groups[sku.product_id].append((sku.pk, " ".join((sku.variant_name or sku.unit_description).split())))
    out = {}
    for group in groups.values():
        size = all(_SIZE_RE.fullmatch(label) for _pk, label in group)
        for pk, label in group:
            custom = f"Variante:{label.replace(':', ' ').replace(',', '.')}" if len(group) > 1 and label else ""
            out[pk] = (label, "") if size else ("", custom)
    return out


def _photo(sku):
    """A foto da variante, quando existe; senão, a principal do produto. É a mesma que a página abre."""
    return sku.image.url if sku.image else sku.product.picture


def items() -> list[tuple[SKU, dict]]:
    skus = [s for s in _skus() if not s.missing_sale_data()]
    variants = _variants(skus)
    out = []
    for sku in skus:
        product = sku.product
        promo = sku.promo_active()
        image = _photo(sku)
        description = (product.short_description or product.description or product.name).strip()
        size, custom = variants[sku.pk]
        out.append((sku, {
            "id": sku_content_id(sku.pk), "title": sku.display_name[:200], "description": " ".join(description.split())[:5000],
            "availability": "in stock" if sku.is_sellable() else "out of stock", "condition": "new",
            "price": _price(sku.price_cents), "sale_price": _price(sku.promo_price_cents) if promo else "",
            "sale_price_effective_date": _promo_period(sku) if promo else "",
            # ?sku= abre a página já nesta variante, com o preço e o estoque dela (ProductPage.tsx).
            "link": _site(f"/loja/{product.slug}?sku={sku.pk}"), "image_link": _site(image) if image else "",
            "brand": product.brand, "gtin": sku.gtin or "", "mpn": sku.code, "item_group_id": f"pvp-{product.pk}",
            "product_type": product.category.path if product.category_id else "", "size": size,
            "additional_variant_attribute": custom,
        }))
    return out


def rows() -> list[dict]:
    return [row for _sku, row in items()]


MIN_PIXELS = 500


def _photo_problem(sku) -> str:
    """A Meta pede JPG ou PNG com pelo menos 500 × 500 pixels. Lê só o cabeçalho do arquivo."""
    from PIL import Image

    gallery = [i.image for i in sku.product.images.all() if i.image]
    field = sku.image or (gallery[0] if gallery else sku.product.image)
    if not field:
        return ""
    try:
        with field.open("rb") as file, Image.open(file) as image:
            if image.format not in ("JPEG", "PNG"):
                return f"foto em {image.format} (a Meta pede JPG ou PNG)"
            if min(image.size) < MIN_PIXELS:
                return f"foto pequena ({image.width} × {image.height}; mínimo 500 × 500)"
    except Exception:  # noqa: BLE001 — arquivo ausente ou corrompido
        return "foto que não abre"
    return ""


def problems(sku, row: dict, repeated: set) -> list[str]:
    photo = _photo_problem(sku) if row["image_link"] else "sem foto (fica fora do arquivo)"
    out = [photo] if photo else []
    if not row["brand"]:
        out.append("sem marca")
    if (row["item_group_id"], row["size"], row["additional_variant_attribute"]) in repeated:
        out.append("variante com o mesmo nome de outra")
    return out


def _safe(value: str) -> str:
    """Texto que começa com sinal de fórmula não vira fórmula se alguém abrir o arquivo numa planilha."""
    return "'" + value if value[:1] in ("=", "+", "-", "@") else value


def csv_text() -> str:
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, COLUMNS)
    writer.writeheader()
    for row in rows():
        if row["image_link"]:  # sem foto a Meta recusa o item
            writer.writerow({k: _safe(v) for k, v in row.items()})
    return buffer.getvalue()


def summary() -> dict:
    found = items()
    names = Counter((r["item_group_id"], r["size"], r["additional_variant_attribute"]) for _s, r in found)
    repeated = {key for key, n in names.items() if n > 1}
    missing = [{"id": r["id"], "name": r["title"], "problems": p} for s, r in found if (p := problems(s, r, repeated))]
    return {"total": len(found), "ready": sum(bool(r["image_link"]) for _s, r in found),
            "in_stock": sum(r["availability"] == "in stock" and bool(r["image_link"]) for _s, r in found),
            "missing": missing[:200], "missing_total": len(missing)}
