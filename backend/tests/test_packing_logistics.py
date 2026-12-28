"""PDR Gestão logística (28/12/2026): embalagem no frete, conferência, etiquetas por volume, reembolso e custos.

Os números das seções seguem os 14 cenários obrigatórios do documento.
"""

import json
import threading
from decimal import Decimal

import pytest
from django.utils import timezone

from apps.backoffice import finance
from apps.backoffice.models import CostItem
from apps.catalog.models import SKU
from apps.core.models import OperationalAlert, OperationalSetting
from apps.fiscal.models import FiscalDocument
from apps.logistics import labels, melhorenvio as me, packing
from apps.logistics.models import (LabelPrintJob, LabelPrintSettings, Shipment, ShipmentLabel, ShipmentVolume,
                                   ShippingPackage)
from apps.notifications.models import OutboundEmail
from apps.orders.models import Order

from .conftest import webhook
from .test_backoffice import checkout, sku
from .test_melhorenvio import SENDER, FakeME

A = "/api/v1/admin"


class CarrierME(FakeME):
    """Melhor Envio simulado com preço por peso, uma etiqueta por pedido e situação própria de cada uma."""

    def __init__(self):
        super().__init__()
        self.orders, self.base_cents = {}, 1000
        self.checkout_error = self.cancel_error = self.cart_error = None
        self.cancel_answer = True

    def calculate(self, body):
        self.calls.append(("calculate", body))
        if self.quote_error:
            raise me.MelhorEnvioError(self.quote_error, status=500)
        cents = self.base_cents + round(sum(p["weight"] * p["quantity"] for p in body["products"]) * 1000)
        return [{"id": 1, "name": "PAC", "price": f"{cents / 100:.2f}", "delivery_time": 6, "company": {"name": "Correios"}},
                {"id": 2, "name": "SEDEX", "price": f"{cents / 50:.2f}", "delivery_time": 2, "company": {"name": "Correios"}}]

    def add_to_cart(self, body):
        self.calls.append(("cart", body))
        if self.cart_error and len(self.orders) >= self.cart_error:
            raise me.MelhorEnvioError("Tempo esgotado", status=None)
        label_id = f"me-{len(self.orders) + 1}"
        price = (self.base_cents + round(body["volumes"][0]["weight"] * 1000)) / 100
        self.orders[label_id] = {"id": label_id, "status": "pending", "price": price}
        return dict(self.orders[label_id])

    def checkout(self, ids):
        self.calls.append(("checkout", list(ids)))
        if self.checkout_error == "timeout_paid":  # pagou, mas a resposta se perdeu
            self._set(ids, "released")
            raise me.MelhorEnvioError("Tempo esgotado", status=None)
        if self.checkout_error:
            raise me.MelhorEnvioError(self.checkout_error, status=422)
        self._set(ids, "released")
        return {}

    def generate(self, ids):
        self.calls.append(("generate", list(ids)))
        self._set(ids, "generated")
        return {}

    def order(self, label_id):
        row = self.orders[label_id]
        tracking = f"BR{label_id[3:]}" if row["status"] in ("generated", "posted", "delivered") else None
        return {**row, "tracking": tracking, "self_tracking": None, "protocol": f"ORD-{label_id}"}

    def remove_from_cart(self, label_id):
        self.calls.append(("remove", label_id))
        self.orders[label_id]["status"] = "canceled"

    def cancel(self, label_id, description):
        self.calls.append(("cancel", label_id))
        if self.cancel_error:
            raise me.MelhorEnvioError("Falhou", status=None if self.cancel_error == "timeout" else 422)
        if self.cancel_answer:
            self.orders[label_id]["status"] = "canceled"
        return {label_id: {"canceled": self.cancel_answer}}

    def _set(self, ids, status):
        for label_id in ids:
            self.orders[label_id]["status"] = status

    def count(self, name):
        return sum(1 for call in self.calls if call[0] == name)


@pytest.fixture
def carrier(monkeypatch, settings, seeded):
    from apps.logistics.models import MelhorEnvioConfig

    fake = CarrierME()
    settings.MELHOR_ENVIO_TOKEN, settings.MELHOR_ENVIO_CLIENT_SECRET = "token-teste", "segredo-app"
    settings.MELHOR_ENVIO_ENV = "sandbox"
    monkeypatch.setattr(me, "get_client", lambda: fake)
    config = MelhorEnvioConfig.load()
    config.sender = SENDER
    config.save()
    OperationalSetting.objects.update_or_create(key="melhorenvio_quote_enabled", defaults={"value": True})
    return fake


def box(code, inner, weight=130, *, limit=5000, cost=250, wall=1, **extra):
    names = ("length_cm", "width_cm", "height_cm")
    return ShippingPackage.objects.create(
        name=f"Caixa {code}", code=code, weight_g=weight, max_weight_g=limit, cost_cents=cost,
        **{f"inner_{n}": Decimal(str(v)) for n, v in zip(names, inner)},
        **{f"outer_{n}": Decimal(str(v + wall)) for n, v in zip(names, inner)}, **extra)


@pytest.fixture
def boxes(db):
    return {"P": box("P", (16, 11, 6), 60, limit=1000, cost=150), "M": box("M", (22, 16, 10)),
            "G": box("G", (40, 30, 25), 300, limit=10000, cost=600)}


