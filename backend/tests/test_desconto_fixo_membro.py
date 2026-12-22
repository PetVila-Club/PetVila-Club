"""Desconto fixo de membro (Felipe, 21/12/2026): cadastra o preço público e o de membro sai da porcentagem."""

import pytest

from apps.backoffice import product_pricing
from apps.catalog import member_pricing
from apps.catalog.member_pricing import Rule, member_price
from apps.catalog.models import SKU
from apps.core.models import AuditLog
from apps.orders.pricing import lowest_recurring_price, unit_price

URL = "/api/v1/admin/pricing/member-discount/"


def _sku(**filters):
    return (SKU.objects.filter(price_cents__gt=0, cost_cents__gt=0, product__is_originals=False,
                               product__is_recurring_food=False, **filters)
            .select_related("product__category__parent").order_by("pk").first())


def _on(auth, staff, bp=1000, **extra):
    r = auth(staff["gestor"]).post(URL, {"bp": bp, "include_manual": True, **extra}, format="json")
    assert r.status_code == 200, r.json()
    return r.json()


@pytest.mark.parametrize("price,cost,floor,bp,expected", [
    (10000, 5000, None, 1000, (9000, "")),
    (4999, 1000, None, 1000, (4499, "")),  # arredonda para baixo: nunca dá menos do que promete
    (10000, 9500, None, 1000, (9500, "cost")),  # nunca abaixo do custo
    (10000, 5000, 9200, 1000, (9200, "min_price")),
    (10000, 10000, None, 1000, (None, "cost")),  # nada a dar: sem preço de membro
    (10000, 5000, None, 0, (None, "")),
    (None, 5000, None, 1000, (None, "")),
])
def test_member_price(price, cost, floor, bp, expected):
    assert member_price(price_cents=price, cost_cents=cost, min_price_cents=floor, bp=bp, recurring=False,
                        rule=Rule(bp)) == expected


@pytest.mark.parametrize("stack", [True, False])
def test_recurring_food_never_goes_below_cost(db, stack):
    rule = Rule(1000, 0.10, stack)
    price, limit = member_price(price_cents=10000, cost_cents=8900, min_price_cents=None, bp=1000, recurring=True, rule=rule)
    assert lowest_recurring_price(10000, price, rate=0.10, stack=stack) >= 8900
    if stack:  # 9000 − 10% = 8100 < custo: o desconto de membro encolhe até caber
        assert limit == "recurring" and lowest_recurring_price(10000, price - 1, rate=0.10, stack=True) < 8900
    else:
        assert (price, limit) == (9000, "")


def test_off_by_default_nothing_changes(seeded, auth, staff):
    before = dict(SKU.objects.values_list("pk", "member_price_cents"))
    data = auth(staff["gestor"]).get(URL).json()
    assert data["current_bp"] is None
    assert data["bp"] == data["boxes"]["average_bp"] == 1000  # sugestão: média de 5, 10 e 15
    sku = _sku()
    sku.save()
    assert dict(SKU.objects.values_list("pk", "member_price_cents")) == before


def test_box_average_ignores_modalities_not_for_sale(seeded, auth, staff):
    from apps.plans.models import Plan

    Plan.objects.update(hidden_commitments=[12])
    boxes = auth(staff["gestor"]).get(URL).json()["boxes"]
    assert boxes["average_bp"] == 750 and "Anual" not in [d["label"] for d in boxes["discounts"]]


def test_turning_on_reprices_and_public_price_edit_follows(seeded, auth, staff):
    out = _on(auth, staff)
    assert out["changed"] and out["current_bp"] == 1000 and not out["summary"]["changes"]
    sku = _sku()
    r = auth(staff["gestor"]).patch(f"/api/v1/admin/skus/{sku.pk}/", {"price_cents": sku.cost_cents * 3}, format="json")
    assert r.status_code == 200, r.json()
    assert r.json()["member_price_cents"] == sku.cost_cents * 3 * 9 // 10
    sku.refresh_from_db()
    assert unit_price(sku, True) == sku.cost_cents * 3 * 9 // 10
    assert AuditLog.objects.filter(action="member_discount_changed").exists()


def test_new_sku_only_needs_public_price(seeded, auth, staff):
    _on(auth, staff)
    r = auth(staff["gestor"]).post("/api/v1/admin/skus/", {"product": _sku().product_id, "code": "NOVO-1",
                                                           "price_cents": 5000, "cost_cents": 2000}, format="json")
    assert r.status_code == 201, r.json()
    assert r.json()["member_price_cents"] == 4500


def test_manual_price_stays_out_of_the_rule(seeded, auth, staff):
    _on(auth, staff)
    sku, gestor = _sku(), auth(staff["gestor"])
    price = sku.cost_cents * 3
    body = {"price_cents": price, "member_price_auto": False, "member_price_cents": price - 7}
    assert gestor.patch(f"/api/v1/admin/skus/{sku.pk}/", body, format="json").json()["member_price_cents"] == price - 7
    gestor.post(URL, {"bp": 2000}, format="json")
    sku.refresh_from_db()
    assert sku.member_price_cents == price - 7
    # volta para a regra
    r = gestor.patch(f"/api/v1/admin/skus/{sku.pk}/", {"member_price_auto": True}, format="json")
    assert r.json()["member_price_cents"] == price * 8 // 10


