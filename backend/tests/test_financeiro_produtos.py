"""Financeiro, etapa 4: precificação de produtos da loja, promoção no checkout e propostas de preço."""

from datetime import date, timedelta

import pytest
from django.utils import timezone

from apps.backoffice import fincalc, product_pricing
from apps.backoffice.models import CostItem, PriceProposal
from apps.catalog.models import SKU
from apps.orders.pricing import recurring_discount_rate, recurring_unit_price, unit_price

FIRST = date.today().replace(day=1)


def _costs():
    CostItem.objects.create(name="Imposto", category="taxes", kind="percent_revenue", rate_bp=400, starts_on=FIRST)
    CostItem.objects.create(name="Cartão", category="fees", kind="per_charge", value_format="composite", amount_cents=49,
                            rate_bp=249, payment_method="CREDIT_CARD", starts_on=FIRST)
    CostItem.objects.create(name="Embalagem pedido", category="packaging", kind="per_order", amount_cents=300,
                            operation="store", starts_on=FIRST)
    # custo só das assinaturas não entra na loja
    CostItem.objects.create(name="Embalagem box", category="packaging", kind="per_box", amount_cents=1100,
                            operation="subscriptions", starts_on=FIRST)


def _sku():
    return SKU.objects.filter(price_cents__gt=0, cost_cents__gt=0, product__is_originals=False).select_related(
        "product__category").first()


def test_unit_breakdown_and_price_for_target(seeded):
    _costs()
    b = product_pricing.unit_breakdown(price_cents=5000, cost_cents=2000, per_order_units=2)
    v = b["variable_costs"]
    assert v["Tributação"] == 200
    assert v["Taxa de pagamento"] == fincalc.apply_rate(5000, 249) + fincalc.round_cents(49 / 2)
    assert v["Custos por pedido (rateados)"] == 150
    assert b["contribution_cents"] == 5000 - 2000 - sum(v.values())
    price = product_pricing.price_for(b, 3500)
    at = product_pricing.unit_breakdown(price_cents=price, cost_cents=2000, per_order_units=2)
    assert abs(at["contribution_margin"] - 0.35) < 0.001


def test_promo_price_in_checkout_only_in_period_and_not_in_recurring(seeded):
    sku = _sku()
    full = sku.price_cents
    sku.promo_price_cents = full - 500
    sku.promo_starts_at = timezone.now() - timedelta(hours=1)
    sku.promo_ends_at = timezone.now() + timedelta(days=1)
    sku.save()
    assert sku.promo_active() and unit_price(sku, False) == full - 500
    sku.product.is_recurring_food = True
    # a ração recorrente parte do preço cheio, sem a promoção
    assert recurring_unit_price(sku, False) == full - round(full * recurring_discount_rate())
    sku.promo_ends_at = timezone.now() - timedelta(minutes=1)
    assert not sku.promo_active() and unit_price(sku, False) == full


def test_category_target_overrides_default_and_alerts(seeded, auth, staff):
    _costs()
    sku = _sku()
    cat = sku.product.category
    client = auth(staff["financeiro"])
    assert auth(staff["operacao"]).get("/api/v1/admin/pricing/products/").status_code == 403
    r = client.post("/api/v1/admin/pricing/products/", {"target_bp": 4000, "min_bp": 1000,
                                                        "categories": [{"id": cat.pk, "margin_target_bp": 9000,
                                                                        "margin_min_bp": 2000}]}, format="json")
    assert r.status_code == 200
    row = next(x for x in r.json()["rows"] if x["id"] == sku.pk)
    assert row["target_bp"] == 9000 and row["target_source"] == "category"
    assert any("meta" in a["text"] for a in row["alerts"])
    bad = client.post("/api/v1/admin/pricing/products/", {"categories": [{"id": cat.pk, "margin_target_bp": 1000,
                                                                          "margin_min_bp": 2000}]}, format="json")
    assert bad.status_code == 400


def test_min_price_blocks_direct_edit(seeded, auth, staff):
    sku = _sku()
    sku.min_price_cents = sku.price_cents
    sku.save()
    r = auth(staff["gestor"]).patch(f"/api/v1/admin/skus/{sku.pk}/", {"price_cents": sku.price_cents - 1}, format="json")
    assert r.status_code == 400


def test_proposal_flow_financeiro_proposes_gestor_publishes(seeded, auth, staff):
    _costs()
    sku = _sku()
    old = sku.price_cents
    fin, gestor = auth(staff["financeiro"]), auth(staff["gestor"])
    sim = fin.post(f"/api/v1/admin/pricing/products/{sku.pk}/simulate/", {"price_cents": old + 1000}, format="json").json()
    assert sim["points"][0]["price_cents"] == old + 1000 and not sim["errors"]
    SKU.objects.filter(pk=sku.pk).update(cost_cents=sku.cost_cents)
    r = fin.post("/api/v1/admin/pricing/proposals/", {"sku": sku.pk, "price_cents": old + 1000, "reason": "custo subiu",
                                                      "submit": True}, format="json")
    assert r.status_code == 201, r.json()
    pid = r.json()["id"]
    assert r.json()["status"] == "in_review"
    sku.refresh_from_db()
    assert sku.price_cents == old  # nada muda antes de publicar
    assert fin.post(f"/api/v1/admin/pricing/proposals/{pid}/approve/").status_code == 403
    assert gestor.post(f"/api/v1/admin/pricing/proposals/{pid}/publish/").status_code == 400  # precisa aprovar
    assert gestor.post(f"/api/v1/admin/pricing/proposals/{pid}/approve/").status_code == 200
    assert gestor.post(f"/api/v1/admin/pricing/proposals/{pid}/publish/").status_code == 200
    sku.refresh_from_db()
    assert sku.price_cents == old + 1000
    p = PriceProposal.objects.get(pk=pid)
    assert p.status == "published" and p.current["price_cents"] == old and p.published_by is not None


def test_proposal_rejected_when_prices_changed_meanwhile(seeded, auth, staff):
    sku = _sku()
    gestor = auth(staff["gestor"])
    pid = gestor.post("/api/v1/admin/pricing/proposals/", {"sku": sku.pk, "price_cents": sku.price_cents + 500,
                                                           "reason": "teste"}, format="json").json()["id"]
    gestor.post(f"/api/v1/admin/pricing/proposals/{pid}/approve/")
    SKU.objects.filter(pk=sku.pk).update(price_cents=sku.price_cents + 1)
    r = gestor.post(f"/api/v1/admin/pricing/proposals/{pid}/publish/")
    assert r.status_code == 400
    assert gestor.post(f"/api/v1/admin/pricing/proposals/{pid}/reject/", {"note": ""}, format="json").status_code == 400


@pytest.mark.parametrize("values,ok", [
    ({"price_cents": 1000, "member_price_cents": 1200}, False),
    ({"price_cents": 1000, "promo_price_cents": 1000}, False),
    ({"price_cents": 1000, "promo_price_cents": 800, "min_price_cents": 900}, False),
    ({"price_cents": 1000, "member_price_cents": 900, "promo_price_cents": 850, "min_price_cents": 800}, True),
])
def test_validate_prices(values, ok):
    assert (not product_pricing.validate_prices(values, 500)) is ok
