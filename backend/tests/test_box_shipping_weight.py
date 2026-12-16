"""Peso do envio do box: caixa vazia (Boxes e preços › Editar box) + peso de cada item do kit, num volume só."""

from decimal import Decimal

from apps.curation import services as curation
from apps.logistics import labels
from apps.logistics import services as logistics
from apps.logistics.models import Shipment
from apps.plans.models import Plan

from .test_backoffice_fulfillment import _kit
from .test_melhorenvio import fake_me  # noqa: F401  (fixture)


def _checked_kit_shipment(auth, api, tutor, staff):
    kit = _kit(auth, api, tutor)
    curation.approve_kit(kit, actor=staff["curador"], note="ok")
    curation.close_kit(kit, actor=staff["operacao"])
    shipment = Shipment.objects.get(cycle=kit.cycle, resend_of=None)
    logistics.start_picking(shipment, actor=staff["operacao"])
    assert logistics.check_shipment(shipment, logistics.expected_counts(shipment), actor=staff["operacao"]) == []
    return shipment


def test_admin_edits_box_weight_and_dimensions(auth, staff, seeded):
    plan = Plan.objects.get(code="happy")
    gestor = auth(staff["gestor"])
    url = f"/api/v1/admin/plans/{plan.pk}/"
    resp = gestor.patch(url, {"box_weight_g": 350, "box_length_cm": "30", "box_width_cm": "22,5",
                              "box_height_cm": 12}, format="json")
    assert resp.status_code == 200, resp.json()
    body = resp.json()
    assert body["box_weight_g"] == 350 and body["box_width_cm"] == "22.5"
    plan.refresh_from_db()
    assert plan.box_width_cm == Decimal("22.5")
    assert gestor.patch(url, {"box_weight_g": -5}, format="json").status_code == 400
    assert gestor.patch(url, {"box_height_cm": "abc"}, format="json").status_code == 400
    assert auth(staff["operacao"]).patch(url, {"box_weight_g": 1}, format="json").status_code == 403
    # vazio volta a "sem cadastro"
    assert gestor.patch(url, {"box_weight_g": ""}, format="json").json()["box_weight_g"] is None


def test_kit_label_weighs_box_plus_items(auth, api, tutor, staff, fake_me):  # noqa: F811
    shipment = _checked_kit_shipment(auth, api, tutor, staff)
    plan = shipment.cycle.plan
    plan.box_weight_g, plan.box_length_cm, plan.box_width_cm, plan.box_height_cm = 350, 32, 24, 14
    plan.save()
    lines = list(shipment.lines.select_related("sku"))
    for i, line in enumerate(lines):
        line.sku.weight_g = 100 * (i + 1)
        line.sku.save(update_fields=["weight_g"])
    items_g = sum(100 * (i + 1) * line.quantity for i, line in enumerate(lines))

    summary = labels.package_summary(Shipment.objects.get(pk=shipment.pk))
    assert summary["box_weight_g"] == 350 and summary["items_weight_g"] == items_g
    assert summary["total_weight_g"] == 350 + items_g and summary["items_without_weight"] == []

    op = auth(staff["operacao"])
    base = f"/api/v1/admin/shipments/{shipment.pk}"
    detail = op.get(f"{base}/").json()
    assert detail["label"]["package"]["total_weight_g"] == 350 + items_g

    assert op.get(f"{base}/shipping-options/").status_code == 200
    quote = [c[1] for c in fake_me.calls if c[0] == "calculate"][-1]
    assert len(quote["products"]) == 1  # a caixa fechada vai como um volume só
    product = quote["products"][0]
    assert product["weight"] == (350 + items_g) / 1000 and product["quantity"] == 1
    assert (product["length"], product["width"], product["height"]) == (32.0, 24.0, 14.0)

    resp = op.post(f"{base}/buy_label/", {}, format="json")
    assert resp.status_code == 200, resp.json()
    cart = next(c[1] for c in fake_me.calls if c[0] == "cart")
    assert cart["volumes"] == [{"height": 14.0, "width": 24.0, "length": 32.0, "weight": round((350 + items_g) / 1000, 3)}]
    assert len(cart["products"]) == len(lines)  # a declaração/NF continua listando os itens


def test_kit_without_box_data_uses_defaults_and_flags(auth, api, tutor, staff, fake_me):  # noqa: F811
    shipment = _checked_kit_shipment(auth, api, tutor, staff)
    lines = list(shipment.lines.select_related("sku"))
    for line in lines:
        line.sku.weight_g = None
        line.sku.save(update_fields=["weight_g"])
    summary = labels.package_summary(shipment)
    assert summary["box_weight_missing"] and summary["dimensions_missing"]
    assert len(summary["items_without_weight"]) == len(lines)
    assert summary["total_weight_g"] == sum(300 * line.quantity for line in lines)


def test_store_order_is_not_a_box(auth, api, tutor, staff, fake_me):  # noqa: F811
    from .test_melhorenvio import _paid_checked_shipment

    _, shipment, _ = _paid_checked_shipment(auth, api, tutor, staff)
    assert labels.package_summary(shipment) is None


def test_box_card_estimates_items_weight(auth, staff, seeded):
    plan = Plan.objects.get(code="happy")
    data = auth(staff["gestor"]).get("/api/v1/admin/plans/").json()
    row = next(p for p in data if p["id"] == plan.pk)
    assert "box_weight_g" in row
    if row["stock"]:
        assert "items_weight_g" in row["stock"] and "lines_without_weight" in row["stock"]
