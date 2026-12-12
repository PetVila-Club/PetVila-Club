"""Financeiro, etapa 5: simulador no servidor (mesmo modelo da antiga calculadora do navegador)."""

import pytest

from apps.backoffice import simulator

BASE = {
    "horizon_months": 12,
    "plans": [{"code": "vila-care", "name": "Vila Care", "current_subscribers": 100, "new_per_month": 0,
               "prices": {"1": 20000, "3": 20000, "6": 20000, "12": 20000}, "product_cost_cents": 7000}],
    "commitment_mix": {"1": 1, "3": 0, "6": 0, "12": 0},
    "monthly_churn": 0, "growth_rate": 0, "fee_rate": 0, "tax_rate": 0, "per_box_cost_cents": 0,
    "fixed_costs_cents": 0, "marketing_cents": 0, "cac_cents": 0, "store_revenue_cents": 0, "store_margin": 0.5,
    "initial_cash_cents": 0,
}


def _with(**kw):
    return {**BASE, **kw}


def test_stable_without_churn_or_fixed_costs():
    r = simulator.run(BASE)
    assert r["months"][0]["revenue"] == 2_000_000
    assert r["months"][11]["contribution"] == 100 * (20000 - 7000)
    assert r["breakEvenMonth"] == 1


def test_churn_reduces_base():
    r = simulator.run(_with(monthly_churn=0.1))
    assert r["months"][0]["totalSubscribers"] == pytest.approx(90)
    assert r["months"][1]["totalSubscribers"] == pytest.approx(81)


def test_fixed_cost_delays_break_even_and_shows_cash_need():
    plan = {**BASE["plans"][0], "current_subscribers": 0, "new_per_month": 10}
    r = simulator.run(_with(plans=[plan], fixed_costs_cents=500_000))
    assert r["breakEvenMonth"] == 4  # 40 assinantes × R$ 130 = R$ 5.200 > R$ 5.000
    assert r["cashNeed"] < 0


def test_ltv_cac_and_payback():
    r = simulator.run(_with(monthly_churn=0.05, cac_cents=5000))
    assert r["ltv"] == pytest.approx(13000 / 0.05, rel=1e-6)
    assert r["paybackMonths"] == pytest.approx(5000 / 13000)


def test_sensitivity_ranks_price_and_moves_in_right_direction():
    s = simulator.sensitivity(_with(monthly_churn=0.05, fixed_costs_cents=100_000))
    by = {x["key"]: x for x in s}
    assert by["price"]["up_cents"] > 0 > by["price"]["down_cents"]
    assert by["churn"]["up_cents"] < 0 < by["churn"]["down_cents"]
    assert by["fixed_costs"]["up_cents"] == -by["fixed_costs"]["down_cents"] == -12 * 10_000
    assert s[0]["impact_cents"] >= s[-1]["impact_cents"]


def test_invalid_inputs_rejected():
    from apps.core.exceptions import DomainError

    with pytest.raises(DomainError):
        simulator.run(_with(horizon_months=0))
    with pytest.raises(DomainError):
        simulator.run(_with(fee_rate=2))


def test_api_runs_compares_and_does_not_save(auth, staff):
    from apps.backoffice.models import ProjectionScenario as Scenario

    before = Scenario.objects.count()
    client = auth(staff["financeiro"])
    assert auth(staff["operacao"]).post("/api/v1/admin/projection/run/", {"inputs": BASE}, format="json").status_code == 403
    r = client.post("/api/v1/admin/projection/run/", {"inputs": BASE, "sensitivity": True,
                                                      "compare": [{"name": "Preço maior", "inputs": _with(
                                                          plans=[{**BASE["plans"][0], "prices": {"1": 25000}}])}]},
                    format="json")
    assert r.status_code == 200
    data = r.json()
    assert len(data["result"]["months"]) == 12 and data["sensitivity"]
    assert data["compare"][0]["summary"]["totalRevenue"] > data["result"]["totalRevenue"]
    assert Scenario.objects.count() == before
    assert client.post("/api/v1/admin/projection/run/", {"inputs": {"plans": "x"}}, format="json").status_code == 400
