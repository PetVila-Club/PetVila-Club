"""Painel de gestão: cobranças, estornos, eventos do Asaas e ações de assinatura (antes só no /painel/)."""

from datetime import timedelta

from apps.payments.asaas import get_client
from apps.payments.models import Payment, PaymentEvent
from apps.subscriptions.models import Subscription

from .test_subscription_flow import contract, pay_first_cycle


def _active(auth, api, tutor, *, commitment=12):
    payload = contract(auth(tutor), tutor, [tutor.dogs.first()], plan="care", commitment=commitment).json()["subscriptions"][0]
    pay_first_cycle(api, payload)
    sub = Subscription.objects.get(pk=payload["id"])
    Subscription.objects.filter(pk=sub.pk).update(created_at=sub.created_at - timedelta(days=10))
    sub.refresh_from_db()
    return sub


def test_payments_list_and_refund_from_admin(auth, api, tutor, staff):
    sub = _active(auth, api, tutor)
    payment = Payment.objects.filter(subscription=sub).first()
    assert payment.is_paid

    assert auth(staff["operacao"]).get("/api/v1/admin/payments/").status_code == 403
    rows = auth(staff["atendimento"]).get("/api/v1/admin/payments/?status=paid").json()
    assert [r["id"] for r in rows] == [payment.pk]
    assert auth(staff["gestor"]).get(f"/api/v1/admin/payments/?q={sub.number}").json()[0]["id"] == payment.pk

    # atendimento vê, mas não estorna
    detail = auth(staff["atendimento"]).get(f"/api/v1/admin/payments/{payment.pk}/").json()
    assert detail["can_refund"] is False
    assert auth(staff["atendimento"]).post(f"/api/v1/admin/payments/{payment.pk}/refund/",
                                           {"value_cents": 100, "reason": "x", "key": "k1"}, format="json").status_code == 403

    client = auth(staff["gestor"])
    detail = client.get(f"/api/v1/admin/payments/{payment.pk}/").json()
    assert detail["can_refund"] is True and detail["refundable_cents"] == payment.value_cents
    body = {"value_cents": 1000, "reason": "Item avariado", "key": "tela-1"}
    assert client.post(f"/api/v1/admin/payments/{payment.pk}/refund/", body, format="json").status_code == 200
    # repetir o envio da mesma tela não duplica
    assert client.post(f"/api/v1/admin/payments/{payment.pk}/refund/", body, format="json").status_code == 200
    payment.refresh_from_db()
    assert payment.refunded_cents == 1000
    assert sum(1 for c in get_client().calls if c[0] == "refund_payment") == 1
    too_much = {"value_cents": payment.value_cents, "reason": "Total", "key": "tela-2"}
    assert client.post(f"/api/v1/admin/payments/{payment.pk}/refund/", too_much, format="json").status_code == 400
    detail = client.get(f"/api/v1/admin/payments/{payment.pk}/").json()
    assert detail["refundable_cents"] == payment.value_cents - 1000
    assert detail["refunds"][0]["status"] == "done"


def test_payment_events_list_and_reprocess(auth, api, tutor, staff):
    _active(auth, api, tutor)
    event = PaymentEvent.objects.first()
    PaymentEvent.objects.filter(pk=event.pk).update(error="falhou")
    assert auth(staff["atendimento"]).get("/api/v1/admin/payment-events/").status_code == 403
    data = auth(staff["financeiro"]).get("/api/v1/admin/payment-events/?errors=1").json()
    assert data["errors"] == 1 and data["events"][0]["id"] == event.pk
    resp = auth(staff["financeiro"]).post(f"/api/v1/admin/payment-events/{event.pk}/reprocess/")
    assert resp.status_code == 200, resp.json()
    assert resp.json()["error"] == "" and resp.json()["result"].startswith("reprocessed:")


def test_subscription_detail_and_actions(auth, api, tutor, staff):
    sub = _active(auth, api, tutor, commitment=12)
    url = f"/api/v1/admin/subscriptions/{sub.pk}/"
    detail = auth(staff["curador"]).get(url).json()
    assert detail["allowed_actions"] == [] and detail["payments"] is None
    assert detail["cycles"][0]["number"] == 1
    assert auth(staff["curador"]).post(f"{url}pause/", {"reason": "x"}, format="json").status_code == 403

    att = auth(staff["atendimento"])
    detail = att.get(url).json()
    assert "release" not in detail["allowed_actions"] and {"cancel", "pause"} <= set(detail["allowed_actions"])
    assert att.post(f"{url}pause/", {}, format="json").status_code == 400  # sem motivo
    assert att.post(f"{url}pause/", {"reason": "Viagem do tutor"}, format="json").status_code == 200
    sub.refresh_from_db()
    assert sub.status == "paused"
    assert att.get(url).json()["allowed_actions"] == ["cancel", "resume"]
    assert att.post(f"{url}resume/", {}, format="json").status_code == 200
    sub.refresh_from_db()
    assert sub.status == "active"

    # dentro da fidelidade: cancelar agenda para o fim; liberar é só do gestor
    resp = att.post(f"{url}cancel/", {"reason": "Pediu cancelamento"}, format="json")
    assert resp.status_code == 200, resp.json()
    assert att.post(f"{url}release/", {"reason": "x"}, format="json").status_code == 403
    gestor = auth(staff["gestor"])
    assert "release" in gestor.get(url).json()["allowed_actions"]
    assert gestor.post(f"{url}release/", {"reason": "Mudança para o exterior"}, format="json").status_code == 200
    sub.refresh_from_db()
    assert sub.status == "canceled"
    detail = gestor.get(url).json()
    assert detail["allowed_actions"] == []
    assert {e["kind"] for e in detail["events"]} >= {"paused", "resumed", "canceled"}
