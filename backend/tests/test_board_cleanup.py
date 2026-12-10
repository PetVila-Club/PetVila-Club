"""Boards limpos: arquivar pedido/kit/expedição que terminou e excluir de vez pedido/kit de teste."""

from apps.backoffice.models import PurgeSnapshot
from apps.core.models import AuditLog
from apps.curation.models import CycleKit
from apps.inventory.models import StockLevel
from apps.logistics.models import Shipment
from apps.orders.models import Order
from apps.payments.asaas import get_client
from apps.payments.models import Payment
from apps.subscriptions.models import Cycle

from .conftest import webhook
from .test_backoffice import checkout, sku
from .test_melhorenvio import _paid_checked_shipment, fake_me  # noqa: F401 - fixture
from .test_subscription_flow import contract, pay_first_cycle

A = "/api/v1/admin"


def _ids(client, path, archived=False):
    return {c["id"] for c in client.get(f"{A}/boards/{path}/" + ("?archived=1" if archived else "")).json()}


def test_archive_only_finished_and_unarchive(auth, tutor, staff):
    ops = auth(staff["operacao"])
    s = sku("bolinha-vila")
    order = checkout(auth(tutor), tutor, [{"sku_id": s.pk, "quantity": 1}], 3990 + 1490).json()
    card = next(c for c in ops.get(f"{A}/boards/orders/").json() if c["id"] == order["id"])
    assert card["can_archive"] is False and card["archived"] is False
    # Em andamento não sai do board.
    assert ops.post(f"{A}/orders/{order['id']}/archive/", {}, format="json").status_code in (400, 409)

    assert ops.post(f"{A}/orders/{order['id']}/cancel/", {"reason": "teste"}, format="json").status_code == 200
    assert ops.post(f"{A}/orders/{order['id']}/archive/", {}, format="json").status_code == 200
    assert order["id"] not in _ids(ops, "orders") and order["id"] in _ids(ops, "orders", archived=True)
    assert Order.objects.filter(pk=order["id"]).exists()  # nada apagado
    assert ops.get(f"{A}/orders/{order['id']}/").json()["archived"] is True

    assert ops.post(f"{A}/orders/{order['id']}/unarchive/", {}, format="json").status_code == 200
    assert order["id"] in _ids(ops, "orders")
    assert AuditLog.objects.filter(action="board_archived").exists()
    # Leitura (financeiro) não arquiva.
    assert auth(staff["financeiro"]).post(f"{A}/orders/{order['id']}/archive/", {}, format="json").status_code == 403
    # Rota de cancelamento continua funcionando ao lado das novas.
    assert ops.post(f"{A}/orders/{order['id']}/cancel/", {"reason": "x"}, format="json").status_code in (400, 409)


def test_archive_rejected_kit(auth, api, tutor, staff):
    sub = contract(auth(tutor), tutor, [tutor.dogs.first()]).json()["subscriptions"][0]
    pay_first_cycle(api, sub)
    kit = CycleKit.objects.get(cycle__subscription_id=sub["id"])
    cur = auth(staff["curador"])
    assert cur.post(f"{A}/kits/{kit.pk}/archive/", {}, format="json").status_code in (400, 409)
    assert cur.post(f"{A}/kits/{kit.pk}/reject/", {"note": "teste"}, format="json").status_code == 200
    assert cur.post(f"{A}/kits/{kit.pk}/archive/", {}, format="json").status_code == 200
    assert kit.pk not in _ids(cur, "curation") and kit.pk in _ids(cur, "curation", archived=True)
    assert cur.post(f"{A}/kits/{kit.pk}/unarchive/", {}, format="json").status_code == 200
    assert kit.pk in _ids(cur, "curation")


