"""NF-e de box e ração recorrente: o meio de pagamento vem da cobrança confirmada do ciclo, não da assinatura."""

import pytest

from apps.catalog.models import SKU
from apps.core.exceptions import DomainError
from apps.core.models import AuditLog
from apps.core.services import PermissionDeniedError
from apps.curation import services as curation
from apps.fiscal import cycle_payment
from apps.fiscal import services as nfe
from apps.fiscal.models import FiscalDocument
from apps.logistics import services as logistics
from apps.logistics.models import Shipment
from apps.orders.pricing import recurring_unit_price
from apps.payments.models import Payment, PaymentEvent
from apps.subscriptions import services as subscriptions
from apps.subscriptions.models import Cycle, Subscription

from .test_nfe import focus  # noqa: F401 (fixture)
from .test_subscription_flow import contract


def pay_cycle(api, sub_payload, **data):
    payment = sub_payload["pending_payment"]
    body = {"event": "PAYMENT_CONFIRMED", "id": f"evt-{payment['external_id']}",
            "payment": {"id": payment["external_id"], "status": "CONFIRMED", **data}}
    assert api.post("/api/v1/payments/asaas/webhook/", body, format="json",
                    HTTP_ASAAS_ACCESS_TOKEN="test-webhook-token").status_code == 200


def kit_document(auth, api, tutor, staff, **data):
    sub = contract(auth(tutor), tutor, [tutor.dogs.get(name="Thor")]).json()["subscriptions"][0]
    return box_document(api, sub, staff, **data)


def box_document(api, sub, staff, **data):
    """Paga o 1º ciclo e leva o box até a conferência: devolve o documento fiscal pronto para emitir."""
    pay_cycle(api, sub, **data)
    kit = curation.generate_kit(Cycle.objects.get(subscription_id=sub["id"]))
    curation.approve_kit(kit, actor=staff["curador"], note="ok")
    curation.close_kit(kit, actor=staff["operacao"])
    shipment = Shipment.objects.get(cycle=kit.cycle, resend_of=None)
    logistics.start_picking(shipment, actor=staff["operacao"])
    logistics.check_shipment(shipment, logistics.expected_counts(shipment), actor=staff["operacao"])
    return FiscalDocument.objects.get(shipment=shipment)


def form_of(doc):
    return nfe.build_payload(doc)["formas_pagamento"][0]


@pytest.mark.parametrize("method,form", [("PIX", "17"), ("CREDIT_CARD", "03"), ("DEBIT_CARD", "04"), ("BOLETO", "15")])
def test_kit_uses_method_of_the_confirmation(auth, api, tutor, staff, focus, method, form):  # noqa: F811
    doc = kit_document(auth, api, tutor, staff, billingType=method, value=1)
    payment = doc.shipment.cycle.payments.get()
    assert payment.paid_billing_type == method and payment.paid_value_cents == 100
    # a assinatura muda depois: a nota do ciclo pago não muda
    Subscription.objects.update(billing_type="PIX" if form != "17" else "CREDIT_CARD")
    sent = form_of(FiscalDocument.objects.get(pk=doc.pk))
    assert sent["forma_pagamento"] == form and nfe.problems(doc) == []
    assert ("tipo_integracao" in sent) == (form in ("03", "04"))


@pytest.mark.parametrize("method,form", [("PIX", "17"), ("CREDIT_CARD", "03")])
def test_recurring_food_uses_method_of_the_confirmation(auth, api, tutor, staff, focus, method, form):  # noqa: F811
    client = auth(tutor)
    sku = SKU.objects.get(product__slug="racao-adulto-frango")
    sub = subscriptions.contract_food(
        tutor, sku_id=sku.pk, quantity=1, frequency_days=30, dog_id=None, address_id=tutor.addresses.first().pk,
        billing_type="CREDIT_CARD", expected_price_cents=recurring_unit_price(sku, False), accept_terms=True,
        checkout_key="k-food-nfe")
    pay_cycle(api, client.get(f"/api/v1/me/subscriptions/{sub.pk}/").json(), billingType=method)
    doc = FiscalDocument.objects.get(shipment__cycle__subscription_id=sub.pk)
    assert doc.shipment.kind == "food" and form_of(doc)["forma_pagamento"] == form


