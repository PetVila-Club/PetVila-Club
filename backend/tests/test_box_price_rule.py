"""Regra "preço fixo, caixa mais cheia" (decisão do Felipe, 21/12/2026): tudo editável no /admin."""

from apps.backoffice import box_price_rule
from apps.plans.models import Plan

URL = "/api/v1/admin/pricing/plans/"


def test_price_90_never_gives_less_discount_than_promised():
    assert box_price_rule.price_90(14990 * 0.96) == 14390
    assert box_price_rule.price_90(18990 * 0.93) == 17590
    assert box_price_rule.price_90(16990 * 0.90) == 15290
    assert box_price_rule.price_90(15290) == 15290


def test_rule_is_editable_by_finance_and_audited(auth, staff):
    from apps.core.models import AuditLog

    data = auth(staff["financeiro"]).get(URL).json()
    assert data["price_rule"] == box_price_rule.DEFAULT
    new = {"discount_bp": {"1": 0, "3": 400, "6": 900, "12": 1400}, "excellent_extra_bp": 500,
           "min_contribution_cents": 1500, "max_purchase_bp": 4500, "fill_by_value": True, "fill_max_over_bp": 1200,
           "fill_max_items": 6}
    res = auth(staff["financeiro"]).post(URL, {"price_rule": new, "reason": "teste"}, format="json")
    assert res.status_code == 200, res.content
    assert res.json()["price_rule"] == new
    assert AuditLog.objects.filter(action="box_price_rule_changed").exists()
    for key, value in (("fill_max_over_bp", -1), ("fill_max_items", 0), ("fill_max_items", 40)):
        assert auth(staff["financeiro"]).post(URL, {"price_rule": {key: value}}, format="json").status_code == 400
    # Escada não pode encolher com o prazo; curadoria não edita.
    bad = auth(staff["financeiro"]).post(URL, {"price_rule": {"discount_bp": {"3": 900, "6": 700}}}, format="json")
    assert bad.status_code == 400
    assert auth(staff["curador"]).post(URL, {"price_rule": {"min_contribution_cents": 0}}, format="json").status_code == 403


def test_box_price_comes_from_items_in_the_store_minus_discount(auth, staff):
    care = Plan.objects.get(code="care")
    offer = care.current_offer()
    before = {m: offer.price_for(m) for m in (1, 3, 6, 12)}
    rule = auth(staff["financeiro"]).post(f"{URL}{care.pk}/", {}, format="json").json()["price_rule"]
    store = rule["store_value_cents"]
    # Desconto direto sobre a soma dos itens, sem acumular: Mensal 0% (empata), 5%, 10% e 15%.
    assert [m["suggested_cents"] for m in rule["modalities"]] == [
        box_price_rule.price_90(store * (10000 - d) / 10000) for d in (0, 500, 1000, 1500)]
    assert rule["mensal_cents"] == rule["modalities"][0]["suggested_cents"] <= store
    assert [round(m["store_discount"] * 100) >= d for m, d in zip(rule["modalities"], (0, 5, 10, 15))] == [True] * 4
    assert rule["closes"] == all(not m["below_floor"] for m in rule["modalities"])
    # Nada muda sozinho: a oferta publicada segue igual.
    assert {m: care.current_offer().price_for(m) for m in (1, 3, 6, 12)} == before


def test_rule_says_how_much_store_value_is_missing_when_floor_fails(auth, staff):
    care = Plan.objects.get(code="care")
    rule = dict(box_price_rule.DEFAULT, min_contribution_cents=500000)  # trava impossível
    out = box_price_rule.plan_rule(care, rule=rule)
    assert out["closes"] is False
    assert out["store_value_needed_cents"] > out["store_value_cents"]
    assert out["cost_reduction_needed_cents"] > 0
    # Com o valor na loja pedido, a pior modalidade chega na trava (mesmo custo).
    values = {"cost": {"avg": out["product_cost_cents"]}, "public": {"avg": out["store_value_needed_cents"] + 200},
              "partial": {}, "lines": [], "exclusive_box_products": []}
    again = box_price_rule.plan_rule(care, rule=dict(rule), values=values)
    worst = min(m["after_variable_cents"] for m in again["modalities"])
    assert worst >= rule["min_contribution_cents"] - 300  # tolerância do arredondamento em ,90


def test_composition_panel_applies_floor_and_purchase_cap(auth, staff):
    from apps.catalog.models import SKU

    care = Plan.objects.get(code="care")
    comp = care.current_composition()
    sku = SKU.objects.filter(box_slots__composition=comp).first() or SKU.objects.filter(
        product__category__in=comp.ordered_lines()[0].matching_category_ids(), purpose__in=("store", "store_box")).first()
    SKU.objects.filter(pk=sku.pk).update(cost_cents=int(sku.price_cents * 0.8), purpose="store_box")
    fin = auth(staff["financeiro"]).get(f"/api/v1/admin/composition-stock/{comp.pk}/").json()["finance"]
    assert any(e["sku_id"] == sku.pk for e in fin["expensive_products"])
    assert any("teto de compra" in a["text"] for a in fin["alerts"])
    assert fin["rule_price"]["mensal_cents"] is not None
    pr = fin["estimated"]["price_range"]
    assert pr["contribution_floor_cents"] is not None and pr["floor_cents"] >= pr["contribution_floor_cents"]
