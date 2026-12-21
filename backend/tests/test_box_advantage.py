"""PDR Precificação estratégica, fase 2 (21/12/2026): vantagem comercial do box."""

import pytest

from apps.backoffice import box_advantage
from apps.backoffice.models import BoxAdvantageSnapshot
from apps.catalog.models import SKU
from apps.core.models import AuditLog
from apps.plans.models import Plan

BANDS = {"adequate_bp": 1500, "excellent_bp": 2000}


@pytest.mark.parametrize("pct,key", [
    (-0.0001, "critical"), (0.0, "attention"), (0.1499, "attention"), (0.15, "adequate"),
    (0.1999, "adequate"), (0.20, "excellent"), (None, "unknown"),
])
def test_classify_bands_without_overlap(pct, key):
    assert box_advantage.classify(pct, BANDS)["key"] == key


def test_economy_uses_store_value_as_base():
    e = box_advantage.economy(29990, 23990)
    assert e["saving_cents"] == 6000 and e["pct"] == round(6000 / 29990, 4)  # ~20%, não 25%


def test_product_prices_exclusives():
    row = {"price_cents": 1000, "member_price_cents": 800, "promo_price_cents": 700}
    assert box_advantage.product_prices({**row, "purpose": "box"}, member_on=True) == {
        "public": None, "member": None, "promo": None}  # exclusivo do box: sem valor inventado
    members = box_advantage.product_prices({**row, "purpose": "members"}, member_on=True)
    assert members["public"] is None and members["member"] == 800  # só entra para quem é elegível
    store = box_advantage.product_prices({**row, "purpose": "store_box"}, promo_active=True, member_on=True)
    assert store == {"public": 1000, "member": 800, "promo": 700}
    assert box_advantage.product_prices({**row, "purpose": "store_box"}, promo_active=False, member_on=False)["member"] == 1000


def _care():
    return Plan.objects.get(code="care")


def test_analyze_per_enabled_modality_and_ranges(seeded):
    care = _care()
    care.hidden_commitments = [12]
    care.save()
    a = box_advantage.analyze(care)
    months = [m["commitment_months"] for m in a["modalities"]]
    assert 12 not in months and 1 in months
    v = a["values"]
    assert v["public"]["min"] <= v["public"]["avg"] <= v["public"]["max"]
    assert v["cost"]["min"] <= v["cost"]["avg"] <= v["cost"]["max"]
    m = a["modalities"][0]
    pub = m["bases"]["public"]
    assert pub["pct"] == round((pub["value_cents"] - m["price_cents"]) / pub["value_cents"], 4)
    assert pub["worst"]["value_cents"] == v["public"]["min"] and pub["best"]["value_cents"] == v["public"]["max"]
    # frete separado: avulso = público + frete, e não é a base da classificação
    av = m["bases"]["avulso"]
    assert av["value_cents"] == pub["value_cents"] + av["shipping_cents"]
    # Meta de economia da modalidade = desconto dela na Regra de preço (Mensal 0%: pode empatar com o site).
    assert m["bands"]["adequate_bp"] == 0 and m["bands"]["source"] == "rule"
    assert m["level"] == box_advantage.classify(pub["pct"], m["bands"])
    assert m["required_store_value_cents"] == m["price_cents"]
    for x in a["modalities"]:
        assert x["bands"]["adequate_bp"] == {1: 0, 3: 500, 6: 1000, 12: 1500}[x["commitment_months"]]
    assert m["financial"]["gross_margin_cents"] == m["price_cents"] - v["cost"]["avg"]


def test_simulating_other_modality_does_not_use_monthly(seeded):
    care = _care()
    a = box_advantage.analyze(care, price_cents=9990, commitment_months=6)
    six = next(m for m in a["modalities"] if m["commitment_months"] == 6)
    one = next(m for m in a["modalities"] if m["commitment_months"] == 1)
    assert six["price_cents"] == 9990 and six.get("simulated")
    assert one["price_cents"] == care.current_offer().price_for(1)


def test_box_exclusive_makes_comparison_partial(seeded):
    from apps.plans.box_stock import composition_stock

    care = _care()
    lines = composition_stock(care.current_composition())["lines"]
    sku_id = next(r["sku_id"] for ls in lines for r in ls["products"] if r["sku_id"] in ls["basis_sku_ids"])
    SKU.objects.filter(pk=sku_id).update(purpose="box")
    b = box_advantage.analyze(care)
    assert b["values"]["partial"]["public"]
    assert b["values"]["exclusive_box_products"]
    assert any("parcial" in x["text"] for x in b["modalities"][0]["alerts"])


