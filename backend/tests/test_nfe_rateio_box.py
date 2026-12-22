"""Rateio fiscal dos boxes na NF-e: critério no /admin, preço de referência congelado, snapshot e prévia (API simulada)."""

from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal

import pytest
from django.utils import timezone

from apps.backoffice.models import Coupon
from apps.catalog.models import SKU
from apps.core.exceptions import DomainError
from apps.core.models import AuditLog, OperationalAlert
from apps.curation import services as curation
from apps.curation.models import KitLine
from apps.fiscal import box_split, danfe_layout, focusnfe
from apps.fiscal import services as nfe
from apps.fiscal.models import (BoxSplit, BoxSplitChange, FiscalCalculation, FiscalDocument, FiscalSettings,
                                SkuFiscalReference)
from apps.payments.models import Payment
from apps.subscriptions.models import Cycle, Subscription

from .test_cupom_club import _contract as contract_with_coupon
from .test_danfe_layout import KEY, XML, read
from .test_marketing_qr import VISITOR, make_campaign, ref
from .test_nfe import _store_shipment, focus  # noqa: F401 (fixture)
from .test_nfe_meio_pagamento import box_document, kit_document
from .test_subscription_flow import contract

URL = "/api/v1/admin/fiscal-box-split/"
REVIEW = {"accountant_name": "Contadora Teste", "reviewed_on": "2026-12-20", "confirmed": True}


def use(criterion):
    FiscalSettings.load()
    FiscalSettings.objects.update(box_split_criterion=criterion)


def with_items(doc, items, price=14000, freight=0):
    """Deixa o box com estes itens: (referência da loja, referência fiscal, custo, quantidade)."""
    lines = list(doc.shipment.lines.select_related("kit_line").order_by("pk"))
    assert len(lines) >= len(items)
    for line in lines[len(items):]:
        line.delete()
    for line, (public, fiscal, cost, qty) in zip(lines, items):
        KitLine.objects.filter(pk=line.kit_line_id).update(unit_public_cents=public, unit_fiscal_ref_cents=fiscal,
                                                           unit_cost_cents=cost, quantity=qty)
        line.quantity = qty
        line.save()
    Cycle.objects.filter(pk=doc.shipment.cycle_id).update(price_cents=price, shipping_cents=freight)
    Payment.objects.filter(cycle_id=doc.shipment.cycle_id).update(paid_value_cents=price + freight)
    return FiscalDocument.objects.get(pk=doc.pk)


def check_totals(body, total_cents):
    """Contas que a SEFAZ refaz: quantidade × unitário = valor do item, e a soma dos itens = pagamento."""
    total = Decimal(0)
    for i in body["items"]:
        gross = Decimal(str(i["valor_bruto"]))
        for qty, unit in (("quantidade_comercial", "valor_unitario_comercial"),
                          ("quantidade_tributavel", "valor_unitario_tributavel")):
            assert (Decimal(str(i[unit])) * i[qty]).quantize(Decimal("0.01"), ROUND_HALF_UP) == gross
        total += gross + Decimal(str(i.get("valor_frete", 0))) - Decimal(str(i.get("valor_desconto", 0)))
    assert total * 100 == total_cents == Decimal(str(body["formas_pagamento"][0]["valor_pagamento"])) * 100


def gross(body):
    return [round(i["valor_bruto"] * 100) for i in body["items"]]


@pytest.fixture
def box(auth, api, tutor, staff, focus):  # noqa: F811
    return kit_document(auth, api, tutor, staff, billingType="PIX")


EXAMPLE = [(8000, None, 3000, 1), (5000, None, 2500, 1), (3000, None, 1500, 1)]


def test_reference_example_from_the_request(box):
    doc = with_items(box, EXAMPLE)
    use(BoxSplit.REFERENCE)
    body = nfe.build_payload(doc)
    assert gross(body) == [7000, 4375, 2625]
    check_totals(body, 14000)
    assert "proporcionalmente ao preço de referência de cada um" in body["informacoes_adicionais_contribuinte"]


