"""PDR Precificação estratégica, fase 1 (21/12/2026): nenhum preço abaixo do custo sem exceção aprovada pelo gestor."""

import pytest
from django.core.management import call_command

from apps.backoffice import product_pricing
from apps.backoffice.models import PriceProposal
from apps.catalog.models import SKU
from apps.core.models import AuditLog, OperationalSetting


def _sku(**filters):
    return (SKU.objects.filter(price_cents__gt=0, cost_cents__gt=0, product__is_originals=False, **filters)
            .select_related("product__category").order_by("pk").first())


@pytest.mark.parametrize("values,ok", [
    ({"price_cents": 400}, False),  # público abaixo do custo
    ({"price_cents": 1000, "member_price_cents": 450}, False),  # membro abaixo do custo
    ({"price_cents": 1000, "promo_price_cents": 499}, False),  # promoção abaixo do custo
    ({"price_cents": 1000, "member_price_cents": 500, "promo_price_cents": 500}, True),  # igual ao custo passa
])
def test_validate_prices_blocks_below_cost_without_manual_floor(values, ok):
    assert (not product_pricing.validate_prices(values, 500)) is ok


def test_below_cost_only_on_changed_keys_and_with_exception():
    values = {"price_cents": 1000, "member_price_cents": 400}
    # preço de membro já estava abaixo e não está mudando: não trava mudar o público
    assert not product_pricing.validate_prices(values, 500, changed={"price_cents"})
    assert product_pricing.validate_prices(values, 500, changed={"member_price_cents"})
    assert not product_pricing.validate_prices(values, 500, allow_loss=True)
    # sem custo não há como comparar: não bloqueia (vira "informação insuficiente" na tela)
    assert not product_pricing.validate_prices(values, 0)


def test_recurring_price_counts_as_price(db):
    OperationalSetting.objects.update_or_create(key="food_recurring_discount_rate", defaults={"value": 0.2})
    # 1000 - 20% = 800 < custo 900
    errors = product_pricing.validate_prices({"price_cents": 1000}, 900, recurring=True)
    assert any("recorrente" in e for e in errors)
    assert not product_pricing.validate_prices({"price_cents": 1000}, 900, recurring=False)


def test_direct_edit_below_cost_is_blocked(seeded, auth, staff):
    sku = _sku()
    r = auth(staff["gestor"]).patch(f"/api/v1/admin/skus/{sku.pk}/", {"price_cents": sku.cost_cents - 1}, format="json")
    assert r.status_code == 400
    assert "abaixo do custo" in str(r.json())
    sku.refresh_from_db()
    assert sku.price_cents > sku.cost_cents


def test_direct_edit_of_other_fields_not_blocked_by_old_below_cost_price(seeded, auth, staff):
    sku = _sku(member_price_cents__isnull=False)
    SKU.objects.filter(pk=sku.pk).update(member_price_cents=sku.cost_cents - 10)  # preço antigo já abaixo
    r = auth(staff["gestor"]).patch(f"/api/v1/admin/skus/{sku.pk}/", {"price_cents": sku.price_cents + 100}, format="json")
    assert r.status_code == 200, r.json()


def test_loss_proposal_needs_reason_and_gestor_note(seeded, auth, staff):
    sku = _sku()
    fin, gestor = auth(staff["financeiro"]), auth(staff["gestor"])
    low = sku.cost_cents - 100
    sim = fin.post(f"/api/v1/admin/pricing/products/{sku.pk}/simulate/", {"promo_price_cents": low}, format="json").json()
    assert sim["errors"] and sim["below_cost"][0]["key"] == "promo_price_cents"
    sim = fin.post(f"/api/v1/admin/pricing/products/{sku.pk}/simulate/", {"promo_price_cents": low, "allow_loss": True},
                   format="json").json()
    assert not sim["errors"] and sim["allow_loss"]
    # sem marcar a exceção: recusada
    r = fin.post("/api/v1/admin/pricing/proposals/", {"sku": sku.pk, "promo_price_cents": low, "reason": "campanha"},
                 format="json")
    assert r.status_code == 400
    # marcada sem justificativa da perda: recusada
    r = fin.post("/api/v1/admin/pricing/proposals/", {"sku": sku.pk, "promo_price_cents": low, "reason": "campanha",
                                                      "allow_loss": True}, format="json")
    assert r.status_code == 400
    r = fin.post("/api/v1/admin/pricing/proposals/", {"sku": sku.pk, "promo_price_cents": low, "reason": "campanha",
                                                      "allow_loss": True, "loss_reason": "aquisição de dezembro",
                                                      "submit": True}, format="json")
    assert r.status_code == 201, r.json()
    pid = r.json()["id"]
    assert r.json()["allows_loss"] is True
    assert fin.post(f"/api/v1/admin/pricing/proposals/{pid}/approve/", {"note": "ok"}, format="json").status_code == 403
    assert gestor.post(f"/api/v1/admin/pricing/proposals/{pid}/approve/", {"note": ""}, format="json").status_code == 400
    assert gestor.post(f"/api/v1/admin/pricing/proposals/{pid}/approve/", {"note": "campanha aprovada"},
                       format="json").status_code == 200
    assert gestor.post(f"/api/v1/admin/pricing/proposals/{pid}/publish/").status_code == 200
    sku.refresh_from_db()
    assert sku.promo_price_cents == low
    logs = AuditLog.objects.filter(object_type="backoffice.PriceProposal", object_id=str(pid))
    assert logs.filter(action="price_proposal_created", changes__has_key="abaixo_do_custo").exists()
    assert AuditLog.objects.filter(action="sku_price_changed", object_id=str(sku.pk),
                                   changes__has_key="abaixo_do_custo").exists()


