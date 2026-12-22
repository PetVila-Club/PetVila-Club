"""Inteligência financeira da composição do box (PDR complementar, 21/12/2026)."""

from apps.backoffice import box_composition
from apps.catalog.models import SKU
from apps.plans import box_stock
from apps.plans import services as plan_services
from apps.plans.models import Plan


def _care():
    care = Plan.objects.get(code="care")
    return care, care.current_composition()


def _line(comp, label):
    return next(line for line in comp.ordered_lines() if line.label == label)


def _url(comp):
    return f"/api/v1/admin/composition-stock/{comp.pk}/"


def test_matrix_crosses_profitability_and_advantage():
    m = box_composition.matrix
    assert m(2000, 0.20, floor_cents=1000, adequate_bp=1500)["key"] == "ideal"
    assert m(2000, 0.05, floor_cents=1000, adequate_bp=1500)["key"] == "review_value"
    assert m(500, 0.20, floor_cents=1000, adequate_bp=1500)["key"] == "review_costs"
    assert m(-100, -0.2, floor_cents=1000, adequate_bp=1500)["key"] == "critical"
    assert m(None, 0.2, floor_cents=1000, adequate_bp=1500)["key"] == "unknown"
    # Limites inclusivos; Mensal (meta 0%) empatado com o site conta como adequado.
    assert m(1000, 0.15, floor_cents=1000, adequate_bp=1500)["key"] == "ideal"
    assert m(1000, 0.0, floor_cents=1000, adequate_bp=0)["key"] == "ideal"


def test_panel_comes_with_the_stock_view_and_uses_the_box_budget(auth, staff):
    care, comp = _care()
    data = auth(staff["financeiro"]).get(_url(comp)).json()
    fin = data["finance"]
    assert fin["budget"]["total_cents"] == care.max_cost_cents
    assert fin["current_view"] == "estimated" and fin["planned"] is None
    # Conta na modalidade de maior desconto (Anual), com o preço pela regra (itens na loja − 15%).
    assert fin["modality"]["commitment_months"] == 12 and fin["modality"]["discount_bp"] == 1500
    est = fin["estimated"]
    assert est["cost_cents"] == fin["budget"]["used_cents"]
    assert est["method"].startswith("Média simples")
    ev = est["evaluation"]
    assert ev["price_cents"] == fin["modality"]["price_cents"] <= est["store_value_cents"] * 0.85
    assert ev["economy"] >= 0.15 and ev["status"]["advantage_ok"] is True
    assert ev["gross_margin_cents"] == ev["price_cents"] - est["cost_cents"]
    # Margem após custos variáveis sai do mesmo cálculo do Preço dos boxes.
    assert ev["after_variable_cents"] < ev["gross_margin_cents"]
    assert ev["status"]["key"] in {"ideal", "review_value", "review_costs", "critical"}
    assert any("média simples" in a["text"] for a in fin["alerts"])
    # Sugestão de divisão do orçamento: soma igual ao orçamento do box, nada gravado.
    sug = fin["budget"]["suggested"]
    assert sum(sug.values()) == care.max_cost_cents
    assert all(line.budget_cents is None for line in comp.ordered_lines())
    assert data["can_edit_budget"] is True and data["can_edit"] is False


def test_line_budgets_compensate_and_respect_the_box_budget(auth, staff):
    care, comp = _care()
    care.max_cost_cents = 10000
    care.save(update_fields=["max_cost_cents"])
    lines = comp.ordered_lines()
    est = {ls["line_id"]: ls["cost_cents"] for ls in box_stock.composition_stock(comp)["lines"]}
    first, others = lines[0], lines[1:]
    # Vaga 1 com meta R$ 1 abaixo do custo; as outras com folga: compensa, status pelo total.
    budgets = {str(first.pk): est[first.pk] - 100}
    budgets.update({str(line.pk): est[line.pk] + 500 for line in others})
    assert sum(budgets.values()) <= care.max_cost_cents
    client = auth(staff["financeiro"])
    res = client.put(_url(comp), {"budgets": budgets}, format="json")
    assert res.status_code == 200, res.content
    fin = res.json()["finance"]
    row = next(r for r in fin["lines"] if r["line_id"] == first.pk)
    assert row["over_budget"] is True and row["diff_cents"] == 100
    assert fin["budget"]["within"] is True
    assert fin["budget"]["lines_over"] == [first.display_name]
    assert any("compensado" in a["text"] for a in fin["alerts"])

    # A soma das vagas não pode passar do orçamento do box.
    too_much = {str(first.pk): care.max_cost_cents + 1}
    assert client.put(_url(comp), {"budgets": too_much}, format="json").status_code == 400
    # Curadoria não mexe no orçamento.
    assert auth(staff["curador"]).put(_url(comp), {"budgets": budgets}, format="json").status_code == 403

    # O orçamento segue a vaga no novo rascunho.
    draft = plan_services.clone_composition(comp, staff["gestor"])
    assert draft.lines.get(label=first.label).budget_cents == est[first.pk] - 100