def test_cost_stays_the_default_rule(box):
    doc = with_items(box, EXAMPLE)
    assert FiscalSettings.load().box_split_criterion == "cost"
    body = nfe.build_payload(doc)
    assert gross(body) == [6000, 5000, 3000]
    assert "proporcionalmente ao custo de cada um" in body["informacoes_adicionais_contribuinte"]


@pytest.mark.parametrize("criterion", ["cost", "reference"])
@pytest.mark.parametrize("price,freight", [(13990, 0), (10001, 1590), (9997, 1)])
def test_multiple_quantities_and_rounding(box, criterion, price, freight):
    doc = with_items(box, [(3333, None, 1111, 3), (4990, None, 777, 7), (None, 1999, 501, 2)], price, freight)
    use(criterion)
    body = nfe.build_payload(doc)
    check_totals(body, price + freight)
    assert sum(gross(body)) == price  # o frete vai no campo próprio, fora do valor dos produtos
    assert round(sum(i.get("valor_frete", 0) for i in body["items"]) * 100) == freight


def test_taxes_are_per_item_and_do_not_depend_on_the_criterion(box):
    doc = with_items(box, EXAMPLE)
    line = doc.shipment.lines.order_by("pk").first()
    SKU.objects.filter(pk=line.sku_id).update(ncm="23091000", icms_origin=2)
    keys = ("codigo_ncm", "cfop", "icms_origem", "icms_situacao_tributaria", "pis_situacao_tributaria",
            "cofins_situacao_tributaria")
    seen = []
    for criterion in ("cost", "reference"):
        use(criterion)
        seen.append([[i[k] for k in keys] for i in nfe.build_payload(doc)["items"]])
    assert seen[0] == seen[1] and seen[0][0][:3] == ["23091000", "5102", 2]


# ------------------------------------------------- preço real do ciclo


@pytest.mark.parametrize("months", [1, 3, 6, 12])
def test_modalities_use_the_cycle_price(auth, api, tutor, staff, focus, months):  # noqa: F811
    use(BoxSplit.REFERENCE)
    res = contract(auth(tutor), tutor, [tutor.dogs.get(name="Thor")], commitment=months)
    assert res.status_code == 201, res.json()
    doc = box_document(api, res.json()["subscriptions"][0], staff, billingType="CREDIT_CARD")
    sub = doc.shipment.cycle.subscription
    assert sub.price_cents == sub.offer.price_for(months)
    check_totals(nfe.build_payload(doc), sub.price_cents + sub.shipping_cents)


def test_campaign_discount_of_20_percent(auth, api, tutor, staff, focus):  # noqa: F811
    use(BoxSplit.REFERENCE)
    camp = make_campaign(auth, staff, subscription_discount_bp=2000)
    api.post("/api/v1/marketing/qr/ativacao-petvila/", {"visitor": VISITOR}, format="json")
    client = auth(tutor)
    assert contract_with_coupon(client, tutor, "qr-nfe", **ref(camp)).status_code == 201
    sub = Subscription.objects.get(user=tutor, kind="kit")
    full = sub.offer.price_for(3)
    assert sub.price_cents == full - round(full * 0.2)
    doc = box_document(api, client.get(f"/api/v1/me/subscriptions/{sub.pk}/").json(), staff, billingType="PIX")
    check_totals(nfe.build_payload(doc), sub.price_cents + sub.shipping_cents)


