"""Rações sob demanda (PDR de 18/12/2026): cadastro, venda sem estoque, necessidade de compra, recebimento e regras."""

import uuid

import pytest

from apps.core.exceptions import DomainError

from apps.catalog.food_catalog import CATALOG, import_initial_catalog
from apps.catalog.models import SKU, CommercialStatus, Product
from apps.inventory.models import StockLevel
from apps.logistics import services as logistics
from apps.logistics.models import Shipment
from apps.orders.models import Order
from apps.purchasing import on_demand
from apps.purchasing.models import Supplier, SupplierCostChange, SupplyRequest

from .conftest import webhook
from .test_store_checkout import checkout, quote, sku

ADMIN = "/api/v1/admin/food"


@pytest.fixture
def catalog(seeded):
    import_initial_catalog()
    return Product.objects.get(food__source_code="RAC-RC-01")


@pytest.fixture
def supplier(seeded):
    return Supplier.objects.create(legal_name="Distribuidora Pet Ltda", trade_name="Distribuidora Pet",
                                   cnpj="11222333000181")


def ready(product, supplier, actor, prices=(8990, 21990), cost=6000):
    """Completa a ração como a equipe faria: preço, peso bruto, fornecedor com custo, disponível e publicada."""
    for s, price in zip(product.skus.order_by("net_weight_g"), prices):
        s.price_cents = price
        s.weight_g = s.net_weight_g + 150
        s.save()
        on_demand.save_offer(s, {"supplier_id": supplier.pk, "supplier_code": f"F-{s.code}", "cost_cents": cost,
                                 "lead_time_value": 72, "lead_time_unit": "hours"}, actor)
        on_demand.set_commercial_status([s], CommercialStatus.AVAILABLE, actor)
    on_demand.set_published(product, True, actor)
    product.refresh_from_db()
    return list(product.skus.order_by("net_weight_g"))


def pay(api, order_json, event_id="evt_1"):
    return webhook(api, "PAYMENT_RECEIVED", order_json["payment"]["external_id"], "RECEIVED", event_id=event_id)


def test_initial_catalog_has_31_formulas_38_skus_as_drafts(seeded):
    result = import_initial_catalog()
    assert (result["products_created"], result["skus_created"]) == (31, 38)
    assert len(CATALOG) == 31
    skus = SKU.objects.filter(code__startswith="RAC-")
    assert skus.count() == 38
    assert not Product.objects.filter(food__isnull=False, is_active=True).exists()
    assert set(skus.values_list("supply_mode", flat=True)) == {"on_demand"}
    assert not skus.filter(price_cents__isnull=False).exists() and not skus.filter(gtin__gt="").exists()
    rc = SKU.objects.get(code="RAC-RC-01-7500")
    assert rc.net_weight_g == 7500 and rc.variant_name == "7,5 kg" and rc.product.skus.count() == 2
    assert SKU.objects.get(code="RAC-GOL-06-10100").variant_name == "10,1 kg"
    # Idempotente: rodar de novo não duplica.
    assert import_initial_catalog()["skus_created"] == 0


def test_sku_unique_and_publish_needs_commercial_data(auth, staff, catalog, supplier):
    gestor = auth(staff["gestor"])
    r = gestor.post(f"{ADMIN}/{catalog.pk}/skus/", {"net_weight_g": 2500}, format="json")
    assert r.status_code == 400 and "já existe" in r.json()["detail"]
    r = gestor.post(f"{ADMIN}/publish/", {"ids": [catalog.pk], "published": True}, format="json").json()
    assert r["done"] == [] and "preço de venda" in r["errors"][0]["error"]
    # O cadastro genérico de produtos também não publica ração incompleta.
    r = gestor.patch(f"/api/v1/admin/products/{catalog.pk}/", {"is_active": True}, format="json")
    assert r.status_code == 400
    ready(catalog, supplier, staff["gestor"])
    assert Product.objects.get(pk=catalog.pk).is_active