def measured(slug="bolinha-vila", weight=370, dims=(20, 14, 9), **extra):
    item = sku(slug)
    for name, value in {"weight_g": weight, "length_cm": dims[0], "width_cm": dims[1], "height_cm": dims[2], **extra}.items():
        setattr(item, name, value)
    item.save()
    return item


def second(**kwargs):
    """Outro produto vendável, diferente da bolinha."""
    other = (SKU.objects.filter(price_cents__gt=0, is_active=True, purpose__in=("store", "store_box"),
                                product__is_active=True, product__is_recurring_food=False, product__is_originals=False)
             .exclude(product__slug="bolinha-vila").order_by("pk").first())
    return measured(other.product.slug, **kwargs)


def quote(client, tutor, items, **extra):
    body = {"items": [{"sku_id": s.pk, "quantity": q} for s, q in items], "cep": tutor.addresses.first().cep, **extra}
    response = client.post("/api/v1/checkout/quote/", body, format="json")
    assert response.status_code == 200, response.json()
    return response.json()


def buy(auth, api, tutor, items) -> Order:
    client = auth(tutor)
    q = quote(client, tutor, items)
    response = checkout(client, tutor, [{"sku_id": s.pk, "quantity": n} for s, n in items], q["total_cents"],
                        shipping_service_id=q["shipping_service_id"])
    assert response.status_code == 201, response.json()
    webhook(api, "PAYMENT_CONFIRMED", response.json()["payment"]["external_id"], "CONFIRMED")
    return Order.objects.get(pk=response.json()["id"])


def checked(auth, staff, order):
    operator = auth(staff["operacao"])
    shipment = Shipment.objects.get(order=order, resend_of=None)
    base = f"{A}/shipments/{shipment.pk}"
    assert operator.post(f"{base}/start/", {}, format="json").status_code == 200
    counted = {line.sku_code: line.quantity for line in shipment.lines.all()}
    assert operator.post(f"{base}/check/", {"counted": counted}, format="json").status_code == 200
    return operator, shipment, base


def confirm(operator, base, volumes=None, status=200, **extra):
    if volumes is None:
        volumes = operator.get(f"{base}/packing/").json()["suggestion"]["volumes"]
    response = operator.post(f"{base}/packing/", {"action": "confirm", "volumes": volumes, **extra}, format="json")
    assert response.status_code == status, response.json()
    return response.json()


def act(operator, base, verb, status=200, **data):
    response = operator.post(f"{base}/{verb}/", data, format="json")
    assert response.status_code == status, response.json()
    return response.json()


def volumes_of(order):
    return order.packing_estimate["volumes"]


# ---------------------------------------------------------------- 1 a 6: motor e checkout


def test_01_and_05_single_product_quotes_gross_weight(auth, api, tutor, carrier, boxes):
    """370 g de produto + 130 g de caixa = 500 g, com as medidas externas da caixa."""
    order = buy(auth, api, tutor, [(measured(), 1)])
    sent = [c[1]["products"] for c in carrier.calls if c[0] == "calculate"][-1]
    assert sent == [{"id": "VOLUME", "length": 23.0, "width": 17.0, "height": 11.0, "weight": 0.5,
                     "insurance_value": sent[0]["insurance_value"], "quantity": 1}]
    estimate = order.packing_estimate
    assert (estimate["products_weight_g"], estimate["packaging_weight_g"], estimate["gross_weight_g"]) == (370, 130, 500)
    volume = estimate["volumes"][0]
    assert volume["package_code"] == "M" and volume["package_cost_cents"] == 250 and not estimate["estimated"]
    assert estimate["quoted_cents"] == 1500 == order.shipping_quoted_cents and estimate["service"] == "Correios PAC"
    assert estimate["quoted_at"] and estimate["eta_days"] == 7 and estimate["charged_cents"] == order.shipping_cents


def test_02_and_04_more_units_need_a_bigger_box_and_a_new_quote(auth, tutor, carrier, boxes):
    client, item = auth(tutor), measured(weight=200, dims=(14, 10, 5))
    first = quote(client, tutor, [(item, 1)])
    assert first["shipping_cents"] == 1000 + 260  # caixa P
    more = quote(client, tutor, [(item, 6)])
    assert more["shipping_cents"] == 1000 + 1200 + 300  # caixa G
    calls = carrier.count("calculate")
    assert quote(client, tutor, [(item, 6)])["shipping_cents"] == more["shipping_cents"]
    assert carrier.count("calculate") == calls  # cotação repetida vem do cache


def test_03_different_products_share_a_box(auth, api, tutor, carrier, boxes):
    a, b = measured(weight=200, dims=(14, 10, 5)), second(weight=150, dims=(12, 8, 4))
    order = buy(auth, api, tutor, [(a, 1), (b, 2)])
    assert len(volumes_of(order)) == 1
    assert {i["sku_code"]: i["quantity"] for i in volumes_of(order)[0]["items"]} == {a.code: 1, b.code: 2}
    assert volumes_of(order)[0]["products_weight_g"] == 500


