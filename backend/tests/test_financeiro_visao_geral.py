"""Financeiro, etapa 6: visão geral (realizado x projetado) e histórico de preços."""

from apps.catalog.models import SKU


def test_overview_separates_realized_and_projected(seeded, auth, staff):
    client = auth(staff["financeiro"])
    assert auth(staff["operacao"]).get("/api/v1/admin/finance/overview/").status_code == 403
    r = client.get("/api/v1/admin/finance/overview/")
    assert r.status_code == 200
    data = r.json()
    assert len(data["realized"]["series"]) == 6
    assert data["realized"]["current"]["month"] == data["realized"]["series"][-1]["month"]
    assert len(data["projected"]["months"]) == 3
    assert data["projected"]["months"][0]["month"] > data["realized"]["current"]["month"]
    assert {p["code"] for p in data["pricing"]["plans"]} == {"happy", "essential", "care"}
    assert any("custo" in a["text"] for a in data["alerts"])  # custos sugeridos ainda não cadastrados


def test_price_history_lists_proposals_and_price_changes(seeded, auth, staff):
    gestor = auth(staff["gestor"])
    sku = SKU.objects.filter(price_cents__gt=0, product__is_originals=False).first()
    pid = gestor.post("/api/v1/admin/pricing/proposals/", {"sku": sku.pk, "price_cents": sku.price_cents + 100,
                                                           "reason": "teste"}, format="json").json()["id"]
    gestor.post(f"/api/v1/admin/pricing/proposals/{pid}/approve/")
    gestor.post(f"/api/v1/admin/pricing/proposals/{pid}/publish/")
    rows = auth(staff["financeiro"]).get("/api/v1/admin/finance/price-history/").json()
    actions = {r["action"] for r in rows}
    assert {"price_proposal_created", "price_proposal_approve", "price_proposal_publish", "sku_price_changed"} <= actions
    changed = next(r for r in rows if r["action"] == "sku_price_changed")
    assert changed["changes"]["price_cents"] == [sku.price_cents, sku.price_cents + 100]