def test_delete_test_order_releases_stock_and_stops_asaas(auth, tutor, staff):
    gestor = auth(staff["gestor"])
    s = sku("bolinha-vila")
    before = StockLevel.objects.get(sku=s).reserved
    order = checkout(auth(tutor), tutor, [{"sku_id": s.pk, "quantity": 1}], 3990 + 1490).json()
    assert StockLevel.objects.get(sku=s).reserved == before + 1
    ext = order["payment"]["external_id"]

    assert auth(staff["operacao"]).get(f"{A}/orders/{order['id']}/delete-preview/").status_code == 403
    prev = gestor.get(f"{A}/orders/{order['id']}/delete-preview/").json()
    counts = {g["key"]: g["count"] for g in prev["groups"]}
    assert counts["orders.order"] == 1 and counts["payments.payment"] == 1
    assert prev["can_delete"] is True and any("Asaas" in n for n in prev["notes"])

    assert gestor.post(f"{A}/orders/{order['id']}/delete/", {"confirm": "nao"}, format="json").status_code in (400, 409)
    r = gestor.post(f"{A}/orders/{order['id']}/delete/", {"confirm": "excluir"}, format="json")
    assert r.status_code == 200, r.json()
    assert not Order.objects.filter(pk=order["id"]).exists()
    assert not Payment.objects.filter(external_id=ext).exists()
    assert StockLevel.objects.get(sku=s).reserved == before
    assert ("delete_payment", {"id": ext}) in get_client().calls or any(c[0] == "delete_payment" for c in get_client().calls)
    snap = PurgeSnapshot.objects.get(pk=r.json()["snapshot_id"])
    assert snap.kind == "order" and "orders.order" in snap.data
    assert tutor.__class__.objects.filter(pk=tutor.pk).exists()  # cliente fica


def test_delete_paid_order_blocked_in_production(auth, api, tutor, staff, settings):
    order = checkout(auth(tutor), tutor, [{"sku_id": sku("bolinha-vila").pk, "quantity": 1}], 3990 + 1490).json()
    webhook(api, "PAYMENT_CONFIRMED", order["payment"]["external_id"], "CONFIRMED")
    settings.ASAAS_ENV = "production"
    gestor = auth(staff["gestor"])
    prev = gestor.get(f"{A}/orders/{order['id']}/delete-preview/").json()
    assert prev["blockers"] and prev["can_delete"] is False
    assert gestor.post(f"{A}/orders/{order['id']}/delete/", {"confirm": "EXCLUIR"}, format="json").status_code in (400, 409)
    assert Order.objects.filter(pk=order["id"]).exists()


def test_delete_order_cancels_unposted_label_and_blocks_posted(auth, api, tutor, staff, fake_me):  # noqa: F811
    _op, shipment, _base = _paid_checked_shipment(auth, api, tutor, staff)
    order = {"id": shipment.order_id}
    Shipment.objects.filter(pk=shipment.pk).update(label_provider="melhorenvio", label_external_id="me-1",
                                                   label_external_status="posted")
    gestor = auth(staff["gestor"])
    prev = gestor.get(f"{A}/orders/{order['id']}/delete-preview/").json()
    assert prev["can_delete"] is False and "Melhor Envio" in prev["blockers"][0]

    Shipment.objects.filter(pk=shipment.pk).update(label_external_status="released")
    prev = gestor.get(f"{A}/orders/{order['id']}/delete-preview/").json()
    assert prev["can_delete"] is True and any("Melhor Envio" in n for n in prev["notes"])
    r = gestor.post(f"{A}/orders/{order['id']}/delete/", {"confirm": "EXCLUIR"}, format="json")
    assert r.status_code == 200, r.json()
    assert ("cancel", "me-1") in fake_me.calls
    assert not Shipment.objects.filter(pk=shipment.pk).exists()


def test_delete_test_kit_keeps_cycle_and_reopens_it(auth, api, tutor, staff):
    sub = contract(auth(tutor), tutor, [tutor.dogs.first()]).json()["subscriptions"][0]
    pay_first_cycle(api, sub)
    kit = CycleKit.objects.get(cycle__subscription_id=sub["id"])
    cycle_id = kit.cycle_id
    gestor = auth(staff["gestor"])
    prev = gestor.get(f"{A}/kits/{kit.pk}/delete-preview/").json()
    assert prev["can_delete"] is True and {g["key"] for g in prev["groups"]} >= {"curation.cyclekit"}
    assert auth(staff["curador"]).post(f"{A}/kits/{kit.pk}/delete/", {"confirm": "EXCLUIR"}, format="json").status_code == 403
    r = gestor.post(f"{A}/kits/{kit.pk}/delete/", {"confirm": "EXCLUIR"}, format="json")
    assert r.status_code == 200, r.json()
    assert not CycleKit.objects.filter(pk=kit.pk).exists()
    cycle = Cycle.objects.get(pk=cycle_id)
    assert cycle.status == Cycle.Status.PAID
    assert PurgeSnapshot.objects.get(pk=r.json()["snapshot_id"]).kind == "kit"
