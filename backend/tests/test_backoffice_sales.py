"""Painel de gestão: lista de vendas (aba Vendas de Cobranças e estornos)."""

from apps.logistics.models import Shipment
from apps.payments.models import Payment

from .conftest import webhook
from .test_backoffice_billing import _active
from .test_store_checkout import checkout, sku


def _tab(data, key):
    return next(t["count"] for t in data["tabs"] if t["key"] == key)


def test_sales_list_tabs_items_and_shipping(auth, api, tutor, staff):
    client = auth(tutor)
    paid = checkout(client, tutor, [{"sku_id": sku("bolinha-vila").pk, "quantity": 2}], 2 * 3990 + 1490).json()
    webhook(api, "PAYMENT_CONFIRMED", paid["payment"]["external_id"], "CONFIRMED", event_id="evt_s1")
    open_order = checkout(client, tutor, [{"sku_id": sku("bolinha-vila").pk, "quantity": 1}], 3990 + 1490).json()
    sub = _active(auth, api, tutor)

    assert auth(staff["operacao"]).get("/api/v1/admin/sales/").status_code == 403
    data = auth(staff["atendimento"]).get("/api/v1/admin/sales/").json()
    assert data["total"] == Payment.objects.count() == 3
    assert _tab(data, "to_charge") == 1 and _tab(data, "to_pack") == 1

    row = next(r for r in data["results"] if r["order"] and r["order"]["id"] == paid["id"])
    assert row["units"] == 2 and row["items"][0]["quantity"] == 2
    assert row["shipment"]["status"] == "pending" and row["shipment"]["id"]
    pending = next(r for r in data["results"] if r["order"] and r["order"]["id"] == open_order["id"])
    assert pending["shipment"]["status_label"] == "Aguardando pagamento"
    box = next(r for r in data["results"] if r["subscription"])
    assert box["subscription"]["number"] == sub.number and box["units"] >= 1

    # abas filtram a lista e os números continuam os da busca inteira
    only = auth(staff["gestor"]).get("/api/v1/admin/sales/?tab=to_pack").json()
    assert [r["id"] for r in only["results"]] == [row["id"]] and only["total"] == 1

    Shipment.objects.filter(order_id=paid["id"]).update(status="checked", carrier="Correios", service="SEDEX")
    data = auth(staff["gestor"]).get("/api/v1/admin/sales/?tab=to_ship").json()
    assert data["results"][0]["shipment"]["carrier"] == "Correios · SEDEX" and _tab(data, "to_pack") == 0

    # busca por número do pedido, filtro por meio, ordenação e exportação
    number = row["order"]["number"]
    assert [r["id"] for r in auth(staff["gestor"]).get(f"/api/v1/admin/sales/?q={number}").json()["results"]] == [row["id"]]
    assert auth(staff["gestor"]).get("/api/v1/admin/sales/?billing_type=BOLETO").json()["total"] == 0
    by_value = auth(staff["gestor"]).get("/api/v1/admin/sales/?sort=value_desc&all=1").json()["results"]
    values = [r["value_cents"] for r in by_value]
    assert values == sorted(values, reverse=True) and len(by_value) == 3
