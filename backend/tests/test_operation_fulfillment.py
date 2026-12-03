from .conftest import webhook
from .test_backoffice import checkout, sku
from apps.fiscal.models import FiscalDocument


def test_paid_order_journey(auth, api, tutor, staff):
    client = auth(tutor)
    operator = auth(staff["operacao"])
    product = sku("bolinha-vila")
    response = checkout(client, tutor, [{"sku_id": product.pk, "quantity": 2}], 9470)
    assert response.status_code == 201, response.json()
    order = response.json()
    webhook(api, "PAYMENT_CONFIRMED", order["payment"]["external_id"], "CONFIRMED")
    path = f"/api/v1/admin/orders/{order['id']}/"
    assert client.get(path).status_code == 403
    detail = operator.get(path).json()
    assert detail["lines"][0]["quantity"] == 2
    shipment = detail["shipments"][0]
    assert shipment["allowed_actions"] == ["start"]
    base = f"/api/v1/admin/shipments/{shipment['id']}"

    def act(verb, body, expected=200):
        result = operator.post(f"{base}/{verb}/", body, format="json")
        assert result.status_code == expected, result.json()

    def statuses(order_status, shipment_status):
        current = client.get(f"/api/v1/me/orders/{order['id']}/").json()
        assert current["status"] == order_status
        assert current["shipments"][0]["status"] == shipment_status

    statuses("paid", "pending")
    act("start", {})
    statuses("fulfilling", "picking")
    act("check", {}, 400)
    act("check", {"counted": {product.code: 1}})
    statuses("fulfilling", "divergent")
    act("ship", {}, 400)
    act("check", {"counted": {product.code: 2}})
    act("label", {"carrier": "Correios", "tracking_code": "BR123"})
    act("ship", {}, 400)
    FiscalDocument.objects.filter(shipment_id=shipment["id"]).update(status="authorized")
    act("ship", {})
    statuses("shipped", "shipped")
    act("deliver", {})
    statuses("delivered", "delivered")
