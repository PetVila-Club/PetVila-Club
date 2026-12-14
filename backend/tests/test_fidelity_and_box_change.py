"""Fidelidade (Felipe, 01/12/2026), renovação, troca de box trimestral e créditos PetVila."""

from datetime import date, timedelta

import pytest

from apps.core.exceptions import DomainError
from apps.orders.models import Order, StoreCreditEntry
from apps.payments.asaas import get_client
from apps.subscriptions import box_change
from apps.subscriptions import services as subs
from apps.subscriptions.models import BoxChange, Cycle, Subscription

from .conftest import webhook
from .test_store_checkout import checkout, quote, sku
from .test_subscription_flow import contract, pay_first_cycle


def _active(auth, api, tutor, *, plan="care", commitment=12, dog="Thor"):
    payload = contract(auth(tutor), tutor, [tutor.dogs.get(name=dog)], plan=plan, commitment=commitment).json()["subscriptions"][0]
    pay_first_cycle(api, payload)
    sub = Subscription.objects.get(pk=payload["id"])
    # Contratada há mais de 7 dias: fora do prazo de arrependimento.
    Subscription.objects.filter(pk=sub.pk).update(created_at=sub.created_at - timedelta(days=10))
    sub.refresh_from_db()
    return sub


def test_commitment_end_is_set_on_first_payment(auth, api, tutor):
    sub = _active(auth, api, tutor, commitment=12)
    first = sub.cycles.get(number=1).billing_date
    assert sub.commitment_ends_on == subs.add_months(first, 12) - timedelta(days=1)
    monthly = _active(auth, api, tutor, commitment=1, dog="Paçoca")
    assert monthly.commitment_ends_on is None


def test_cancel_during_commitment_is_scheduled_for_the_end(auth, api, tutor):
    sub = _active(auth, api, tutor, commitment=6)
    response = auth(tutor).post(f"/api/v1/me/subscriptions/{sub.pk}/cancel/", {"reason": "mudei de ideia"}, format="json")
    assert response.status_code == 200
    sub.refresh_from_db()
    assert sub.status == "active"  # segue ativa e cobrando até o fim
    assert sub.cancel_effective_date == sub.commitment_ends_on + timedelta(days=1)
    assert ("update_subscription", {"id": sub.asaas_subscription_id, "endDate": sub.commitment_ends_on.isoformat()}) \
        in get_client().calls
    assert "fidelidade" in response.json()["message"]
    # Não renova depois do fim.
    assert subs.renew_commitments(today=sub.commitment_ends_on + timedelta(days=2)) == 0


def test_monthly_and_regret_window_cancel_immediately(auth, api, tutor):
    monthly = _active(auth, api, tutor, commitment=1)
    subs.cancel_subscription(monthly, actor=tutor)
    monthly.refresh_from_db()
    assert monthly.status == "canceled"

    payload = contract(auth(tutor), tutor, [tutor.dogs.get(name="Paçoca")], commitment=12).json()["subscriptions"][0]
    pay_first_cycle(api, payload)
    fresh = Subscription.objects.get(pk=payload["id"])
    subs.cancel_subscription(fresh, actor=tutor)  # dentro de 7 dias: arrependimento
    fresh.refresh_from_db()
    assert fresh.status == "canceled"


def test_only_manager_releases_commitment_and_customer_cannot_pause(auth, api, tutor, staff):
    sub = _active(auth, api, tutor, commitment=12)
    with pytest.raises(DomainError) as exc:
        subs.pause_subscription(sub, actor=tutor)
    assert exc.value.code == "pause_in_commitment"
    with pytest.raises(DomainError):
        subs.cancel_subscription(sub, actor=staff["atendimento"], reason="pedido", override=True)
    subs.cancel_subscription(sub, actor=staff["gestor"], reason="Mudança para o exterior, aprovado", override=True)
    sub.refresh_from_db()
    assert sub.status == "canceled"


