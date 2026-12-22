"""Box estornado antes do envio: alerta, bloqueio do envio e botão Cancelar expedição no /admin."""

import pytest

from apps.core.exceptions import DomainError
from apps.core.models import AuditLog, OperationalAlert
from apps.curation import services as curation
from apps.curation.models import CycleKit
from apps.fiscal.models import FiscalDocument
from apps.inventory.models import StockLevel
from apps.logistics import services as logistics
from apps.logistics.models import Shipment
from apps.payments import services as pay
from apps.payments.models import Payment

from .conftest import webhook
from .test_subscription_flow import run_until_shipped
from .test_three_boxes_curation import _paid_cycle


@pytest.fixture
def cycle(auth, api, tutor):
    return _paid_cycle(auth, api, tutor)


@pytest.fixture
def box(cycle, staff):
    """Box fechado e reservado, aguardando separação."""
    kit = CycleKit.objects.get(cycle=cycle)
    curation.approve_kit(kit, actor=staff["gestor"], note="ok")
    curation.close_kit(kit, actor=staff["operacao"])
    return Shipment.objects.get(cycle=cycle)


def _post(client, box, verb, body=None):
    return client.post(f"/api/v1/admin/shipments/{box.pk}/{verb}/", body or {}, format="json")


def _detail(client, box):
    return client.get(f"/api/v1/admin/shipments/{box.pk}/").json()


def _refund(cycle, staff, value=None):
    payment = Payment.objects.get(cycle=cycle)
    pay.request_refund(payment, value or payment.value_cents, actor=staff["financeiro"], reason="Teste", key=f"r{value}")
    return payment


def _alerts(cycle):
    return OperationalAlert.objects.filter(dedupe_key__startswith=f"box-refund:{cycle.pk}:")


def _reserved():
    return dict(StockLevel.objects.values_list("sku_id", "reserved"))


def test_cancel_returns_stock_and_closes_cycle(auth, cycle, box, staff):
    lines = list(box.lines.all())
    before, physical = _reserved(), dict(StockLevel.objects.values_list("sku_id", "physical"))
    _refund(cycle, staff)
    gestor = auth(staff["gestor"])
    info = _detail(gestor, box)["box_cancel"]
    assert info["allowed"] and info["full"] and info["remaining_cents"] == 0

    assert _post(gestor, box, "cancel", {"reason": "Compra de teste"}).status_code == 200
    assert _post(gestor, box, "cancel", {"reason": "Compra de teste"}).status_code == 200  # clique repetido
    box.refresh_from_db()
    cycle.refresh_from_db()
    assert box.status == "canceled" and cycle.status == "canceled"
    after = _reserved()
    for sku_id in {line.sku_id for line in lines}:
        assert after[sku_id] == before[sku_id] - sum(line.quantity for line in lines if line.sku_id == sku_id)
    assert dict(StockLevel.objects.values_list("sku_id", "physical")) == physical
    kit = CycleKit.objects.get(cycle=cycle)
    assert kit.status == CycleKit.Status.REJECTED and "Compra de teste" in kit.decision_note
    assert AuditLog.objects.filter(action="shipment_canceled", object_id=str(box.pk)).count() == 1
    assert not _alerts(cycle).exclude(status="resolved").exists()

    detail = _detail(gestor, box)
    assert detail["box_cancel"] is None and detail["blocked_reason"] == "" and detail["allowed_actions"] == []
    assert detail["can_archive"] and _post(gestor, box, "archive").status_code == 200


def test_canceled_cycle_never_gets_another_kit(cycle, box, staff):
    logistics.cancel_box_shipment(box, actor=staff["gestor"], reason="Teste")
    curation.generate_pending_kits()
    assert CycleKit.objects.get(cycle=cycle).status == CycleKit.Status.REJECTED
    with pytest.raises(DomainError):
        curation.generate_kit(cycle, regenerate=True)
    box.lines.all().delete()
    CycleKit.objects.get(cycle=cycle).lines.all().delete()
    CycleKit.objects.filter(cycle=cycle).delete()
    curation.generate_pending_kits()
    assert not CycleKit.objects.filter(cycle=cycle).exists()