def test_planned_distribution_uses_weighted_average(auth, staff):
    care, comp = _care()
    line = _line(comp, "Cuidado e bem-estar")
    skus = list(SKU.objects.filter(pk__in=[r["sku_id"] for r in box_stock.line_stock(line)["products"]])
                .order_by("cost_cents"))[:2]
    a, b = skus
    assert a.cost_cents != b.cost_cents
    planned = {str(line.pk): {str(a.pk): 10, str(b.pk): 30}}
    expected = int((a.cost_cents * 10 + b.cost_cents * 30) / 40 + 0.5)  # arredonda meio para cima

    # Prévia: recalcula sem gravar.
    client = auth(staff["curador"])
    prev = client.post(_url(comp), {"planned": planned}, format="json").json()
    assert prev["preview"] is True
    ls = next(x for x in prev["lines"] if x["line_id"] == line.pk)
    assert ls["planned_unit_cost_cents"] == expected and ls["planned_units"] == 40
    row = next(r for r in prev["finance"]["lines"] if r["line_id"] == line.pk)
    assert row["method"] == "weighted" and row["cost_cents"] == expected * line.quantity
    assert prev["finance"]["current_view"] == "planned"
    assert prev["finance"]["planned"]["cost_cents"] is not None
    line.refresh_from_db()
    assert line.planned_units == {}

    # Gravado, vira a visão da tela; a média simples segue na estimada.
    saved = client.put(_url(comp), {"planned": planned}, format="json").json()
    line.refresh_from_db()
    assert line.planned_units == {str(a.pk): 10, str(b.pk): 30}
    fin = saved["finance"]
    assert fin["current_view"] == "planned" and fin["budget"]["view"] == "planned"
    assert fin["estimated"]["method"].startswith("Média simples")
    # Produto fora da vaga não entra na distribuição.
    other = SKU.objects.get(product__slug="chips-peixe")
    bad = client.put(_url(comp), {"planned": {str(line.pk): {str(other.pk): 5}}}, format="json")
    assert bad.status_code == 400


def test_preview_of_product_choice_recalculates_without_saving(auth, staff):
    care, comp = _care()
    line = _line(comp, "Cuidado e bem-estar")
    products = box_stock.line_stock(line)["products"]
    cheapest = min(products, key=lambda r: r["cost_cents"])
    client = auth(staff["curador"])
    base = client.get(_url(comp)).json()["finance"]
    prev = client.post(_url(comp), {"choices": {str(line.pk): [cheapest["sku_id"]]}}, format="json").json()
    assert prev["finance"]["estimated"]["cost_cents"] <= base["estimated"]["cost_cents"]
    assert list(line.skus.all()) == []


def test_price_range_flags_floor_above_ceiling(auth, staff):
    care, _ = _care()
    # Custo alto e valor na loja baixo: o piso passa do teto.
    pr = box_composition.price_range(care, cost_cents=20000, store_value_cents=10000)
    assert pr["floor_cents"] > pr["ceiling_cents"] and pr["compatible"] is False
    assert pr["ceiling_cents"] == 8500  # Anual: 15% de desconto sobre R$ 100
    assert box_composition.price_range(care, cost_cents=20000, store_value_cents=10000, months=1)["ceiling_cents"] == 10000
    ok = box_composition.price_range(care, cost_cents=1000, store_value_cents=50000)
    assert ok["compatible"] is True


def test_panel_never_changes_prices_or_stock(auth, staff):
    from apps.inventory.models import StockLevel

    care, comp = _care()
    before_prices = list(SKU.objects.order_by("pk").values_list("price_cents", "member_price_cents", "cost_cents"))
    before_stock = list(StockLevel.objects.order_by("pk").values_list("physical", "reserved"))
    offer_prices = {m: care.current_offer().price_for(m) for m in (1, 3, 6, 12)}
    client = auth(staff["gestor"])
    client.get(_url(comp))
    client.post(_url(comp), {"planned": {}}, format="json")
    assert list(SKU.objects.order_by("pk").values_list("price_cents", "member_price_cents", "cost_cents")) == before_prices
    assert list(StockLevel.objects.order_by("pk").values_list("physical", "reserved")) == before_stock
    assert {m: care.current_offer().price_for(m) for m in (1, 3, 6, 12)} == offer_prices


# ---------------------------------------------------------------- realizada e consolidado (PR B)


def _closed_care_kit(auth, api, tutor, staff):
    from apps.curation import services as curation
    from apps.curation.models import CycleKit

    from .test_three_boxes_curation import _paid_cycle

    cycle = _paid_cycle(auth, api, tutor)
    kit = CycleKit.objects.filter(cycle=cycle).first() or curation.generate_kit(cycle)
    curation.approve_kit(kit, actor=staff["gestor"], note="ok")
    return curation.close_kit(kit, actor=staff["operacao"])


