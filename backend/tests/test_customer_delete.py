"""Excluir ou anonimizar o cadastro de um cliente pelo /admin."""

from apps.accounts.models import Address, User
from apps.backoffice.models import PurgeSnapshot
from apps.core.models import AuditLog
from apps.curation.models import CycleKit
from apps.inventory.models import StockLevel
from apps.orders.models import Order
from apps.payments.asaas import get_client
from apps.payments.models import Payment
from apps.pets.models import Dog
from apps.plans.models import Plan
from apps.subscriptions.models import Subscription
from apps.support.services import open_ticket

from .conftest import webhook
from .test_backoffice import checkout, sku
from .test_subscription_flow import contract, pay_first_cycle


def _url(user, what):
    return f"/api/v1/admin/customers/{user.pk}/{what}/"


def test_delete_customer_with_everything(auth, api, tutor, other_tutor, staff):
    gestor = auth(staff["gestor"])
    # Pedido pago, pedido em aberto (reserva estoque), assinatura ativa, atendimento.
    s = sku("bolinha-vila")
    paid = checkout(auth(tutor), tutor, [{"sku_id": s.pk, "quantity": 1}], 3990 + 1490).json()
    webhook(api, "PAYMENT_CONFIRMED", paid["payment"]["external_id"], "CONFIRMED")
    reserved_before = StockLevel.objects.get(sku=s).reserved
    pending = checkout(auth(tutor), tutor, [{"sku_id": s.pk, "quantity": 1}], 3990 + 1490).json()
    assert StockLevel.objects.get(sku=s).reserved == reserved_before + 1
    sub = contract(auth(tutor), tutor, [tutor.dogs.first()]).json()["subscriptions"][0]
    pay_first_cycle(api, sub)
    open_ticket(tutor, kind="delivery", subject="Teste", description="teste")
    kit_ids = list(CycleKit.objects.filter(cycle__subscription_id=sub["id"]).values_list("pk", flat=True))
    asaas_sub = Subscription.objects.get(pk=sub["id"]).asaas_subscription_id

    # Só gestor
    assert auth(staff["atendimento"]).get(_url(tutor, "delete-preview")).status_code == 403
    assert auth(staff["atendimento"]).get(f"/api/v1/admin/customers/{tutor.pk}/").json()["can"]["delete"] is False
    assert gestor.get(f"/api/v1/admin/customers/{tutor.pk}/").json()["can"]["delete"] is True
    # Conta da equipe nunca
    assert gestor.get(_url(staff["operacao"], "delete-preview")).status_code == 404

    prev = gestor.get(_url(tutor, "delete-preview")).json()
    counts = {g["key"]: g["count"] for g in prev["groups"]}
    assert counts["accounts.user"] == 1 and counts["pets.dog"] >= 1 and counts["orders.order"] == 2
    assert counts["subscriptions.subscription"] == 1 and counts["support.ticket"] == 1
    assert prev["blockers"] == [] and prev["can_delete"] is True and prev["notes"]

    assert gestor.post(_url(tutor, "delete"), {"confirm": "sim"}, format="json").status_code in (400, 409)
    assert User.objects.filter(pk=tutor.pk).exists()

    r = gestor.post(_url(tutor, "delete"), {"confirm": "excluir"}, format="json")
    assert r.status_code == 200, r.json()
    assert not User.objects.filter(pk=tutor.pk).exists()
    assert not Order.objects.filter(pk__in=[paid["id"], pending["id"]]).exists()
    assert not Subscription.objects.filter(pk=sub["id"]).exists()
    assert not CycleKit.objects.filter(pk__in=kit_ids).exists()
    assert not Payment.objects.filter(user_id=tutor.pk).exists()
    assert not Dog.objects.filter(tutor_id=tutor.pk).exists()
    assert not Address.objects.filter(user_id=tutor.pk).exists()
    # Reserva do pedido em aberto foi liberada; Asaas parou de cobrar.
    assert StockLevel.objects.get(sku=s).reserved <= reserved_before
    assert ("cancel_subscription", {"id": asaas_sub}) in get_client().calls
    # O resto fica: outro cliente, produto, boxes.
    assert User.objects.filter(pk=other_tutor.pk).exists() and Plan.objects.filter(code="care").exists()
    assert s.__class__.objects.filter(pk=s.pk).exists()
    snap = PurgeSnapshot.objects.get(pk=r.json()["snapshot_id"])
    assert snap.kind == "customer" and "accounts.user" in snap.data
    assert AuditLog.objects.filter(action="customer_deleted").exists()


def test_production_with_paid_charge_only_anonymizes(auth, api, tutor, staff, settings):
    gestor = auth(staff["gestor"])
    s = sku("bolinha-vila")
    order = checkout(auth(tutor), tutor, [{"sku_id": s.pk, "quantity": 1}], 3990 + 1490).json()
    webhook(api, "PAYMENT_CONFIRMED", order["payment"]["external_id"], "CONFIRMED")
    settings.ASAAS_ENV = "production"

    prev = gestor.get(_url(tutor, "delete-preview")).json()
    assert prev["blockers"] and prev["can_delete"] is False and prev["suggest_anonymize"] is True
    assert gestor.post(_url(tutor, "delete"), {"confirm": "EXCLUIR"}, format="json").status_code in (400, 409)
    assert User.objects.filter(pk=tutor.pk).exists()

    r = gestor.post(_url(tutor, "anonymize"), {"confirm": "EXCLUIR"}, format="json")
    assert r.status_code == 200, r.json()
    tutor.refresh_from_db()
    assert tutor.full_name == "Cliente removido" and tutor.cpf == "" and tutor.phone == ""
    assert not tutor.is_active and not tutor.has_usable_password() and "removido" in tutor.email
    assert not tutor.addresses.exists() and all(d.name == "Pet" for d in tutor.dogs.all())
    assert Order.objects.filter(pk=order["id"]).exists()  # registro fiscal fica
    assert gestor.post(_url(tutor, "anonymize"), {"confirm": "EXCLUIR"}, format="json").status_code in (400, 409)


def test_anonymize_requires_no_open_subscription(auth, api, tutor, staff):
    sub = contract(auth(tutor), tutor, [tutor.dogs.first()]).json()["subscriptions"][0]
    pay_first_cycle(api, sub)
    prev = auth(staff["gestor"]).get(_url(tutor, "delete-preview")).json()
    assert prev["can_anonymize"] is False
    assert auth(staff["gestor"]).post(_url(tutor, "anonymize"), {"confirm": "EXCLUIR"}, format="json").status_code in (400, 409)
