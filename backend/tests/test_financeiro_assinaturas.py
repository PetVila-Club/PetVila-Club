"""Financeiro, etapa 3: precificação das assinaturas (boxes) por modalidade."""

from datetime import date

from apps.backoffice import fincalc, plan_pricing
from apps.backoffice.models import CostItem
from apps.catalog.models import SKU
from apps.plans.models import OfferVersion, Plan

FIRST = date.today().replace(day=1)


def _costs():
    CostItem.objects.create(name="Embalagem", category="packaging", kind="per_box", amount_cents=1100,
                            operation="subscriptions", starts_on=FIRST)
    CostItem.objects.create(name="Frete box", category="logistics", kind="per_shipment", amount_cents=1590,
                            operation="subscriptions", starts_on=FIRST)
    CostItem.objects.create(name="Imposto", category="taxes", kind="percent_revenue", rate_bp=400, starts_on=FIRST)
    CostItem.objects.create(name="Cartão", category="fees", kind="per_charge", value_format="composite", amount_cents=49,
                            rate_bp=249, payment_method="CREDIT_CARD", starts_on=FIRST)
    CostItem.objects.create(name="Pix", category="fees", kind="per_charge", amount_cents=79, payment_method="PIX",
                            starts_on=FIRST)
    CostItem.objects.create(name="Antecipação", category="fees", kind="per_charge", value_format="percent", rate_bp=150,
                            payment_method="CREDIT_CARD", is_optional=True, starts_on=FIRST)
    CostItem.objects.create(name="Notificação", category="fees", kind="per_charge", amount_cents=99, starts_on=FIRST)
    CostItem.objects.create(name="Nota", category="fiscal", kind="per_invoice", amount_cents=11, included_quantity=100,
                            starts_on=FIRST)
    CostItem.objects.create(name="Infra", category="tech", kind="fixed", operation="corporate", amount_cents=40000,
                            allocation_method="manual", allocation_subscriptions_bp=3000, starts_on=FIRST)


def test_breakdown_components_and_three_margins(seeded):
    _costs()
    care = Plan.objects.get(code="care")
    b = plan_pricing.plan_breakdown(care, price_cents=22990, product_cost_cents=7000, include_allocation=True,
                                    boxes_per_month=40)
    v = b["variable_costs"]
    assert v["Embalagem e outros por box"] == 1100 and v["Subsídio de frete"] == 1590
    assert v["Tributação"] == fincalc.apply_rate(22990, 400)
    assert v["Taxa de pagamento"] == fincalc.payment_fee(22990, fincalc.CostRule(49, 249))
    assert v["Notificações"] == 99 and v["Emissão fiscal"] == 11 and "Antecipação" not in v
    assert b["gross_margin_cents"] == 22990 - 7000
    assert b["contribution_cents"] == 22990 - 7000 - sum(v.values())
    assert b["allocated_fixed_cents"] == 300  # 30% de R$ 400 ÷ 40 boxes
    assert b["after_allocation_cents"] == b["contribution_cents"] - 300
    pix = plan_pricing.plan_breakdown(care, price_cents=22990, product_cost_cents=7000, payment_method="PIX",
                                      include_allocation=False)
    assert pix["variable_costs"]["Taxa de pagamento"] == 79 and pix["allocated_fixed_cents"] == 0
    ant = plan_pricing.plan_breakdown(care, price_cents=22990, product_cost_cents=7000, anticipation=True,
                                      include_allocation=False)
    assert ant["variable_costs"]["Antecipação"] == fincalc.anticipation_cost(22990, 150, 30)


def test_suggested_price_hits_target(seeded):
    _costs()
    care = Plan.objects.get(code="care")
    probe = plan_pricing.plan_breakdown(care, price_cents=10000, product_cost_cents=7000, include_allocation=False)
    price = plan_pricing.suggested_price(probe, 3500)
    at = plan_pricing.plan_breakdown(care, price_cents=price, product_cost_cents=7000, include_allocation=False)
    assert abs(at["contribution_margin"] - 0.35) < 0.001


def test_pricing_api_modalities_alerts_and_simulation(auth, staff):
    _costs()
    client = auth(staff["financeiro"])
    assert auth(staff["operacao"]).get("/api/v1/admin/pricing/plans/").status_code == 403
    overview = client.get("/api/v1/admin/pricing/plans/").json()
    assert {p["code"] for p in overview["plans"]} == {"happy", "essential", "care"}
    care = Plan.objects.get(code="care")
    data = client.post(f"/api/v1/admin/pricing/plans/{care.pk}/", {"commitment_months": 12}, format="json").json()
    offer = care.current_offer()
    assert data["params"]["price_cents"] == offer.price_for(12)
    anual = next(m for m in data["modalities"] if m["commitment_months"] == 12)
    assert anual["charges"] == 12 and anual["boxes"] == 12 and anual["invoices"] == 12
    assert anual["contract_total_cents"] == offer.price_for(12) * 12
    assert anual["discount_vs_monthly"] > 0
    low = client.post(f"/api/v1/admin/pricing/plans/{care.pk}/", {"price_cents": 2000}, format="json").json()
    assert any(a["level"] == "danger" for a in low["alerts"])
    skus = list(SKU.objects.filter(cost_cents__gt=0)[:2])
    sim = client.post(f"/api/v1/admin/pricing/plans/{care.pk}/", {
        "simulated_items": [{"sku_id": skus[0].pk, "quantity": 2}, {"sku_id": skus[1].pk, "quantity": 1}]},
        format="json").json()
    assert sim["product_cost_cents"] == skus[0].cost_cents * 2 + skus[1].cost_cents
    assert sim["params"]["cost_basis"] == "simulated"
    assert care.current_offer().price_for(12) == offer.price_for(12)  # nada publicado muda
    target = client.post("/api/v1/admin/pricing/plans/", {"target_margin_bp": 4000}, format="json").json()
    assert target["target_margin_bp"] == 4000
    # A meta nova chega na tela Boxes e preços (barra de margem da nova tabela de preços)
    from apps.backoffice import finance

    assert all(e["target_margin_bp"] == 4000 for e in finance.plan_economics())


def test_finance_proposes_offer_and_manager_approves(auth, staff):
    care = Plan.objects.get(code="care")
    fin = auth(staff["financeiro"])
    created = fin.post(f"/api/v1/admin/plans/{care.pk}/offers/", {"prices": {"1": 23990, "3": 22990, "6": 21990,
                                                                              "12": 20990}}, format="json")
    assert created.status_code == 201, created.json()
    oid = created.json()["id"]
    assert fin.post(f"/api/v1/admin/offers/{oid}/review/", {}, format="json").status_code == 200
    assert OfferVersion.objects.get(pk=oid).status == "in_review"
    assert fin.post(f"/api/v1/admin/offers/{oid}/approve/", {"note": "x"}, format="json").status_code == 403
    gestor = auth(staff["gestor"])
    assert gestor.post(f"/api/v1/admin/offers/{oid}/approve/", {"note": "Felipe"}, format="json").status_code == 200
    assert care.current_offer().pk != oid  # aprovar não publica