def test_06_smaller_volume_but_longer_side_does_not_fit(carrier, boxes):
    """30 × 2 × 2 cm tem menos volume que a caixa M, mas não entra nela."""
    stick = packing.unit_from_sku(measured(weight=100, dims=(30, 2, 2)))
    assert not packing.fits([stick], boxes["M"]) and packing.fits([stick], boxes["G"])


def test_rotation_stacking_protection_and_weight_limits(carrier, boxes):
    upright = packing.unit_from_sku(measured(dims=(5, 5, 14), can_rotate=False))
    assert not packing.fits([upright], boxes["M"])
    assert packing.fits([packing.unit_from_sku(measured(dims=(5, 5, 14), can_rotate=True))], boxes["M"])

    flat = {"weight": 100, "dims": (22, 16, 5)}
    assert packing.fits([packing.unit_from_sku(measured(**flat))] * 2, boxes["M"])
    assert not packing.fits([packing.unit_from_sku(measured(**flat, can_stack=False))] * 2, boxes["M"])

    snug = box("PROT", (22, 16, 10), protection_clearance_cm=1, protection_weight_g=25, protection_cost_cents=80)
    fragile = measured(dims=(20, 14, 8), is_fragile=True, can_stack=True)
    plan = packing.compositions([(fragile, 1)], packages=[snug])[0].as_dict()["volumes"][0]
    assert (plan["protection_weight_g"], plan["protection_cost_cents"], plan["gross_weight_g"]) == (25, 80, 370 + 130 + 25)
    assert not packing.fits([packing.unit_from_sku(measured(dims=(21, 14, 8), is_fragile=True))], snug)

    heavy = packing.unit_from_sku(measured(weight=1100, dims=(10, 8, 4), is_fragile=False))
    assert not packing.fits([heavy], boxes["P"])


def test_plans_are_deterministic_and_never_overlap(carrier, boxes):
    items = [(measured(weight=90, dims=(8, 6, 4)), 30), (second(weight=250, dims=(13, 9, 7)), 7)]
    plans = [json.dumps([p.as_dict() for p in packing.compositions(items)], sort_keys=True) for _ in range(2)]
    assert plans[0] == plans[1]
    units = [packing.unit_from_sku(s) for s, q in items for _ in range(q)]
    room = (400, 300, 250)
    placed, left = packing._place(units, room, None, packing._Budget())
    assert not left
    for i, a in enumerate(placed):
        assert all(a[k] + a[k + 3] <= room[k] for k in range(3))
        for b in placed[i + 1:]:
            assert any(a[k] + a[k + 3] <= b[k] or b[k] + b[k + 3] <= a[k] for k in range(3))


def test_inactive_package_is_ignored_and_missing_data_does_not_block_sale(auth, tutor, carrier, boxes):
    ShippingPackage.objects.update(is_active=False)
    item = measured(weight=None, dims=(None, None, None))
    data = quote(auth(tutor), tutor, [(item, 1)])
    assert data["can_checkout"] and data["shipping_cents"] == 1000 + 300 + 130  # pesos padrão de produto e embalagem
    plan = packing.compositions([(item, 1)])[0]
    assert plan.estimated and plan.missing == {item.code: ["peso", "dimensões"]}


def test_packing_failure_does_not_stop_the_sale(auth, tutor, carrier, boxes, monkeypatch):
    monkeypatch.setattr(packing, "compositions", lambda *a, **k: 1 / 0)
    assert quote(auth(tutor), tutor, [(measured(), 1)])["shipping_cents"] == 1370
    assert OperationalAlert.objects.filter(dedupe_key="packing-failed").exists()


def test_quote_picks_the_cheapest_combination(auth, tutor, carrier):
    """Caixa mais leve e barata de enviar pode custar mais: vale a soma do frete com a embalagem."""
    box("LEVE", (22, 16, 10), 50, cost=900)
    box("PESADA", (22, 16, 11), 150, cost=100)
    order = quote(auth(tutor), tutor, [(measured(), 1)])
    assert order["shipping_cents"] == 1000 + 370 + 150


# ---------------------------------------------------------------- 7 e 8: vários volumes e expedição especial


def test_07_multi_volume_has_one_label_and_tracking_per_volume(auth, api, tutor, staff, carrier, boxes):
    order = buy(auth, api, tutor, [(measured(weight=4000, dims=(25, 20, 20)), 4)])
    assert [v["gross_weight_g"] for v in volumes_of(order)] == [8300, 8300]
    assert order.shipping_quoted_cents == 2 * (1000 + 8300)

    operator, shipment, base = checked(auth, staff, order)
    confirm(operator, base)
    act(operator, base, "buy_label")
    shipment.refresh_from_db()
    rows = list(shipment.labels.order_by("volume_position"))
    assert [(r.external_id, r.tracking_code) for r in rows] == [("me-1", "BR1"), ("me-2", "BR2")]
    assert shipment.label_cost_cents == 2 * 9300 and carrier.count("cart") == 2 and carrier.count("checkout") == 1
    carts = [c[1] for c in carrier.calls if c[0] == "cart"]
    assert all(len(c["volumes"]) == 1 and c["products"][0]["quantity"] == "2" for c in carts)
    assert carts[1]["options"]["tags"][0]["tag"].endswith("volume 2")

    FiscalDocument.objects.filter(shipment=shipment).update(status="not_required", decision_note="teste")
    labels.handle_webhook({"event": "order.posted", "data": {"id": "me-1", "status": "posted"}})
    labels.handle_webhook({"event": "order.posted", "data": {"id": "me-2", "status": "posted"}})
    shipment.refresh_from_db()
    assert shipment.status == "shipped"
    sent = OutboundEmail.objects.filter(kind="shipped")
    assert sent.count() == 1  # um aviso só, com os dois rastreios
    delivery = auth(tutor).get("/api/v1/me/deliveries/").json()
    delivery = (delivery["results"] if isinstance(delivery, dict) else delivery)[0]
    assert [t["tracking_code"] for t in delivery["trackings"]] == ["BR1", "BR2"]

    labels.handle_webhook({"event": "order.delivered", "data": {"id": "me-1", "status": "delivered"}})
    shipment.refresh_from_db()
    assert shipment.status == "shipped"  # falta o segundo volume
    labels.handle_webhook({"event": "order.delivered", "data": {"id": "me-2", "status": "delivered"}})
    shipment.refresh_from_db()
    assert shipment.status == "delivered"


