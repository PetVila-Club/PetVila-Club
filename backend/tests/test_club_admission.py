"""Vagas do Club (PDR pré-lançamento, 19/12/2026): estado, reserva, confirmação no 1º pagamento e concorrência."""

import threading
import uuid
from datetime import timedelta

import pytest
from django.db import connection
from django.utils import timezone

from apps.core.models import AuditLog, OperationalAlert
from apps.pets.models import Dog
from apps.plans.models import Plan
from apps.subscriptions import admission
from apps.subscriptions.models import AdmissionSlot, ClubAdmission, Subscription

from .conftest import webhook


def contract(client, user, dogs, *, key=None, billing="PIX", plan="care"):
    offer = Plan.objects.get(code=plan).current_offer()
    return client.post(
        "/api/v1/checkout/subscription/",
        {"plan": plan, "dog_ids": [d.pk for d in dogs], "address_id": user.addresses.first().pk,
         "billing_type": billing, "commitment_months": 3, "offer_id": offer.pk, "accept_terms": True},
        format="json", HTTP_IDEMPOTENCY_KEY=key or uuid.uuid4().hex,
    )


def pay(api, sub_payload, n=1):
    payment = sub_payload["pending_payment"]
    return webhook(api, "PAYMENT_CONFIRMED", payment["external_id"], "CONFIRMED",
                   event_id=f"evt{n}-{payment['external_id']}",
                   subscription=Subscription.objects.get(pk=sub_payload["id"]).asaas_subscription_id)


def set_mode(mode, limit=None, actor=None, plan="care"):
    return admission.update_config(actor, reason="teste", mode=mode,
                                   limits={plan: limit} if limit is not None else None)


def state(plan="care"):
    return admission.effective_state(admission.get_config(), Plan.objects.get(code=plan))


@pytest.fixture
def second(other_tutor):
    Dog.objects.create(tutor=other_tutor, name="Bolinha", size="pequeno")
    return other_tutor


def test_default_mode_keeps_free_sales_and_records_slots(auth, api, tutor):
    assert admission.get_config().mode == ClubAdmission.Mode.OFF
    assert admission.public_state()["state"] == "open"
    response = contract(auth(tutor), tutor, list(tutor.dogs.all()))
    assert response.status_code == 201, response.json()
    subs = response.json()["subscriptions"]
    assert AdmissionSlot.objects.filter(status="reserved").count() == len(subs)
    for sub in subs:
        pay(api, sub)
    assert AdmissionSlot.objects.filter(status="confirmed").count() == len(subs)
    assert Subscription.objects.filter(user=tutor, status="active").count() == len(subs)


def test_prelaunch_blocks_new_subscription_without_charging(auth, api, tutor):
    set_mode("pre_launch", limit=50)
    response = contract(auth(tutor), tutor, [tutor.dogs.first()])
    assert response.status_code == 409
    assert response.json()["code"] == "club_prelaunch"
    assert not Subscription.objects.filter(user=tutor, kind="kit").exists()
    public = api.get("/api/v1/club/status/").json()
    assert public["state"] == "pre_launch" and public["accepting"] is False
    assert "limit" not in public and "counts" not in public  # sem números na loja


def test_counts_per_dog_and_sells_out(auth, api, tutor, second):
    set_mode("open", limit=2)
    dogs = list(tutor.dogs.order_by("name"))[:2]
    response = contract(auth(tutor), tutor, dogs)
    assert response.status_code == 201, response.json()
    eff = state()
    assert eff["counts"]["reserved"] == 2 and eff["state"] == "waitlist" and eff["reason"] == "reserved"

    # Outro cliente tenta enquanto as 2 vagas estão em pagamento: nada é criado.
    blocked = contract(auth(second), second, list(second.dogs.all()))
    assert blocked.status_code == 409 and blocked.json()["code"] == "club_full"
    assert not Subscription.objects.filter(user=second).exists()

    subs = response.json()["subscriptions"]
    for sub in subs:
        pay(api, sub)
        pay(api, sub, n=2)  # webhook repetido não conta de novo
    eff = state()
    assert eff["counts"]["confirmed"] == 2 and eff["reason"] == "sold_out"
    assert admission.plan_config(Plan.objects.get(code="care")).sold_out_at is not None
    assert AuditLog.objects.filter(action="club_admission_sold_out").count() == 1
    public = api.get("/api/v1/club/status/").json()
    assert public["plans"]["care"]["state"] == "waitlist" and "Care" in public["plans"]["care"]["message"]

    # Aumentar o limite do box reabre só ele.
    admission.update_config(None, reason="lote 2", limits={"care": 5})
    assert state()["accepting"] is True