def test_full_refund_alerts_and_blocks_shipping(auth, cycle, box, staff):
    _refund(cycle, staff)
    alert = _alerts(cycle).get()
    assert "estornado" in alert.title and box.number in alert.detail
    operator = auth(staff["operacao"])
    assert _post(operator, box, "start").status_code == 400
    detail = _detail(operator, box)
    assert "estornado" in detail["blocked_reason"] and "start" not in detail["allowed_actions"]
    assert detail["box_cancel"] is None  # só gestor e financeiro cancelam
    card = next(c for c in operator.get("/api/v1/admin/boards/shipping/").json() if c["id"] == box.pk)
    assert card["box_refunded"] is True
    Shipment.objects.filter(pk=box.pk).update(status="checked", tracking_code="BR1")
    FiscalDocument.objects.filter(shipment=box).update(status="authorized")
    with pytest.raises(DomainError) as exc:
        logistics.ship(box, actor=None, system=True)
    assert exc.value.code == "box_refunded"


def test_refund_made_in_asaas_alerts_once(api, cycle, box):
    payment = Payment.objects.get(cycle=cycle)
    for event_id in ("evt_a", "evt_b"):
        webhook(api, "PAYMENT_REFUNDED", payment.external_id, "REFUNDED", event_id=event_id)
    assert _alerts(cycle).count() == 1
    with pytest.raises(DomainError):
        logistics._check_fulfillable(Shipment.objects.get(pk=box.pk))


def test_partial_refund_only_warns(auth, cycle, box, staff):
    _refund(cycle, staff, 500)
    assert "parcial" in _alerts(cycle).get().title
    assert _post(auth(staff["operacao"]), box, "start").status_code == 200


def test_refund_during_curation_blocks_closing(cycle, staff):
    kit = CycleKit.objects.get(cycle=cycle)
    curation.approve_kit(kit, actor=staff["gestor"], note="ok")
    _refund(cycle, staff)
    assert "Curadoria" in _alerts(cycle).get().detail
    with pytest.raises(DomainError) as exc:
        curation.close_kit(kit, actor=staff["operacao"])
    assert exc.value.code == "box_refunded"
    assert not Shipment.objects.filter(cycle=cycle).exists()


def test_label_and_invoice_must_be_canceled_first(auth, cycle, box, staff):
    _refund(cycle, staff)
    gestor = auth(staff["gestor"])
    Shipment.objects.filter(pk=box.pk).update(label_provider="melhorenvio", label_external_id="me-1")
    detail = _detail(gestor, box)
    assert "etiqueta" in detail["box_cancel"]["reason"] and "cancel_label" in detail["allowed_actions"]
    assert _post(gestor, box, "cancel", {"reason": "x"}).status_code == 400
    Shipment.objects.filter(pk=box.pk).update(label_provider="", label_external_id="")
    for status in ("processing", "authorized"):
        FiscalDocument.objects.filter(shipment=box).update(status=status)
        assert "NF-e" in _detail(gestor, box)["box_cancel"]["reason"]
        assert _post(gestor, box, "cancel", {"reason": "x"}).status_code == 400
    FiscalDocument.objects.filter(shipment=box).update(status="canceled")
    assert _post(gestor, box, "cancel", {"reason": "x"}).status_code == 200


def test_role_reason_and_shipped_box(auth, cycle, staff):
    box = run_until_shipped(CycleKit.objects.get(cycle=cycle), staff)
    gestor = auth(staff["gestor"])
    assert _detail(gestor, box)["box_cancel"] is None
    assert _post(gestor, box, "cancel", {"reason": "x"}).status_code == 400
    Shipment.objects.filter(pk=box.pk).update(status="pending")
    assert _post(gestor, box, "cancel", {"reason": " "}).status_code == 400
    assert _post(auth(staff["operacao"]), box, "cancel", {"reason": "x"}).status_code == 403


def test_refund_after_shipping_does_not_alert(cycle, staff):
    run_until_shipped(CycleKit.objects.get(cycle=cycle), staff)
    _refund(cycle, staff)
    assert not _alerts(cycle).exists()