def test_loss_flag_ignored_when_nothing_is_below_cost(seeded, auth, staff):
    sku = _sku()
    r = auth(staff["gestor"]).post("/api/v1/admin/pricing/proposals/", {
        "sku": sku.pk, "price_cents": sku.price_cents + 100, "reason": "reajuste", "allow_loss": True,
        "loss_reason": "x"}, format="json")
    assert r.status_code == 201 and r.json()["allows_loss"] is False
    assert not PriceProposal.objects.get(pk=r.json()["id"]).loss_reason


def test_publish_rechecks_cost(seeded, auth, staff):
    sku = _sku()
    SKU.objects.filter(pk=sku.pk).update(member_price_cents=None, promo_price_cents=None)
    gestor = auth(staff["gestor"])
    pid = gestor.post("/api/v1/admin/pricing/proposals/", {"sku": sku.pk, "price_cents": sku.cost_cents + 50,
                                                           "reason": "ajuste"}, format="json").json()["id"]
    gestor.post(f"/api/v1/admin/pricing/proposals/{pid}/approve/")
    SKU.objects.filter(pk=sku.pk).update(cost_cents=sku.cost_cents + 200)  # custo subiu depois da proposta
    r = gestor.post(f"/api/v1/admin/pricing/proposals/{pid}/publish/")
    assert r.status_code == 400 and "abaixo do custo" in str(r.json())


def test_no_cost_means_no_margin(seeded, auth, staff):
    sku = _sku()
    SKU.objects.filter(pk=sku.pk).update(cost_cents=0)
    data = auth(staff["financeiro"]).get("/api/v1/admin/pricing/products/").json()
    row = next(x for x in data["rows"] if x["id"] == sku.pk)
    assert row["level"] == "nodata"
    assert row["margins"]["price"]["contribution"] is None and row["suggested_price_cents"] is None
    assert any("Informação insuficiente" in a["text"] for a in row["alerts"])
    sim = auth(staff["financeiro"]).post(f"/api/v1/admin/pricing/products/{sku.pk}/simulate/", {}, format="json").json()
    assert sim["points"][0]["breakdown"]["contribution_margin"] is None
    assert any("Informação insuficiente" in w for w in sim["warnings"])


def test_list_flags_below_cost_and_filters(seeded, auth, staff):
    sku = _sku()
    SKU.objects.filter(pk=sku.pk).update(price_cents=sku.cost_cents - 1, member_price_cents=None, promo_price_cents=None)
    data = auth(staff["financeiro"]).get("/api/v1/admin/pricing/products/?level=below_cost").json()
    row = next(r for r in data["rows"] if r["id"] == sku.pk)
    assert row["below_cost"] == ["price_cents"]
    assert all(r["below_cost"] for r in data["rows"]) and data["summary"]["below_cost"] == len(data["rows"])


def test_floor_warning_is_not_blocking(seeded, auth, staff):
    sku = _sku()
    SKU.objects.filter(pk=sku.pk).update(member_price_cents=None, promo_price_cents=None)
    sim = auth(staff["financeiro"]).post(f"/api/v1/admin/pricing/products/{sku.pk}/simulate/",
                                         {"price_cents": sku.cost_cents + 1}, format="json").json()
    assert not sim["errors"]
    assert any("mínimo sustentável" in w for w in sim["warnings"])


def test_category_member_discount_saved(seeded, auth, staff):
    cat = _sku().product.category
    r = auth(staff["financeiro"]).post("/api/v1/admin/pricing/products/", {
        "categories": [{"id": cat.pk, "margin_target_bp": cat.margin_target_bp, "margin_min_bp": cat.margin_min_bp,
                        "member_discount_bp": 1200}]}, format="json")
    assert r.status_code == 200
    cat.refresh_from_db()
    assert cat.member_discount_bp == 1200
    assert next(c for c in r.json()["categories"] if c["id"] == cat.pk)["member_discount_bp"] == 1200


def test_recurring_discount_refused_when_food_goes_below_cost(seeded, auth, staff):
    food = SKU.objects.filter(product__is_recurring_food=True, is_active=True, price_cents__gt=0).first()
    SKU.objects.filter(pk=food.pk).update(cost_cents=food.price_cents - 50)  # margem de R$ 0,50
    r = auth(staff["gestor"]).patch("/api/v1/admin/recurring-food/", {"discount_rate": 0.2}, format="json")
    assert r.status_code == 400 and "abaixo do custo" in str(r.json())
    SKU.objects.filter(pk=food.pk).update(cost_cents=1)
    assert auth(staff["gestor"]).patch("/api/v1/admin/recurring-food/", {"discount_rate": 0.2}, format="json").status_code == 200


def test_painel_price_fields_read_only():
    from django.contrib import admin

    from apps.catalog.admin import PRICE_READONLY

    assert {"price_cents", "member_price_cents", "promo_price_cents"} <= set(admin.site._registry[SKU].readonly_fields)
    assert "price_cents" in PRICE_READONLY


def test_report_command_is_read_only(seeded, capsys):
    sku = _sku()
    SKU.objects.filter(pk=sku.pk).update(price_cents=sku.cost_cents - 1)
    before = list(SKU.objects.order_by("pk").values_list("pk", "price_cents", "member_price_cents", "promo_price_cents"))
    call_command("precos_abaixo_do_custo")
    out = capsys.readouterr().out
    assert sku.code in out and "Abaixo do custo" in out
    assert before == list(SKU.objects.order_by("pk").values_list("pk", "price_cents", "member_price_cents",
                                                                 "promo_price_cents"))