def test_commitment_renews_in_same_modality(auth, api, tutor):
    sub = _active(auth, api, tutor, commitment=3)
    end = sub.commitment_ends_on
    assert subs.renew_commitments(today=end + timedelta(days=1)) == 1
    sub.refresh_from_db()
    assert sub.commitment_ends_on == subs.commitment_end(end + timedelta(days=1), 3)


def test_box_change_waits_for_next_quarter_and_keeps_commitment(auth, api, tutor):
    sub = _active(auth, api, tutor, plan="care", commitment=12)
    end = sub.commitment_ends_on
    client = auth(tutor)
    options = client.get(f"/api/v1/me/subscriptions/{sub.pk}/box-options/").json()["options"]
    assert {o["plan"]: o["price_cents"] for o in options} == {"happy": 13990, "essential": 16990}

    response = client.post(f"/api/v1/me/subscriptions/{sub.pk}/box-change/", {"plan": "happy"}, format="json")
    assert response.status_code == 200, response.json()
    change = BoxChange.objects.get(subscription=sub)
    assert change.effective_cycle_number == 4
    assert change.effective_on == subs.add_months(sub.cycles.get(number=1).billing_date, 3)
    assert change.to_price_cents == 13990

    # Novo pedido substitui o anterior; nunca há duas trocas abertas.
    client.post(f"/api/v1/me/subscriptions/{sub.pk}/box-change/", {"plan": "essential"}, format="json")
    assert BoxChange.objects.filter(subscription=sub, status="scheduled").count() == 1
    change = BoxChange.objects.get(subscription=sub, status="scheduled")

    # Antes do corte, nada muda.
    assert box_change.apply_change(change, today=change.effective_on - timedelta(days=10)) == "not_due"
    # No corte: Asaas atualizado, box e valor trocados, fidelidade intacta. Aplicar de novo não faz nada.
    cutoff = subs.cutoff_for(change.effective_on)
    assert box_change.apply_change(change, today=cutoff) == "applied"
    assert box_change.apply_change(change, today=cutoff) == "noop"
    sub.refresh_from_db()
    assert sub.plan.code == "essential" and sub.price_cents == 16990
    assert sub.commitment_ends_on == end
    assert any(c[0] == "update_subscription" and c[1].get("value") == 169.90 for c in get_client().calls)
    # Ciclo anterior continua no box antigo.
    assert sub.cycles.get(number=1).plan.code == "care"


def _paid_cycle_four(sub):
    """Simula o provedor ter cobrado o ciclo 4 no valor antigo antes da troca ser aplicada."""
    first = sub.cycles.get(number=1)
    for n in (2, 3, 4):
        Cycle.objects.create(subscription=sub, plan=sub.plan, number=n, billing_date=subs.add_months(first.billing_date, n - 1),
                             price_cents=sub.price_cents, paid_at=first.paid_at, status="paid",
                             external_payment_id=f"pay-c{n}-{sub.pk}")


def test_upgrade_after_payment_generates_one_complementary_charge(auth, api, tutor):
    sub = _active(auth, api, tutor, plan="happy", commitment=12)
    change = box_change.request_change(sub, "care", actor=tutor)
    _paid_cycle_four(sub)
    box_change.apply_change(change, today=change.effective_on)
    change.refresh_from_db()
    assert change.adjustment == "charge" and change.adjustment_cents == 19990 - 13990
    charges = [c for c in get_client().calls if c[0] == "create_payment" and c[1].get("external_reference") == f"boxchange:{change.pk}"]
    assert len(charges) == 1
    webhook(api, "PAYMENT_CONFIRMED", change.adjustment_payment.external_id, "CONFIRMED", event_id=f"evt-adj-{change.pk}")
    change.refresh_from_db()
    assert change.adjustment_paid_at is not None
    # A cobrança complementar não vira ciclo novo.
    assert sub.cycles.count() == 4


