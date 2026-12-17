"""Compras via NF-e (13/12/2026): importação, conferência, custo efetivo, preço, recebimento, contas a pagar e central.

Cenários do critério de aceite do PDR, um teste por cenário (ou grupo pequeno de cenários parecidos).
"""

from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone

from apps.backoffice.models import CostItem, PriceProposal
from apps.catalog.models import SKU, Category, Product
from apps.core.models import OperationalAlert, OperationalSetting
from apps.fiscal.models import FiscalSettings
from apps.inventory.models import StockLevel, StockMovement
from apps.purchasing import nfe_xml, receiving, services
from apps.purchasing.models import GoodsReceipt, Payable, PurchaseInvoice, SkuCostChange, Supplier, SupplierProductLink

from .nfe_factory import PETVILA, SUPPLIER, access_key, build, ean13

FIRST = date.today().replace(day=1)
URL = "/api/v1/admin/purchasing"


@pytest.fixture
def ready(seeded):
    fs = FiscalSettings.load()
    fs.cnpj = PETVILA
    fs.save()
    CostItem.objects.create(name="Imposto", category="taxes", kind="percent_revenue", rate_bp=400, starts_on=FIRST)
    CostItem.objects.create(name="Cartão", category="fees", kind="per_charge", value_format="composite", amount_cents=49,
                            rate_bp=249, payment_method="CREDIT_CARD", starts_on=FIRST)
    for cat in Category.objects.all():
        cat.member_discount_bp = 1000
        cat.save(update_fields=["member_discount_bp"])


def _upload(client, xml: bytes, name="nota.xml"):
    return client.post(f"{URL}/invoices/", {"xml": SimpleUploadedFile(name, xml, content_type="text/xml")},
                       format="multipart")


def _import(user, xml) -> PurchaseInvoice:
    return services.import_xml(xml, user)


def _item(inv, line):
    return inv.items.get(line=line)


# ---------------------------------------------------------------- leitura e validação


def test_parser_reads_header_items_and_duplicates():
    xml = build([{"name": "Osso de couro 10cm", "qty": 2, "unit": "12.50", "freight": "3.00", "ean": ean13("789100000001"),
                  "cest": "2806400", "lots": [("L1", "2027-06-30")]}],
                dups=[("2027-01-10", "28.00")])
    inv = nfe_xml.parse(xml)
    assert inv.access_key == access_key(SUPPLIER, 101) and nfe_xml.access_key_is_valid(inv.access_key)
    assert inv.supplier["cnpj"] == SUPPLIER and inv.supplier["trade_name"] == "Pet Teste"
    assert inv.recipient_document == PETVILA and inv.protocol == "135260000000001"
    assert inv.totals["products_cents"] == 2500 and inv.totals["freight_cents"] == 300 and inv.totals["total_cents"] == 2800
    it = inv.items[0]
    assert it.gtin == ean13("789100000001") and it.cest == "2806400" and it.quantity == Decimal("2")
    assert it.lots[0]["code"] == "L1" and it.taxes["CSOSN"] == "202"
    assert inv.payment["duplicates"] == [{"number": "001", "due_date": "2027-01-10", "amount_cents": 2800}]
    assert inv.warnings == []