def test_price_follows_weight_and_on_demand_sells_without_stock(api, auth, tutor, staff, catalog, supplier):
    small, big = ready(catalog, supplier, staff["gestor"])
    assert not StockLevel.objects.filter(sku__in=[small, big], physical__gt=0).exists()
    detail = api.get(f"/api/v1/catalog/products/{catalog.slug}/").json()
    by_code = {s["code"]: s for s in detail["skus"]}
    assert by_code[small.code]["price_cents"] == 8990 and by_code[big.code]["price_cents"] == 21990
    assert by_code[small.code]["sellable"] and by_code[small.code]["max_quantity"] > 0
    assert "encomenda" not in str(detail).lower()  # Felipe: nada de "sob encomenda" na loja
    assert detail["food"]["sizes"] == ["mini"] and detail["food"]["weights_g"] == [2500, 7500]
    q = quote(auth(tutor), [{"sku_id": big.pk, "quantity": 2}])
    assert q["can_checkout"], q["problems"]
    assert q["lines"][0]["unit_price_cents"] == 21990


def test_unavailable_variant_is_blocked(auth, tutor, staff, catalog, supplier):
    small, _ = ready(catalog, supplier, staff["gestor"])
    on_demand.set_commercial_status([small], CommercialStatus.UNAVAILABLE, staff["gestor"], note="Falta no fornecedor")
    q = quote(auth(tutor), [{"sku_id": small.pk, "quantity": 1}])
    assert not q["can_checkout"]
    # Fornecedor sem o produto também bloqueia, mesmo com o status "disponível".
    on_demand.set_commercial_status([small], CommercialStatus.AVAILABLE, staff["gestor"])
    link = small.supplier_links.get()
    on_demand.save_offer(small, {"available": False}, staff["gestor"], link=link)
    assert not SKU.objects.get(pk=small.pk).is_sellable()


def test_shipping_uses_variant_weight_and_eta_adds_supply(auth, tutor, staff, catalog, supplier, monkeypatch):
    small, big = ready(catalog, supplier, staff["gestor"])
    seen = []
    from apps.orders import delivery

    real = delivery.quote_delivery

    def spy(cep, items, **kw):
        seen.append([(s.code, s.weight_g, q) for s, q, _ in items])
        return real(cep, items, **kw)

    monkeypatch.setattr(delivery, "quote_delivery", spy)
    base = quote(auth(tutor), [{"sku_id": sku("bolinha-vila").pk, "quantity": 1}])["eta_days"]
    q = quote(auth(tutor), [{"sku_id": big.pk, "quantity": 1}])
    assert seen[-1] == [(big.code, 7650, 1)]
    assert q["eta_days"] == base + 3 + on_demand.prep_days()  # 72 h = 3 dias úteis + preparação


def test_on_demand_max_quantity_respects_merged_cart_lines(auth, tutor, staff, catalog, supplier):
    small, _ = ready(catalog, supplier, staff["gestor"])
    q = quote(auth(tutor), [{"sku_id": small.pk, "quantity": 6}, {"sku_id": small.pk, "quantity": 5}])
    assert not q["can_checkout"] and any("limite de 10" in p for p in q["problems"])


def test_on_demand_supply_days_are_in_every_shipping_option(auth, tutor, staff, catalog, supplier, monkeypatch):
    from apps.logistics.shipping import ShippingOption
    from apps.orders import delivery

    _, big = ready(catalog, supplier, staff["gestor"])
    options = [ShippingOption(1, "A", "Frete", "", 1000, 2), ShippingOption(2, "B", "Frete", "", 1200, 5)]
    monkeypatch.setattr(delivery, "quote_delivery", lambda *args, **kwargs: delivery.Delivery(
        eta_days=2, options=options, chosen=options[0], price_cents=1000))
    q = quote(auth(tutor), [{"sku_id": big.pk, "quantity": 1}])
    extra_days = 3 + on_demand.prep_days()
    assert q["eta_days"] == 2 + extra_days
    assert [o["eta_days"] for o in q["shipping_options"]] == [2 + extra_days, 5 + extra_days]
    assert [o.eta_days for o in options] == [2, 5]