def test_first_month_coupon_keeps_the_discounted_price(auth, api, tutor, staff, focus):  # noqa: F811
    use(BoxSplit.REFERENCE)
    Coupon.objects.create(code="BEMVINDO", kind="percent", percent_bp=2000, valid_in_store=False, valid_in_club=True,
                          club_months=1)
    client = auth(tutor)
    assert contract_with_coupon(client, tutor, "cupom-nfe", "BEMVINDO").status_code == 201
    sub = Subscription.objects.get(user=tutor, kind="kit")
    paid = sub.price_cents
    doc = box_document(api, client.get(f"/api/v1/me/subscriptions/{sub.pk}/").json(), staff, billingType="PIX")
    sub.refresh_from_db()
    assert sub.price_cents > paid  # a assinatura já voltou ao preço cheio; a nota é do ciclo pago
    check_totals(nfe.build_payload(doc), paid + sub.shipping_cents)


# ------------------------------------------------- referência: congelamento, exclusivos e ausência


def test_reference_is_frozen_when_the_kit_closes(auth, api, tutor, staff, focus):  # noqa: F811
    use(BoxSplit.REFERENCE)
    doc = kit_document(auth, api, tutor, staff, billingType="PIX")
    before = nfe.build_payload(doc)["items"]
    for sku in SKU.objects.filter(shipmentline__shipment=doc.shipment).distinct():
        SKU.objects.filter(pk=sku.pk).update(price_cents=sku.price_cents * 3 + sku.pk * 100, cost_cents=1)
    assert nfe.build_payload(FiscalDocument.objects.get(pk=doc.pk))["items"] == before


def _exclusive(auth, api, tutor, staff):
    """Box fechado em que um dos produtos é exclusivo do box (sem preço público)."""
    sub = contract(auth(tutor), tutor, [tutor.dogs.get(name="Thor")]).json()["subscriptions"][0]
    original = curation.freeze_store_prices

    def freeze(kit, **kwargs):
        line = kit.active_lines.order_by("pk").first()
        SKU.objects.filter(pk=line.sku_id).update(purpose="box")
        return original(kit, **kwargs)

    curation.freeze_store_prices = freeze
    try:
        doc = box_document(api, sub, staff, billingType="PIX")
    finally:
        curation.freeze_store_prices = original
    return doc, SKU.objects.get(purpose="box", shipmentline__shipment=doc.shipment)


def test_exclusive_without_reference_blocks_then_accountant_value_releases(auth, api, tutor, staff, focus):  # noqa: F811
    doc, sku = _exclusive(auth, api, tutor, staff)
    assert nfe.problems(doc) == []  # pelo custo, nada muda
    use(BoxSplit.REFERENCE)
    FiscalSettings.objects.update(auto_issue=True)
    assert sku.code in " ".join(nfe.problems(doc))
    nfe.auto_issue(doc.shipment_id)
    alert = OperationalAlert.objects.get(dedupe_key=f"nfe-auto:{doc.pk}")
    assert sku.code in alert.detail and focus.calls == []
    with pytest.raises(DomainError, match="referência"):
        nfe.build_payload(doc)

    gestor = auth(staff["gestor"])
    preview = gestor.get(f"/api/v1/admin/fiscal/{doc.pk}/rateio/").json()
    assert preview["calculation"]["missing"] == [sku.code]
    assert {r["cents"] for r in preview["calculation"]["lines"]} == {None}
    row = next(p for p in gestor.get(URL).json()["products"] if p["sku_code"] == sku.code)
    assert row["waiting_kits"] == 1 and row["reference_cents"] is None

    body = {"sku_code": sku.code, "price_cents": 8000, "note": "Preço de similar no mercado", **REVIEW}
    ref_url = "/api/v1/admin/fiscal-references/"
    assert auth(staff["financeiro"]).post(ref_url, body, format="json").status_code == 403
    for bad in ({"confirmed": False}, {"accountant_name": ""}, {"price_cents": 0}, {"note": "curto"},
                {"reviewed_on": (timezone.localdate() + timedelta(days=1)).isoformat()}):
        assert gestor.post(ref_url, {**body, **bad}, format="json").status_code == 400, bad
    assert not SkuFiscalReference.objects.exists()
    done = gestor.post(ref_url, body, format="json")
    assert done.status_code == 200 and done.json()["filled_kits"] == 1
    assert nfe.problems(doc) == []
    first = nfe.build_payload(FiscalDocument.objects.get(pk=doc.pk))
    check_totals(first, doc.shipment.cycle.price_cents + doc.shipment.cycle.shipping_cents)

    # valor novo vale só para os próximos kits; o que já está congelado não muda
    gestor.post(ref_url, {**body, "price_cents": 100}, format="json")
    assert nfe.build_payload(FiscalDocument.objects.get(pk=doc.pk))["items"] == first["items"]
    assert box_split.current_references([sku.pk]) == {sku.pk: 100}
    gestor.post(ref_url, {**body, "price_cents": None}, format="json")
    assert box_split.current_references([sku.pk]) == {} and SkuFiscalReference.objects.count() == 3
    assert AuditLog.objects.filter(action="sku_fiscal_reference_set").count() == 3
    assert AuditLog.objects.filter(action="kit_fiscal_reference_filled").count() == 1


