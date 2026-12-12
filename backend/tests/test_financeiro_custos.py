"""Financeiro, etapa 1: fórmulas centrais, estrutura de custos com histórico e custos novos no resultado do mês."""

from datetime import date, timedelta

from apps.backoffice import fincalc
from apps.backoffice.models import CostItem, CostItemChange
from apps.payments.models import Payment

from .conftest import webhook
from .test_backoffice import checkout, sku

# ---------------------------------------------------------------- fórmulas


def test_round_half_up_in_cents():
    assert fincalc.round_cents(0.5) == 1
    assert fincalc.round_cents(1.49) == 1
    assert fincalc.apply_rate(19990, 400) == 800  # 4% de 199,90 = 7,996


def test_composite_card_fee():
    card = fincalc.CostRule(amount_cents=49, rate_bp=249)
    assert fincalc.payment_fee(19990, card) == 547  # 2,49% × 199,90 = 4,98 + 0,49


def test_franchise_charges_only_excess():
    focus = fincalc.CostRule(amount_cents=11, included_quantity=100)
    assert focus.charge_cents(80) == 0
    assert focus.charge_cents(130) == 330


def test_anticipation_proportional_to_days():
    assert fincalc.anticipation_cost(10000, 150, 30) == 150
    assert fincalc.anticipation_cost(10000, 150, 15) == 75
    assert fincalc.anticipation_cost(10000, 150, 0) == 0


def test_price_for_margin_and_breakdown():
    # custos fixos R$ 80 por box, 4% imposto + 2,49% cartão, margem alvo 30%
    price = fincalc.price_for_margin(fixed_costs_cents=8000, rate_bp=649, target_margin_bp=3000)
    assert price == 12596  # 8000 / (1 − 0,0649 − 0,30)
    assert fincalc.price_for_margin(fixed_costs_cents=100, rate_bp=6000, target_margin_bp=4000) is None
    b = fincalc.PriceBreakdown(price_cents=20000, product_cost_cents=7000, variable_costs={"embalagem": 1100},
                               allocated_fixed_cents=500).as_dict()
    assert b["gross_margin_cents"] == 13000 and b["contribution_cents"] == 11900 and b["after_allocation_cents"] == 11400
    assert fincalc.ratio(1, 0) is None


# ---------------------------------------------------------------- cadastro e histórico


def test_cost_history_records_before_after_and_reason(auth, staff):
    client = auth(staff["financeiro"])
    resp = client.post("/api/v1/admin/costs/", {
        "name": "Asaas — cartão", "kind": "per_charge", "category": "fees", "value_format": "composite",
        "amount_cents": 49, "rate_bp": 249, "payment_method": "CREDIT_CARD", "starts_on": "2026-12-01",
        "change_reason": "Tabela do Asaas"}, format="json")
    assert resp.status_code == 201, resp.json()
    cid = resp.json()["id"]
    assert resp.json()["nature"] == "variable"
    upd = client.patch(f"/api/v1/admin/costs/{cid}/", {"rate_bp": 299, "change_reason": "Reajuste"}, format="json")
    assert upd.status_code == 200, upd.json()
    client.patch(f"/api/v1/admin/costs/{cid}/", {"is_active": False}, format="json")
    hist = client.get(f"/api/v1/admin/costs/{cid}/history/").json()
    assert [h["action"] for h in hist] == ["deactivated", "changed", "created"]
    changed = hist[1]
    assert changed["before"]["rate_bp"] == 249 and changed["after"]["rate_bp"] == 299
    assert changed["reason"] == "Reajuste" and changed["changed_fields"] == ["rate_bp"]
    assert changed["actor_name"]


def test_new_value_keeps_previous_months(auth, staff):
    client = auth(staff["gestor"])
    cid = client.post("/api/v1/admin/costs/", {"name": "Infraestrutura", "kind": "fixed", "category": "tech",
                                               "amount_cents": 40000, "starts_on": "2026-10-01"},
                      format="json").json()["id"]
    resp = client.post(f"/api/v1/admin/costs/{cid}/new-value/", {"starts_on": "2026-12-01", "amount_cents": 45000,
                                                                 "reason": "Servidor maior"}, format="json")
    assert resp.status_code == 201, resp.json()
    old = CostItem.objects.get(pk=cid)
    new = CostItem.objects.get(pk=resp.json()["id"])
    assert old.ends_on == date(2026, 11, 30) and old.amount_cents == 40000
    assert new.previous_id == old.pk and new.amount_cents == 45000 and new.starts_on == date(2026, 12, 1)
    assert old.active_in(date(2026, 11, 1)) and not old.active_in(date(2026, 12, 1))
    assert new.active_in(date(2026, 12, 1)) and not new.active_in(date(2026, 11, 1))
    hist = client.get(f"/api/v1/admin/costs/{new.pk}/history/").json()
    assert {h["action"] for h in hist} == {"created", "changed", "new_value"}
    bad = client.post(f"/api/v1/admin/costs/{new.pk}/new-value/", {"starts_on": "2026-11-01", "amount_cents": 1},
                      format="json")
    assert bad.status_code == 400