def test_08_special_shipping(auth, api, tutor, carrier, boxes):
    bag = measured(weight=10100, dims=(60, 40, 12), ships_in_own_package=True)
    small = second(weight=100, dims=(8, 8, 3))
    volumes = volumes_of(buy(auth, api, tutor, [(bag, 1), (small, 1)]))
    assert sorted((v["kind"], v["gross_weight_g"]) for v in volumes) == [("own", 10100), ("package", 160)]

    alone = measured(weight=300, dims=(14, 10, 5), ships_in_own_package=False, ships_alone=True)
    plan = packing.compositions([(alone, 2), (small, 1)])[0].as_dict()["volumes"]
    assert sorted(sum(i["quantity"] for i in v["items"]) for v in plan) == [1, 1, 1]


# ---------------------------------------------------------------- 9: conferência


def test_09_manual_correction_prevails_and_keeps_the_estimate(auth, api, tutor, staff, carrier, boxes):
    order = buy(auth, api, tutor, [(measured(), 1)])
    before = json.dumps(order.packing_estimate, sort_keys=True)
    operator, shipment, base = checked(auth, staff, order)
    assert act(operator, base, "buy_label", status=400)["code"] == "packing_required"
    assert "buy_label" not in operator.get(f"{base}/").json()["allowed_actions"]

    volume = {**volumes_of(order)[0], "gross_weight_g": 900, "height_cm": 14}
    warned = confirm(operator, base, [volume], status=409)
    assert warned["code"] == "packing_changes" and warned["freight_cents"] == 1900
    assert {c["field"] for c in warned["changes"] if c["relevant"]} == {"weight", "size", "freight"}
    assert not ShipmentVolume.objects.exists()

    done = confirm(operator, base, [volume], accept_changes=True)
    assert done["freight_cents"] == 1900 and done["confirmed_by"] and done["costs"]["charged_cents"] == 1500
    order.refresh_from_db()
    shipment.refresh_from_db()
    assert json.dumps(order.packing_estimate, sort_keys=True) == before and shipment.packing_estimate == order.packing_estimate
    assert order.shipping_cents == 1500  # pedido pago não muda

    act(operator, base, "buy_label")
    cart = next(c[1] for c in carrier.calls if c[0] == "cart")
    assert cart["volumes"] == [{"height": 14.0, "width": 17.0, "length": 23.0, "weight": 0.9}]
    assert confirm(operator, base, [volume], status=400, accept_changes=True)["code"] == "label_active"


def test_conference_same_as_checkout_needs_no_extra_confirmation(auth, api, tutor, staff, carrier, boxes):
    order = buy(auth, api, tutor, [(measured(), 1)])
    operator, _, base = checked(auth, staff, order)
    assert confirm(operator, base)["confirmed_at"]


def test_conference_validation(auth, api, tutor, staff, carrier, boxes):
    item = measured()
    order = buy(auth, api, tutor, [(item, 2)])
    operator, shipment, base = checked(auth, staff, order)
    good = operator.get(f"{base}/packing/").json()["suggestion"]["volumes"][0]

    def refused(volumes, text):
        body = confirm(operator, base, volumes, status=400, accept_changes=True)
        assert text in body["detail"], body

    one = [{"sku_id": item.pk, "quantity": 1}]
    refused([], "ao menos um volume")
    refused([{**good, "items": one}], "somam 1")
    refused([{**good, "items": []}], "vazio")
    refused([{**good, "items": [{"sku_id": 999999, "quantity": 2}]}], "não é desta expedição")
    refused([{**good, "gross_weight_g": 0}], "peso")
    refused([{**good, "length_cm": -3}], "comprimento")
    boxes["P"].is_active = False
    boxes["P"].save()
    refused([{**good, "package_id": boxes["P"].pk}], "inativa")

    # dividir em dois volumes: soma confere, frete de cada um é cotado
    split = [{"package_id": boxes["M"].pk, "items": one}, {"package_id": boxes["M"].pk, "items": one}]
    preview = operator.post(f"{base}/packing/", {"action": "quote", "volumes": split}, format="json").json()
    assert preview["freight_cents"] == 2 * 1500 and len(preview["volumes"]) == 2
    tight = confirm(operator, base, [{**good, "package_id": boxes["M"].pk, "gross_weight_g": 100}], status=409)
    assert any("menor que o dos produtos" in w for w in tight["warnings"]) and any("não cabem" in w for w in tight["warnings"])
    assert auth(staff["financeiro"]).post(f"{base}/packing/", {"action": "quote", "volumes": split},
                                          format="json").status_code == 403