def test_unavailable_on_demand_sku_cannot_start_recurrence(tutor, staff, catalog, supplier):
    from apps.orders.pricing import recurring_unit_price
    from apps.subscriptions.services import _food_price

    small, _ = ready(catalog, supplier, staff["gestor"])
    Product.objects.filter(pk=catalog.pk).update(is_recurring_food=True)
    expected = recurring_unit_price(small, False)
    assert _food_price(tutor, small.pk, 1, expected, member=False)[1] == expected
    on_demand.set_commercial_status([small], CommercialStatus.UNAVAILABLE, staff["gestor"])
    with pytest.raises(DomainError, match="temporariamente indisponível"):
        _food_price(tutor, small.pk, 1, expected, member=False)


def test_mixed_order_payment_creates_supply_once_and_blocks_picking(api, auth, tutor, staff, catalog, supplier):
    small, _ = ready(catalog, supplier, staff["gestor"])
    toy = sku("bolinha-vila")
    toy_reserved = StockLevel.objects.get(sku=toy).reserved
    client = auth(tutor)
    items = [{"sku_id": small.pk, "quantity": 1}, {"sku_id": toy.pk, "quantity": 1}]
    total = quote(client, items)["total_cents"]
    order = checkout(client, tutor, items, total).json()
    # Estoque próprio segue reservando; a ração não reserva nada.
    assert StockLevel.objects.get(sku=toy).reserved == toy_reserved + 1
    assert not StockLevel.objects.filter(sku=small, reserved__gt=0).exists()
    assert not SupplyRequest.objects.exists()  # sem pagamento, sem compra

    pay(api, order, "evt_a")
    pay(api, order, "evt_b")  # evento duplicado / repetido
    from apps.orders.services import mark_order_paid
    mark_order_paid(order["id"], None)
    reqs = SupplyRequest.objects.filter(order_id=order["id"])
    assert reqs.count() == 1
    req = reqs.get()
    assert req.sku == small and req.status == "awaiting_purchase" and req.expected_unit_cost_cents == 6000
    assert req.supplier == supplier and req.due_at is not None

    shipment = Shipment.objects.get(order_id=order["id"])
    with pytest.raises(Exception) as exc:
        logistics.start_picking(shipment, actor=staff["operacao"])
    assert "Aguardando abastecimento" in str(exc.value)

    ops = auth(staff["operacao"])
    assert ops.post(f"{ADMIN}/supply/{req.pk}/request/", {"supplier_order_ref": "PC-77", "expected_at": "2026-12-22"},
                    format="json").status_code == 200
    r = ops.post(f"{ADMIN}/supply/{req.pk}/receive/", {"quantity": 1, "unit_cost_cents": 6100, "invoice_ref": "NF 123",
                                                       "lot_code": "L1", "expires_on": "2027-10-01", "key": "k1"},
                 format="json")
    assert r.status_code == 200 and r.json()["status"] == "released"
    # Repetir o mesmo envio não recebe duas vezes.
    repeated = ops.post(f"{ADMIN}/supply/{req.pk}/receive/", {"quantity": 1, "key": "k1"}, format="json")
    assert repeated.status_code == 200 and repeated.json()["status"] == "released"
    level = StockLevel.objects.get(sku=small)
    assert (level.physical, level.reserved, level.available) == (1, 1, 0)  # reservado ao pedido, não vai a outro cliente
    req.refresh_from_db()
    assert req.actual_unit_cost_cents == 6100 and req.invoice_ref == "NF 123"
    logistics.start_picking(shipment, actor=staff["operacao"])  # agora libera