def test_reference_registered_before_closing_is_frozen_in_the_kit(auth, api, tutor, staff, focus):  # noqa: F811
    for sku in SKU.objects.all():
        SkuFiscalReference.objects.create(sku=sku, price_cents=4321, accountant_name="C", approved_on="2026-12-20", note="x")
    doc, sku = _exclusive(auth, api, tutor, staff)
    lines = {ln.sku_id: ln for ln in KitLine.objects.filter(kit__cycle=doc.shipment.cycle)}
    assert lines[sku.pk].unit_public_cents is None and lines[sku.pk].unit_fiscal_ref_cents == 4321
    # quem tem preço público usa o da loja, mesmo com referência fiscal cadastrada
    assert all(ln.unit_fiscal_ref_cents is None and ln.unit_public_cents for pk, ln in lines.items() if pk != sku.pk)


def test_item_swapped_after_closing_gets_its_own_reference(auth, api, tutor, staff, focus):  # noqa: F811
    use(BoxSplit.REFERENCE)
    doc = kit_document(auth, api, tutor, staff, billingType="PIX")
    kit = doc.shipment.cycle.kit
    kept = {ln.pk: ln.unit_public_cents for ln in kit.active_lines}
    detail = auth(staff["gestor"]).get(f"/api/v1/admin/kits/{kit.pk}/").json()
    line = next(ln for ln in detail["lines"] if [c for c in ln["candidates"] if c["available"] > 0])
    target = SKU.objects.get(pk=next(c["id"] for c in line["candidates"] if c["available"] > 0))
    SKU.objects.exclude(pk=target.pk).update(price_cents=1)  # os demais não podem ser congelados de novo
    new = curation.substitute_line(KitLine.objects.get(pk=line["id"]), target, actor=staff["gestor"], justification="Troca")
    new.refresh_from_db()
    assert new.unit_public_cents == target.price_cents and new.prices_frozen_at
    for ln in kit.active_lines.exclude(pk=new.pk):
        assert ln.unit_public_cents == kept[ln.pk]
    assert nfe._split_problems(FiscalDocument.objects.get(pk=doc.pk)) == []


# ------------------------------------------------- snapshot e reprocessamento