def test_product_without_weight_must_be_weighed(auth, api, tutor, staff, carrier, boxes):
    order = buy(auth, api, tutor, [(measured(weight=None), 1)])
    operator, _, base = checked(auth, staff, order)
    volume = {**volumes_of(order)[0], "gross_weight_g": None}
    assert "Pese o volume 1" in confirm(operator, base, [volume], status=400)["detail"]


def test_price_increase_between_conference_and_purchase(auth, api, tutor, staff, carrier, boxes):
    operator, shipment, base = checked(auth, staff, buy(auth, api, tutor, [(measured(), 1)]))
    confirm(operator, base)
    carrier.base_cents = 3000
    changed = act(operator, base, "buy_label", status=409, expected_cents=1500)
    assert changed["code"] == "freight_changed" and changed["price_cents"] == 3500 and carrier.count("cart") == 0
    act(operator, base, "buy_label", expected_cents=3500)


# ---------------------------------------------------------------- 10: cancelamento e reemissão


def test_10_cancel_and_reissue_keeps_history(auth, api, tutor, staff, carrier, boxes):
    order = buy(auth, api, tutor, [(measured(), 1)])
    operator, shipment, base = checked(auth, staff, order)
    FiscalDocument.objects.filter(shipment=shipment).update(status="not_required", decision_note="teste")
    confirm(operator, base)
    act(operator, base, "buy_label")
    reserved = list(shipment.lines.values_list("reserve_key", flat=True))
    act(operator, base, "cancel_label", reason="peso errado")

    old = ShipmentLabel.objects.get(external_id="me-1")
    assert old.canceled_at and old.cancel_reason == "peso errado" and old.canceled_by == staff["operacao"]
    assert old.refund_status == "pending" and old.refund_cents == 1500 and old.tracking_code == "BR1"
    order.refresh_from_db()
    shipment.refresh_from_db()
    assert order.status == "fulfilling" and order.payments.get().status == "CONFIRMED" and shipment.status == "checked"
    assert FiscalDocument.objects.get(shipment=shipment).status == "not_required"
    assert list(shipment.lines.values_list("reserve_key", flat=True)) == reserved
    assert shipment.packing_confirmed_at is None and shipment.volumes.count() == 1
    costs = operator.get(f"{base}/").json()["conference"]["costs"]
    assert (costs["refund_pending_cents"], costs["lost_cents"], costs["label_cents"]) == (1500, 0, 0)

    volume = {**volumes_of(order)[0], "gross_weight_g": 700}
    confirm(operator, base, [volume], accept_changes=True)
    act(operator, base, "buy_label")
    detail = operator.get(f"{base}/").json()
    assert detail["tracking_code"] == "BR2" and detail["label"]["cost_cents"] == 1700
    assert [(x["external_id"], x["active"]) for x in detail["labels"]] == [("me-2", True), ("me-1", False)]
    customer = auth(tutor).get(f"/api/v1/me/orders/{order.pk}/").json()
    assert [t["tracking_code"] for t in customer["shipments"][0]["trackings"]] == ["BR2"]

    # aviso atrasado da etiqueta antiga não mexe na nova
    for status in ("canceled", "posted", "delivered"):
        labels.handle_webhook({"event": f"order.{status}", "data": {"id": "me-1", "status": status}})
    shipment.refresh_from_db()
    assert shipment.label_external_id == "me-2" and shipment.status == "checked" and shipment.tracking_code == "BR2"


def test_cancel_waits_for_the_provider(auth, api, tutor, staff, carrier, boxes):
    operator, shipment, base = checked(auth, staff, buy(auth, api, tutor, [(measured(), 1)]))
    confirm(operator, base)
    act(operator, base, "buy_label")
    carrier.cancel_answer = False
    act(operator, base, "cancel_label", reason="endereço")
    label = ShipmentLabel.objects.get()
    assert label.canceled_at is None and label.cancel_requested_at and label.refund_status == "none"
    detail = operator.get(f"{base}/").json()
    assert detail["label"]["cancel_pending"] and detail["labels"][0]["status_label"] == "Cancelamento aguardando confirmação"
    assert confirm(operator, base, status=400)["code"] == "label_active"

    labels.handle_webhook({"event": "order.cancelled", "data": {"id": "me-1", "status": "canceled"}})
    label.refresh_from_db()
    assert label.canceled_at and label.refund_status == "pending" and label.cancel_reason == "endereço"
    assert not OperationalAlert.objects.filter(dedupe_key__startswith="me-canceled").exists()  # fomos nós que pedimos


