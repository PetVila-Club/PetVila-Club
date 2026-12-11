"""Conciliação com o Asaas: webhook perdido não pode fazer a loja cancelar um pedido pago."""

from datetime import timedelta

import pytest
from django.utils import timezone

from apps.core.models import OperationalAlert
from apps.orders.models import Order
from apps.payments import services as pay
from apps.payments.asaas import AsaasError
from apps.payments.models import Payment

from .test_store_checkout import checkout, sku


class StubAsaas:
    def __init__(self, status="PENDING", fail=False):
        self.status, self.fail, self.deleted = status, fail, []

    def get_payment(self, payment_id):
        if self.fail:
            raise AsaasError("Falha de comunicação com o Asaas: ConnectTimeout")
        payment = Payment.objects.get(external_id=payment_id)
        return {"id": payment_id, "status": self.status, "value": payment.value_cents / 100}

    def delete_payment(self, payment_id):
        self.deleted.append(payment_id)
        return {"deleted": True, "id": payment_id}


@pytest.fixture
def expired_order(auth, tutor):
    s = sku("bolinha-vila")
    order = checkout(auth(tutor), tutor, [{"sku_id": s.pk, "quantity": 1}], 3990 + 1490).json()
    Order.objects.filter(pk=order["id"]).update(expires_at=timezone.now() - timedelta(minutes=1))
    Payment.objects.filter(order_id=order["id"]).update(created_at=timezone.now() - timedelta(hours=49))
    return Order.objects.get(pk=order["id"])


def _patch(monkeypatch, stub):
    monkeypatch.setattr(pay, "get_client", lambda: stub)
    import apps.payments.asaas as asaas_mod

    monkeypatch.setattr(asaas_mod, "get_client", lambda: stub)
    return stub


def test_expire_confirms_order_paid_when_webhook_was_lost(monkeypatch, expired_order):
    from apps.orders.services import expire_unpaid_orders

    stub = _patch(monkeypatch, StubAsaas(status="RECEIVED"))
    assert expire_unpaid_orders() == 0
    expired_order.refresh_from_db()
    assert expired_order.status != Order.Status.PENDING_PAYMENT
    assert expired_order.status not in (Order.Status.CANCELED,)
    assert Payment.objects.get(order=expired_order).status == "RECEIVED"
    assert stub.deleted == []
    assert OperationalAlert.objects.filter(dedupe_key__startswith="reconciled-paid:").exists()


def test_expire_skips_when_asaas_unreachable(monkeypatch, expired_order):
    from apps.orders.services import expire_unpaid_orders

    _patch(monkeypatch, StubAsaas(fail=True))
    assert expire_unpaid_orders() == 0
    expired_order.refresh_from_db()
    assert expired_order.status == Order.Status.PENDING_PAYMENT


def test_expire_still_cancels_really_unpaid(monkeypatch, expired_order):
    from apps.orders.services import expire_unpaid_orders

    stub = _patch(monkeypatch, StubAsaas(status="PENDING"))
    assert expire_unpaid_orders() == 1
    expired_order.refresh_from_db()
    assert expired_order.status == Order.Status.CANCELED
    assert len(stub.deleted) == 1


def test_hourly_reconcile_marks_paid(monkeypatch, expired_order):
    Order.objects.filter(pk=expired_order.pk).update(expires_at=timezone.now() + timedelta(hours=10))
    _patch(monkeypatch, StubAsaas(status="CONFIRMED"))
    summary = pay.reconcile_open_payments()
    assert summary["checked"] == 1 and summary["paid"] == 1
    assert pay.reconcile_open_payments()["checked"] == 0
