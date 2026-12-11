"""Sobra de testes: compras feitas com conta da equipe e alertas que ficaram sem origem."""

import pytest
from django.core.management import call_command

from apps.backoffice import finance, test_cleanup
from apps.core.models import OperationalAlert
from apps.core.services import raise_alert
from apps.payments.models import Payment
from apps.subscriptions.models import Cycle, Subscription

from .test_subscription_flow import contract, pay_first_cycle


def _staff_with_test_subscription(auth, api, staff, tutor):
    """Assinatura de teste feita por alguém que depois virou conta da equipe (não aparece em Clientes)."""
    from django.contrib.auth.models import Group

    sub = contract(auth(tutor), tutor, [tutor.dogs.first()]).json()["subscriptions"][0]
    pay_first_cycle(api, sub)
    tutor.groups.add(Group.objects.get(name="gestor"))
    return tutor, Subscription.objects.get(pk=sub["id"])


def test_purge_staff_test_purchases_clears_dashboard_and_alerts(auth, api, staff, tutor, settings):
    gestor, sub = _staff_with_test_subscription(auth, api, staff, tutor)
    raise_alert("payment", "Arrependimento em até 7 dias", obj=sub)
    manual = raise_alert("reconciliation", "Cobrança desconhecida pay_0_x")
    before = finance.dashboard()
    assert before["kpis"]["revenue_month_cents"] > 0
    assert before["kpis"]["new_subscriptions_month"] == 1

    # Em produção só cobrança simulada pode sair; esta é simulada (_fake_).
    settings.ASAAS_ENV = "production"
    assert "_fake_" in Payment.objects.get(subscription=sub).external_id

    call_command("limpar_teste", "--conta", gestor.email, "--alertas", str(manual.pk))  # prévia
    assert Subscription.objects.filter(pk=sub.pk).exists()

    call_command("limpar_teste", "--conta", gestor.email, "--alertas", str(manual.pk), "--confirmar")
    assert not Subscription.objects.filter(user=gestor).exists()
    assert not Payment.objects.filter(user=gestor).exists()
    assert not Cycle.objects.filter(subscription_id=sub.pk).exists()
    gestor.refresh_from_db()
    assert gestor.dogs.exists() and gestor.addresses.exists()
    assert OperationalAlert.objects.exclude(status="resolved").count() == 0

    after = finance.dashboard()
    assert after["kpis"]["revenue_month_cents"] == 0
    assert after["kpis"]["new_subscriptions_month"] == 0
    assert after["queues"]["cycles_awaiting_curation"] == 0


def test_real_paid_payment_blocks_in_production(auth, api, staff, tutor, settings):
    gestor, sub = _staff_with_test_subscription(auth, api, staff, tutor)
    Payment.objects.filter(subscription=sub).update(external_id="pay_real123")
    settings.ASAAS_ENV = "production"
    info = test_cleanup.account_purchases_preview(gestor)
    assert info["blockers"]
    from apps.core.exceptions import DomainError

    with pytest.raises(DomainError):
        test_cleanup.purge_account_purchases(gestor, None, "EXCLUIR")
    assert Subscription.objects.filter(pk=sub.pk).exists()


def test_deleting_customer_resolves_its_alerts(auth, staff, tutor):
    sub_alert = raise_alert("payment", "Cobrança vencida", obj=tutor)
    r = auth(staff["gestor"]).post(f"/api/v1/admin/customers/{tutor.pk}/delete/", {"confirm": "excluir"}, format="json")
    assert r.status_code == 200, r.json()
    sub_alert.refresh_from_db()
    assert sub_alert.status == "resolved"
