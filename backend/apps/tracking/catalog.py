"""Catálogo da loja no formato de feed da Meta, gerado na hora a partir dos produtos: preço e estoque sempre atuais.

Só entram produtos físicos vendidos a qualquer pessoa. Os planos do Club ficam de fora: a Meta proíbe assinatura
digital em catálogo e não deixa claro o caso de caixa física por assinatura; a elegibilidade precisa ser confirmada
no Gerenciador de Comércio antes de incluir (docs/meta-ads.md).
"""

from __future__ import annotations

import csv
import io
from urllib.parse import urljoin

from django.conf import settings
from django.utils import timezone

from apps.catalog.models import SKU, Category
from apps.catalog.originals import hide_products

from .products import sku_content_id

COLUMNS = ["id", "title", "description", "availability", "condition", "price", "sale_price",
           "sale_price_effective_date", "link", "image_link", "brand", "gtin", "mpn", "item_group_id", "product_type",
           "size"]
# "members" fica fora: só assinante compra, e o preço do anúncio precisa valer para quem clica.
OPEN_PURPOSES = ("store", "store_box")


def _site(path: str) -> str:
    return urljoin(settings.FRONTEND_URL.rstrip("/") + "/", path)


def _price(cents: int) -> str:
    return f"{cents / 100:.2f} BRL"


def _skus():
    qs = SKU.objects.filter(Category.store_visible_q("product__category__"), purpose__in=OPEN_PURPOSES, is_active=True,
                            product__is_active=True, sellable_in_store=True)
    return (hide_products(qs, "product__").select_related("product__category__parent", "stock")
            .prefetch_related("product__images", "supplier_links").order_by("product__name", "pk"))


def _promo_period(sku) -> str:
    if not sku.promo_ends_at:
        return ""
    start = sku.promo_starts_at or timezone.now()
    return "/".join(timezone.localtime(d).isoformat(timespec="minutes") for d in (start, sku.promo_ends_at))


def rows() -> list[dict]:
    out = []
    for sku in _skus():
        product = sku.product
        if sku.missing_sale_data():
            continue
        promo = sku.promo_active()
        image = product.picture
        description = (product.short_description or product.description or product.name).strip()
        out.append({
            "id": sku_content_id(sku.pk), "title": sku.display_name[:200], "description": " ".join(description.split())[:5000],
            "availability": "in stock" if sku.is_sellable() else "out of stock", "condition": "new",
            "price": _price(sku.price_cents), "sale_price": _price(sku.promo_price_cents) if promo else "",
            "sale_price_effective_date": _promo_period(sku) if promo else "",
            "link": _site(f"/loja/{product.slug}"), "image_link": _site(image) if image else "",
            "brand": product.brand, "gtin": sku.gtin or "", "mpn": sku.code, "item_group_id": f"pvp-{product.pk}",
            "product_type": product.category.path if product.category_id else "", "size": sku.variant_name,
        })
    return out


def problems(row: dict) -> list[str]:
    out = []
    if not row["image_link"]:
        out.append("sem foto")
    if not row["brand"]:
        out.append("sem marca")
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
    items = rows()
    missing = [{"id": r["id"], "name": r["title"], "problems": p} for r in items if (p := problems(r))]
    return {"total": len(items), "ready": sum(bool(r["image_link"]) for r in items),
            "in_stock": sum(r["availability"] == "in stock" and bool(r["image_link"]) for r in items),
            "missing": missing[:200], "missing_total": len(missing)}