def test_retry_repeats_values_but_rereads_tax_codes(box, staff, focus):  # noqa: F811
    doc = with_items(box, EXAMPLE)
    focus.reject = True
    nfe.issue(doc, actor=staff["gestor"])
    doc = nfe.sync(FiscalDocument.objects.get(pk=doc.pk))
    assert doc.status == "rejected"
    first = focus.calls[0][2]
    # entre as tentativas muda o critério, o custo, a referência, a assinatura, o frete padrão e o NCM
    use(BoxSplit.REFERENCE)
    KitLine.objects.filter(kit__cycle=doc.shipment.cycle).update(unit_cost_cents=1)
    Subscription.objects.update(billing_type="CREDIT_CARD", price_cents=1)
    SKU.objects.update(ncm="23099010")
    nfe.issue(FiscalDocument.objects.get(pk=doc.pk), actor=staff["gestor"])
    second = [c for c in focus.calls if c[0] == "issue"][1][2]
    assert gross(first) == gross(second) == [6000, 5000, 3000]
    assert first["formas_pagamento"] == second["formas_pagamento"]
    assert first["informacoes_adicionais_contribuinte"] == second["informacoes_adicionais_contribuinte"]
    assert {i["codigo_ncm"] for i in second["items"]} == {"23099010"}
    one, two = FiscalCalculation.objects.filter(document=doc).order_by("pk")
    assert (one.attempt, two.attempt, two.reused_from) == (1, 2, one) and one.data == two.data
    assert one.criterion == "cost" and one.config["box_split_criterion"] == "cost" and one.created_by == staff["gestor"]
    assert one.taxes[0]["codigo_ncm"] == "42010090" and two.taxes[0]["codigo_ncm"] == "23099010"


def test_changed_content_is_recalculated(box, staff, focus):  # noqa: F811
    doc = with_items(box, EXAMPLE)
    focus.reject = True
    nfe.issue(doc, actor=staff["gestor"])
    nfe.sync(FiscalDocument.objects.get(pk=doc.pk))
    use(BoxSplit.REFERENCE)
    line = doc.shipment.lines.order_by("pk").first()
    line.quantity = 2
    line.save()
    body = nfe.build_payload(FiscalDocument.objects.get(pk=doc.pk))
    check_totals(body, 14000)
    assert gross(body) == nfe.allocate(14000, [16000, 5000, 3000])


def test_network_failure_keeps_the_calculation(box, staff, focus, monkeypatch):  # noqa: F811
    doc = with_items(box, EXAMPLE)

    def down(ref, body):
        raise focusnfe.FocusNFeError("tempo esgotado")

    monkeypatch.setattr(focus, "issue", down)
    with pytest.raises(DomainError):
        nfe.issue(doc, actor=staff["gestor"])
    use(BoxSplit.REFERENCE)  # a Focus pode ter recebido a 1ª: a repetição tem de ser igual
    assert gross(nfe.build_payload(FiscalDocument.objects.get(pk=doc.pk))) == [6000, 5000, 3000]


def test_test_note_does_not_bind_the_real_one(box, staff, focus, settings):  # noqa: F811
    doc = with_items(box, EXAMPLE)
    focus.result = "autorizado"
    nfe.issue(doc, actor=staff["gestor"])
    nfe.sync(FiscalDocument.objects.get(pk=doc.pk))
    use(BoxSplit.REFERENCE)
    settings.FOCUS_NFE_ENV = "producao"
    nfe.issue(FiscalDocument.objects.get(pk=doc.pk), actor=staff["gestor"])
    assert gross([c for c in focus.calls if c[0] == "issue"][1][2]) == [7000, 4375, 2625]


def test_authorized_note_is_untouched_by_a_new_criterion(auth, box, staff, focus):  # noqa: F811
    doc = with_items(box, EXAMPLE)
    focus.result = "autorizado"
    nfe.issue(doc, actor=staff["gestor"])
    nfe.sync(FiscalDocument.objects.get(pk=doc.pk))
    before = FiscalDocument.objects.filter(pk=doc.pk).values().get()
    gestor = auth(staff["gestor"])
    res = gestor.post(URL, {"criterion": "reference", "justification": "Orientação da contadora", **REVIEW}, format="json")
    assert res.status_code == 200, res.json()
    assert FiscalDocument.objects.filter(pk=doc.pk).values().get() == before
    with pytest.raises(DomainError, match="já está autorizada"):
        nfe.issue(FiscalDocument.objects.get(pk=doc.pk), actor=staff["gestor"])
    preview = gestor.get(f"/api/v1/admin/fiscal/{doc.pk}/rateio/").json()
    assert preview["issued"] and preview["calculation"]["criterion"] == "cost" and preview["other"] is None
    assert [r["cents"] for r in preview["calculation"]["lines"]] == [6000, 5000, 3000]
    # nota autorizada antes de existir o registro: não inventa um cálculo
    FiscalCalculation.objects.all().delete()
    assert gestor.get(f"/api/v1/admin/fiscal/{doc.pk}/rateio/").json()["calculation"] is None