def test_partial_and_damaged_receipt(api, auth, tutor, staff, catalog, supplier):
    small, _ = ready(catalog, supplier, staff["gestor"])
    client = auth(tutor)
    items = [{"sku_id": small.pk, "quantity": 3}]
    order = checkout(client, tutor, items, quote(client, items)["total_cents"]).json()
    pay(api, order)
    req = SupplyRequest.objects.get(order_id=order["id"])
    ops = auth(staff["operacao"])
    r = ops.post(f"{ADMIN}/supply/{req.pk}/receive/", {"quantity": 2, "rejected": 1, "reject_reason": "Avaria no saco",
                                                       "key": "p1"}, format="json").json()
    assert r["status"] == "problem" and r["problem"] == "damaged" and r["pending_quantity"] == 1
    level = StockLevel.objects.get(sku=small)
    assert (level.physical, level.reserved, level.available) == (2, 2, 0)
    from apps.subscriptions.models import Cycle, Subscription

    sub = Subscription.objects.create(user=tutor, kind="food", status="active", sku=small, quantity=1,
                                      price_cents=8990, billing_type="CREDIT_CARD", shipping_address={},
                                      dog=tutor.dogs.first())
    cycle = Cycle.objects.create(subscription=sub, number=1, price_cents=8990, status="paid")
    logistics.create_shipment_for_food_cycle(cycle)
    assert SupplyRequest.objects.filter(food_cycle=cycle).exists()
    assert StockLevel.objects.get(sku=small).reserved == 2
    r = ops.post(f"{ADMIN}/supply/{req.pk}/receive/", {"quantity": 1, "key": "p2"}, format="json").json()
    assert r["status"] == "released"
    assert StockLevel.objects.get(sku=small).reserved == 3


def test_cancel_paid_order_releases_partial_receipt(api, auth, tutor, staff, catalog, supplier):
    small, _ = ready(catalog, supplier, staff["gestor"])
    buyer = auth(tutor)
    items = [{"sku_id": small.pk, "quantity": 2}]
    order = checkout(buyer, tutor, items, quote(buyer, items)["total_cents"]).json()
    pay(api, order)
    req = SupplyRequest.objects.get(order_id=order["id"])
    on_demand.receive(req, actor=staff["operacao"], quantity=1, key="partial")
    assert StockLevel.objects.get(sku=small).available == 0
    r = auth(staff["gestor"]).post(f"/api/v1/admin/orders/{order['id']}/cancel-paid/",
                                 {"reason": "Pedido cancelado", "refund_remaining": True, "key": "partial-cancel"},
                                 format="json")
    assert r.status_code == 200, r.content
    req.refresh_from_db()
    assert req.status == "canceled"
    level = StockLevel.objects.get(sku=small)
    assert (level.physical, level.reserved, level.available) == (1, 0, 1)


def test_supplier_out_after_sale_then_cancel_and_refund(api, auth, tutor, staff, catalog, supplier):
    small, _ = ready(catalog, supplier, staff["gestor"])
    client = auth(tutor)
    items = [{"sku_id": small.pk, "quantity": 1}]
    order = checkout(client, tutor, items, quote(client, items)["total_cents"]).json()
    pay(api, order)
    req = SupplyRequest.objects.get(order_id=order["id"])
    gestor = auth(staff["gestor"])
    r = gestor.post(f"{ADMIN}/supply/{req.pk}/problem/", {"problem": "supplier_out", "note": "Sem previsão",
                                                          "suspend_sales": True}, format="json").json()
    assert r["status"] == "problem"
    small.refresh_from_db()
    assert small.commercial_status == "unavailable" and not small.is_sellable()
    from apps.core.models import OperationalAlert
    assert OperationalAlert.objects.filter(title__contains=small.code).exists()
    # Nada é trocado sozinho: o pedido continua com a mesma ração.
    assert Order.objects.get(pk=order["id"]).lines.get().sku_id == small.pk
    r = gestor.post(f"/api/v1/admin/orders/{order['id']}/cancel-paid/",
                    {"reason": "Fornecedor sem o produto", "refund_remaining": True, "key": "1"}, format="json")
    assert r.status_code == 200, r.content
    req.refresh_from_db()
    assert req.status == "canceled"
    assert Order.objects.get(pk=order["id"]).status == "canceled"