def test_old_payment_reads_stored_event_then_the_charge(auth, api, tutor, staff, focus):  # noqa: F811
    doc = kit_document(auth, api, tutor, staff, billingType="PIX")
    Payment.objects.update(paid_billing_type="", paid_value_cents=None)
    assert form_of(doc)["forma_pagamento"] == "17"  # criada como cartão, paga por Pix: vale o aviso guardado
    PaymentEvent.objects.all().delete()
    assert cycle_payment.resolve(doc.shipment.cycle).source == "charge"
    assert form_of(doc)["forma_pagamento"] == "03"


def test_uncertain_payment_waits_for_review(auth, api, tutor, staff, focus):  # noqa: F811
    doc = kit_document(auth, api, tutor, staff, billingType="UNDEFINED")
    with pytest.raises(DomainError, match="não identificado"):
        nfe.issue(doc, actor=staff["gestor"])
    assert focus.calls == []
    row = auth(staff["financeiro"]).get(f"/api/v1/admin/fiscal/{doc.pk}/").json()
    assert row["payment"]["can_override"] and row["problems"]
    with pytest.raises(PermissionDeniedError):
        nfe.set_payment_form(doc, actor=staff["operacao"], form="17", note="visto no painel do Asaas")
    url = f"/api/v1/admin/fiscal/{doc.pk}/payment_form/"
    fin = auth(staff["financeiro"])
    assert fin.post(url, {"form": "99", "note": "visto no painel do Asaas"}, format="json").status_code == 400
    assert fin.post(url, {"form": "17", "note": "x"}, format="json").status_code == 400
    done = fin.post(url, {"form": "17", "note": "visto no painel do Asaas"}, format="json").json()
    assert done["problems"] == [] and done["payment"]["source"] == "manual"
    assert AuditLog.objects.get(action="nfe_payment_form_set").actor == staff["financeiro"]
    nfe.issue(FiscalDocument.objects.get(pk=doc.pk), actor=staff["gestor"])
    assert focus.calls[0][2]["formas_pagamento"][0]["forma_pagamento"] == "17"


@pytest.mark.parametrize("status,override", [("RECEIVED_IN_CASH", True), ("REFUNDED", False), ("PENDING", True),
                                             ("CHARGEBACK_REQUESTED", False)])
def test_unsafe_status_never_guesses(auth, api, tutor, staff, focus, status, override):  # noqa: F811
    doc = kit_document(auth, api, tutor, staff, billingType="PIX")
    Payment.objects.update(status=status)
    found = cycle_payment.resolve(doc.shipment.cycle)
    assert found.form == "" and found.problem and found.can_override is override
    if not override:  # estorno e contestação não têm atalho, nem com meio já registrado
        assert cycle_payment.resolve(doc.shipment.cycle, "17").problem
        with pytest.raises(DomainError):
            nfe.set_payment_form(doc, actor=staff["gestor"], form="17", note="visto no painel do Asaas")


def test_two_confirmed_charges_need_review(auth, api, tutor, staff, focus):  # noqa: F811
    doc = kit_document(auth, api, tutor, staff, billingType="PIX")
    payment = doc.shipment.cycle.payments.get()
    payment.pk, payment.external_id = None, "pay_duplicada"
    payment.save()
    assert "mais de uma" in cycle_payment.resolve(doc.shipment.cycle).problem


def test_identified_payment_cannot_be_overridden(auth, api, tutor, staff, focus):  # noqa: F811
    doc = kit_document(auth, api, tutor, staff, billingType="PIX")
    with pytest.raises(DomainError, match="já identifica"):
        nfe.set_payment_form(doc, actor=staff["gestor"], form="03", note="quero trocar para cartão")