def test_two_dogs_do_not_fit_in_one_slot(auth, tutor):
    set_mode("open", limit=1)
    response = contract(auth(tutor), tutor, list(tutor.dogs.order_by("name"))[:2])
    assert response.status_code == 409
    assert not Subscription.objects.filter(user=tutor, kind="kit").exists()


def test_retry_same_checkout_keeps_the_same_reservation(auth, tutor):
    set_mode("open", limit=1)
    key = uuid.uuid4().hex
    dog = tutor.dogs.first()
    first = contract(auth(tutor), tutor, [dog], key=key)
    again = contract(auth(tutor), tutor, [dog], key=key)
    assert first.status_code == 201 and again.status_code == 201
    assert AdmissionSlot.objects.count() == 1


def test_pause_honors_reservation_already_taken(auth, api, tutor):
    set_mode("open", limit=5)
    sub = contract(auth(tutor), tutor, [tutor.dogs.first()]).json()["subscriptions"][0]
    set_mode("paused")
    assert admission.public_state()["state"] == "waitlist"
    pay(api, sub)
    assert Subscription.objects.get(pk=sub["id"]).status == "active"
    assert AdmissionSlot.objects.get(subscription_id=sub["id"]).status == "confirmed"


def test_expired_reservation_and_late_payment_without_slot(auth, api, tutor, second, staff):
    set_mode("open", limit=1)
    late = contract(auth(tutor), tutor, [tutor.dogs.first()]).json()["subscriptions"][0]
    AdmissionSlot.objects.update(expires_at=timezone.now() - timedelta(minutes=1))
    result = admission.release_expired()
    assert result["released"] == 1
    assert AdmissionSlot.objects.get(subscription_id=late["id"]).status == "released"

    # A vaga liberada vai para outro cliente, que paga.
    other = contract(auth(second), second, list(second.dogs.all()))
    assert other.status_code == 201, other.json()
    pay(api, other.json()["subscriptions"][0])

    # O primeiro paga tarde: não ativa acima do limite e abre alerta.
    pay(api, late)
    pay(api, late, n=2)
    sub = Subscription.objects.get(pk=late["id"])
    assert sub.status == "pending" and sub.started_at is None
    slot = AdmissionSlot.objects.get(subscription=sub)
    assert slot.status == "exception"
    assert OperationalAlert.objects.filter(dedupe_key=f"admission-exception:{sub.pk}").count() == 1
    assert state()["counts"]["confirmed"] == 1

    # O gestor libera uma vaga extra: o box é ativado pelo fluxo normal.
    client = auth(staff["gestor"])
    denied = auth(staff["atendimento"]).post(f"/api/v1/admin/club-admission/slots/{slot.pk}/grant/", {"reason": "x"})
    assert denied.status_code == 403
    response = client.post(f"/api/v1/admin/club-admission/slots/{slot.pk}/grant/", {"reason": "cliente fiel"},
                           format="json")
    assert response.status_code == 200, response.json()
    sub.refresh_from_db()
    assert sub.status == "active" and sub.cycles.filter(paid_at__isnull=False).count() == 1
    assert AdmissionSlot.objects.get(subscription=sub).extra is True


def test_expired_reservation_still_paid_is_confirmed_not_released(auth, api, tutor, monkeypatch):
    set_mode("open", limit=3)
    sub = contract(auth(tutor), tutor, [tutor.dogs.first()]).json()["subscriptions"][0]
    AdmissionSlot.objects.update(expires_at=timezone.now() - timedelta(minutes=1))

    from apps.payments import services as payments

    def paid_at_provider(payment, **kwargs):
        return pay(api, sub) and "paid"

    monkeypatch.setattr(payments, "sync_payment", paid_at_provider)
    assert admission.release_expired()["released"] == 0
    assert AdmissionSlot.objects.get(subscription_id=sub["id"]).status == "confirmed"


