"""Composição do box pelo valor na loja (pedido do Felipe, 22/12/2026)."""

import time

import pytest

from apps.backoffice import box_price_rule
from apps.catalog.models import SKU
from apps.core.exceptions import DomainError
from apps.core.models import AuditLog
from apps.curation import services as curation
from apps.curation import value_fill
from apps.curation.value_fill import Item, Limits
from apps.inventory import services as stock
from apps.plans import box_stock
from apps.plans.models import Plan

from .test_three_boxes_curation import _paid_cycle

# Preço, custo e saldo de produtos do Vila Happy (22/12/2026).
TOYS = [(83, 2750, 1483), (80, 2350, 1012), (87, 2350, 898), (79, 2990, 1314), (81, 2580, 919), (77, 5580, 2475),
        (76, 4500, 1485), (78, 5190, 2568), (85, 3180, 1518)]
CHEWS = [(48, 4620, 2544), (46, 5590, 2348), (44, 3114, 1696), (50, 2315, 1239)]
HAPPY = {1: [Item(k, v, c, group=1 if k in (80, 87, 79, 81) else 2) for k, v, c in TOYS],
         2: [Item(k, v, c, group=3) for k, v, c in CHEWS]}
LIMITS = Limits(target_cents=14000, max_value_cents=15400, max_items=7, max_cost_cents=7700)


@pytest.fixture
def value_on(monkeypatch):
    monkeypatch.setitem(box_price_rule.DEFAULT, "fill_by_value", True)


def _values(box, slots=HAPPY):
    items = {i.sku_id: i for s in slots.values() for i in s}
    return [items[k] for _, k in box.picks]


def test_box_reaches_the_price_with_one_item_of_each_slot():
    box = value_fill.fill(HAPPY, LIMITS)
    picked = _values(box)
    assert box.status == "ok"
    assert 14000 <= sum(i.value_cents for i in picked) == box.value_cents <= 15400
    assert sum(i.cost_cents for i in picked) == box.cost_cents <= 7700
    assert set(box.by_slot()) == {1, 2} and len({i.sku_id for i in picked}) == len(picked) <= 7
    assert value_fill.fill(HAPPY, LIMITS) == box  # mesmas entradas, mesma caixa


def test_dog_preference_comes_before_cost():
    liked = {1: [Item(i.sku_id, i.value_cents, i.cost_cents, 3 if i.sku_id == 78 else 0, i.group) for i in HAPPY[1]],
             2: HAPPY[2]}
    assert 78 in {k for _, k in value_fill.fill(liked, LIMITS).picks}


def test_relaxes_and_says_why_when_nothing_fits():
    tight = Limits(14000, 15400, 7, 3000)
    assert value_fill.fill(HAPPY, tight, strict=True) is None
    assert value_fill.fill(HAPPY, tight).status == "over_cost"
    # Só um item por vaga e nenhum par entre 14000 e 15400: passa da folga, o mínimo possível.
    pair = {1: [Item(1, 9000, 100)], 2: [Item(2, 9000, 100)]}
    assert value_fill.fill(pair, LIMITS).status == "over_value"
    short = value_fill.fill({1: [Item(1, 2000, 100)], 2: [Item(2, 3000, 100)]}, LIMITS)
    assert (short.status, short.value_cents) == ("short", 5000)
    assert value_fill.fill({1: [], 2: []}, LIMITS) is None


def test_product_in_two_slots_goes_once_and_gift_does_not_count():
    shared = {1: [Item(1, 8000, 100), Item(2, 8000, 100)], 2: [Item(1, 8000, 100)]}
    box = value_fill.fill(shared, Limits(14000, 17000, 7))
    assert sorted(box.picks) == [(1, 2), (2, 1)]
    gift = {1: [Item(1, 14000, 100)], 2: [Item(9, 0, 50)]}  # exclusivo do box: entra, mas vale 0 na conta
    assert value_fill.fill(gift, LIMITS).value_cents == 14000
    assert value_fill.counted_price({"purpose": "box", "price_cents": 5000}) == 0
    assert value_fill.counted_price({"purpose": "members", "price_cents": 5000}) == 0
    assert value_fill.counted_price({"purpose": "store_box", "price_cents": 5000, "promo_price_cents": 4000,
                                     "promo_active": True}) == 4000


def test_simulation_uses_the_stock_and_is_fast():
    left = {i.sku_id: 10 for s in HAPPY.values() for i in s}
    start = time.monotonic()
    boxes = value_fill.simulate(HAPPY, left, LIMITS)
    assert time.monotonic() - start < 10
    assert len(boxes) > 5
    for sku in left:
        assert sum(1 for b in boxes for _, k in b.picks if k == sku) <= 10