def test_alternative_supplier_same_sku_only(auth, staff, catalog, supplier, api, tutor):
    small, big = ready(catalog, supplier, staff["gestor"])
    other = Supplier.objects.create(legal_name="Outra Distribuidora", cnpj="99888777000166")
    alt = on_demand.save_offer(small, {"supplier_id": other.pk, "cost_cents": 6500, "lead_time_value": 2,
                                       "lead_time_unit": "days", "is_primary": False}, staff["gestor"])
    client = auth(tutor)
    items = [{"sku_id": small.pk, "quantity": 1}]
    order = checkout(client, tutor, items, quote(client, items)["total_cents"]).json()
    pay(api, order)
    req = SupplyRequest.objects.get(order_id=order["id"])
    gestor = auth(staff["gestor"])
    wrong = big.supplier_links.get()
    assert gestor.post(f"{ADMIN}/supply/{req.pk}/switch/", {"link_id": wrong.pk}, format="json").status_code == 400
    r = gestor.post(f"{ADMIN}/supply/{req.pk}/switch/", {"link_id": alt.pk}, format="json").json()
    assert r["supplier"] == "Outra Distribuidora" and r["expected_unit_cost_cents"] == 6500


def test_cost_change_keeps_order_history(api, auth, tutor, staff, catalog, supplier):
    small, _ = ready(catalog, supplier, staff["gestor"])
    client = auth(tutor)
    items = [{"sku_id": small.pk, "quantity": 1}]
    order = checkout(client, tutor, items, quote(client, items)["total_cents"]).json()
    line = Order.objects.get(pk=order["id"]).lines.get()
    assert line.unit_cost_cents == 6000 and line.unit_price_cents == 8990
    link = small.supplier_links.get()
    on_demand.save_offer(small, {"cost_cents": 7000, "inbound_freight_cents": 200, "reason": "Tabela nova"},
                         staff["financeiro"], link=link)
    SKU.objects.filter(pk=small.pk).update(price_cents=9990)
    line.refresh_from_db()
    assert (line.unit_cost_cents, line.unit_price_cents) == (6000, 8990)
    assert SKU.objects.get(pk=small.pk).cost_cents == 7200
    change = SupplierCostChange.objects.filter(link=link).first()
    assert (change.before_cents, change.after_cents, change.freight_after_cents) == (6000, 7000, 200)


def test_own_stock_rules_unchanged(auth, tutor):
    toy = sku("bolinha-vila")
    StockLevel.objects.filter(sku=toy).update(physical=0, reserved=0)
    q = quote(auth(tutor), [{"sku_id": toy.pk, "quantity": 1}])
    assert not q["can_checkout"]  # produto de estoque próprio sem saldo continua bloqueado


def test_permissions(auth, staff, catalog, supplier):
    small = catalog.skus.order_by("net_weight_g").first()
    atendimento = auth(staff["atendimento"])
    assert atendimento.get(f"{ADMIN}/").status_code == 200
    assert atendimento.patch(f"{ADMIN}/skus/{small.pk}/", {"price_cents": 9000}, format="json").status_code == 403
    assert auth(staff["operacao"]).patch(f"{ADMIN}/skus/{small.pk}/", {"price_cents": 9000},
                                         format="json").status_code == 403  # preço é do gestor/financeiro
    assert auth(staff["operacao"]).post(f"{ADMIN}/publish/", {"ids": [catalog.pk], "published": True},
                                        format="json").status_code == 403
    assert auth(staff["curador"]).post(f"{ADMIN}/skus/{small.pk}/offers/", {"supplier_id": supplier.pk},
                                       format="json").status_code == 403
    data = auth(staff["operacao"]).get(f"{ADMIN}/{catalog.pk}/").json()
    assert data["skus"][0]["cost_cents"] is None  # custo e margem só para gestor e financeiro


def test_admin_list_indicators_and_bulk_availability(auth, staff, catalog, supplier):
    gestor = auth(staff["gestor"])
    data = gestor.get(f"{ADMIN}/").json()
    assert data["indicators"]["formulas"] == 31 and data["indicators"]["variations"] == 38
    assert data["indicators"]["drafts"] == 31
    ids = list(catalog.skus.values_list("pk", flat=True))
    r = gestor.post(f"{ADMIN}/availability/", {"sku_ids": ids, "status": "available"}, format="json")
    assert r.status_code == 400  # sem fornecedor não libera
    ready(catalog, supplier, staff["gestor"])
    r = gestor.post(f"{ADMIN}/availability/", {"sku_ids": ids, "status": "unavailable", "note": "Revisão"},
                    format="json")
    assert r.json()["updated"] == 2
    detail = gestor.get(f"{ADMIN}/{catalog.pk}/").json()
    assert detail["skus"][0]["commercial_status_by"] and detail["skus"][0]["margin"] is not None