def test_closing_a_kit_freezes_store_prices(auth, api, tutor, staff):
    kit = _closed_care_kit(auth, api, tutor, staff)
    lines = list(kit.active_lines.select_related("sku"))
    assert lines and all(line.prices_frozen_at for line in lines)
    for line in lines:
        if line.sku.purpose in ("store", "store_box"):
            assert line.unit_public_cents == line.sku.price_cents
        assert line.unit_member_cents is None or line.unit_member_cents <= line.sku.price_cents
    assert all("unit_public_cents" in row for row in kit.snapshot["lines"])


def test_realized_month_keeps_closing_values_and_sums_in_reais(auth, api, tutor, staff):
    from django.utils import timezone

    kit = _closed_care_kit(auth, api, tutor, staff)
    care = Plan.objects.get(code="care")
    month = timezone.localdate().strftime("%Y-%m")
    url = f"/api/v1/admin/pricing/plans/{care.pk}/month/?month={month}"
    data = auth(staff["financeiro"]).get(url).json()
    assert data["kind"] == "realized" and len(data["kits"]) == 1
    row = data["kits"][0]
    expected_cost = sum(line.unit_cost_cents * line.quantity for line in kit.active_lines)
    expected_value = sum((line.unit_public_cents or 0) * line.quantity for line in kit.active_lines)
    assert row["product_cost_cents"] == expected_cost
    assert row["price_cents"] == kit.cycle.price_cents
    assert row["store_value_cents"] == (expected_value or None)
    assert row["current_prices"] is False
    t = data["totals"]
    assert t["boxes"] == 1 and t["revenue_cents"] == kit.cycle.price_cents
    assert t["gross_margin_cents"] == t["revenue_cents"] - t["product_cost_cents"]
    assert t["status"]["key"] in {"ideal", "review_value", "review_costs", "critical", "unknown"}

    # Preço do produto muda depois do fechamento: o box montado continua com o valor do fechamento.
    for line in kit.active_lines.select_related("sku"):
        SKU.objects.filter(pk=line.sku_id).update(price_cents=line.sku.price_cents * 3, cost_cents=1)
    again = auth(staff["financeiro"]).get(url).json()
    assert again["kits"][0]["store_value_cents"] == row["store_value_cents"]
    assert again["kits"][0]["product_cost_cents"] == row["product_cost_cents"]
    # Outro mês: sem kits, vira simulação.
    other = auth(staff["financeiro"]).get(f"/api/v1/admin/pricing/plans/{care.pk}/month/?month=2020-01&boxes=30").json()
    assert other["kind"] == "simulation" and other["totals"]["boxes"] == 30
    assert auth(staff["curador"]).get(url).status_code == 403


def test_totals_use_sums_not_average_of_percentages():
    def row(price, cost, value):
        return {"price_cents": price, "product_cost_cents": cost, "store_value_cents": value, "over_budget": False,
                "below_commercial_target": False,
                "evaluation": {"variable_costs_cents": 0, "allocated_fixed_cents": 0, "missing_costs": [],
                               "economy_target_bp": 1500}}

    t = box_composition._totals([row(10000, 1000, 20000), row(30000, 27000, 30000)], 1000)
    # Média simples dos percentuais daria (90% + 10%) / 2 = 50%; sobre os totais: 12.000 / 40.000 = 30%.
    assert t["gross_margin"] == 0.3
    assert t["avg_cost_cents"] == 14000 and t["min_cost_cents"] == 1000 and t["max_cost_cents"] == 27000
    assert t["avg_economy"] == round((50000 - 40000) / 50000, 4)
    assert t["economy_target_bp"] == 1500 and t["status"]["key"] == "ideal"


def test_panel_only_counts_modalities_on_sale(auth, staff):
    # Felipe (21/12): Anual desligado na loja não entra na conta; uma linha por modalidade à venda.
    care, comp = _care()
    care.hidden_commitments = [12]
    care.save(update_fields=["hidden_commitments"])
    fin = auth(staff["financeiro"]).get(_url(comp)).json()["finance"]
    assert fin["modality"]["commitment_months"] == 6 and fin["modality"]["discount_bp"] == 1000
    assert [m["commitment_months"] for m in fin["sold_modalities"]] == [1, 3, 6]
    rows = fin["estimated"]["by_modality"]
    assert [(r["label"], r["economy_target_bp"]) for r in rows] == [("Mensal", 0), ("Trimestral", 500), ("Semestral", 1000)]
    assert rows[-1]["price_cents"] == fin["estimated"]["evaluation"]["price_cents"]
    assert fin["estimated"]["price_range"]["adequate_bp"] == 1000
    anual = next(m for m in fin["rule_price"]["modalities"] if m["commitment_months"] == 12)
    assert anual["on_sale"] is False