def test_limits_come_from_the_published_monthly_price(seeded, value_on):
    care = Plan.objects.get(code="care")
    limits = box_price_rule.fill_limits(care)
    assert limits.target_cents == care.current_offer().price_for(1)
    assert limits.max_value_cents == limits.target_cents * 11000 // 10000
    assert limits.max_cost_cents <= care.max_cost_cents
    rule = {**box_price_rule.config(), "fill_by_value": False}
    assert box_price_rule.fill_limits(care, rule) is None
    # Com desconto também no Mensal, os itens precisam valer mais que o preço.
    rule = {**box_price_rule.config(), "discount_bp": {"1": 1000, "3": 1000, "6": 1000, "12": 1500}}
    assert box_price_rule.fill_limits(care, rule).target_cents > limits.target_cents


def _cheaper_care(monthly=9000):
    """Preço do Care que os produtos de teste alcançam."""
    care = Plan.objects.get(code="care")
    offer = care.current_offer()
    before = offer.price_for(1)
    offer.prices.update(price_cents=monthly)
    assert Plan.objects.get(pk=care.pk).current_offer().price_for(1) == monthly != before
    care.max_cost_cents = None
    care.save()
    return Plan.objects.get(pk=care.pk)


def _kit(auth, api, tutor, monthly=9000):
    care = _cheaper_care(monthly)
    return care, curation.generate_kit(_paid_cycle(auth, api, tutor), regenerate=True)


def test_suggested_kit_is_worth_the_box(auth, api, tutor, staff, value_on):
    care, kit = _kit(auth, api, tutor)
    value = curation.kit_value(kit)
    assert kit.trace["mode"] == "value"
    assert value["target_cents"] == 9000 and value["missing_cents"] == 0
    assert value["value_cents"] == sum(value_fill.sku_price(line.sku) for line in kit.active_lines)
    slots = {line.slot_id for line in kit.active_lines}
    assert slots == {line.pk for line in care.current_composition().ordered_lines()}
    curation.approve_kit(kit, actor=staff["curador"], note="ok")
    closed = curation.close_kit(kit, actor=staff["curador"])
    # Fechado: o valor é o congelado, mesmo que o produto mude de preço depois.
    SKU.objects.filter(pk__in=closed.active_lines.values("sku")).update(price_cents=100)
    assert curation.kit_value(closed)["value_cents"] == value["value_cents"]


def test_approval_checks_the_value_again(auth, api, tutor, staff, value_on):
    """O box subiu de preço (ou um item caiu) entre a sugestão e a aprovação: só passa com justificativa."""
    care, kit = _kit(auth, api, tutor)
    type(kit).objects.filter(pk=kit.pk).update(status="suggested", review_reasons=[])
    care.current_offer().prices.update(price_cents=60000)
    with pytest.raises(DomainError) as exc:
        curation.approve_kit(kit, actor=staff["curador"])
    assert exc.value.code == "kit_below_store_value"
    assert curation.approve_kit(kit, actor=staff["curador"], note="Aceito nesta edição").status == "approved"


def test_items_can_be_added_and_removed_until_the_value_is_reached(auth, api, tutor, staff, value_on):
    _, kit = _kit(auth, api, tutor, monthly=14000)
    client = auth(staff["curador"])
    by_slot: dict = {}
    for line in kit.active_lines:
        by_slot.setdefault(line.slot_id, []).append(line)
    for lines in by_slot.values():
        for line in lines[1:]:
            assert client.post(f"/api/v1/admin/kit-lines/{line.pk}/remove/").status_code == 200
    # Cada vaga fica com pelo menos um item.
    assert client.post(f"/api/v1/admin/kit-lines/{next(iter(by_slot.values()))[0].pk}/remove/").status_code == 400
    detail = client.get(f"/api/v1/admin/kits/{kit.pk}/").json()
    assert detail["can_edit_items"] is True and detail["value"]["missing_cents"] > 0
    assert detail["status"] == "needs_review" and any(r.startswith("Valor na loja:") for r in detail["review_reasons"])
    kit.refresh_from_db()
    with pytest.raises(DomainError):
        curation.approve_kit(kit, actor=staff["curador"])

    while detail["value"]["missing_cents"]:
        slot, option = next((s, o) for s in detail["slots"] for o in s["options"])
        res = client.post(f"/api/v1/admin/kits/{kit.pk}/items/", {"slot_id": slot["id"], "sku_id": option["id"]},
                          format="json")
        assert res.status_code == 200, res.content
        detail = client.get(f"/api/v1/admin/kits/{kit.pk}/").json()
    assert not any(r.startswith("Valor na loja:") for r in detail["review_reasons"])
    assert AuditLog.objects.filter(action="kit_item_added").exists()
    # Repetido, fora da vaga ou sem permissão: não entra.
    body = {"slot_id": slot["id"], "sku_id": option["id"]}
    assert client.post(f"/api/v1/admin/kits/{kit.pk}/items/", body, format="json").status_code == 400
    assert client.post(f"/api/v1/admin/kits/{kit.pk}/items/", {}, format="json").status_code == 400
    assert auth(staff["financeiro"]).post(f"/api/v1/admin/kits/{kit.pk}/items/", body, format="json").status_code == 403


