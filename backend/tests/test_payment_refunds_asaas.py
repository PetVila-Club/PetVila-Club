"""Estornos feitos direto no painel do Asaas precisam aparecer na loja (cobrança, pedido e DRE)."""

import pytest
from django.utils import timezone

from apps.core.models import OperationalAlert
from apps.orders.models import Order
from apps.payments import services as pay
from apps.payments.models import Payment, PaymentEvent, Refund

from .conftest import webhook
from .test_store_checkout import checkout, sku

URL = "/api/v1/payments/asaas/webhook/"


def send(api, event, pid, status, *, refunds=None, event_id):
    payment = {"id": pid, "status": status}
    if refunds is not None:
        payment["refunds"] = refunds
    return api.post(URL, {"id": event_id, "event": event, "payment": payment}, format="json",
                    HTTP_ASAAS_ACCESS_TOKEN="test-webhook-token").json()["result"]


class StubAsaas:
    def __init__(self, status="RECEIVED", refunds=None):
        self.status, self.refunds, self.calls = status, refunds, 0

    def get_payment(self, payment_id):
        self.calls += 1
        p = Payment.objects.get(external_id=payment_id)
        return {"id": payment_id, "status": self.status, "value": p.value_cents / 100, "refunds": self.refunds}

    def refund_payment(self, payment_id, value_cents, description):
        return {"id": payment_id, "status": "RECEIVED"}


def _patch(monkeypatch, stub):
    import apps.payments.asaas as asaas_mod

    monkeypatch.setattr(pay, "get_client", lambda: stub)
    monkeypatch.setattr(asaas_mod, "get_client", lambda: stub)
    return stub


@pytest.fixture
def paid(auth, api, tutor):
    order = checkout(auth(tutor), tutor, [{"sku_id": sku("bolinha-vila").pk, "quantity": 1}], 3990 + 1490).json()
    pid = order["payment"]["external_id"]
    webhook(api, "PAYMENT_RECEIVED", pid, "RECEIVED", event_id="evt_paid")
    return Payment.objects.get(external_id=pid)


def test_partial_refund_from_asaas_with_refunds_in_payload(api, paid):
    result = send(api, "PAYMENT_PARTIALLY_REFUNDED", paid.external_id, "RECEIVED", event_id="evt_r1",
                  refunds=[{"value": 10.0, "status": "DONE", "description": "Produto avariado"}])
    assert result == "refund_registered"
    paid.refresh_from_db()
    assert paid.refunded_cents == 1000 and paid.status == "RECEIVED"
    refund = Refund.objects.get(payment=paid)
    assert refund.status == Refund.Status.DONE and refund.requested_by is None
    assert "Produto avariado" in refund.reason
    assert Order.objects.get(pk=paid.order_id).status != Order.Status.REFUNDED  # parcial não muda o pedido
    assert OperationalAlert.objects.filter(dedupe_key__startswith="provider-refund:").exists()
    # Mesmo aviso de novo (ou outro evento com a mesma lista) não duplica.
    assert send(api, "PAYMENT_UPDATED", paid.external_id, "RECEIVED", event_id="evt_r2",
                refunds=[{"value": 10.0, "status": "DONE"}]) == "noop"
    assert Refund.objects.filter(payment=paid).count() == 1


def test_partial_refund_without_list_fetches_from_asaas(monkeypatch, api, paid):
    stub = _patch(monkeypatch, StubAsaas(refunds=[{"value": 4.5, "status": "DONE"}, {"value": 9, "status": "CANCELLED"}]))
    assert send(api, "PAYMENT_PARTIALLY_REFUNDED", paid.external_id, "RECEIVED", event_id="evt_r1") == "refund_registered"
    assert stub.calls == 1
    paid.refresh_from_db()
    assert paid.refunded_cents == 450


def test_second_partial_refund_records_only_the_difference(api, paid):
    send(api, "PAYMENT_PARTIALLY_REFUNDED", paid.external_id, "RECEIVED", event_id="e1",
         refunds=[{"value": 10, "status": "DONE"}])
    send(api, "PAYMENT_PARTIALLY_REFUNDED", paid.external_id, "RECEIVED", event_id="e2",
         refunds=[{"value": 10, "status": "DONE"}, {"value": 5, "status": "DONE"}])
    paid.refresh_from_db()
    assert paid.refunded_cents == 1500
    assert sorted(Refund.objects.filter(payment=paid).values_list("value_cents", flat=True)) == [500, 1000]


def test_full_refund_from_asaas_marks_order_refunded(api, paid):
    total = paid.value_cents / 100
    result = send(api, "PAYMENT_REFUNDED", paid.external_id, "REFUNDED", event_id="e1",
                  refunds=[{"value": total, "status": "DONE"}])
    assert result == "refunded+refund_registered"
    paid.refresh_from_db()
    assert paid.refunded_cents == paid.value_cents
    assert Refund.objects.filter(payment=paid).count() == 1
    assert Order.objects.get(pk=paid.order_id).status == Order.Status.REFUNDED


def test_admin_refund_is_not_counted_twice(monkeypatch, api, paid, staff):
    _patch(monkeypatch, StubAsaas())
    pay.request_refund(paid, 1000, actor=staff["financeiro"], reason="Avaria", key="k1")
    send(api, "PAYMENT_PARTIALLY_REFUNDED", paid.external_id, "RECEIVED", event_id="e1",
         refunds=[{"value": 10, "status": "DONE"}])
    paid.refresh_from_db()
    assert paid.refunded_cents == 1000
    assert Refund.objects.filter(payment=paid).count() == 1


def test_old_noop_event_is_fixed_by_hourly_reconcile(monkeypatch, paid):
    """Aviso de estorno que chegou antes da correção (resultado noop) é refeito pela rotina horária."""
    PaymentEvent.objects.create(external_event_id="old", event_type="PAYMENT_PARTIALLY_REFUNDED",
                                payment_external_id=paid.external_id, payload={}, result="noop")
    Payment.objects.filter(pk=paid.pk).update(last_event_at=timezone.now() - timezone.timedelta(hours=2))
    _patch(monkeypatch, StubAsaas(refunds=[{"value": 2.0, "status": "DONE"}]))
    summary = pay.reconcile_refunds()
    assert summary["refunds"] == 1
    paid.refresh_from_db()
    assert paid.refunded_cents == 200
    # Já conferida: não consulta de novo na próxima hora.
    assert pay.reconcile_refunds()["checked"] == 0


def test_admin_button_syncs_with_asaas(monkeypatch, auth, paid, staff):
    _patch(monkeypatch, StubAsaas(refunds=[{"value": 3.0, "status": "DONE"}]))
    r = auth(staff["financeiro"]).post(f"/api/v1/admin/payments/{paid.pk}/sync/")
    assert r.status_code == 200, r.content
    detail = auth(staff["financeiro"]).get(f"/api/v1/admin/payments/{paid.pk}/").json()
    assert detail["refunded_cents"] == 300
    assert detail["refunds"][0]["requested_by"] == "Asaas (fora da loja)"
    assert auth(staff["atendimento"]).post(f"/api/v1/admin/payments/{paid.pk}/sync/").status_code == 403