def test_posted_label_cannot_be_canceled(auth, api, tutor, staff, carrier, boxes):
    operator, shipment, base = checked(auth, staff, buy(auth, api, tutor, [(measured(), 1)]))
    confirm(operator, base)
    act(operator, base, "buy_label")
    carrier.orders["me-1"]["status"] = "posted"  # o aviso ainda não chegou aqui
    assert "já recebeu" in act(operator, base, "cancel_label", status=400, reason="erro")["detail"]
    assert carrier.count("cancel") == 0 and ShipmentLabel.objects.get().canceled_at is None


def test_unpaid_label_leaves_the_cart_without_refund(auth, api, tutor, staff, carrier, boxes):
    operator, shipment, base = checked(auth, staff, buy(auth, api, tutor, [(measured(), 1)]))
    confirm(operator, base)
    carrier.checkout_error = "Saldo insuficiente"
    act(operator, base, "buy_label", status=502)
    act(operator, base, "cancel_label", reason="desisti")
    label = ShipmentLabel.objects.get()
    assert carrier.count("remove") == 1 and label.canceled_at and label.refund_status == "none"


# ---------------------------------------------------------------- 11: falhas da integração


def test_11_payment_timeout_is_checked_before_paying_again(auth, api, tutor, staff, carrier, boxes):
    operator, shipment, base = checked(auth, staff, buy(auth, api, tutor, [(measured(), 1)]))
    confirm(operator, base)
    carrier.checkout_error = "timeout_paid"
    act(operator, base, "buy_label", status=502)
    assert ShipmentLabel.objects.get().checkout_uncertain
    act(operator, base, "buy_label")
    assert carrier.count("checkout") == 1 and carrier.count("cart") == 1
    shipment.refresh_from_db()
    assert shipment.label_registered_at and shipment.label_busy_until is None


def test_11_partial_cart_resumes_only_what_is_missing(auth, api, tutor, staff, carrier, boxes):
    order = buy(auth, api, tutor, [(measured(weight=4000, dims=(25, 20, 20)), 4)])
    operator, shipment, base = checked(auth, staff, order)
    confirm(operator, base)
    carrier.cart_error = 1  # o segundo volume falha
    act(operator, base, "buy_label", status=502)
    assert ShipmentLabel.objects.count() == 1 and carrier.count("checkout") == 0
    shipment.refresh_from_db()
    assert shipment.label_registered_at is None and not shipment.trackings()
    carrier.cart_error = None
    act(operator, base, "buy_label")
    assert sorted(ShipmentLabel.objects.values_list("volume_position", flat=True)) == [1, 2]
    assert [c[1] for c in carrier.calls if c[0] == "checkout"] == [["me-1", "me-2"]]


def test_11_cancel_failure_and_timeout(auth, api, tutor, staff, carrier, boxes):
    operator, shipment, base = checked(auth, staff, buy(auth, api, tutor, [(measured(), 1)]))
    confirm(operator, base)
    act(operator, base, "buy_label")
    carrier.cancel_error = "refused"
    act(operator, base, "cancel_label", status=502, reason="x")
    label = ShipmentLabel.objects.get()
    assert label.canceled_at is None and label.cancel_requested_at is None
    carrier.cancel_error = "timeout"  # não se sabe se cancelou
    act(operator, base, "cancel_label", status=502, reason="x")
    label.refresh_from_db()
    assert label.canceled_at is None and label.cancel_requested_at
    carrier.orders["me-1"]["status"] = "canceled"
    carrier.cancel_error = None
    act(operator, base, "cancel_label", reason="x")
    label.refresh_from_db()
    assert label.canceled_at and label.refund_status == "pending"


def test_quote_failure_at_conference_changes_nothing(auth, api, tutor, staff, carrier, boxes):
    operator, _, base = checked(auth, staff, buy(auth, api, tutor, [(measured(), 1)]))
    carrier.quote_error = "fora do ar"
    volumes = operator.get(f"{base}/packing/").json()["suggestion"]["volumes"]
    assert "fora do ar" in confirm(operator, base, volumes, status=502)["detail"]
    assert not ShipmentVolume.objects.exists()


# ---------------------------------------------------------------- 12: duplicidade e simultaneidade


def test_12_busy_shipment_and_repeated_clicks(auth, api, tutor, staff, carrier, boxes):
    operator, shipment, base = checked(auth, staff, buy(auth, api, tutor, [(measured(), 1)]))
    confirm(operator, base)
    Shipment.objects.filter(pk=shipment.pk).update(label_busy_until=timezone.now() + timezone.timedelta(seconds=60))
    assert act(operator, base, "buy_label", status=409)["code"] == "label_busy"
    Shipment.objects.filter(pk=shipment.pk).update(label_busy_until=timezone.now() - timezone.timedelta(seconds=1))
    act(operator, base, "buy_label")
    act(operator, base, "buy_label")  # clique repetido
    assert (carrier.count("cart"), carrier.count("checkout")) == (1, 1)


