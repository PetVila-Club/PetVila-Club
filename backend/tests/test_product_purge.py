"""Exclusão definitiva de produtos de teste arquivados, com tudo o que depende deles."""

from apps.backoffice.models import PurgeSnapshot
from apps.catalog.models import SKU, Product
from apps.core.models import AuditLog
from apps.curation.models import CycleKit
from apps.inventory.models import Lot, StockLevel, StockMovement
from apps.logistics.models import Shipment
from apps.orders.models import Order
from apps.payments.models import Payment
from apps.plans.models import Plan
from apps.subscriptions.models import Cycle, Subscription

from .conftest import webhook
from .test_backoffice import checkout, sku
from .test_subscription_flow import contract, pay_first_cycle, run_until_shipped


def _archive(client, product_id):
    assert client.delete(f"/api/v1/admin/products/{product_id}/").json()["result"] == "archived"


def test_purge_removes_archived_product_and_whole_test_documents(auth, api, tutor, staff):
    gestor = auth(staff["gestor"])
    # Pedido avulso pago com dois produtos: um vai ser excluído, o outro fica sem esse pedido.
    gone, kept = sku("bolinha-vila"), sku("corda-algodao")
    r = checkout(auth(tutor), tutor, [{"sku_id": gone.pk, "quantity": 1}, {"sku_id": kept.pk, "quantity": 1}], 3990 + 3490 + 1490)
    assert r.status_code == 201, r.json()
    order_id = r.json()["id"]
    webhook(api, "PAYMENT_CONFIRMED", r.json()["payment"]["external_id"], "CONFIRMED")
    assert Shipment.objects.filter(order_id=order_id).exists()

    # Box pago, montado e enviado (Care): pega um SKU que entrou no kit.
    sub = contract(auth(tutor), tutor, [tutor.dogs.first()]).json()["subscriptions"][0]
    pay_first_cycle(api, sub)
    kit = CycleKit.objects.get(cycle__subscription_id=sub["id"])
    in_box = kit.active_lines.first().sku
    run_until_shipped(kit, staff)

    targets = [gone.product, in_box.product]
    # Ativo não pode: precisa arquivar antes.
    ids = [p.pk for p in targets]
    r = gestor.post("/api/v1/admin/products/purge/", {"ids": ids, "confirm": "EXCLUIR"}, format="json")
    assert r.status_code in (400, 409) and "arquivado" in r.json()["detail"]
    for p in targets:
        _archive(gestor, p.pk)

    # Só gestor
    assert auth(staff["operacao"]).get(f"/api/v1/admin/products/purge-preview/?ids={ids[0]}").status_code == 403

    prev = gestor.get(f"/api/v1/admin/products/purge-preview/?ids={','.join(map(str, ids))}").json()
    counts = {g["key"]: g["count"] for g in prev["groups"]}
    assert counts["catalog.product"] == 2
    assert counts["orders.order"] == 1 and counts["curation.cyclekit"] == 1 and counts["subscriptions.cycle"] == 1
    assert counts["payments.payment"] >= 2 and counts["logistics.shipment"] >= 2
    assert prev["blockers"] == []

    # Sem a palavra de confirmação não apaga
    r = gestor.post("/api/v1/admin/products/purge/", {"ids": ids, "confirm": "sim"}, format="json")
    assert r.status_code in (400, 409)
    assert Product.objects.filter(pk__in=ids).count() == 2

    r = gestor.post("/api/v1/admin/products/purge/", {"ids": ids, "confirm": "excluir"}, format="json")
    assert r.status_code == 200, r.json()
    assert r.json()["result"] == "purged"
    assert not Product.objects.filter(pk__in=ids).exists()
    assert not SKU.objects.filter(pk__in=[gone.pk, in_box.pk]).exists()
    assert not StockLevel.objects.filter(sku_id__in=[gone.pk, in_box.pk]).exists()
    assert not Lot.objects.filter(sku_id__in=[gone.pk, in_box.pk]).exists()
    assert not StockMovement.objects.filter(sku_id__in=[gone.pk, in_box.pk]).exists()
    assert not Order.objects.filter(pk=order_id).exists()
    assert not CycleKit.objects.filter(pk=kit.pk).exists()
    assert not Cycle.objects.filter(subscription_id=sub["id"]).exists()
    # O que não é do produto fica: o outro produto, a assinatura, o box, o cliente e o cão.
    assert SKU.objects.filter(pk=kept.pk, is_active=True).exists()
    assert Subscription.objects.filter(pk=sub["id"]).exists()
    assert Plan.objects.filter(code="care").exists() and tutor.dogs.exists()
    assert not Payment.objects.filter(order_id=order_id).exists()

    snap = PurgeSnapshot.objects.get(pk=r.json()["snapshot_id"])
    assert "catalog.product" in snap.data and snap.actor == staff["gestor"]
    assert AuditLog.objects.filter(action="products_purged").exists()


def test_purge_blocked_for_paid_charges_in_production(auth, api, tutor, staff, settings):
    gestor = auth(staff["gestor"])
    s = sku("bolinha-vila")
    r = checkout(auth(tutor), tutor, [{"sku_id": s.pk, "quantity": 1}], 3990 + 1490)
    webhook(api, "PAYMENT_CONFIRMED", r.json()["payment"]["external_id"], "CONFIRMED")
    _archive(gestor, s.product_id)
    settings.ASAAS_ENV = "production"
    prev = gestor.get(f"/api/v1/admin/products/purge-preview/?ids={s.product_id}").json()
    assert prev["blockers"]
    r = gestor.post("/api/v1/admin/products/purge/", {"ids": [s.product_id], "confirm": "EXCLUIR"}, format="json")
    assert r.status_code in (400, 409)
    assert Product.objects.filter(pk=s.product_id).exists()