def test_simulated_composition_uses_exact_skus_for_cost_and_value(seeded):
    care = _care()
    skus = list(SKU.objects.filter(price_cents__gt=0, cost_cents__gt=0, purpose="store_box")[:2])
    items = [{"sku_id": skus[0].pk, "quantity": 2}, {"sku_id": skus[1].pk, "quantity": 1}]
    a = box_advantage.analyze(care, simulated_items=items)
    v = a["values"]
    assert v["public"]["avg"] == skus[0].price_cents * 2 + skus[1].price_cents
    assert v["cost"]["avg"] == skus[0].cost_cents * 2 + skus[1].cost_cents
    assert a["simulated"]


def test_worst_composition_alert_even_when_average_is_fine(seeded):
    care = _care()
    a = box_advantage.analyze(care)
    v = a["values"]
    price = (v["public"]["min"] + v["public"]["avg"]) // 2  # média positiva, pior caso negativo
    if v["public"]["min"] == v["public"]["avg"]:
        pytest.skip("composição do seed sem variação de preço")
    b = box_advantage.analyze(care, price_cents=price, commitment_months=1)
    m = next(x for x in b["modalities"] if x["commitment_months"] == 1)
    assert m["bases"]["public"]["pct"] > 0 and m["bases"]["public"]["worst"]["pct"] < 0
    assert any("pior composição" in x["text"] for x in m["alerts"])


def test_bands_global_and_per_plan_with_audit(seeded, auth, staff):
    care = _care()
    fin = auth(staff["financeiro"])
    assert auth(staff["operacao"]).post("/api/v1/admin/pricing/plans/", {"advantage_default": BANDS},
                                        format="json").status_code == 403
    r = fin.post("/api/v1/admin/pricing/plans/", {"advantage_default": {"adequate_bp": 1000, "excellent_bp": 1800},
                                                  "advantage_plans": {str(care.pk): {"adequate_bp": 500, "excellent_bp": 900}},
                                                  "reason": "teste"}, format="json")
    assert r.status_code == 200, r.json()
    assert r.json()["advantage_bands"]["default"] == {"adequate_bp": 1000, "excellent_bp": 1800}
    assert box_advantage.bands_for(care)["adequate_bp"] == 500
    assert box_advantage.bands_for(Plan.objects.exclude(pk=care.pk).first())["adequate_bp"] == 1000
    assert AuditLog.objects.filter(action="box_advantage_bands_changed").exists()
    bad = fin.post("/api/v1/admin/pricing/plans/", {"advantage_default": {"adequate_bp": 2500, "excellent_bp": 2000}},
                   format="json")
    assert bad.status_code == 400
    fin.post("/api/v1/admin/pricing/plans/", {"advantage_plans": {str(care.pk): None}}, format="json")
    assert box_advantage.bands_for(care)["source"] == "default"


def test_plan_detail_and_overview_carry_advantage(seeded, auth, staff):
    care = _care()
    fin = auth(staff["financeiro"])
    d = fin.post(f"/api/v1/admin/pricing/plans/{care.pk}/", {"commitment_months": 1}, format="json").json()
    assert d["advantage"]["modalities"] and "history" in d["advantage"]
    o = fin.get("/api/v1/admin/pricing/plans/").json()
    row = next(p for p in o["plans"] if p["id"] == care.pk)
    assert row["advantage"]["level"]["key"] in box_advantage.LEVELS


def test_snapshots_daily_one_per_plan(seeded):
    n = box_advantage.record_snapshots()
    assert n == Plan.objects.filter(is_active=True).count()
    box_advantage.record_snapshots()  # mesmo dia: atualiza
    assert BoxAdvantageSnapshot.objects.count() == n
    hist = box_advantage.history(_care())
    assert hist and hist[0]["modalities"]


def test_no_price_changes(seeded):
    before = list(SKU.objects.order_by("pk").values_list("price_cents", "member_price_cents", "promo_price_cents"))
    for plan in Plan.objects.all():
        box_advantage.analyze(plan)
    box_advantage.record_snapshots()
    assert before == list(SKU.objects.order_by("pk").values_list("price_cents", "member_price_cents", "promo_price_cents"))


def test_club_calculator_uses_public_value(seeded):
    from apps.backoffice.club_advantage import plans_value

    care = _care()
    row = next(p for p in plans_value() if p["code"] == "care")
    v = box_advantage.composition_values(care)
    expected = v["public"]["avg"] if not v["partial"]["public"] else None
    assert row["store_value_cents"] == expected