def test_admin_config_requires_gestor_and_reason(auth, staff):
    response = auth(staff["atendimento"]).patch("/api/v1/admin/club-admission/", {"mode": "open", "reason": "x"},
                                                format="json")
    assert response.status_code == 403
    gestor = auth(staff["gestor"])
    assert gestor.patch("/api/v1/admin/club-admission/", {"mode": "open"}, format="json").status_code == 400
    response = gestor.patch("/api/v1/admin/club-admission/", {"mode": "open", "limits": {"care": 50}, "reason": "abertura"},
                            format="json")
    assert response.status_code == 200
    body = response.json()
    assert body["mode"] == "open" and body["accepting"] is True
    assert {p["code"]: p["limit"] for p in body["plans"]}["care"] == 50
    history = gestor.get("/api/v1/admin/club-admission/history/").json()["results"]
    assert history[0]["changes"]["mode"] == ["off", "open"] and history[0]["reason"] == "abertura"


def test_lower_limit_does_not_touch_existing_subscriptions(auth, api, tutor):
    set_mode("open", limit=5)
    for sub in contract(auth(tutor), tutor, list(tutor.dogs.order_by("name"))[:2]).json()["subscriptions"]:
        pay(api, sub)
    admission.update_config(None, reason="corte", limits={"care": 1})
    assert Subscription.objects.filter(user=tutor, status="active").count() == 2
    eff = state()
    assert eff["accepting"] is False and eff["counts"]["available"] == 0


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_last_slot_race_only_one_wins(seeded):
    """Duas contratações reais em paralelo (conexões separadas no Postgres) para a última vaga."""
    from rest_framework.test import APIClient

    from apps.accounts.models import Address, User

    set_mode("open", limit=1)
    users = []
    for i in range(2):
        user = User.objects.create_user(f"corrida{i}@petvila.local", "senha-forte-123", full_name=f"Corrida {i}",
                                        cpf=["52998224725", "11144477735"][i])
        Address.objects.create(user=user, recipient="X", cep="01001000", street="Praça da Sé", number="1",
                               district="Sé", city="São Paulo", state="SP", is_default=True)
        Dog.objects.create(tutor=user, name=f"Cão {i}", size="medio")
        users.append(user)

    barrier = threading.Barrier(2)
    results = []

    def run(user):
        client = APIClient()
        client.force_authenticate(user)
        try:
            barrier.wait()
            results.append(contract(client, user, list(user.dogs.all())).status_code)
        finally:
            connection.close()

    threads = [threading.Thread(target=run, args=(u,)) for u in users]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(results) == [201, 409]
    assert Subscription.objects.filter(kind="kit", user__in=users).count() == 1
    assert AdmissionSlot.objects.filter(status="reserved").count() == 1


def test_each_box_sells_out_on_its_own(auth, api, tutor, second):
    """Pedido do Felipe (19/12/2026): cada box tem o seu limite; esgotou o Care, só o Care vai para a lista."""
    admission.update_config(None, reason="teste", mode="open", limits={"care": 1, "happy": 10})
    first = contract(auth(tutor), tutor, [tutor.dogs.first()])
    assert first.status_code == 201, first.json()
    pay(api, first.json()["subscriptions"][0])
    assert state("care")["reason"] == "sold_out" and state("happy")["accepting"] is True

    public = api.get("/api/v1/club/status/").json()
    assert public["state"] == "open" and public["accepting"] is True  # o Club segue aberto
    assert public["plans"]["care"]["accepting"] is False and public["plans"]["happy"]["accepting"] is True
    assert "limit" not in str(public) and "confirmed" not in str(public)

    blocked = contract(auth(second), second, list(second.dogs.all()))
    assert blocked.status_code == 409 and blocked.json()["code"] == "club_full"
    assert blocked.json()["plan"] == "care"
    ok = contract(auth(second), second, list(second.dogs.all()), plan="happy")
    assert ok.status_code == 201, ok.json()

    # Lista de espera do box esgotado: entra; do box aberto: só cadastro.
    from apps.marketing.models import WaitlistEntry
    base = {"name": "Ana", "email": "ana@example.com", "accept_privacy": True, "waitlist": True,
            "heard_from": "instagram"}
    assert api.post("/api/v1/crm/signup/", {**base, "plan": "care"}, format="json").json()["waitlist"] is True
    assert api.post("/api/v1/crm/signup/", {**base, "email": "bia@example.com", "plan": "happy"},
                    format="json").json()["waitlist"] is False
    assert WaitlistEntry.objects.count() == 1