def test_store_sale_has_no_split_and_records_the_calculation(auth, api, tutor, staff, focus):  # noqa: F811
    use(BoxSplit.REFERENCE)
    shipment, quote = _store_shipment(auth, api, tutor, staff)
    doc = FiscalDocument.objects.get(shipment=shipment)
    nfe.issue(doc, actor=staff["gestor"])
    body = focus.calls[0][2]
    check_totals(body, quote["total_cents"])
    line = shipment.order.lines.get()
    assert gross(body) == [line.unit_price_cents * line.quantity]
    assert "proporcionalmente" not in body["informacoes_adicionais_contribuinte"]
    assert FiscalCalculation.objects.get(document=doc).criterion == ""
    assert auth(staff["gestor"]).get(f"/api/v1/admin/fiscal/{doc.pk}/rateio/").status_code == 400


# ------------------------------------------------- conferência antes da emissão automática


def test_paid_value_different_from_cycle_stops_only_the_automatic_issue(box, staff, focus):  # noqa: F811
    doc = with_items(box, EXAMPLE)
    Payment.objects.update(paid_value_cents=14350)
    FiscalSettings.objects.update(auto_issue=True)
    assert "R$ 143,50" in " ".join(nfe.notices(doc)) and nfe.problems(doc) == []
    nfe.auto_issue(doc.shipment_id)
    assert focus.calls == [] and OperationalAlert.objects.filter(dedupe_key=f"nfe-auto:{doc.pk}").exists()
    nfe.issue(doc, actor=staff["gestor"])
    assert len(focus.calls) == 1


def test_partial_refund_asks_for_review(box):
    doc = with_items(box, EXAMPLE)
    assert nfe.review_reasons(doc) == []
    Payment.objects.update(refunded_cents=1000)
    assert "estorno parcial" in nfe.review_reasons(doc)[0]


# ------------------------------------------------- permissões, auditoria e prévia


def test_only_gestor_changes_with_new_accountant_review(auth, staff, seeded):
    body = {"criterion": "reference", "justification": "Orientação da contadora", **REVIEW}
    assert auth(staff["financeiro"]).get(URL).json()["can_edit"] is False
    for role in ("financeiro", "operacao", "curador", "atendimento"):
        assert auth(staff[role]).post(URL, body, format="json").status_code == 403
    assert auth(staff["operacao"]).get(URL).status_code == 403
    gestor = auth(staff["gestor"])
    for bad in ({"confirmed": False}, {"accountant_name": " "}, {"reviewed_on": None}, {"justification": "curta"},
                {"criterion": "outro"}, {"criterion": "cost"}):
        assert gestor.post(URL, {**body, **bad}, format="json").status_code == 400, bad
    assert FiscalSettings.load().box_split_criterion == "cost" and not BoxSplitChange.objects.exists()

    data = gestor.post(URL, body, format="json").json()
    assert data["criterion"] == "reference" and data["history"][0]["justification"] == "Orientação da contadora"
    assert data["history"][0]["accountant_name"] == "Contadora Teste" and data["history"][0]["created_by"]
    log = AuditLog.objects.get(action="fiscal_box_split_changed")
    assert log.actor == staff["gestor"] and log.changes["box_split_criterion"] == ["cost", "reference"]
    # voltar também exige revisão nova
    back = {"criterion": "cost", "justification": "Voltar à regra anterior"}
    assert gestor.post(URL, back, format="json").status_code == 400
    assert gestor.post(URL, {**back, **REVIEW}, format="json").status_code == 200
    assert BoxSplitChange.objects.count() == 2