@pytest.mark.parametrize("data,msg", [
    (b"", "vazio"),
    (b"isto nao e xml", "XML válido"),
    (b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY e SYSTEM "file:///etc/passwd">]><x>&e;</x>', "segurança"),
    (b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;&a;">]><x>&b;</x>', "segurança"),
    (b'<x xmlns="http://www.portalfiscal.inf.br/nfe"/>', "não é de uma NF-e"),
])
def test_parser_rejects_invalid_and_malicious_xml(data, msg):
    with pytest.raises(nfe_xml.NFeXMLError, match=msg):
        nfe_xml.parse(data)


def test_parser_rejects_bad_access_key():
    xml = build([{"name": "Bola"}]).replace(access_key(SUPPLIER, 101).encode(), (access_key(SUPPLIER, 101)[:-1] + "0").encode()
                                            if not access_key(SUPPLIER, 101).endswith("0") else b"x")
    with pytest.raises(nfe_xml.NFeXMLError, match="dígito"):
        nfe_xml.parse(xml)


def test_gtin_validation():
    assert nfe_xml.gtin_is_valid(ean13("789100000001"))
    assert not nfe_xml.gtin_is_valid("7891000000010") or ean13("789100000001") == "7891000000010"
    assert not nfe_xml.gtin_is_valid("SEM GTIN") and nfe_xml.clean_gtin("SEM GTIN") == ""


def test_import_requires_role_recipient_and_blocks_duplicates(ready, auth, staff):
    assert _upload(auth(staff["atendimento"]), build([{"name": "Bola"}])).status_code == 403
    wrong = _upload(auth(staff["financeiro"]), build([{"name": "Bola"}], recipient="11444777000161"))
    assert wrong.status_code == 400 and wrong.json()["code"] == "wrong_recipient"
    assert PurchaseInvoice.objects.count() == 0

    ok = _upload(auth(staff["financeiro"]), build([{"name": "Bola"}]))
    assert ok.status_code == 201 and ok.json()["results"][0]["status"] == "in_review"
    dup = _upload(auth(staff["gestor"]), build([{"name": "Bola"}]))
    assert dup.status_code == 409 and dup.json()["code"] == "duplicate_invoice"
    assert PurchaseInvoice.objects.count() == 1
    inv = PurchaseInvoice.objects.get()
    assert inv.xml_content.startswith("<?xml") and len(inv.xml_sha256) == 64
    xml = auth(staff["financeiro"]).get(f"{URL}/invoices/{inv.pk}/xml/")
    assert xml.status_code == 200 and xml["Content-Disposition"].endswith(f'NFe{inv.access_key}.xml"')


def test_import_without_protocol_warns(ready, staff):
    inv = _import(staff["financeiro"], build([{"name": "Bola"}], protocol=False))
    assert any("protocolo" in w for w in inv.warnings)


def test_processing_failure_marks_error_and_reprocess_does_not_duplicate(ready, staff, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("falha simulada")

    monkeypatch.setattr(services, "compute_costs", boom)
    inv = _import(staff["financeiro"], build([{"name": "Bola"}, {"name": "Xyzzy pet"}]))
    assert inv.status == "error" and "falha simulada" in inv.error
    assert inv.items.count() == 2 and Product.objects.filter(name__icontains="Xyzzy").count() == 0
    monkeypatch.undo()
    again = services.reprocess(inv, staff["financeiro"])
    assert again.pk == inv.pk and again.status == "in_review" and again.attempts == 2
    assert PurchaseInvoice.objects.count() == 1 and again.items.count() == 2


# ---------------------------------------------------------------- fornecedor, identificação e cadastro


def test_new_supplier_new_products_and_drafts(ready, staff):
    xml = build([{"name": "OSSO DE COURO BOVINO 10CM", "qty": 3, "unit": "8.00"},
                 {"name": "Bola de borracha maciça", "qty": 2, "unit": "15.00", "ean": ean13("789100000002")}])
    inv = _import(staff["financeiro"], xml)
    assert inv.supplier is None and inv.supplier_data["cnpj"] == SUPPLIER
    osso, bola = _item(inv, 1), _item(inv, 2)
    assert osso.action == "create" and osso.category.slug == "mordedor-natural"
    assert osso.commercial_name == "Osso de Couro Bovino 10cm"
    assert any(x["key"] == "no_gtin" for x in osso.issues)

    inv = services.approve(inv, staff["financeiro"])
    supplier = Supplier.objects.get(cnpj=SUPPLIER)
    assert inv.status == "approved" and inv.supplier == supplier and supplier.trade_name == "Pet Teste"
    osso.refresh_from_db()
    sku = osso.sku
    assert sku.code.startswith("MDN-") and sku.product.is_active is False  # rascunho
    assert sku.ncm == "42010090" and sku.ncm_status == "supplier" and sku.cost_cents == 0
    assert sku.product.description == "" and sku.weight_g is None  # nada inventado
    assert SupplierProductLink.objects.filter(supplier=supplier, supplier_code="C1", sku=sku).exists()
    # Draft não aparece na loja
    assert sku.is_sellable() is False


def test_existing_supplier_ean_match_cost_comparison_and_price_proposal(ready, auth, staff):
    sku = SKU.objects.filter(price_cents__gt=0, cost_cents__gt=0, product__is_originals=False).select_related(
        "product__category").first()
    sku.gtin = ean13("789100000003")
    sku.save()
    Supplier.objects.create(legal_name="Distribuidora Teste de Pet LTDA", cnpj=SUPPLIER)
    new_cost = sku.cost_cents * 2
    xml = build([{"name": "Produto do fornecedor", "qty": 4, "unit": f"{new_cost / 100:.2f}", "ean": ean13("789100000003")}])
    inv = _import(staff["financeiro"], xml)
    item = _item(inv, 1)
    assert inv.supplier.cnpj == SUPPLIER
    assert item.sku == sku and item.match_method == "gtin" and item.action == "link"
    cmp = item.pricing["comparison"]
    assert cmp["cost_before_cents"] == sku.cost_cents and cmp["purchase_cost_cents"] == new_cost
    assert cmp["gross_margin_after"] < cmp["gross_margin_before"]
    assert item.pricing["suggested_price_cents"] and item.pricing["member_price_cents"] < item.pricing["suggested_price_cents"]
    assert item.pricing["rule_version"] == inv.costing["pricing_rule"]["id"]

    price_before = sku.price_cents
    services.approve(inv, staff["financeiro"])
    sku.refresh_from_db()
    assert sku.price_cents == price_before  # preço publicado não muda sozinho
    p = PriceProposal.objects.get(sku=sku)
    assert p.status == "in_review" and p.analysis["purchase_invoice"] == inv.pk and p.analysis["rule_version"]["id"]
    assert p.proposed["price_cents"] == item.pricing["suggested_price_cents"]
    # Gestor aprova e publica pelo fluxo existente.
    client = auth(staff["gestor"])
    assert client.post(f"/api/v1/admin/pricing/proposals/{p.pk}/approve/", {}, format="json").status_code == 200
    assert client.post(f"/api/v1/admin/pricing/proposals/{p.pk}/publish/", {}, format="json").status_code == 200
    sku.refresh_from_db()
    assert sku.price_cents == item.pricing["suggested_price_cents"]


def test_product_without_ean_is_recognized_by_supplier_code_next_time(ready, staff):
    inv = _import(staff["financeiro"], build([{"name": "Chifre de cervo P", "code": "CHF-P", "unit": "20.00"}], number=1))
    services.approve(inv, staff["financeiro"])
    sku = _item(inv, 1).sku
    inv2 = _import(staff["financeiro"], build([{"name": "Chifre de cervo P (novo lote)", "code": "CHF-P", "unit": "22.00"}],
                                             number=2))
    it = _item(inv2, 1)
    assert it.sku == sku and it.match_method == "supplier_code" and it.action == "link"


def test_similar_name_is_only_a_suggestion(ready, staff):
    existing = SKU.objects.select_related("product").first()
    inv = _import(staff["financeiro"], build([{"name": existing.product.name}]))
    it = _item(inv, 1)
    assert it.sku is None and it.action == "create"
    assert existing.pk in [s["sku_id"] for s in it.suggestions]


def test_box_with_multiple_units_and_fraction_blocker(ready, staff):
    unit_ean = ean13("789100000004")
    sku = SKU.objects.filter(product__is_originals=False).first()
    sku.gtin = unit_ean
    sku.save()
    # 2 caixas com 12 unidades: a nota traz o EAN da unidade na unidade tributável.
    inv = _import(staff["financeiro"], build([{"name": "Caixa sachê 12un", "qty": 2, "unit": "60.00", "unit_name": "CX",
                                               "ean": ean13("789100000005"), "ean_trib": unit_ean, "qtrib": 24}]))
    it = _item(inv, 1)
    assert it.sku == sku and it.match_method == "gtin_tax" and it.conversion_factor == 12
    assert services.whole_units(it) == 24 and it.effective_unit_cents == 500
    # Fator que gera fração bloqueia a aprovação.
    services.update_item(it, {"conversion_factor": "2.3"}, staff["financeiro"])
    services.analyze(inv, keep_choices=True)
    it.refresh_from_db()
    assert any(x["key"] == "fraction" for x in it.issues)
    with pytest.raises(Exception, match="fator de conversão"):
        services.approve(inv, staff["financeiro"])


def test_ncm_divergence_alerts(ready, staff):
    sku = SKU.objects.filter(product__is_originals=False).first()
    sku.gtin, sku.ncm = ean13("789100000006"), "23091000"
    sku.save()
    inv = _import(staff["financeiro"], build([{"name": "Item", "ean": ean13("789100000006"), "ncm": "42010090"}]))
    assert any(x["key"] == "ncm_divergent" for x in _item(inv, 1).issues)
    services.approve(inv, staff["financeiro"])
    sku.refresh_from_db()
    assert sku.ncm == "23091000" and sku.ncm_status == "divergent"  # o fiscal decide; o cadastro não é sobrescrito
    assert OperationalAlert.objects.filter(kind="ncm_divergent").exists()


# ---------------------------------------------------------------- custo efetivo


def test_effective_cost_with_freight_discount_ipi_st_and_extra_freight_reconciles(ready, staff):
    xml = build([{"name": "Bola A", "qty": 10, "unit": "10.00", "discount": "5.00", "ipi": "10.00"},
                 {"name": "Bola B", "qty": 5, "unit": "20.00", "st": "4.00", "other": "1.00"}],
                header_freight="30.00")
    inv = _import(staff["financeiro"], xml)
    a, b = _item(inv, 1), _item(inv, 2)
    # frete do cabeçalho (30,00) não veio nos itens: rateio por valor (100 e 100 → 15 e 15)
    assert inv.costing["shared_cents"] == 3000 and inv.costing["reconciles"] is True
    assert a.effective_total_cents == 10000 - 500 + 1000 + 1500
    assert b.effective_total_cents == 10000 + 400 + 100 + 1500
    assert a.effective_unit_cents == 1200 and b.effective_unit_cents == 2400
    assert a.original_unit_cents == 1000
    # Frete de aquisição fora da nota (CT-e), rateado por quantidade
    services.update_invoice(inv, {"extra_freight_cents": 1500, "allocation_method": "quantity"}, staff["financeiro"])
    a.refresh_from_db()
    b.refresh_from_db()
    inv.refresh_from_db()
    assert inv.costing["reconciles"] is True
    assert a.allocated_cents + b.allocated_cents == 4500 and a.allocated_cents == 3000
    # IPI como crédito (regime normal): sai do custo e a conciliação continua fechando
    OperationalSetting.objects.update_or_create(key="purchase_tax_credits", defaults={"value": ["ipi"]})
    services.analyze(inv, keep_choices=True)
    a.refresh_from_db()
    inv.refresh_from_db()
    assert a.credit_cents == 1000 and inv.costing["reconciles"] is True, {k: v for k, v in inv.costing.items() if k not in ("boxes",)}


def test_manual_allocation_must_match(ready, staff):
    inv = _import(staff["financeiro"], build([{"name": "A"}, {"name": "B"}], header_freight="10.00"))
    services.update_invoice(inv, {"allocation_method": "manual"}, staff["financeiro"])
    inv.refresh_from_db()
    assert any("Rateio manual" in w for w in inv.costing["warnings"])
    services.update_item(_item(inv, 1), {"manual_allocation_cents": 1000}, staff["financeiro"])
    services.analyze(inv, keep_choices=True)
    inv.refresh_from_db()
    assert inv.costing["reconciles"] is True and _item(inv, 1).allocated_cents == 1000


def test_incomplete_pricing_rule_is_flagged_not_invented(seeded, staff):
    fs = FiscalSettings.load()
    fs.cnpj = PETVILA
    fs.save()
    # sem imposto cadastrado e sem desconto de membro: nada de preço inventado
    inv = _import(staff["financeiro"], build([{"name": "Bola de borracha", "unit": "10.00"}]))
    pr = _item(inv, 1).pricing
    assert pr["suggested_price_cents"] is None and pr["member_price_cents"] is None
    assert any("imposto" in p for p in pr["pending"])
    Category.objects.update(member_discount_bp=None)
    CostItem.objects.create(name="Imposto", category="taxes", kind="percent_revenue", rate_bp=400, starts_on=FIRST)
    services.analyze(inv, keep_choices=True)
    pr = _item(inv, 1).pricing
    assert pr["suggested_price_cents"] and pr["member_price_cents"] is None
    assert any("assinante" in p for p in pr["pending"])


# ---------------------------------------------------------------- destinação, boxes e insumos


def test_box_item_is_also_priced_and_sold_in_store(ready, staff, api):
    """Felipe, 13/12/2026: o produto que vai para o box também é vendido na loja, então nasce com preço de loja."""
    inv = _import(staff["financeiro"], build([{"name": "Osso natural grande", "unit": "9.00"},
                                              {"name": "Osso natural pequeno", "unit": "6.00"}]))
    services.update_item(_item(inv, 1), {"destination": "box"}, staff["financeiro"])
    services.update_item(_item(inv, 2), {"destination": "store_box"}, staff["financeiro"])
    services.analyze(inv, keep_choices=True)
    assert _item(inv, 1).destination == "store_box"  # "só box" vira loja e boxes
    assert _item(inv, 1).pricing["applies"] is True and _item(inv, 1).pricing["box"] is True
    assert _item(inv, 2).pricing["applies"] is True
    services.approve(inv, staff["financeiro"])
    first, both = _item(inv, 1).sku, _item(inv, 2).sku
    for s in (first, both):
        assert s.purpose == "store_box" and s.sellable_in_store is True
        assert s.price_proposals.count() == 1
        s.product.is_active = True
        s.product.save()
    res = api.get("/api/v1/catalog/products/?search=Osso natural").json()
    slugs = {p["slug"] for p in (res["results"] if isinstance(res, dict) else res)}
    assert both.product.slug in slugs and first.product.slug in slugs
    from apps.plans import box_stock

    cands = set(box_stock._candidates(next(line for comp in [__import__("apps.plans.models", fromlist=["Plan"]).Plan
                                                             .objects.get(code="care").current_composition()]
                                           for line in comp.ordered_lines() if "natural" in line.display_name.lower()))
                .values_list("pk", flat=True))
    assert first.pk in cands and both.pk in cands


def test_generate_proposals_for_invoice_approved_as_box_only(ready, staff, auth):
    """Nota aprovada antes da regra nova, com item "só box": o botão cria a proposta e libera o produto para a loja."""
    from apps.backoffice.models import PriceProposal

    inv = _import(staff["financeiro"], build([{"name": "Osso natural grande", "unit": "9.00"}]))
    services.approve(inv, staff["financeiro"])
    item = _item(inv, 1)
    PriceProposal.objects.filter(sku=item.sku).delete()
    type(item).objects.filter(pk=item.pk).update(destination="box")
    item.sku.purpose, item.sku.sellable_in_store = "box", False
    item.sku.save()
    client = auth(staff["financeiro"])
    r = client.post(f"{URL}/invoices/{inv.pk}/proposals/", {}, format="json")
    assert r.status_code == 200, r.content
    item = _item(inv, 1)
    item.sku.refresh_from_db()
    assert item.destination == "store_box" and item.sku.purpose == "store_box" and item.sku.sellable_in_store
    assert PriceProposal.objects.filter(sku=item.sku).count() == 1
    services.generate_proposals(inv, staff["financeiro"])  # de novo: não duplica
    assert PriceProposal.objects.filter(sku=item.sku).count() == 1


def test_box_cost_impact_flags_budget(ready, staff):
    from apps.plans.models import Plan

    care = Plan.objects.get(code="care")
    comp = care.current_composition()
    line = next(line for line in comp.ordered_lines() if "natural" in line.display_name.lower())
    sku = SKU.objects.filter(product__category__in=line.categories(), stock__physical__gt=0).first()
    sku.gtin = ean13("789100000007")
    sku.save()
    care.max_cost_cents = 1000
    care.save()
    inv = _import(staff["financeiro"], build([{"name": "Mordedor natural", "unit": "200.00", "ean": ean13("789100000007")}]))
    impact = {b["plan"]: b for b in inv.costing["boxes"]}
    row = impact[care.name]
    assert row["cost_after_cents"] > row["cost_before_cents"] and row["over_budget"] is True and row["needs_review"]
    assert care.current_composition().pk == comp.pk  # nada muda sozinho


def test_operational_supplies_stock_consumption_and_result(ready, staff, auth):
    inv = _import(staff["financeiro"], build([{"name": "Caixa de papelão 20x20", "qty": 100, "unit": "1.50"},
                                              {"name": "Papel de seda colorido", "qty": 200, "unit": "0.20"}]))
    box, paper = _item(inv, 1), _item(inv, 2)
    assert box.destination == "operational" and box.category.slug == "insumos-operacionais"
    assert box.pricing["applies"] is False
    services.approve(inv, staff["financeiro"])
    box.refresh_from_db()
    paper.refresh_from_db()
    assert box.sku.product.is_active is True and box.sku.purpose == "operational" and not box.sku.sellable_in_store
    assert Payable.objects.get(invoice=inv).kind == "supplies"
    receiving.receive(inv, [{"item": box.pk, "units": 100}, {"item": paper.pk, "units": 200}], staff["operacao"], key="r1")
    box.sku.refresh_from_db()
    assert box.sku.cost_cents == 150

    # Baixa manual de consumo (operação) e perda
    client = auth(staff["operacao"])
    r = client.post(f"{URL}/consumption/", {"sku": box.sku_id, "units": 10, "category": "packaging",
                                            "operation": "subscriptions", "reason": "Montagem do lote"}, format="json")
    assert r.status_code == 201 and r.json()["unit_cost_cents"] == 150
    from apps.backoffice.finance import month_result

    res = month_result(timezone.localdate())
    subs = next(c for c in res["centers"] if c["key"] == "subscriptions")
    assert {"name": "Embalagem consumida (estoque de insumos)", "category": "packaging", "value_cents": 1500,
            "source": "stock"} in subs["variable_items"]
    assert res["corporate"]["reconciles"] is True

    # Receita de embalagem na expedição, só quando ligada
    auth(staff["gestor"]).post(f"{URL}/consumption-rules/", {"sku": paper.sku_id, "per": "box", "quantity": 2}, format="json")
    from apps.purchasing.central import consume_for_shipment
    from types import SimpleNamespace

    ship = SimpleNamespace(kind="kit", cycle=None, number="EX-T1", pk=999999, _meta=StockMovement._meta)
    assert consume_for_shipment(ship) == []
    OperationalSetting.objects.update_or_create(key="packaging_consumption_enabled", defaults={"value": True})
    moves = consume_for_shipment(ship)
    assert len(moves) == 1 and moves[0].quantity == -2
    assert consume_for_shipment(ship)[0].pk == moves[0].pk  # idempotente por envio


# ---------------------------------------------------------------- recebimento e estoque


def test_partial_receipt_average_cost_idempotency_and_reversal(ready, auth, staff):
    sku = SKU.objects.filter(product__is_originals=False, tracks_lots=False).first()
    sku.gtin = ean13("789100000008")
    sku.cost_cents = 1000
    sku.save()
    level, _ = StockLevel.objects.get_or_create(sku=sku)
    level.physical, level.reserved = 10, 0
    level.save()
    inv = _import(staff["financeiro"], build([{"name": "Item", "qty": 10, "unit": "20.00", "ean": ean13("789100000008")}]))
    it = _item(inv, 1)
    # Importar não muda estoque nem custo
    sku.refresh_from_db()
    level.refresh_from_db()
    assert sku.cost_cents == 1000 and level.physical == 10
    with pytest.raises(Exception, match="Aprove"):
        receiving.receive(inv, [{"item": it.pk, "units": 1}], staff["operacao"], key="k0")
    services.approve(inv, staff["financeiro"])

    r1 = receiving.receive(inv, [{"item": it.pk, "units": 4}], staff["operacao"], key="k1")
    again = receiving.receive(inv, [{"item": it.pk, "units": 4}], staff["operacao"], key="k1")
    assert again.pk == r1.pk
    sku.refresh_from_db()
    level.refresh_from_db()
    inv.refresh_from_db()
    # médio = (10 × 10,00 + 4 × 20,00) / 14 = 12,86
    assert level.physical == 14 and sku.cost_cents == 1286 and sku.last_cost_cents == 2000
    assert inv.status == "partial" and inv.entry_date == timezone.localdate()
    mv = StockMovement.objects.get(reference_type="purchasing.GoodsReceipt", reference_id=str(r1.pk))
    assert mv.unit_cost_cents == 2000 and mv.idempotency_key.startswith(f"nfe:{inv.access_key}:item:1:")
    with pytest.raises(Exception, match="mais do que falta"):
        receiving.receive(inv, [{"item": it.pk, "units": 7}], staff["operacao"], key="k2")
    with pytest.raises(Exception):
        receiving.receive(inv, [{"item": it.pk, "units": 1}], staff["curador"], key="k3")

    receiving.reverse(r1, staff["gestor"], "Contagem errada")
    sku.refresh_from_db()
    level.refresh_from_db()
    inv.refresh_from_db()
    assert level.physical == 10 and sku.cost_cents == 1000 and inv.status == "approved"
    assert StockMovement.objects.filter(kind="reversal", sku=sku).count() == 1
    assert list(SkuCostChange.objects.filter(sku=sku).values_list("source", flat=True)) == ["reversal", "receipt"]

    receiving.receive(inv, [{"item": it.pk, "units": 10}], staff["operacao"], key="k4")
    inv.refresh_from_db()
    assert inv.status == "received"
    # Nota recebida não pode ser cancelada sem estorno; reprocessar também não
    with pytest.raises(Exception, match="Estorne"):
        services.cancel(inv, staff["gestor"], "erro")
    assert "Estorne" in auth(staff["gestor"]).get(f"{URL}/invoices/{inv.pk}/").json()["can"]["cancel_blocker"]
    with pytest.raises(Exception, match="estorno"):
        services.reprocess(inv, staff["financeiro"])


def test_receipt_requires_lot_for_tracked_sku_and_creates_lot(ready, staff):
    inv = _import(staff["financeiro"], build([{"name": "Bifinho de frango", "qty": 5, "unit": "4.00",
                                               "lots": [("LT9", "2027-08-01")]}]))
    services.approve(inv, staff["financeiro"])
    it = _item(inv, 1)
    assert it.sku.tracks_lots is True
    with pytest.raises(Exception, match="lote"):
        receiving.receive(inv, [{"item": it.pk, "units": 5}], staff["operacao"], key="l1")
    receiving.receive(inv, [{"item": it.pk, "units": 5, "lot_code": "LT9", "expires_on": "2027-08-01"}],
                      staff["operacao"], key="l2")
    assert it.sku.lots.get(code="LT9").quantity_remaining == 5


def test_reversal_blocked_when_units_already_reserved(ready, staff):
    inv = _import(staff["financeiro"], build([{"name": "Bola de tênis", "qty": 2, "unit": "5.00"}]))
    services.approve(inv, staff["financeiro"])
    it = _item(inv, 1)
    r = receiving.receive(inv, [{"item": it.pk, "units": 2}], staff["operacao"], key="x1")
    level = StockLevel.objects.get(sku=it.sku)
    level.reserved = level.physical
    level.save()
    with pytest.raises(Exception, match="saldo livre"):
        receiving.reverse(r, staff["gestor"], "teste")
    assert GoodsReceipt.objects.get(pk=r.pk).status == "posted"


# ---------------------------------------------------------------- financeiro


def test_payables_from_duplicates_dedupe_and_manual_payment(ready, staff, auth):
    Supplier.objects.create(legal_name="Distribuidora Teste de Pet LTDA", cnpj=SUPPLIER)
    manual = Payable.objects.create(supplier=Supplier.objects.get(), document="101/001", description="Lançada antes",
                                    due_date=date(2027, 1, 10), amount_cents=1000)
    inv = _import(staff["financeiro"], build([{"name": "Bola", "qty": 2, "unit": "10.00"}],
                                             dups=[("2027-01-10", "10.00"), ("2027-02-10", "10.00")]))
    services.approve(inv, staff["financeiro"])
    pays = list(Payable.objects.filter(invoice=inv).order_by("due_date"))
    assert len(pays) == 2 and pays[0].pk == manual.pk  # vinculou a que já existia
    assert Payable.objects.count() == 2
    # Repetir não duplica
    from apps.purchasing.payables import create_from_invoice

    create_from_invoice(inv, staff["financeiro"])
    assert Payable.objects.count() == 2
    # Pagar é manual e não mexe no resultado
    from apps.backoffice.finance import month_result

    before = month_result(timezone.localdate())["lines"]
    client = auth(staff["financeiro"])
    r = client.post(f"{URL}/payables/{pays[1].pk}/pay/", {"paid_on": timezone.localdate().isoformat()}, format="json")
    assert r.status_code == 200 and r.json()["status"] == "paid"
    assert month_result(timezone.localdate())["lines"] == before
    assert auth(staff["operacao"]).get(f"{URL}/payables/").status_code == 403
    listed = client.get(f"{URL}/payables/?status=open").json()
    assert listed["summary"]["open_cents"] == 1000


def test_cancel_invoice_cancels_open_payables(ready, auth, staff):
    inv = _import(staff["financeiro"], build([{"name": "Bola"}]))
    services.approve(inv, staff["financeiro"])
    # Nota aprovada mostra o botão de cancelar na tela (antes só aparecia em conferência)
    can = auth(staff["gestor"]).get(f"{URL}/invoices/{inv.pk}/").json()["can"]
    before = auth(staff["gestor"]).get(f"{URL}/central/").json()["kpis"]
    total = Payable.objects.get(invoice=inv).amount_cents
    acquired = sum(i.effective_total_cents for i in inv.items.exclude(action="ignore"))
    assert total > 0 and acquired > 0
    assert can["cancel"] is True and can["cancel_blocker"] == ""
    services.cancel(inv, staff["gestor"], "Nota devolvida")
    assert auth(staff["gestor"]).get(f"{URL}/invoices/{inv.pk}/").json()["can"]["cancel"] is False
    # Cancelada sai da lista padrão e dos totais da Central; continua no filtro próprio
    ids = lambda q: [r["id"] for r in auth(staff["gestor"]).get(f"{URL}/invoices/{q}").json()["invoices"]]
    assert inv.pk not in ids("") and inv.pk in ids("?status=canceled") and inv.pk in ids("?status=all")
    after = auth(staff["gestor"]).get(f"{URL}/central/").json()["kpis"]
    assert after["acquired_total_cents"] == before["acquired_total_cents"] - acquired
    assert after["pending_payment_cents"] == before["pending_payment_cents"] - total
    assert Payable.objects.get(invoice=inv).status == "canceled"
    assert PurchaseInvoice.objects.get(pk=inv.pk).status == "canceled"


# ---------------------------------------------------------------- API da conferência e central


def test_review_api_edit_bulk_and_approve(ready, auth, staff):
    client = auth(staff["financeiro"])
    up = _upload(client, build([{"name": "Bola"}, {"name": "Corda"}, {"name": "Brinde chaveiro"}]))
    inv_id = up.json()["results"][0]["invoice_id"]
    data = client.get(f"{URL}/invoices/{inv_id}/").json()
    assert data["summary"]["items"] == 3 and data["summary"]["new"] == 3 and data["can"]["edit"]
    ids = [ln["id"] for ln in data["lines"]]
    cat = Category.objects.get(slug="brinquedos")
    r = client.post(f"{URL}/invoices/{inv_id}/bulk/", {"items": ids[:2], "changes": {"category": cat.pk,
                                                                                     "destination": "store"}},
                    format="json")
    assert r.status_code == 200 and all(ln["category_id"] == cat.pk for ln in r.json()["lines"][:2])
    r = client.patch(f"{URL}/items/{ids[2]}/", {"action": "ignore"}, format="json")
    assert r.json()["summary"]["ignored"] == 1
    assert auth(staff["operacao"]).post(f"{URL}/invoices/{inv_id}/approve/", {}, format="json").status_code == 403
    r = client.post(f"{URL}/invoices/{inv_id}/approve/", {}, format="json")
    assert r.status_code == 200 and r.json()["status"] == "approved"
    lines = r.json()["lines"]
    r = auth(staff["operacao"]).post(f"{URL}/invoices/{inv_id}/receive/", {
        "key": "tela-1", "lines": [{"item": lines[0]["id"], "units": 1}]}, format="json")
    assert r.status_code == 200 and r.json()["status"] == "received" is False or r.json()["status"] == "partial"
    listing = client.get(f"{URL}/invoices/?status=partial").json()
    assert [i["id"] for i in listing["invoices"]] == [inv_id]
    assert client.get(f"{URL}/suppliers/").json()["suppliers"][0]["invoices"] == 1


def test_central_reports_reconcile(ready, auth, staff):
    inv = _import(staff["financeiro"], build([{"name": "Caixa de papelão", "qty": 10, "unit": "2.00"},
                                              {"name": "Bola de borracha", "qty": 4, "unit": "10.00"}],
                                             dups=[("2027-01-10", "60.00")]))
    services.approve(inv, staff["financeiro"])
    a, b = _item(inv, 1), _item(inv, 2)
    receiving.receive(inv, [{"item": a.pk, "units": 10}], staff["operacao"], key="c1")
    client = auth(staff["financeiro"])
    ov = client.get(f"{URL}/central/").json()
    k = ov["kpis"]
    assert k["acquired_total_cents"] == 6000 and k["pending_receipt_cents"] == 4000 and k["pending_payment_cents"] == 6000
    assert k["supplies_acquired_cents"] == 2000
    br = client.get(f"{URL}/central/breakdown/?dim=destination").json()
    assert br["total_cents"] == 6000 and {r["key"] for r in br["rows"]} == {"operational", "store_box"}
    val = client.get(f"{URL}/central/valuation/").json()
    assert val["reconciles"] is True
    transit = next(x for x in val["buckets"] if x["key"] == "in_transit")
    assert transit["value_cents"] == 4000
    hist = client.get(f"{URL}/central/sku/{a.sku_id}/").json()
    assert hist["first_cost_cents"] == 200 and hist["purchased_units"] == 10 and hist["stock_value_cents"] == 2000
    assert client.get(f"{URL}/central/suppliers/").json()["rows"][0]["open_cents"] == 6000
    assert client.get(f"{URL}/central/boxes/").status_code == 200
    assert client.get(f"{URL}/central/alerts/").status_code == 200
    csv = client.get(f"{URL}/central/export/?report=items")
    assert csv.status_code == 200 and "Custo efetivo total" in csv.content.decode("utf-8-sig")
    assert auth(staff["atendimento"]).get(f"{URL}/central/").status_code == 403


def test_purchase_never_hits_result_until_sold_or_consumed(ready, staff):
    from apps.backoffice.finance import month_result

    before = month_result(timezone.localdate())["lines"]
    inv = _import(staff["financeiro"], build([{"name": "Bola", "qty": 5, "unit": "10.00"}]))
    services.approve(inv, staff["financeiro"])
    receiving.receive(inv, [{"item": _item(inv, 1).pk, "units": 5}], staff["operacao"], key="d1")
    assert month_result(timezone.localdate())["lines"] == before


def test_box_unit_suggests_factor_from_taxable_unit_for_new_item(ready, staff):
    inv = _import(staff["financeiro"], build([{"name": "Palito couro cx c/10", "qty": 10, "unit": "45.00",
                                               "unit_name": "CX", "qtrib": 100, "tax_unit": "UN"}], number=880))
    item = _item(inv, 1)
    assert item.sku_id is None and item.conversion_factor == 10 and services.whole_units(item) == 100
    assert any(i["key"] == "factor" and i["level"] == "warn" for i in item.issues)


def test_new_products_go_live_when_bulk_approved_and_published(ready, staff, auth):
    """Felipe, 13/12/2026: aprovar e publicar várias de uma vez; produto novo da nota vai para a loja no 1º preço,
    mesmo sem peso, medidas e descrição (o frete usa o pacote padrão)."""
    from apps.backoffice.models import PriceProposal

    inv = _import(staff["financeiro"], build([{"name": "Mordedor de nylon grande", "unit": "12.00"},
                                              {"name": "Mordedor de nylon pequeno", "unit": "8.00"}]))
    services.approve(inv, staff["financeiro"])
    skus = [_item(inv, n).sku for n in (1, 2)]
    for s in skus:
        assert s.product.is_active is False and not s.weight_g and not s.product.description
    ids = list(PriceProposal.objects.filter(sku__in=skus).values_list("pk", flat=True))
    assert len(ids) == 2
    client = auth(staff["financeiro"])  # financeiro propõe, não aprova
    r = client.post("/api/v1/admin/pricing/proposals/bulk/", {"ids": ids, "action": "approve_publish"}, format="json")
    assert r.status_code == 403
    client = auth(staff["gestor"])
    r = client.post("/api/v1/admin/pricing/proposals/bulk/", {"ids": ids, "action": "approve_publish"}, format="json")
    assert r.status_code == 200 and sorted(r.json()["done"]) == sorted(ids) and r.json()["errors"] == {}
    for s in skus:
        s.refresh_from_db()
        s.product.refresh_from_db()
        assert s.price_cents and s.product.is_active and s.is_active and s.sellable_in_store
        assert s.missing_sale_data() == [] and "peso" in s.recommended_data()
    assert PriceProposal.objects.filter(pk__in=ids, status="published").count() == 2


def test_issued_at_can_be_filled_when_missing(ready, auth, staff):
    inv = _import(staff["financeiro"], build([{"name": "Bola"}]))
    services.approve(inv, staff["financeiro"])
    client = auth(staff["gestor"])
    # Nota com data vinda do XML: não editável
    assert client.get(f"{URL}/invoices/{inv.pk}/").json()["can"]["edit_issued_at"] is False
    assert client.patch(f"{URL}/invoices/{inv.pk}/", {"issued_at": "2026-12-01"}, format="json").status_code == 400
    PurchaseInvoice.objects.filter(pk=inv.pk).update(issued_at=None)
    assert client.get(f"{URL}/invoices/{inv.pk}/").json()["can"]["edit_issued_at"] is True
    r = client.patch(f"{URL}/invoices/{inv.pk}/", {"issued_at": "2026-12-01"}, format="json")
    assert r.status_code == 200 and r.json()["issued_at"].startswith("2026-12-01")
    inv.refresh_from_db()
    assert inv.status == "approved" and timezone.localtime(inv.issued_at).date().isoformat() == "2026-12-01"
    assert client.patch(f"{URL}/invoices/{inv.pk}/", {"issued_at": "2999-01-01"}, format="json").status_code == 400
    # Entra no período da Central
    k = client.get(f"{URL}/central/?from=2026-12-01&to=2026-12-01").json()["kpis"]
    assert k["acquired_period_cents"] > 0


# ---------------------------------------------------------------- 17/12/2026: tudo da nota no custo e caixa → unidade


def test_taxes_only_on_invoice_total_are_allocated_and_reconcile(ready, staff):
    """Nota lida do PDF (ou XML sem imposto por item): IPI, ICMS ST, FCP ST e II do total entram no custo pelo rateio."""
    inv = _import(staff["financeiro"], build([{"name": "Bola A", "qty": 10, "unit": "10.00"},
                                              {"name": "Bola B", "qty": 10, "unit": "30.00"}]))
    PurchaseInvoice.objects.filter(pk=inv.pk).update(ipi_cents=2000, icms_st_cents=1200, fcp_st_cents=400,
                                                    ii_cents=0, total_cents=40000 + 3600)
    inv.refresh_from_db()
    services.analyze(inv, keep_choices=True)
    inv.refresh_from_db()
    a, b = _item(inv, 1), _item(inv, 2)
    assert inv.costing["reconciles"] is True, inv.costing["warnings"]
    assert inv.costing["taxes_shared_cents"] == 3600
    # rateio por valor: 1/4 e 3/4
    assert a.allocated_cents == 900 and b.allocated_cents == 2700
    assert a.effective_unit_cents == 1090 and b.effective_unit_cents == 3270
    keys = {c["key"]: c for c in inv.costing["components"]}
    assert keys["fcp_st_cents"]["allocated_cents"] == 400 and keys["ipi_cents"]["items_cents"] == 0
    # IPI como crédito: o do total também sai do custo e a nota continua fechando
    OperationalSetting.objects.update_or_create(key="purchase_tax_credits", defaults={"value": ["ipi"]})
    services.analyze(inv, keep_choices=True)
    inv.refresh_from_db()
    assert inv.costing["reconciles"] is True and inv.costing["shared_cents"] == 1600


def test_fcp_st_and_icms_desonerado_per_item_from_xml(ready, staff):
    xml = build([{"name": "Petisco", "qty": 4, "unit": "25.00", "st": "8.00"}]).decode()
    # FCP ST e desoneração no item; o total da nota soma o FCP e abate o desonerado.
    xml = xml.replace("<vICMSST>8.00</vICMSST>", "<vICMSST>8.00</vICMSST><vFCPST>2.00</vFCPST>"
                      "<vICMSDeson>5.00</vICMSDeson><motDesICMS>9</motDesICMS><indDeduzDeson>1</indDeduzDeson>")
    xml = xml.replace("<vNF>108.00</vNF>", "<vICMSDeson>5.00</vICMSDeson><vFCPST>2.00</vFCPST><vNF>105.00</vNF>")
    inv = _import(staff["financeiro"], xml.encode())
    it = _item(inv, 1)
    assert it.fcp_st_cents == 200 and it.icms_deson_cents == 500 and inv.icms_deson_cents == 500
    assert it.effective_total_cents == 10000 + 800 + 200 - 500
    assert inv.costing["reconciles"] is True, inv.costing["warnings"]


def test_box_in_description_becomes_units(ready, staff):
    """Felipe, 17/12/2026: "2 UN" de "(Caixa Com 10 Un)" são 20 unidades; loja e box nunca vendem a caixa."""
    inv = _import(staff["financeiro"], build([{"name": "YOWUP Natural Dog 115g - (Caixa Com 10 Un)", "qty": 2,
                                               "unit": "135.94"}], number=990))
    it = _item(inv, 1)
    assert it.conversion_factor == 10 and services.whole_units(it) == 20
    assert it.effective_unit_cents == 1359 and it.commercial_name == "Yowup Natural Dog 115g"
    assert any(i["key"] == "factor" and i["level"] == "warn" for i in it.issues)
    # Produto já cadastrado como caixa: escolher na conferência mantém as 20 unidades e avisa do cadastro.
    sku = SKU.objects.filter(product__is_originals=False).first()
    sku.product.name = "Yowup Natural Dog 115g - (caixa com 10 Un)"
    sku.product.save()
    services.update_item(it, {"conversion_factor": "1"}, staff["financeiro"])
    services.analyze(inv, keep_choices=True)
    it.refresh_from_db()
    assert any(i["key"] == "pack" for i in it.issues)
    services.update_item(it, {"sku": sku.pk, "conversion_factor": "10"}, staff["financeiro"])
    services.analyze(inv, keep_choices=True)
    it.refresh_from_db()
    assert it.conversion_factor == 10 and any(i["key"] == "sku_is_pack" for i in it.issues)


def test_pack_size_reading():
    assert services.pack_size("YOWUP Natural Dog 115g - (Caixa Com 10 Un)") == 10
    assert services.pack_size("SACHE 85G CX 12UN") == 12
    assert services.pack_size("Palito couro cx c/10") == 10
    assert services.pack_size("Petisco 115g") is None
    assert services.pack_size("Bola tam 3") is None
    assert services.strip_pack("SACHE 85G CX 12UN") == "SACHE 85G"
