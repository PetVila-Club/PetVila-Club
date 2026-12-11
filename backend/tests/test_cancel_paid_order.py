"""Cancelar pelo /admin um pedido pago que ainda não saiu (ex.: estornado direto no Asaas)."""

import pytest

from apps.inventory.models import StockLevel
from apps.logistics.models import Shipment
from apps.orders.models import Order
from apps.payments.models import Payment, Refund

from .conftest import webhook
from .test_store_checkout import checkout, sku


@pytest.fixture
def paid_order(auth, api, tutor):
    order = checkout(auth(tutor), tutor, [{"sku_id": sku("bolinha-vila").pk, "quantity": 2}], 2 * 3990 + 1490).json()
    webhook(api, "PAYMENT_RECEIVED", order["payment"]["external_id"], "RECEIVED", event_id="evt_paid")
    return Order.objects.get(pk=order["id"])


def _detail(client, order):
    return client.get(f"/api/v1/admin/orders/{order.pk}/").json()


def test_cancel_after_partial_refund_returns_rest_and_stock(auth, paid_order, staff):
    s = sku("bolinha-vila")
    reserved_before = StockLevel.objects.get(sku=s).reserved
    payment = Payment.objects.get(order=paid_order)
    Refund.objects.create(payment=payment, value_cents=500, reason="Asaas", status="done", idempotency_key="x")
    Payment.objects.filter(pk=payment.pk).update(refunded_cents=500)
    gestor = auth(staff["gestor"])
    pc = _detail(gestor, paid_order)["paid_cancel"]
    assert pc["allowed"] and pc["refunded_cents"] == 500 and pc["remaining_cents"] == payment.value_cents - 500

    r = gestor.post(f"/api/v1/admin/orders/{paid_order.pk}/cancel-paid/",
                    {"reason": "Cliente desistiu", "refund_remaining": True, "key": "1"}, format="json")
    assert r.status_code == 200, r.content
    paid_order.refresh_from_db()
    payment.refresh_from_db()
    assert paid_order.status == Order.Status.CANCELED
    assert payment.refunded_cents == payment.value_cents
    assert not Shipment.objects.filter(order=paid_order).exclude(status="canceled").exists()
    assert StockLevel.objects.get(sku=s).reserved == reserved_before - 2
    assert _detail(gestor, paid_order)["paid_cancel"] is None


def test_cancel_without_refunding_rest(auth, paid_order, staff):
    payment = Payment.objects.get(order=paid_order)
    r = auth(staff["financeiro"]).post(f"/api/v1/admin/orders/{paid_order.pk}/cancel-paid/",
                                       {"reason": "Já combinado", "refund_remaining": False}, format="json")
    assert r.status_code == 200
    payment.refresh_from_db()
    assert payment.refunded_cents == 0
    assert Order.objects.get(pk=paid_order.pk).status == Order.Status.CANCELED


def test_cannot_cancel_shipped_or_without_role(auth, paid_order, staff):
    assert auth(staff["operacao"]).post(f"/api/v1/admin/orders/{paid_order.pk}/cancel-paid/",
                                        {"reason": "x"}, format="json").status_code == 403
    Shipment.objects.filter(order=paid_order).update(status="shipped")
    gestor = auth(staff["gestor"])
    assert _detail(gestor, paid_order)["paid_cancel"]["allowed"] is False
    r = gestor.post(f"/api/v1/admin/orders/{paid_order.pk}/cancel-paid/", {"reason": "x"}, format="json")
    assert r.status_code == 400
    assert gestor.post(f"/api/v1/admin/orders/{paid_order.pk}/cancel-paid/", {"reason": ""}, format="json").status_code == 400