def test_general_rules_form_cannot_change_the_criterion(auth, staff, focus):  # noqa: F811
    fin = auth(staff["financeiro"])
    rules = fin.get("/api/v1/admin/integrations/nfe/").json()["settings"]
    assert "box_split_criterion" not in rules
    res = fin.patch("/api/v1/admin/integrations/nfe/", {"settings": {**rules, "box_split_criterion": "reference"}},
                    format="json")
    assert res.status_code == 200 and FiscalSettings.load().box_split_criterion == "cost"


def test_preview_shows_both_criteria_and_writes_nothing(auth, box, staff):
    doc = with_items(box, EXAMPLE)
    use(BoxSplit.REFERENCE)
    url = f"/api/v1/admin/fiscal/{doc.pk}/rateio/"
    data = auth(staff["financeiro"]).get(url).json()
    calc = data["calculation"]
    assert [r["reference_cents"] for r in calc["lines"]] == [8000, 5000, 3000]
    assert [r["cents"] for r in calc["lines"]] == [7000, 4375, 2625] and calc["price_cents"] == 14000
    assert data["other"]["cents"] == [6000, 5000, 3000] and data["issued"] is False
    op = auth(staff["operacao"]).get(url).json()  # operação confere os valores, sem ver custo
    assert op["other"] is None and "cost_cents" not in op["calculation"]["lines"][0]
    assert auth(staff["atendimento"]).get(url).status_code == 403
    assert not FiscalCalculation.objects.exists()


def test_xml_and_thermal_danfe_show_the_split(box):
    doc = with_items(box, [(8000, None, 1, 1), (2500, None, 1, 2), (3000, None, 1, 1)])
    use(BoxSplit.REFERENCE)
    body = nfe.build_payload(doc)
    check_totals(body, 14000)
    det = "".join(f'<det nItem="{i["numero_item"]}"><prod><xProd>{i["descricao"]}</xProd>'
                  f'<qCom>{i["quantidade_comercial"]:.4f}</qCom><vUnCom>{i["valor_unitario_comercial"]:.10f}</vUnCom>'
                  f'<vProd>{i["valor_bruto"]:.2f}</vProd></prod></det>' for i in body["items"]).encode()
    start, end = XML.index(b'<det nItem="1">'), XML.rindex(b"</det>") + 6
    xml = XML[:start] + det + XML[end:]
    invoice = danfe_layout.parse(xml)
    assert [(q, v) for q, _, v in invoice.items] == [("1", "70,00"), ("2", "43,75"), ("1", "26,25")]
    text = read(danfe_layout.render(xml, access_key=KEY))
    for value in ("70,00", "43,75", "26,25"):
        assert value in text


def test_migration_keeps_the_current_rule_and_past_notes(transactional_db):
    """Banco de antes da mudança, com regras salvas e uma nota: o critério entra como custo e nada mais muda."""
    from django.core.management import call_command
    from django.db import connection
    from django.db.migrations.executor import MigrationExecutor

    try:
        executor = MigrationExecutor(connection)
        executor.migrate([("fiscal", "0002_focusnfe"), ("curation", "0005_preco_na_loja_no_fechamento")])
        old = executor.loader.project_state([("fiscal", "0002_focusnfe")]).apps
        old.get_model("fiscal", "FiscalSettings").objects.update_or_create(
            pk=1, defaults={"cnpj": "12345678000195", "auto_issue": True, "reviewed_with_accountant": True})
        call_command("migrate", verbosity=0)
        cfg = FiscalSettings.objects.get(pk=1)
        assert (cfg.box_split_criterion, cfg.cnpj, cfg.auto_issue, cfg.reviewed_with_accountant) == (
            "cost", "12345678000195", True, True)
        assert not BoxSplitChange.objects.exists()
    finally:
        call_command("migrate", verbosity=0)