def test_recurring_food_cycle_uses_stock_bought_ahead_or_supply(seeded, staff, catalog, supplier, tutor):
    from apps.subscriptions.models import Cycle, Subscription

    small, _ = ready(catalog, supplier, staff["gestor"])
    sub = Subscription.objects.create(user=tutor, kind="food", status="active", sku=small, quantity=1, price_cents=8990,
                                      billing_type="CREDIT_CARD", shipping_address={}, dog=tutor.dogs.first())
    c1 = Cycle.objects.create(subscription=sub, number=1, price_cents=8990, status="paid")
    logistics.create_shipment_for_food_cycle(c1)
    assert SupplyRequest.objects.filter(food_cycle=c1).count() == 1
    # Compra antecipada: ração já no estoque antes da cobrança é reservada direto, sem nova compra.
    from apps.inventory import services as stock

    stock.receive(small, 1, key=f"ahead-{uuid.uuid4().hex}")
    logistics.create_shipment_for_food_cycle(c1)  # replay não pode pegar o saldo comprado para outro ciclo
    assert StockLevel.objects.get(sku=small).available == 1
    c2 = Cycle.objects.create(subscription=sub, number=2, price_cents=8990, status="paid")
    logistics.create_shipment_for_food_cycle(c2)
    assert not SupplyRequest.objects.filter(food_cycle=c2).exists()
    assert StockLevel.objects.get(sku=small).reserved == 1


def test_delete_food_without_sales_even_with_supplier_and_photos(auth, staff, catalog, supplier):
    """Ração cadastrada e nunca vendida sai de vez, com ficha, pesos e fornecedores (pedido do Felipe, 21/12/2026)."""
    ready(catalog, supplier, staff["gestor"])
    on_demand.set_published(catalog, False, staff["gestor"])
    small = catalog.skus.order_by("net_weight_g").first()
    gestor = auth(staff["gestor"])
    assert auth(staff["atendimento"]).delete(f"{ADMIN}/skus/{small.pk}/").status_code == 403
    # Um peso só.
    r = gestor.delete(f"{ADMIN}/skus/{small.pk}/").json()
    assert r["result"] == "deleted" and len(r["detail"]["skus"]) == 1
    assert not SKU.objects.filter(pk=small.pk).exists()
    # A fórmula inteira.
    pk = catalog.pk
    assert auth(staff["atendimento"]).delete(f"{ADMIN}/{pk}/").status_code == 403
    r = gestor.delete(f"{ADMIN}/{pk}/").json()
    assert r["result"] == "deleted"
    assert not Product.objects.filter(pk=pk).exists() and not SKU.objects.filter(product_id=pk).exists()
    assert not supplier.product_links.exists()


def test_delete_food_with_sale_archives_and_bulk_remove(api, auth, tutor, staff, catalog, supplier):
    small, _ = ready(catalog, supplier, staff["gestor"])
    client = auth(tutor)
    items = [{"sku_id": small.pk, "quantity": 1}]
    checkout(client, tutor, items, quote(client, items)["total_cents"])
    other = Product.objects.get(food__source_code="RAC-RC-02")
    r = auth(staff["operacao"]).post(f"{ADMIN}/remove/", {"ids": [catalog.pk, other.pk]}, format="json").json()
    assert [x["id"] for x in r["deleted"]] == [other.pk]
    assert [x["id"] for x in r["archived"]] == [catalog.pk]
    catalog.refresh_from_db()
    assert not catalog.is_active and not catalog.skus.filter(is_active=True).exists()
    assert Order.objects.filter(lines__sku=small).exists()  # pedido intacto
    row = next(p for p in auth(staff["gestor"]).get(f"{ADMIN}/").json()["products"] if p["id"] == catalog.pk)
    assert row["archived"] is True