@pytest.mark.django_db(transaction=True)
def test_12_simultaneous_purchases_create_one_label(auth, api, tutor, staff, carrier, boxes):
    from django.db import connection

    operator, shipment, base = checked(auth, staff, buy(auth, api, tutor, [(measured(), 1)]))
    confirm(operator, base)
    inside, release, results = threading.Event(), threading.Event(), []
    original = carrier.add_to_cart

    def slow(body):
        inside.set()
        release.wait(10)
        return original(body)

    carrier.add_to_cart = slow

    def purchase():
        try:
            labels.buy_label(Shipment.objects.get(pk=shipment.pk), actor=staff["operacao"])
            results.append("ok")
        except labels.DomainError as exc:
            results.append(exc.code)
        finally:
            connection.close()

    first = threading.Thread(target=purchase)
    first.start()
    assert inside.wait(10)
    second_try = threading.Thread(target=purchase)
    second_try.start()
    second_try.join(10)
    release.set()
    first.join(10)
    assert results == ["label_busy", "ok"] and ShipmentLabel.objects.count() == 1 and carrier.count("checkout") == 1


# ---------------------------------------------------------------- 13: financeiro


def _dre():
    result = finance.month_result(finance.parse_month(None))
    return result["store_freight"], result["store_packaging"]


def test_13_finance_counts_real_costs_once(auth, api, tutor, staff, carrier, boxes):
    CostItem.objects.filter(kind="per_order").delete()
    CostItem.objects.create(name="Embalagem média", kind="per_order", category="packaging", amount_cents=400,
                            operation="store", starts_on=timezone.localdate().replace(day=1))
    order = buy(auth, api, tutor, [(measured(), 1)])
    freight, packaging = _dre()
    assert freight["cost_cents"] == freight["estimated_cents"] == 1500 and packaging == {"cost_cents": 0, "orders": 0}

    operator, shipment, base = checked(auth, staff, order)
    confirm(operator, base)
    act(operator, base, "buy_label")
    act(operator, base, "cancel_label", reason="peso errado")
    confirm(operator, base, [{**volumes_of(order)[0], "gross_weight_g": 700}], accept_changes=True)
    act(operator, base, "buy_label")
    freight, packaging = _dre()
    # a cancelada, com reembolso pendente, não é despesa; a embalagem real substitui o custo médio
    assert (freight["cost_cents"], freight["refund_pending_cents"], freight["lost_cents"]) == (1700, 1500, 0)
    assert packaging == {"cost_cents": 250, "orders": 1}

    old = ShipmentLabel.objects.get(external_id="me-1")
    url = f"{A}/shipping-labels/{old.pk}"
    assert operator.post(f"{url}/refund-confirm/", {}, format="json").status_code == 403
    money = auth(staff["financeiro"])
    assert money.post(f"{url}/refund-confirm/", {"cents": 9999}, format="json").status_code == 400
    assert money.post(f"{url}/refund-confirm/", {"cents": 1200}, format="json").json()["refund_status"] == "confirmed"
    active = ShipmentLabel.objects.get(external_id="me-2")
    adjust = money.post(f"{A}/shipping-labels/{active.pk}/adjust/", {"cents": 200, "note": "peso conferido"}, format="json")
    assert adjust.json()["total_cents"] == 1900
    freight, _ = _dre()
    assert (freight["cost_cents"], freight["lost_cents"], freight["refund_pending_cents"]) == (1900 + 300, 300, 0)
    costs = operator.get(f"{base}/").json()["conference"]["costs"]
    assert costs["final_cents"] == 1700 + 200 + 250 + 300 and costs["refund_confirmed_cents"] == 1200


def test_13_stock_consumption_uses_the_confirmed_box(auth, api, tutor, staff, carrier, boxes):
    from apps.inventory import services as stock
    from apps.inventory.models import StockMovement
    from apps.purchasing.models import ConsumptionRule

    OperationalSetting.objects.update_or_create(key="packaging_consumption_enabled", defaults={"value": True})
    supply = SKU.objects.exclude(pk=sku("bolinha-vila").pk).order_by("-pk").first()
    supply.purpose, supply.cost_cents = "operational", 250
    supply.save()
    stock.receive(supply, 5, actor=staff["operacao"], reason="teste")
    boxes["M"].supply_sku = supply
    boxes["M"].save()
    ConsumptionRule.objects.create(sku=supply, quantity=1, per="order")
    order = buy(auth, api, tutor, [(measured(), 1)])
    operator, shipment, base = checked(auth, staff, order)
    FiscalDocument.objects.filter(shipment=shipment).update(status="not_required", decision_note="teste")
    confirm(operator, base)
    act(operator, base, "buy_label")
    act(operator, base, "ship")
    used = StockMovement.objects.filter(kind="consume", sku=supply)
    assert sum(-m.quantity for m in used) == 1  # a caixa conferida, sem somar a da receita
    assert _dre()[1] == {"cost_cents": 0, "orders": 0}  # com a baixa ligada, o custo vem só do estoque


# ---------------------------------------------------------------- impressão, automático e cadastro