def test_swap_below_the_value_sends_the_kit_to_review(auth, api, tutor, staff, value_on):
    _, kit = _kit(auth, api, tutor)
    line = max(kit.active_lines, key=lambda x: value_fill.sku_price(x.sku))
    other = next(s for s in SKU.objects.filter(product__category__in=line.slot.matching_category_ids(), is_active=True)
                 .exclude(pk__in=kit.active_lines.values("sku"))
                 if curation.engine.check_compatibility(s, kit.profile_version.data).status == "ok")
    SKU.objects.filter(pk=other.pk).update(price_cents=100)
    other.refresh_from_db()
    before = kit.review_reasons
    curation.substitute_line(line, other, actor=staff["curador"], justification="ruptura")
    kit.refresh_from_db()
    assert kit.status == "needs_review" and any(r.startswith("Valor na loja:") for r in kit.review_reasons)
    assert set(before) <= set(kit.review_reasons)


def test_short_stock_goes_to_review_with_what_is_missing(auth, api, tutor, staff, value_on):
    cycle = _paid_cycle(auth, api, tutor)
    keep = {line.pk: None for line in cycle.plan.current_composition().ordered_lines()}
    for line in cycle.plan.current_composition().ordered_lines():
        for sku in SKU.objects.filter(product__category__in=line.matching_category_ids()).order_by("price_cents"):
            level = getattr(sku, "stock", None)
            if keep[line.pk] is None:
                keep[line.pk] = sku.pk
            elif level and level.available:
                stock.adjust(sku, -level.available, actor=staff["gestor"], reason="teste")
    kit = curation.generate_kit(cycle, regenerate=True)
    value = curation.kit_value(kit)
    assert kit.status == "needs_review" and value["missing_cents"] > 0
    assert any("Faltam " + value_fill.money(value["missing_cents"]) in r for r in kit.review_reasons)


def test_kit_from_before_the_rule_keeps_its_own_check(auth, api, tutor, staff, monkeypatch):
    kit = curation.generate_kit(_paid_cycle(auth, api, tutor), regenerate=True)
    assert kit.trace["mode"] == "quantity"
    monkeypatch.setitem(box_price_rule.DEFAULT, "fill_by_value", True)
    assert curation.kit_value(kit)["target_cents"] is None
    assert not [e for e in curation.validate_kit(kit) if "vaga" in e]
    with pytest.raises(DomainError):
        curation.remove_kit_item(kit.active_lines.first(), actor=staff["curador"])


def test_admin_screens_use_the_same_boxes(auth, staff, value_on):
    care = _cheaper_care()
    comp = care.current_composition()
    data = auth(staff["gestor"]).get(f"/api/v1/admin/composition-stock/{comp.pk}/").json()
    fill = data["fill"]
    assert fill["target_cents"] == 9000 and fill["status"] == "ok" and data["boxes_possible"] == fill["boxes_possible"] > 0
    assert "picks" not in fill
    assert sum(i["price_cents"] for i in fill["example"]["items"]) == fill["example"]["value_cents"] >= 9000
    rows = data["finance"]["estimated"]
    assert rows["cost_cents"] == data["estimated_cost_cents"] == box_stock.estimated_box_cost(care)
    assert rows["store_value_cents"] >= 9000
    # O preço é o publicado, não a soma dos itens: a meta não sobe sozinha a cada oferta.
    monthly = rows["by_modality"][0]
    assert monthly["price_cents"] == 9000 and monthly["status"]["advantage_ok"] is True

    pricing = auth(staff["financeiro"]).post(f"/api/v1/admin/pricing/plans/{care.pk}/", {}, format="json").json()
    assert pricing["price_rule"]["by_value"] is True and pricing["price_rule"]["mensal_cents"] == 9000
    assert pricing["product_cost_cents"] == data["estimated_cost_cents"]
    assert pricing["store_value"]["public_total_cents"] == rows["store_value_cents"]
    assert pricing["advantage"]["values"]["public"]["avg"] == rows["store_value_cents"]
    plans = auth(staff["gestor"]).get("/api/v1/admin/plans/").json()
    row = next(p for p in (plans["plans"] if isinstance(plans, dict) else plans) if p["code"] == "care")
    assert row["stock"]["fill"]["target_cents"] == 9000


def test_nearest_90():
    assert [box_price_rule.nearest_90(c) for c in (13385.5, 14990, 10915.5, 10570.8)] == [13390, 14990, 10890, 10590]