def test_downgrade_after_payment_becomes_credit_once_and_is_used_in_store(auth, api, tutor):
    sub = _active(auth, api, tutor, plan="care", commitment=12)
    change = box_change.request_change(sub, "happy", actor=tutor)
    _paid_cycle_four(sub)
    box_change.apply_change(change, today=change.effective_on)
    client = auth(tutor)
    detail = client.get(f"/api/v1/me/subscriptions/{sub.pk}/").json()
    assert detail["box_change"]["adjustment"] == "credit_offer"
    response = client.post(f"/api/v1/me/subscriptions/{sub.pk}/box-change/settle/", {"choice": "credit"}, format="json")
    assert response.status_code == 200
    again = client.post(f"/api/v1/me/subscriptions/{sub.pk}/box-change/settle/", {"choice": "credit"}, format="json")
    assert again.status_code == 400
    assert StoreCreditEntry.balance_for(tutor) == 19990 - 13990

    s = sku("bolinha-vila")
    items = [{"sku_id": s.pk, "quantity": 2}]
    q = quote(client, items)
    assert q["credit_available_cents"] == 6000
    assert q["total_cents"] > 6000 + 500
    order = checkout(client, tutor, items, q["total_cents"], use_credit=True).json()
    assert order["credit_cents"] == 6000
    assert StoreCreditEntry.balance_for(tutor) == 0
    order_obj = Order.objects.get(pk=order["id"])
    assert order_obj.payments.first().value_cents == order_obj.total_cents - order_obj.credit_cents
    # Pedido cancelado devolve o crédito.
    from apps.orders.services import cancel_unpaid_order

    cancel_unpaid_order(order_obj.pk, reason="teste")
    cancel_unpaid_order(order_obj.pk, reason="teste")
    assert StoreCreditEntry.balance_for(tutor) == 6000


def test_box_change_blocked_when_cancel_requested(auth, api, tutor):
    sub = _active(auth, api, tutor, plan="care", commitment=6)
    subs.cancel_subscription(sub, actor=tutor)
    sub.refresh_from_db()
    with pytest.raises(DomainError):
        box_change.request_change(sub, "happy", actor=tutor)


def test_order_fully_paid_with_credit_skips_provider(auth, tutor):
    StoreCreditEntry.objects.create(user=tutor, kind="manual", amount_cents=50000, note="teste")
    client = auth(tutor)
    items = [{"sku_id": sku("bolinha-vila").pk, "quantity": 1}]
    q = quote(client, items)
    order = Order.objects.get(pk=checkout(client, tutor, items, q["total_cents"], use_credit=True).json()["id"])
    assert order.status == "paid" and order.credit_cents == order.total_cents
    assert not order.payments.exists()
    assert StoreCreditEntry.balance_for(tutor) == 50000 - order.total_cents