def test_automatic_purchase_waits_for_the_conference(auth, api, tutor, staff, carrier, boxes,
                                                     django_capture_on_commit_callbacks):
    from apps.logistics import printing

    LabelPrintSettings.objects.update_or_create(pk=LabelPrintSettings.load().pk, defaults={"auto_buy_on_invoice": True})
    operator, shipment, base = checked(auth, staff, buy(auth, api, tutor, [(measured(), 1)]))
    FiscalDocument.objects.filter(shipment=shipment).update(
        status="authorized", number="123", access_key="35261212345678000195550010000001231000001234")
    printing.after_invoice_authorized(shipment.pk)
    assert carrier.count("cart") == 0 and not OperationalAlert.objects.filter(dedupe_key__startswith="label-auto-buy").exists()
    with django_capture_on_commit_callbacks(execute=True):
        confirm(operator, base)
    shipment.refresh_from_db()
    assert shipment.label_registered_at and LabelPrintJob.objects.filter(kind="label").count() == 1

    act(operator, base, "cancel_label", reason="reemitir")
    assert LabelPrintJob.objects.get(kind="label").status == "canceled"
    with django_capture_on_commit_callbacks(execute=True):
        confirm(operator, base)
    assert carrier.count("cart") == 1  # reemissão é sempre manual


def test_print_queue_has_one_job_per_volume(auth, api, tutor, staff, carrier, boxes):
    order = buy(auth, api, tutor, [(measured(weight=4000, dims=(25, 20, 20)), 4)])
    operator, shipment, base = checked(auth, staff, order)
    confirm(operator, base)
    act(operator, base, "buy_label")
    act(operator, base, "print_label")
    act(operator, base, "print_label")
    assert sorted(LabelPrintJob.objects.values_list("label__external_id", flat=True)) == ["me-1", "me-2"]


def test_package_registry_rules(auth, api, tutor, staff, carrier, boxes):
    operator = auth(staff["operacao"])
    body = {"name": "Envelope", "code": "env-1", "kind": "envelope", "weight_g": 20, "inner_length_cm": 25,
            "inner_width_cm": 18, "inner_height_cm": 3, "outer_length_cm": 26, "outer_width_cm": 19, "outer_height_cm": 3,
            "max_weight_g": 500, "cost_cents": 80}
    created = operator.post(f"{A}/shipping-packages/", body, format="json")
    assert created.status_code == 201 and created.json()["code"] == "ENV-1"
    assert operator.post(f"{A}/shipping-packages/", body, format="json").status_code == 400  # código repetido
    assert operator.post(f"{A}/shipping-packages/", {**body, "code": "x", "outer_width_cm": 10}, format="json").status_code == 400
    assert auth(staff["financeiro"]).post(f"{A}/shipping-packages/", {**body, "code": "y"}, format="json").status_code == 403
    assert auth(tutor).get(f"{A}/shipping-packages/").status_code == 403

    item = measured(weight=None)
    listing = operator.get(f"{A}/shipping-packages/").json()
    assert {"code": item.code, "missing": ["peso"]}.items() <= next(g for g in listing["gaps"] if g["id"] == item.pk).items()
    plans = operator.post(f"{A}/shipping-packages/simulate/", {"items": [{"sku_id": item.pk, "quantity": 1}]}, format="json").json()
    assert plans["plans"][0]["volumes"][0]["package_code"] == "M"

    shipping, _, base = checked(auth, staff, buy(auth, api, tutor, [(measured(), 1)]))
    confirm(shipping, base)
    used = operator.delete(f"{A}/shipping-packages/{boxes['M'].pk}/")
    assert used.status_code == 400 and "Desative" in used.json()["detail"]
    assert operator.patch(f"{A}/shipping-packages/{boxes['M'].pk}/", {"is_active": False}, format="json").json()["is_active"] is False
    assert operator.delete(f"{A}/shipping-packages/{created.json()['id']}/").status_code == 204


def test_labels_screen_lists_pending_refunds(auth, api, tutor, staff, carrier, boxes):
    operator, _, base = checked(auth, staff, buy(auth, api, tutor, [(measured(), 1)]))
    confirm(operator, base)
    act(operator, base, "buy_label")
    act(operator, base, "cancel_label", reason="erro")
    data = operator.get(f"{A}/shipping-labels/?status=refund_pending").json()
    assert data["totals"]["refund_pending_cents"] == 1500 and len(data["rows"]) == 1 and data["can_refund"] is False
    assert operator.get(f"{A}/shipping-labels/?status=active").json()["rows"] == []


# ---------------------------------------------------------------- 14: regressão


def test_14_order_from_before_this_release_can_still_ship(auth, api, tutor, staff, carrier, boxes):
    """Pedido pago antes da mudança não tem composição guardada: a conferência usa a sugestão do motor."""
    order = buy(auth, api, tutor, [(measured(), 1)])
    Order.objects.filter(pk=order.pk).update(packing_estimate=None)
    Shipment.objects.filter(order=order).update(packing_estimate=None)
    operator, shipment, base = checked(auth, staff, order)
    assert operator.get(f"{base}/").json()["conference"]["estimate"] is None
    confirm(operator, base)
    act(operator, base, "buy_label")
    order.refresh_from_db()
    shipment.refresh_from_db()
    assert order.packing_estimate is None and shipment.packing_estimate["source"] == "conference"


def test_14_manual_label_keeps_working(auth, api, tutor, staff, carrier, boxes):
    operator, shipment, base = checked(auth, staff, buy(auth, api, tutor, [(measured(), 1)]))
    act(operator, base, "label", carrier="Motoboy", tracking_code="MOTO-1")
    shipment.refresh_from_db()
    assert shipment.tracking_code == "MOTO-1" and [t["tracking_code"] for t in shipment.trackings()] == ["MOTO-1"]
