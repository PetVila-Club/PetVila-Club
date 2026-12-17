"""Preço promocional na loja: "de R$ X por R$ Y" no card, na página do produto e no carrinho."""

from datetime import timedelta

from django.utils import timezone

from apps.catalog.models import SKU
from apps.orders.pricing import promo_off_pct


def _promo_sku(off=500, ends_in=timedelta(days=3)):
    sku = SKU.objects.filter(price_cents__gt=1000, is_active=True, product__is_active=True,
                             product__is_originals=False).select_related("product").first()
    sku.promo_price_cents = sku.price_cents - off
    sku.promo_starts_at = timezone.now() - timedelta(hours=1)
    sku.promo_ends_at = timezone.now() + ends_in
    sku.min_price_cents = None
    sku.save()
    return sku


def _product(api, slug):
    return api.get(f"/api/v1/catalog/products/{slug}/").json()


def test_off_pct_never_rounds_up():
    assert promo_off_pct(1000, 800) == 20
    assert promo_off_pct(999, 800) == 19  # 19,9% vira 19%
    assert promo_off_pct(1000, 1000) == 0


def test_store_shows_promo_with_list_price(seeded, api):
    sku = _promo_sku()
    data = _product(api, sku.product.slug)
    promo = data["promo"]
    assert promo["list_price_cents"] == sku.price_cents
    assert promo["price_cents"] == sku.promo_price_cents
    assert promo["off_pct"] == promo_off_pct(sku.price_cents, sku.promo_price_cents)
    assert promo["ends_at"]
    s = next(x for x in data["skus"] if x["id"] == sku.id)
    assert s["promo_applied"] and s["price_cents"] == sku.promo_price_cents and s["list_price_cents"] == sku.price_cents
    assert s["promo_ends_at"]
    listing = api.get("/api/v1/catalog/products/", {"q": sku.product.name}).json()
    items = listing["results"] if isinstance(listing, dict) else listing
    assert any(p["slug"] == sku.product.slug and p["promo"] for p in items)


def test_no_promo_outside_period(seeded, api):
    sku = _promo_sku()
    sku.promo_ends_at = timezone.now() - timedelta(minutes=1)
    sku.save()
    data = _product(api, sku.product.slug)
    assert data["promo"] is None
    assert not next(x for x in data["skus"] if x["id"] == sku.id)["promo_applied"]


def test_quote_line_marks_promo(seeded, api):
    sku = _promo_sku()
    r = api.post("/api/v1/checkout/quote/", {"items": [{"sku_id": sku.id, "quantity": 2}], "cep": "01310100"}, format="json")
    assert r.status_code == 200, r.content
    line = r.json()["lines"][0]
    assert line["promo_applied"] and line["unit_price_cents"] == sku.promo_price_cents
    assert line["list_price_cents"] == sku.price_cents and line["promo_ends_at"]


def test_promo_showcase_lists_only_products_on_promo(seeded, api):
    """Vitrine de Promoções (/promocoes): a loja pede ?promo=1 e só vêm produtos com promoção vigente."""
    assert api.get("/api/v1/catalog/products/?promo=1").json() == []
    sku = _promo_sku()
    slugs = [p["slug"] for p in api.get("/api/v1/catalog/products/?promo=1").json()]
    assert slugs == [sku.product.slug]

    # Promoção que já acabou ou ainda não começou sai da vitrine sozinha.
    sku.promo_ends_at = timezone.now() - timedelta(minutes=1)
    sku.save()
    assert api.get("/api/v1/catalog/products/?promo=1").json() == []
    sku.promo_starts_at = timezone.now() + timedelta(days=1)
    sku.promo_ends_at = timezone.now() + timedelta(days=3)
    sku.save()
    assert api.get("/api/v1/catalog/products/?promo=1").json() == []


def test_promo_banner_section(seeded, api):
    from apps.backoffice.models import HomeBanner

    HomeBanner.objects.create(name="Promo", section="promocoes", title="Promoções da Vila", cta_label="Ver", cta_url="/promocoes",
                              visual="none")
    res = api.get("/api/v1/store/banners/?section=promocoes").json()
    assert [b["title"] for b in res["banners"]] == ["Promoções da Vila"]