def test_continuous_promo_follows_box_and_next_payments(auth, api, staff, tutor, monkeypatch):
    from apps.backoffice.models import Campaign
    from apps.marketing.models import SubscriptionPromo
    from apps.payments.asaas import AsaasError

    from .test_marketing_qr import make_campaign

    sub = _active(auth, api, tutor, commitment=6)
    end = sub.commitment_ends_on
    assert sub.price_cents == 20990
    campaign = make_campaign(auth, staff, subscription_discount_bp=1000, subscription_discount_months=1)
    Campaign.objects.filter(pk=campaign["id"]).update(status=Campaign.Status.FINISHED)
    promo = SubscriptionPromo.objects.create(subscription=sub, campaign_id=campaign["id"], months=0,
                                            percent_bp=2000, full_price_cents=20990, discounted_price_cents=16792,
                                            paid_cycles=1)
    sub.price_cents, sub.shipping_cents = 16792, 990
    sub.save(update_fields=["price_cents", "shipping_cents"])
    client = auth(tutor)
    url = f"/api/v1/me/subscriptions/{sub.pk}"
    first = sub.cycles.get(number=1)

    def pay(number, price):
        payment_id = f"pay-promo-{number}"
        return webhook(api, "PAYMENT_CONFIRMED", payment_id, "CONFIRMED", event_id=f"evt-promo-{number}",
                       subscription=sub.asaas_subscription_id, value=(price + 990) / 100,
                       due_date=subs.add_months(first.billing_date, number - 1).isoformat())

    for number, plan, full, price in [(4, "essential", 17990, 14392), (7, "care", 20990, 16792)]:
        options = client.get(f"{url}/box-options/").json()["options"]
        assert next(row["price_cents"] for row in options if row["plan"] == plan) == price
        response = client.post(f"{url}/box-change/", {"plan": plan}, format="json")
        assert response.status_code == 200, response.json()
        change = BoxChange.objects.get(subscription=sub, status="scheduled")
        assert (change.effective_cycle_number, change.to_price_cents) == (number, price)
        for n in (number - 2, number - 1):
            assert pay(n, sub.price_cents).status_code == 200
        if number == 4:
            assert webhook(api, "PAYMENT_CREATED", "pay-promo-4", "PENDING", event_id="evt-promo-created",
                           subscription=sub.asaas_subscription_id, value=(sub.price_cents + 990) / 100,
                           due_date=change.effective_on.isoformat()).status_code == 200
            assert sub.cycles.get(number=4).price_cents == 16792
            with monkeypatch.context() as patch:
                def unavailable(*args, **kwargs):
                    raise AsaasError("indisponível")
                patch.setattr(get_client(), "update_subscription", unavailable)
                assert box_change.apply_change(change, today=change.effective_on) == "provider_pending"
            promo.refresh_from_db()
            sub.refresh_from_db()
            assert sub.price_cents == promo.discounted_price_cents == 16792
            assert promo.full_price_cents == 20990
        before = len(get_client().calls)
        assert box_change.apply_change(change, today=change.effective_on) == "applied"
        assert box_change.apply_change(change, today=change.effective_on) == "noop"
        updates = [args for name, args in get_client().calls[before:] if name == "update_subscription"]
        assert len(updates) == 1 and updates[0]["value"] == (price + 990) / 100
        assert pay(number, price).status_code == 200
        assert pay(number, price).status_code == 200
        cycle = sub.cycles.get(number=number)
        sub.refresh_from_db()
        promo.refresh_from_db()
        assert sub.price_cents == cycle.price_cents == promo.discounted_price_cents == price
        assert cycle.offer_snapshot["campaign_discount"]["full_price_cents"] == promo.full_price_cents == full
        assert cycle.plan.code == plan and cycle.shipping_cents == 990
        assert promo.ended_at is None and promo.paid_cycles == number
        assert sub.commitment_ends_on == end
    assert subs.renew_commitments(today=end + timedelta(days=1)) == 1
    sub.refresh_from_db()
    assert sub.price_cents == 16792 and sub.commitment_months == 6



@pytest.mark.parametrize("months, ended", [(0, True), (3, False)])
def test_box_change_excludes_ended_and_limited_promos(auth, api, tutor, staff, months, ended):
    from django.utils import timezone

    from apps.marketing.models import SubscriptionPromo

    from .test_marketing_qr import make_campaign

    sub = _active(auth, api, tutor, commitment=6)
    campaign = make_campaign(auth, staff)
    promo = SubscriptionPromo.objects.create(subscription=sub, campaign_id=campaign["id"], months=months,
                                            ended_at=timezone.now() if ended else None, percent_bp=2000,
                                            full_price_cents=20990, discounted_price_cents=16792, paid_cycles=1)
    client = auth(tutor)
    url = f"/api/v1/me/subscriptions/{sub.pk}"
    options = client.get(f"{url}/box-options/").json()["options"]
    assert next(o["price_cents"] for o in options if o["plan"] == "essential") == 17990
    assert client.post(f"{url}/box-change/", {"plan": "essential"}, format="json").status_code == 200
    change = sub.box_changes.get()
    assert box_change.apply_change(change, today=change.effective_on) == "applied"
    sub.refresh_from_db()
    promo.refresh_from_db()
    assert sub.price_cents == 17990
    assert (promo.ended_at is not None) == ended
    assert promo.discounted_price_cents == 16792 and promo.paid_cycles == 1