def test_delete_keeps_history_and_validation(auth, staff):
    client = auth(staff["gestor"])
    cid = client.post("/api/v1/admin/costs/", {"name": "Teste", "kind": "fixed", "category": "other",
                                               "amount_cents": 100, "starts_on": "2026-12-01"}, format="json").json()["id"]
    assert client.delete(f"/api/v1/admin/costs/{cid}/?reason=duplicado").status_code == 204
    gone = CostItemChange.objects.get(action="deleted")
    assert gone.cost_name == "Teste" and gone.reason == "duplicado" and gone.before["amount_cents"] == 100
    # frete por envio só para boxes; percentual não vale em custo fixo
    assert client.post("/api/v1/admin/costs/", {"name": "Frete", "kind": "per_shipment", "category": "logistics",
                                                "operation": "store", "amount_cents": 1590,
                                                "starts_on": "2026-12-01"}, format="json").status_code == 400
    assert client.post("/api/v1/admin/costs/", {"name": "X", "kind": "fixed", "category": "other",
                                                "value_format": "percent", "rate_bp": 100,
                                                "starts_on": "2026-12-01"}, format="json").status_code == 400
    assert auth(staff["operacao"]).get("/api/v1/admin/costs/changes/").status_code == 403


def test_defaults_preview_and_create_without_duplicates(auth, staff):
    client = auth(staff["gestor"])
    CostItem.objects.create(name="Embalagem caixa", category="packaging", kind="per_box", amount_cents=900,
                            starts_on=date(2026, 11, 1))
    items = client.get("/api/v1/admin/costs/defaults/").json()["items"]
    assert len(items) == 10
    by_key = {i["key"]: i for i in items}
    assert by_key["box_packaging"]["similar"]["name"] == "Embalagem caixa"
    assert by_key["box_packaging"]["suggested"] is False
    keys = [i["key"] for i in items if i["suggested"]]
    resp = client.post("/api/v1/admin/costs/defaults/", {"keys": keys, "starts_on": "2026-12-01"}, format="json")
    assert resp.status_code == 201, resp.json()
    assert len(resp.json()) == 9
    card = CostItem.objects.get(name="Asaas — cartão de crédito")
    assert (card.amount_cents, card.rate_bp, card.value_format) == (49, 249, "composite")
    assert CostItem.objects.get(name="Asaas — antecipação").is_optional
    again = client.get("/api/v1/admin/costs/defaults/").json()["items"]
    assert not any(i["suggested"] for i in again)


# ---------------------------------------------------------------- resultado do mês


def test_month_result_uses_gateway_fee_notifications_and_operation_tax(auth, api, tutor, staff):
    s = sku("bolinha-vila")
    resp = checkout(auth(tutor), tutor, [{"sku_id": s.pk, "quantity": 1}], 3990 + 1490)
    webhook(api, "PAYMENT_CONFIRMED", resp.json()["payment"]["external_id"], "CONFIRMED")
    Payment.objects.update(net_value_cents=None)
    first = date.today().replace(day=1)
    CostItem.objects.create(name="Pix", category="fees", kind="per_charge", amount_cents=79, payment_method="PIX",
                            starts_on=first)
    CostItem.objects.create(name="Notificações", category="fees", kind="per_charge", amount_cents=99, starts_on=first)
    CostItem.objects.create(name="Antecipação", category="fees", kind="per_charge", value_format="percent",
                            rate_bp=150, payment_method="CREDIT_CARD", is_optional=True, starts_on=first)
    CostItem.objects.create(name="Imposto do box", category="taxes", kind="percent_revenue", rate_bp=500,
                            operation="subscriptions", starts_on=first)
    CostItem.objects.create(name="Imposto da loja", category="taxes", kind="percent_revenue", rate_bp=400,
                            operation="store", starts_on=first)
    CostItem.objects.create(name="Focus extra", category="fiscal", kind="per_invoice", amount_cents=11,
                            included_quantity=100, starts_on=first)
    CostItem.objects.create(name="Antigo", category="other", kind="fixed", amount_cents=100,
                            starts_on=first - timedelta(days=90), ends_on=first - timedelta(days=1))
    data = auth(staff["financeiro"]).get("/api/v1/admin/finance/result/").json()
    lines = {line["key"]: line for line in data["lines"]}
    gross = 3990 + 1490
    assert lines["fees"]["value_cents"] == -79
    assert lines["taxes"]["value_cents"] == -fincalc.apply_rate(gross, 400)  # só o imposto da loja
    names = {i["name"]: i["value_cents"] for i in lines["variable"]["items"]}
    assert names["Notificações"] == 99
    assert names["Focus extra"] == 0
    assert "Antecipação" not in names
    assert lines["fixed"]["value_cents"] == 0