def test_keep_typed_prices_when_turning_on(seeded, auth, staff):
    SKU.objects.filter(member_price_cents__isnull=False).update(member_price_auto=False)  # o que a migração faz
    typed = dict(SKU.objects.filter(member_price_auto=False).values_list("pk", "member_price_cents"))
    assert typed
    auth(staff["gestor"]).post(URL, {"bp": 1500, "include_manual": False}, format="json")
    assert dict(SKU.objects.filter(pk__in=typed).values_list("pk", "member_price_cents")) == typed


def test_category_discount_overrides_store(seeded, auth, staff):
    _on(auth, staff)
    sku = _sku()
    SKU.objects.filter(pk=sku.pk).update(price_cents=sku.cost_cents * 4)
    cat = sku.product.category
    cat.member_discount_bp = 2000
    cat.save()
    sku.refresh_from_db()
    assert sku.member_price_cents == sku.price_cents * 8 // 10
    cat.member_discount_bp = 0
    cat.save()
    sku.refresh_from_db()
    assert sku.member_price_cents is None


def test_cost_increase_never_leaves_member_price_below_cost(seeded, auth, staff):
    _on(auth, staff)
    sku = _sku()
    sku.cost_cents = sku.price_cents - 1
    sku.save(update_fields=["cost_cents"])
    sku.refresh_from_db()
    assert sku.member_price_cents == sku.cost_cents


def test_open_proposal_still_publishes_after_discount_change(seeded, auth, staff):
    sku, gestor = _sku(), auth(staff["gestor"])
    price = sku.cost_cents * 3
    r = gestor.post("/api/v1/admin/pricing/proposals/", {"sku": sku.pk, "price_cents": price, "reason": "reajuste"},
                    format="json")
    assert r.status_code == 201, r.json()
    _on(auth, staff)
    for verb in ("approve", "publish"):
        r = gestor.post(f"/api/v1/admin/pricing/proposals/{r.json()['id']}/{verb}/", {}, format="json")
        assert r.status_code == 200, r.json()
    sku.refresh_from_db()
    assert (sku.price_cents, sku.member_price_cents) == (price, price * 9 // 10)


def test_simulation_uses_the_rule(seeded, auth, staff):
    _on(auth, staff)
    sku = _sku()
    sim = product_pricing.simulate(sku, {"price_cents": sku.cost_cents * 5, "member_price_cents": 1})
    assert sim["values"]["member_price_cents"] == sku.cost_cents * 5 * 9 // 10


def test_turning_off_keeps_prices_and_typing_marks_manual(seeded, auth, staff):
    _on(auth, staff)
    sku, gestor = _sku(), auth(staff["gestor"])
    before = sku.member_price_cents
    assert gestor.post(URL, {"bp": None}, format="json").json()["current_bp"] is None
    sku.refresh_from_db()
    assert sku.member_price_cents == before
    r = gestor.patch(f"/api/v1/admin/skus/{sku.pk}/", {"member_price_cents": before + 1}, format="json").json()
    assert r["member_price_cents"] == before + 1 and r["member_price_auto"] is False


def test_only_gestor_changes_and_limits(seeded, auth, staff):
    fin = auth(staff["financeiro"])
    assert fin.get(URL).status_code == 200
    assert fin.post(URL, {"bp": 1000}, format="json").status_code == 403
    assert auth(staff["operacao"]).get(URL).status_code == 403
    assert auth(staff["gestor"]).post(URL, {"bp": 9500}, format="json").status_code == 400
    assert not member_pricing.load_rule().enabled


def test_generic_settings_page_cannot_change_it(seeded, auth, staff):
    _on(auth, staff)
    gestor = auth(staff["gestor"])
    assert member_pricing.SETTING_KEY not in str(gestor.get("/api/v1/admin/settings/").json())
    assert gestor.patch(f"/api/v1/admin/settings/{member_pricing.SETTING_KEY}/", {"value": 1}, format="json").status_code == 400


def test_higher_recurring_discount_shrinks_member_discount_instead_of_blocking(seeded, auth, staff):
    _on(auth, staff)
    food = SKU.objects.filter(product__is_recurring_food=True, is_active=True, product__is_active=True,
                              price_cents__gt=0).first()
    food.cost_cents = food.price_cents * 78 // 100
    food.save()
    r = auth(staff["gestor"]).patch("/api/v1/admin/recurring-food/", {"discount_rate": 0.2}, format="json")
    assert r.status_code == 200, r.json()
    food.refresh_from_db()
    assert lowest_recurring_price(food.price_cents, food.member_price_cents) >= food.cost_cents
