"""Montar o box a partir do estoque da loja (13/12/2026)."""

from apps.catalog.models import SKU
from apps.curation import engine
from apps.inventory import services as stock
from apps.plans import box_stock
from apps.plans import services as plan_services
from apps.plans.models import Plan


def _care():
    care = Plan.objects.get(code="care")
    return care, care.current_composition()


def test_stock_view_lists_products_per_slot_and_boxes_possible(auth, staff):
    care, comp = _care()
    data = auth(staff["curador"]).get(f"/api/v1/admin/composition-stock/{comp.pk}/").json()
    assert [line["label"] for line in data["lines"]] == ["Cuidado e bem-estar", "Mordedor natural", "Snacks naturais"]
    pelos = data["lines"][0]
    names = {p["name"] for p in pelos["products"]}
    # Categoria única (14/12/2026): a vaga vale para Escovação e Patas e focinho; condicionador fica em Banho (Essential).
    assert names == {"Escova de pelos macia", "Spray desembaraçante de pelos", "Hidratante de patas e focinho"}
    assert all(p["available"] == 60 for p in pelos["products"])
    # 3 produtos de pelos com 60 cada = 180 boxes; snacks naturais pedem 2 por box.
    assert pelos["boxes_possible"] == 180
    assert data["boxes_possible"] == min(line["boxes_possible"] for line in data["lines"])
    assert data["from_stock"] is True and data["can_edit"] is True
    assert auth(staff["atendimento"]).get(f"/api/v1/admin/composition-stock/{comp.pk}/").status_code == 403


def test_chosen_products_drive_cost_capacity_and_curation(auth, staff):
    care, comp = _care()
    line = next(line for line in comp.ordered_lines() if line.label == "Cuidado e bem-estar")
    escova = SKU.objects.get(product__slug="escova-pelos")
    client = auth(staff["curador"])
    data = client.put(f"/api/v1/admin/composition-stock/{comp.pk}/", {"choices": {str(line.pk): [escova.pk]}},
                      format="json").json()
    pelos = data["lines"][0]
    assert pelos["chosen"] == [escova.pk] and pelos["cost_basis"] == "chosen"
    assert pelos["cost_cents"] == escova.cost_cents and pelos["boxes_possible"] == 60

    # Produto de outra categoria não entra na vaga.
    snack = SKU.objects.get(product__slug="chips-peixe")
    bad = client.put(f"/api/v1/admin/composition-stock/{comp.pk}/", {"choices": {str(line.pk): [snack.pk]}},
                     format="json")
    assert bad.status_code == 400
    # Financeiro vê, mas não escolhe.
    assert auth(staff["financeiro"]).put(f"/api/v1/admin/composition-stock/{comp.pk}/", {"choices": {}},
                                         format="json").status_code == 403

    # Curadoria usa primeiro o escolhido (se serve para o cão e há estoque).
    profile = {"size": "medio", "restrictions": [], "preferences": []}
    result = engine.suggest(profile=profile, composition=comp, kit_models=[], history_dog=set(), history_household=set(),
                            stock={s.pk: 10 for s in SKU.objects.all()})
    slot = next(c for c in result["categories"] if c["slot"] == "Cuidado e bem-estar")
    assert slot["lines"] == [(escova.pk, 1)]

    # Sem estoque do escolhido: cai para os outros produtos em estoque da vaga.
    stock.adjust(escova, -60, actor=staff["gestor"], reason="teste")
    data = box_stock.composition_stock(comp)
    pelos = data["lines"][0]
    assert pelos["cost_basis"] == "stock" and pelos["chosen_out_of_stock"] == ["Escova de pelos macia"]
    assert pelos["boxes_possible"] == 120

    # Rascunho criado a partir da publicada leva a seleção junto.
    draft = plan_services.clone_composition(comp, staff["gestor"])
    assert list(draft.lines.get(label="Cuidado e bem-estar").skus.all()) == [escova]


def test_box_price_uses_stock_cost_until_there_are_real_kits(auth, staff):
    from apps.backoffice import finance

    care, comp = _care()
    econ = next(e for e in finance.plan_economics() if e["code"] == "care")
    assert econ["reference_cost_basis"] == "stock"
    assert econ["reference_cost_cents"] == box_stock.estimated_box_cost(care)
    assert econ["reference_cost_cents"] != care.max_cost_cents

    pricing = auth(staff["financeiro"]).post(f"/api/v1/admin/pricing/plans/{care.pk}/", {}, format="json").json()
    comp_costs = pricing["costs"]["composition"]
    assert comp_costs["from_stock"] is True and comp_costs["boxes_possible"] > 0
    assert pricing["product_cost_cents"] == comp_costs["avg_cents"]
