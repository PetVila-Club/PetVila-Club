"""Financeiro, etapa 2: centros de resultado e rateio gerencial."""

from datetime import date

from apps.backoffice import fincalc
from apps.backoffice.finance import month_result
from apps.backoffice.models import CostItem
from apps.payments.models import Payment
from apps.subscriptions.models import Cycle

from .conftest import webhook
from .test_backoffice import checkout, sku
from .test_subscription_flow import contract, pay_first_cycle

FIRST = date.today().replace(day=1)


def test_split_proportional_never_loses_cents():
    assert fincalc.split_proportional(1000, {"a": 1, "b": 2}) == {"a": 333, "b": 667}
    assert fincalc.split_proportional(1, {"a": 1, "b": 1}) in ({"a": 1, "b": 0}, {"a": 0, "b": 1})
    assert fincalc.split_proportional(500, {"a": 0, "b": 0}) is None
    assert fincalc.split_proportional(500, {"a": 0, "b": 3}) == {"a": 0, "b": 500}


def _sell_both(auth, api, tutor):
    s = sku("bolinha-vila")
    resp = checkout(auth(tutor), tutor, [{"sku_id": s.pk, "quantity": 1}], 3990 + 1490)
    webhook(api, "PAYMENT_CONFIRMED", resp.json()["payment"]["external_id"], "CONFIRMED")
    sub = contract(auth(tutor), tutor, [tutor.dogs.first()], plan="care").json()["subscriptions"][0]
    pay_first_cycle(api, sub)
    Payment.objects.update(net_value_cents=None)
    assert Cycle.objects.filter(paid_at__isnull=False).exists()


def test_centers_sum_to_consolidated_and_manual_allocation(auth, api, tutor, staff):
    _sell_both(auth, api, tutor)
    CostItem.objects.create(name="Infra", category="tech", kind="fixed", operation="corporate", amount_cents=40000,
                            allocation_method="manual", allocation_subscriptions_bp=3000, starts_on=FIRST)
    CostItem.objects.create(name="Contador", category="services", kind="fixed", operation="corporate",
                            amount_cents=30000, starts_on=FIRST)
    CostItem.objects.create(name="Imposto", category="taxes", kind="percent_revenue", rate_bp=400, starts_on=FIRST)
    CostItem.objects.create(name="Embalagem", category="packaging", kind="per_box", amount_cents=1100,
                            operation="subscriptions", starts_on=FIRST)
    CostItem.objects.create(name="Notificações", category="fees", kind="per_charge", amount_cents=99, starts_on=FIRST)
    r = month_result(FIRST)
    lines = {line["key"]: line["value_cents"] for line in r["lines"]}
    subs, store = r["centers"]
    corp = r["corporate"]
    assert corp["reconciles"] is True
    assert subs["revenue_cents"] + store["revenue_cents"] == lines["gross"]
    assert subs["result_after_allocation_cents"] + store["result_after_allocation_cents"] + corp["result_cents"] == lines["result"]
    # infra 30/70; contador fica no Corporativo
    assert subs["allocated_cents"] == 12000 and store["allocated_cents"] == 28000
    assert corp["fixed_cents"] == 70000 and corp["allocated_out_cents"] == 40000 and corp["result_cents"] == -30000
    # custos variáveis nascem na operação que os gerou
    assert {v["name"] for v in subs["variable_items"]} >= {"Embalagem", "Notificações"}
    assert next(v for v in store["variable_items"] if v["name"] == "Notificações")["value_cents"] == 99
    assert subs["taxes_cents"] == fincalc.apply_rate(subs["revenue_cents"], 400)
    assert -lines["fixed"] == 70000  # o rateio não duplica a despesa no consolidado


def test_proportional_allocation_and_no_sales(auth, api, tutor, staff):
    CostItem.objects.create(name="Sistema", category="tech", kind="fixed", operation="corporate", amount_cents=10000,
                            allocation_method="revenue", starts_on=FIRST)
    CostItem.objects.create(name="Fixo manual", category="tech", kind="fixed", operation="all", amount_cents=10000,
                            allocation_method="manual", allocation_subscriptions_bp=5000, starts_on=FIRST)
    empty = month_result(FIRST)
    # sem vendas: o rateio proporcional não divide por zero e a despesa continua no consolidado
    sistema = next(f for f in empty["corporate"]["fixed_items"] if f["name"] == "Sistema")
    assert sistema["allocated_cents"] == 0 and sistema["kept_reason"]
    assert empty["corporate"]["result_cents"] == -10000
    assert {line["key"]: line["value_cents"] for line in empty["lines"]}["result"] == -20000
    assert empty["corporate"]["reconciles"]

    _sell_both(auth, api, tutor)
    r = month_result(FIRST)
    subs, store = r["centers"]
    share = fincalc.split_proportional(10000, {"subscriptions": subs["revenue_cents"], "store": store["revenue_cents"]})
    sistema_subs = next(a for a in subs["allocated_items"] if a["name"] == "Sistema")["value_cents"]
    assert sistema_subs == share["subscriptions"]
    assert r["corporate"]["result_cents"] == 0 and r["corporate"]["reconciles"]


def test_allocation_validation(auth, staff):
    client = auth(staff["financeiro"])
    bad = client.post("/api/v1/admin/costs/", {"name": "Embalagem", "kind": "per_box", "category": "packaging",
                                               "operation": "subscriptions", "amount_cents": 1100,
                                               "allocation_method": "revenue", "starts_on": "2026-12-01"}, format="json")
    assert bad.status_code == 400
    bad = client.post("/api/v1/admin/costs/", {"name": "Infra", "kind": "fixed", "category": "tech", "operation": "corporate",
                                               "amount_cents": 40000, "allocation_method": "manual",
                                               "allocation_subscriptions_bp": 12000, "starts_on": "2026-12-01"}, format="json")
    assert bad.status_code == 400
    ok = client.post("/api/v1/admin/costs/", {"name": "Infra", "kind": "fixed", "category": "tech", "operation": "corporate",
                                              "amount_cents": 40000, "allocation_method": "manual",
                                              "allocation_subscriptions_bp": 3000, "starts_on": "2026-12-01"}, format="json")
    assert ok.status_code == 201, ok.json()
    cid = ok.json()["id"]
    client.patch(f"/api/v1/admin/costs/{cid}/", {"allocation_subscriptions_bp": 4000, "change_reason": "Mais boxes"},
                 format="json")
    hist = client.get(f"/api/v1/admin/costs/{cid}/history/").json()
    assert hist[0]["changed_fields"] == ["allocation_subscriptions_bp"]
    data = client.get("/api/v1/admin/finance/result/").json()
    assert [c["key"] for c in data["centers"]] == ["subscriptions", "store"] and data["corporate"]["reconciles"]
