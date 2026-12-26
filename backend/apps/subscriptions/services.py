"""Assinaturas de kit e ração (ASS-01/02/03, PET-03, RAC-01/02)."""

from __future__ import annotations

import calendar
import logging
from datetime import date, timedelta

from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from apps.catalog.models import SKU
from apps.core.exceptions import ConflictError, DomainError
from apps.core.models import OperationalAlert
from apps.core.services import Roles, audit, get_setting, has_role, raise_alert
from apps.orders.pricing import recurring_discount_rate
from apps.payments.asaas import AsaasError, get_client
from apps.plans.models import Plan

from .models import Cycle, Subscription, SubscriptionEvent

logger = logging.getLogger(__name__)

OPEN_STATUSES = [Subscription.Status.PENDING, Subscription.Status.ACTIVE, Subscription.Status.PAST_DUE, Subscription.Status.PAUSED]
# Dias entre entregas da ração → periodicidade da assinatura no Asaas. Quinzenal é BIWEEKLY (a cada 14 dias);
# no Pix, BIWEEKLY e BIMONTHLY não têm Pix Automático (o cliente recebe um Pix a cada cobrança).
FOOD_FREQUENCIES = {14: "BIWEEKLY", 30: "MONTHLY", 60: "BIMONTHLY"}


def frequency_text(days: int) -> str:
    return {14: "quinzenal (a cada 14 dias)", 30: "todo mês", 60: "a cada 60 dias"}.get(days, f"a cada {days} dias")
REGRET_DAYS = 7  # direito de arrependimento (CDC, art. 49): contratação online
SUBSCRIPTION_TERMS_VERSION = "2026-11-01"


def add_months(d: date, months: int) -> date:
    month = d.month - 1 + months
    year = d.year + month // 12
    month = month % 12 + 1
    day = min(d.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def next_billing_after(sub: Subscription, billing: date) -> date:
    if sub.kind == Subscription.Kind.KIT:
        return add_months(billing, 1)
    return billing + timedelta(days=sub.frequency_days)


def cutoff_for(billing: date) -> date:
    return billing - timedelta(days=int(get_setting("cutoff_days_before_billing")))


def log_event(sub: Subscription, kind: str, actor=None, **detail) -> None:
    SubscriptionEvent.objects.create(subscription=sub, kind=kind, actor=actor, detail=detail)


def _check_address(user, address_id: int):
    address = user.addresses.filter(pk=address_id).first()
    if address is None:
        raise DomainError("Endereço não encontrado.")
    from apps.orders.delivery import check_served

    problem = check_served(address.cep_digits)
    if problem:
        raise DomainError(problem, code="cep_not_served")
    return address


def asaas_cycle(sub: Subscription) -> str:
    if sub.kind == Subscription.Kind.FOOD:
        return FOOD_FREQUENCIES.get(sub.frequency_days, "MONTHLY")
    return "MONTHLY"


def provider_description(sub: Subscription) -> str:
    if sub.kind == Subscription.Kind.FOOD:
        return f"PetVila Club · Ração {sub.sku.display_name if sub.sku_id else ''}".strip()
    return f"PetVila Club · {sub.plan.name}" + (f" · {sub.dog.name}" if sub.dog_id else "")


def _start_provider_subscription(sub: Subscription, description: str, cycle: str) -> None:
    """Cria a cobrança recorrente no Asaas.

    Cartão (19/12/2026): o cliente vai para o checkout de assinatura do Asaas, que guarda o cartão lá e cria a
    assinatura quando ele paga; o webhook liga a assinatura nova a esta (billing_change.adopt_provider_subscription).
    Se o Asaas não criar o checkout, cai na assinatura com a 1ª cobrança paga na fatura, como antes.
    Pix: assinatura direta, com a oferta do Pix Automático no QR Code da 1ª cobrança."""
    from apps.payments.models import Payment
    from apps.payments.services import call_with_return, ensure_customer, register_provider_payment, return_url

    from django.conf import settings

    from .delivery_day import first_billing

    if sub.billing_type == Subscription.BillingType.CREDIT_CARD and settings.ASAAS_CARD_CHECKOUT:
        from . import billing_change

        if billing_change.open_checkout_url(sub):
            return  # retomada da mesma contratação: o checkout ainda vale
        try:
            billing_change.start_checkout(sub, description=description, cycle=cycle, due=first_billing(sub))
            return
        except AsaasError as exc:
            billing_change.checkout_unavailable(sub, exc)
    customer = ensure_customer(sub.user)
    client = get_client()
    first_due = first_billing(sub)
    if sub.delivery_day and sub.billing_type == Subscription.BillingType.PIX:
        # Pix com dia de receber: a 1ª entrega (que sai já) é uma cobrança Pix avulsa ligada à assinatura, e a
        # assinatura no Asaas já nasce vencendo no dia alinhado do mês seguinte. Assim nunca mudamos a data depois,
        # o que cancelaria a autorização do Pix Automático (oferecida no QR Code da 1ª cobrança da assinatura).
        _start_first_pix_payment(sub, customer, description)
        first_due = aligned_billing(sub)
    try:
        data = call_with_return(
            client.create_subscription, callback_url=return_url(f"subscription-{sub.pk}"),
            customer=customer, billing_type=sub.billing_type, value_cents=sub.total_per_cycle_cents,
            next_due_date=first_due, cycle=cycle, description=description, external_reference=f"subscription:{sub.pk}",
        )
    except AsaasError as exc:
        log_event(sub, "provider_error", error=str(exc))
        raise DomainError(f"Não conseguimos criar a cobrança recorrente: {exc}. Nada foi cobrado.",
                          code="provider_error", status_code=502) from exc
    sub.asaas_subscription_id = data["id"]
    sub.next_billing_date = first_due
    fields = ["asaas_subscription_id", "next_billing_date", "updated_at"]
    if sub.delivery_day and sub.billing_type == Subscription.BillingType.PIX:
        sub.accepted_terms = {**sub.accepted_terms, "realigned": first_due.isoformat()}
        fields.append("accepted_terms")
    # Pix: o Asaas já cria a autorização do Pix Automático e põe a oferta no QR Code da 1ª cobrança.
    if sub.billing_type == Subscription.BillingType.PIX and data.get("pixAutomaticAuthorizationMode") == "OPTIONAL":
        sub.pix_auto_status = Subscription.PixAuto.CREATED
        sub.pix_auto_updated_at = timezone.now()
        fields += ["pix_auto_status", "pix_auto_updated_at"]
    sub.save(update_fields=fields)
    log_event(sub, "provider_subscription_created", provider_id=data["id"],
              pix_automatic=data.get("pixAutomaticAuthorizationMode") or "")
    try:
        for payment_data in client.list_subscription_payments(data["id"])[:1]:
            register_provider_payment(payment_data, user=sub.user, purpose=Payment.Purpose.SUBSCRIPTION, subscription=sub)
    except AsaasError:
        pass  # a primeira cobrança chega também pelo webhook PAYMENT_CREATED


def _start_first_pix_payment(sub: Subscription, customer: str, description: str) -> None:
    from apps.payments.models import Payment
    from apps.payments.services import call_with_return, register_provider_payment, return_url

    if sub.payments.exists():
        return
    try:
        data = call_with_return(
            get_client().create_payment, callback_url=return_url(f"subscription-{sub.pk}"), customer=customer,
            billing_type=sub.billing_type, value_cents=sub.total_per_cycle_cents, due_date=date.today(),
            description=f"{description} · 1ª entrega", external_reference=f"subscription:{sub.pk}",
        )
    except AsaasError as exc:
        log_event(sub, "provider_error", error=str(exc))
        raise DomainError(f"Não conseguimos criar a cobrança: {exc}. Nada foi cobrado.",
                          code="provider_error", status_code=502) from exc
    register_provider_payment(data, user=sub.user, purpose=Payment.Purpose.SUBSCRIPTION, subscription=sub)
    log_event(sub, "first_delivery_payment_created", provider_id=data["id"])


def aligned_billing(sub: Subscription) -> date:
    from . import delivery_day as dd

    transit = sub.delivery_transit_days if sub.delivery_transit_days is not None else dd.reserve_transit_days()
    created = sub.created_at.date() if sub.created_at else date.today()
    delivery = dd.next_month_delivery(sub.delivery_day, sub.kind, transit, today=created,
                                      months=dd.months_step(sub.kind, sub.frequency_days))
    return max(date.today() + timedelta(days=1), dd.schedule(delivery, sub.kind, transit)["billing_on"])


# Recorrência (planos e ração): cartão de crédito ou Pix (18/12/2026). No Pix, o Asaas oferece o Pix Automático
# ao cliente no 1º pagamento; quem autoriza tem as mensalidades debitadas sozinhas, quem não autoriza recebe um
# Pix por mês. Boleto segue nas choices do modelo só para assinaturas antigas.
RECURRING_BILLING_TYPES = {Subscription.BillingType.CREDIT_CARD, Subscription.BillingType.PIX}


def _check_recurring_billing(billing_type: str) -> None:
    if billing_type not in RECURRING_BILLING_TYPES:
        raise DomainError("Assinaturas e ração recorrente são pagas com cartão de crédito ou Pix.",
                          code="billing_not_allowed")
    from apps.payments import methods

    methods.check("recurring", billing_type)  # o gestor pode desligar um dos meios no /admin


def _retry_with_billing(sub: Subscription, billing_type: str) -> None:
    from . import billing_change

    billing_change.drop_checkout(sub)  # o checkout de cartão aberto antes não vale mais
    sub.billing_type = billing_type
    sub.save(update_fields=["billing_type", "updated_at"])
    log_event(sub, "billing_retry", to=billing_type)


def contract_kits(user, *, plan_code: str, dog_ids: list[int], address_id: int, billing_type: str,
                  commitment_months: int | None, offer_id: int, accept_terms: bool, checkout_key: str,
                  ip: str = "", food: dict | None = None, discount_bp: int = 0,
                  delivery_day=None, coupon_code: str = "") -> list[Subscription]:
    """J01/J02: cada contratação cria um vínculo por cão; o mesmo cão pode ter vários planos.

    `food` (opcional, cross sell): {sku_id, quantity, expected_price_cents}. Contrata junto uma recorrência de
    ração mensal a preço de membro, com o mesmo endereço e meio de pagamento. É uma cobrança recorrente própria
    no provedor (kit e ração seguem separados, PDR seção 7), mas entra na mesma contratação.

    `discount_bp`: desconto de campanha (QR Code) na mensalidade do box, decidido pela view (apps.marketing).
    `coupon_code`: cupom marcado "vale na assinatura do Club". Não soma com o desconto de campanha. Desconta na
    mensalidade de cada box pelas mensalidades escolhidas no cupom; depois a recorrência volta ao preço cheio.
    `delivery_day`: dia do mês em que o tutor quer receber (entre os liberados no /admin). Vale para o box e para a
    ração contratada junto, quando ela é mensal ou a cada 60 dias.
    """
    from . import delivery_day as dd

    if not accept_terms:
        raise DomainError("É preciso aceitar as condições da assinatura.")
    _check_recurring_billing(billing_type)
    if not checkout_key:
        raise DomainError("Chave de idempotência ausente.")
    plan = Plan.objects.filter(code=plan_code, is_active=True).first()
    if plan is None:
        raise DomainError("Plano não encontrado.")
    offer = plan.current_offer()
    if offer is None or not offer.price_cents:
        raise DomainError(f"O {plan.name} ainda não está disponível para contratação.", code="offer_unavailable")
    if offer.pk != offer_id:
        raise ConflictError("As condições do plano foram atualizadas. Revise antes de confirmar.", code="offer_changed")
    if offer.commitment_options and commitment_months not in offer.commitment_options:
        raise DomainError("Escolha um ciclo de permanência válido.")
    if not plan.sells_commitment(commitment_months):
        raise DomainError("Esta modalidade não está disponível para novas assinaturas. Escolha outra.",
                          code="commitment_unavailable")
    if not dog_ids:
        raise DomainError("Selecione ao menos um cão.")
    dogs = list(user.dogs.filter(pk__in=dog_ids, is_active=True))
    if len(dogs) != len(set(dog_ids)):
        raise DomainError("Cão não encontrado.")
    address = _check_address(user, address_id)
    day = dd.check_day(delivery_day, Subscription.Kind.KIT)
    transit = dd.transit_days(address.cep_digits, plan=plan) if day else None
    food_key = f"{checkout_key}:racao"
    if food:
        # Valida a ração antes de criar qualquer assinatura, para não deixar contratação pela metade.
        food_sku, _ = _food_price(user, int(food.get("sku_id") or 0), int(food.get("quantity") or 1),
                                  int(food.get("expected_price_cents") or -1), member=True)
        food_frequency = int(food.get("frequency_days") or food_sku.product.default_frequency)
        _check_frequency(food_sku, food_frequency)

    # Retomada idempotente da mesma contratação
    existing = list(Subscription.objects.filter(user=user, checkout_key=checkout_key, kind=Subscription.Kind.KIT))
    if existing and all(s.asaas_subscription_id for s in existing) and len(existing) == len(dogs):
        return existing + list(Subscription.objects.filter(user=user, checkout_key=food_key, kind=Subscription.Kind.FOOD))

    full_price = offer.price_for(commitment_months)
    club_coupon = None
    if (coupon_code or "").strip():
        from apps.backoffice.coupons import evaluate_club

        if discount_bp:
            raise DomainError("Você já tem o desconto da campanha na mensalidade; o cupom não vale junto.",
                              code="coupon_invalid")
        club_coupon = evaluate_club(coupon_code, user, price_cents=full_price, shipping_cents=offer.shipping_cents)
        if club_coupon.error:
            raise DomainError(club_coupon.error, code="coupon_invalid")
    if club_coupon is not None:
        price = full_price - club_coupon.discount_cents
    else:
        price = full_price - round(full_price * discount_bp / 10000) if discount_bp else full_price
    accepted = {
        "terms_version": SUBSCRIPTION_TERMS_VERSION,
        "offer": offer.snapshot(),
        "commitment_months": commitment_months,
        "accepted_at": timezone.now().isoformat(),
        "ip": ip,
        "text": f"Assinatura mensal {plan.name}, {commitment_months or '-'} meses, cobrança recorrente automática.",
    }
    if discount_bp:
        accepted["campaign_discount"] = {"percent_bp": discount_bp, "full_price_cents": full_price,
                                         "price_cents": price}
    if club_coupon is not None:
        accepted["coupon"] = {"code": club_coupon.code, "months": club_coupon.months, "full_price_cents": full_price,
                              "price_cents": price}
    from . import admission

    subs = []
    # Vagas do Club (PDR pré-lançamento): as assinaturas e as reservas de vaga nascem na mesma transação, com a
    # configuração de vagas travada. Sem vaga para todos os cães, nada é criado e nada é cobrado.
    with transaction.atomic():
        cfg = admission.get_config(lock=True)
        for dog in dogs:
            sub, created = Subscription.objects.get_or_create(
                user=user, checkout_key=checkout_key, dog=dog, kind=Subscription.Kind.KIT,
                defaults=dict(
                    plan=plan, offer=offer, commitment_months=commitment_months,
                    price_cents=price,
                    shipping_cents=offer.shipping_cents, billing_type=billing_type, shipping_address=address.snapshot(),
                    accepted_terms={**accepted, "delivery_day": day} if day else accepted,
                    delivery_day=day, delivery_transit_days=transit,
                ),
            )
            if created:
                log_event(sub, "contracted", actor=user, offer_version=offer.version)
                audit(user, "subscription_contracted", sub, changes={"offer": offer.pk, "dog": dog.pk})
                if club_coupon is not None and club_coupon.discount_cents:
                    from apps.marketing.models import SubscriptionPromo

                    c = club_coupon.coupon
                    SubscriptionPromo.objects.create(
                        subscription=sub, coupon=c, percent_bp=c.percent_bp if c.kind == c.Kind.PERCENT else 0,
                        months=c.club_months, full_price_cents=full_price, discounted_price_cents=price)
            subs.append(sub)
        admission.reserve_for_checkout(cfg, [s for s in subs if s.started_at is None])
    for sub in subs:
        if not sub.asaas_subscription_id and sub.billing_type != billing_type and sub.started_at is None:
            _retry_with_billing(sub, billing_type)  # o cliente voltou e trocou o meio antes de pagar
        if not sub.asaas_subscription_id:
            try:
                _start_provider_subscription(sub, f"PetVila Club · {plan.name} · {sub.dog.name}", "MONTHLY")
            except DomainError:
                admission.release(sub, "o provedor não criou a cobrança")
                raise
    if food:
        subs.append(contract_food(
            user, sku_id=int(food["sku_id"]), quantity=int(food.get("quantity") or 1), frequency_days=food_frequency,
            address_id=address_id, billing_type=billing_type, dog_id=dogs[0].pk if len(dogs) == 1 else None,
            expected_price_cents=int(food.get("expected_price_cents") or -1), accept_terms=accept_terms,
            checkout_key=food_key, ip=ip, member_price=True, delivery_day=delivery_day,
        ))
    return subs


def _food_price(user, sku_id: int, quantity: int, expected_price_cents: int, *, member: bool):
    """Valida a ração e devolve (sku, preço total) já com o desconto de recorrência.

    Preço de membro para assinante ou contratação junto do kit; sobre ele, o desconto de recorrência do /admin.
    """
    from apps.orders.pricing import is_member, recurring_unit_price

    if quantity < 1 or quantity > 10:
        raise DomainError("Quantidade inválida.")
    sku = SKU.objects.select_related("product").filter(pk=sku_id, is_active=True, product__is_recurring_food=True).first()
    from apps.catalog.originals import sku_blocked

    if sku is None or not sku.price_cents or sku_blocked(sku):
        raise DomainError("Esta ração não está disponível para recorrência.")
    if sku.missing_sale_data() or (sku.on_demand and not sku.is_sellable()):
        raise DomainError("Esta ração está temporariamente indisponível.")
    price = recurring_unit_price(sku, member or is_member(user)) * quantity
    if price != expected_price_cents:
        raise ConflictError("O valor da ração foi atualizado. Revise antes de confirmar.", code="total_changed",
                            data={"price_cents": price})
    return sku, price


def _check_frequency(sku, frequency_days: int) -> None:
    """A frequência precisa existir no Asaas e estar liberada para esta ração no /admin."""
    if frequency_days not in FOOD_FREQUENCIES:
        raise DomainError("Frequência indisponível.")
    if frequency_days not in sku.product.offered_frequencies:
        raise DomainError(f"{sku.display_name} não está disponível {frequency_text(frequency_days)}.")


def contract_food(user, *, sku_id: int, quantity: int, frequency_days: int, address_id: int, billing_type: str,
                  dog_id: int | None, expected_price_cents: int, accept_terms: bool, checkout_key: str,
                  ip: str = "", member_price: bool = False, shipping_cents: int | None = None,
                  group_key: str = "", delivery_day=None) -> Subscription:
    """RAC-01: ração contratada sem depender de kit, com SKU e quantidade preservados.

    `shipping_cents` substitui o frete da região quando várias rações recorrentes saem do mesmo carrinho
    (o frete é cobrado uma vez só, na primeira). `group_key` liga as recorrências da mesma compra.
    """
    if not accept_terms:
        raise DomainError("É preciso aceitar as condições da recorrência.")
    _check_recurring_billing(billing_type)
    if frequency_days not in FOOD_FREQUENCIES:
        raise DomainError("Frequência indisponível.")
    sku, price = _food_price(user, sku_id, quantity, expected_price_cents, member=member_price)
    _check_frequency(sku, frequency_days)
    dog = user.dogs.filter(pk=dog_id).first() if dog_id else None
    if dog_id and dog is None:
        raise DomainError("Cão não encontrado.")
    address = _check_address(user, address_id)
    from . import delivery_day as dd

    day = dd.check_day(delivery_day, Subscription.Kind.FOOD, frequency_days)
    transit = dd.transit_days(address.cep_digits, items=[(sku, quantity, price // max(quantity, 1))]) if day else None
    if shipping_cents is None:
        from apps.orders.delivery import quote_delivery

        delivery = quote_delivery(address.cep_digits, [(sku, quantity, price // max(quantity, 1))], merchandise_cents=price,
                                  member=member_price, cheapest=True, context="ração todo mês")
        if delivery.problem:
            raise DomainError(delivery.problem, code="cep_not_served")
        shipping_cents = delivery.price_cents

    with transaction.atomic():
        sub, created = Subscription.objects.get_or_create(
            user=user, checkout_key=checkout_key, dog=dog, kind=Subscription.Kind.FOOD,
            defaults=dict(
                sku=sku, quantity=quantity, frequency_days=frequency_days, price_cents=price,
                shipping_cents=shipping_cents, delivery_day=day, delivery_transit_days=transit,
                billing_type=billing_type,
                shipping_address=address.snapshot(),
                accepted_terms={
                    "terms_version": SUBSCRIPTION_TERMS_VERSION, "sku": sku.snapshot(), "quantity": quantity,
                    "frequency_days": frequency_days, "price_cents": price, "accepted_at": timezone.now().isoformat(),
                    "ip": ip, "text": "Recorrência de ração sem troca automática de marca ou fórmula.",
                    "member_price": price < sku.price_cents * quantity,
                    "recurring_discount_rate": recurring_discount_rate(),
                    "group_key": group_key, "delivery_day": day,
                },
            ),
        )
        if created:
            log_event(sub, "contracted", actor=user)
            audit(user, "food_subscription_contracted", sub)
        elif not sub.asaas_subscription_id and sub.billing_type != billing_type:
            _retry_with_billing(sub, billing_type)
    if not sub.asaas_subscription_id:
        _start_provider_subscription(sub, f"PetVila Club · Ração {sku.display_name}", FOOD_FREQUENCIES[frequency_days])
    return sub


# ---------------- Ração recorrente a partir do carrinho ----------------

MAX_FOOD_ITEMS = 5


def _food_items(items) -> list[tuple[int, int, int | None]]:
    """(sku, quantidade, frequência em dias). Sem frequência, vale a padrão da ração (mensal quando oferecida)."""
    merged: dict[int, list] = {}
    for item in items or []:
        try:
            sku_id, qty = int(item["sku_id"]), int(item.get("quantity") or 1)
            freq = item.get("frequency_days")
            freq = int(freq) if freq not in (None, "") else None
        except (KeyError, TypeError, ValueError, AttributeError):
            raise DomainError("Item de recorrência inválido.")
        if sku_id in merged:
            merged[sku_id][0] += qty
            merged[sku_id][1] = freq or merged[sku_id][1]
        else:
            merged[sku_id] = [qty, freq]
    if not merged:
        raise DomainError("Nenhuma ração marcada para receber em casa com recorrência.")
    if len(merged) > MAX_FOOD_ITEMS:
        raise DomainError(f"No máximo {MAX_FOOD_ITEMS} rações recorrentes por compra.")
    return [(sku_id, qty, freq) for sku_id, (qty, freq) in merged.items()]


def quote_food(user, items, cep: str | None = None) -> dict:
    """Resumo da ração recorrente do carrinho: preço por entrega com desconto de recorrência e frete.

    Cada ração tem a sua frequência (a cada 15 dias, todo mês, a cada 60 dias). As rações da mesma frequência
    saem juntas e pagam um frete só (`groups`); frequências diferentes são entregas diferentes, cada uma com
    o seu frete. Os totais do topo somam os grupos: é o que se paga na primeira cobrança.
    """
    from apps.catalog.originals import sku_blocked
    from apps.orders.delivery import quote_delivery
    from apps.orders.pricing import (QuoteLine, has_kit_subscription, is_member, recurring_eligible,
                                     recurring_unit_price, unit_price)

    from .box_shipping import first_food_eta_days

    member = is_member(user)
    subscriber = member or has_kit_subscription(user)
    triples = _food_items(items)
    skus = {s.pk: s for s in SKU.objects.select_related("product").filter(pk__in=[p for p, _, _ in triples], is_active=True)}
    lines, problems, quote_lines = [], [], []
    by_freq: dict[int, list] = {}
    member_merchandise = 0
    for sku_id, qty, freq in triples:
        sku = skus.get(sku_id)
        if sku is None or not recurring_eligible(sku) or sku_blocked(sku) or sku.missing_sale_data():
            problems.append(f"{sku.display_name if sku else 'Produto'} não está disponível para recorrência.")
            continue
        if qty < 1 or qty > 10:
            problems.append(f"{sku.display_name}: escolha de 1 a 10 unidades por entrega.")
            continue
        offered = sku.product.offered_frequencies
        freq = freq or sku.product.default_frequency
        if freq not in FOOD_FREQUENCIES or freq not in offered:
            problems.append(f"{sku.display_name} não está disponível {frequency_text(freq)}. "
                            f"Escolha: {', '.join(frequency_text(f) for f in offered)}.")
            continue
        base, unit = unit_price(sku, member), recurring_unit_price(sku, member)
        member_unit = recurring_unit_price(sku, True)
        member_merchandise += member_unit * qty
        ql = QuoteLine(sku=sku, quantity=qty, list_price_cents=sku.price_cents, unit_price_cents=unit, member=member)
        quote_lines.append(ql)
        by_freq.setdefault(freq, []).append(ql)
        lines.append({"sku_id": sku.pk, "sku_code": sku.code, "name": sku.display_name, "quantity": qty,
                      "list_price_cents": sku.price_cents, "base_unit_price_cents": base, "unit_price_cents": unit,
                      "total_cents": unit * qty, "discount_cents": (base - unit) * qty,
                      "member_unit_price_cents": member_unit, "frequency_days": freq,
                      "frequencies": offered})
    merchandise = sum(line["total_cents"] for line in lines)
    groups = []
    for freq in sorted(by_freq):
        qls = by_freq[freq]
        group_merch = sum(q.unit_price_cents * q.quantity for q in qls)
        delivery = quote_delivery(cep, [(q.sku, q.quantity, q.unit_price_cents) for q in qls],
                                  merchandise_cents=group_merch, member=member, cheapest=True, context="ração recorrente")
        if delivery.problem and delivery.problem not in problems:
            problems.append(delivery.problem)
        groups.append({"frequency_days": freq, "label": frequency_text(freq), "sku_ids": [q.sku.pk for q in qls],
                       "merchandise_cents": group_merch, "shipping_cents": delivery.price_cents,
                       "total_per_delivery_cents": group_merch + delivery.price_cents,
                       "shipping_quoted_cents": delivery.quoted_cents, "free_shipping_rule": delivery.free_rule,
                       "zone": delivery.label or None, "eta_days": delivery.eta_days,
                       "first_eta_days": first_food_eta_days(delivery.eta_days, [q.sku for q in qls])})
    if not groups:  # nada válido: mantém o formato de antes (frete zero, sem CEP)
        delivery = quote_delivery(None, [], merchandise_cents=0, member=member, cheapest=True, context="ração recorrente")
        if delivery.problem and delivery.problem not in problems:
            problems.append(delivery.problem)
    shipping = sum(g["shipping_cents"] for g in groups)
    first = groups[0] if groups else {}
    # Funil: a recorrência sozinha tem desconto; com o Club (preço de membro + recorrência) o desconto é maior.
    club_offer = None
    if not subscriber and quote_lines:
        from apps.plans.services import recommend_plan_for_cart

        club_offer = recommend_plan_for_cart(quote_lines)
    return {
        "lines": lines, "groups": groups, "discount_rate": recurring_discount_rate(), "member_pricing": member,
        "merchandise_cents": merchandise, "discount_cents": sum(line["discount_cents"] for line in lines),
        "shipping_cents": shipping, "total_per_delivery_cents": merchandise + shipping,
        "zone": first.get("zone"), "eta_days": first.get("eta_days"),
        "shipping_quoted_cents": sum(g["shipping_quoted_cents"] or 0 for g in groups) if groups else None,
        "free_shipping_rule": first.get("free_shipping_rule") if len(groups) == 1 else None,
        "problems": problems, "can_checkout": bool(lines) and not problems,
        "subscriber": subscriber, "member_merchandise_cents": member_merchandise,
        "club_savings_cents": 0 if member else max(0, merchandise - member_merchandise),
        "club_offer": club_offer,
    }


def contract_food_items(user, *, items, address_id: int, billing_type: str, expected_total_cents: int,
                        accept_terms: bool, checkout_key: str, ip: str = "", delivery_day=None) -> list[Subscription]:
    """Ração recorrente do carrinho: uma assinatura por SKU, na frequência escolhida, frete uma vez por entrega.

    Cada SKU vira a sua assinatura de ração (cobrança e ciclo próprios). As rações da mesma frequência saem
    juntas: o frete do grupo entra só na primeira assinatura dele, para o cliente não pagar um frete por ração.
    """
    if not accept_terms:
        raise DomainError("É preciso aceitar as condições da recorrência.")
    _check_recurring_billing(billing_type)
    if not checkout_key:
        raise DomainError("Chave de idempotência ausente.")
    address = _check_address(user, address_id)
    quote = quote_food(user, items, address.cep_digits)
    if quote["problems"]:
        raise DomainError(quote["problems"][0])
    if quote["total_per_delivery_cents"] != expected_total_cents:
        raise ConflictError("O valor da recorrência foi atualizado. Revise antes de confirmar.", code="total_changed",
                            data={"food_quote": quote})
    lines = {line["sku_id"]: line for line in quote["lines"]}
    subs = []
    for group in quote["groups"]:
        for i, sku_id in enumerate(group["sku_ids"]):
            line = lines[sku_id]
            subs.append(contract_food(
                user, sku_id=sku_id, quantity=line["quantity"], frequency_days=group["frequency_days"],
                address_id=address_id, billing_type=billing_type, dog_id=None,
                expected_price_cents=line["total_cents"], accept_terms=True,
                checkout_key=f"{checkout_key}:{sku_id}", ip=ip,
                shipping_cents=group["shipping_cents"] if i == 0 else 0, group_key=checkout_key,
                delivery_day=delivery_day,
            ))
    return subs


# ---------------- Ciclos a partir de cobranças ----------------


def cycle_offer_snapshot(sub):
    from apps.marketing.models import SubscriptionPromo

    if not sub.offer_id:
        return sub.accepted_terms
    snapshot = sub.offer.snapshot()
    promo = SubscriptionPromo.objects.filter(subscription=sub, months=0, ended_at__isnull=True).first()
    if promo:
        snapshot["campaign_discount"] = {"percent_bp": promo.percent_bp, "full_price_cents": promo.full_price_cents,
                                         "price_cents": sub.price_cents}
    return snapshot


def get_or_create_cycle_for_payment(payment) -> Cycle:
    """Uma cobrança gera no máximo um ciclo (ASS-01)."""
    with transaction.atomic():
        sub = Subscription.objects.select_for_update().get(pk=payment.subscription_id)
        cycle = Cycle.objects.filter(external_payment_id=payment.external_id).first()
        if cycle is None:
            number = (sub.cycles.aggregate(m=Max("number"))["m"] or 0) + 1
            billing = payment.due_date or date.today()
            cycle = Cycle.objects.create(
                subscription=sub, plan_id=sub.plan_id, number=number, billing_date=billing, cutoff_date=cutoff_for(billing),
                price_cents=sub.price_cents, shipping_cents=sub.shipping_cents,
                offer_snapshot=cycle_offer_snapshot(sub),
                external_payment_id=payment.external_id,
            )
            if sub.delivery_day:
                from .delivery_day import apply_to_cycle

                apply_to_cycle(cycle)
        if payment.cycle_id != cycle.pk:
            type(payment).objects.filter(pk=payment.pk).update(cycle=cycle)
            payment.cycle = cycle
    return cycle


def on_cycle_paid(payment) -> None:
    cycle = payment.cycle or get_or_create_cycle_for_payment(payment)
    sub = Subscription.objects.get(pk=cycle.subscription_id)
    if sub.kind == Subscription.Kind.KIT and sub.started_at is None:
        # 1º pagamento do box: confirma a vaga do Club. Sem vaga (reserva vencida e lote cheio), o box não é
        # ativado nem montado; o gestor decide em Club › Adesões (vaga extra ou estorno).
        from . import admission

        if not admission.admit_on_first_payment(sub):
            log_event(sub, "admission_exception", payment=payment.external_id)
            return
        from apps.marketing.crm import on_subscriber

        try:
            on_subscriber(sub)  # CRM: a lista de espera vira "assinante" só aqui, com o pagamento confirmado
        except Exception:  # noqa: BLE001 - o CRM nunca atrapalha a ativação do box
            logger.exception("CRM: falha ao marcar conversão de %s", sub.number)
    with transaction.atomic():
        sub = Subscription.objects.select_for_update().get(pk=cycle.subscription_id)
        cycle = Cycle.objects.select_for_update().get(pk=cycle.pk)
        if cycle.paid_at is not None:
            return
        cycle.paid_at = timezone.now()
        if cycle.status in (Cycle.Status.AWAITING_PAYMENT, Cycle.Status.PAYMENT_FAILED):
            cycle.status = Cycle.Status.PAID
        cycle.save(update_fields=["paid_at", "status", "updated_at"])
        if sub.status in (Subscription.Status.PENDING, Subscription.Status.PAST_DUE):
            sub.status = Subscription.Status.ACTIVE
        sub.card_refused_at = None  # pago: some o aviso de cartão recusado
        first_payment = sub.started_at is None
        if sub.started_at is None:
            sub.started_at = timezone.now()
            if sub.kind == Subscription.Kind.KIT and (sub.commitment_months or 0) > 1 and sub.commitment_ends_on is None:
                sub.commitment_ends_on = commitment_end(cycle.billing_date or date.today(), sub.commitment_months)
        sub.next_billing_date = next_billing_after(sub, cycle.billing_date or date.today())
        if sub.delivery_day and cycle.number == 1:
            # o aviso abaixo já sai com a 2ª cobrança alinhada ao dia escolhido (realign_after_first grava no Asaas)
            from .delivery_day import aligned_second_billing

            sub.next_billing_date = aligned_second_billing(sub) or sub.next_billing_date
        sub.save(update_fields=["status", "started_at", "next_billing_date", "commitment_ends_on", "card_refused_at",
                                "updated_at"])
        log_event(sub, "cycle_paid", cycle=cycle.code)
        if sub.kind == Subscription.Kind.KIT:
            from apps.marketing.services import on_promo_cycle_paid

            on_promo_cycle_paid(sub)
        from apps.notifications import services as emails

        emails.cycle_paid(cycle, payment)
    if sub.kind == Subscription.Kind.FOOD:
        from apps.logistics.services import create_shipment_for_food_cycle

        create_shipment_for_food_cycle(cycle)
    elif sub.kind == Subscription.Kind.KIT:
        _generate_kit_now(cycle)
    if sub.delivery_day and cycle.number == 1:
        # 1ª entrega sai já; a próxima cobrança passa a vencer alinhada ao dia escolhido do mês seguinte
        from .delivery_day import realign_after_first

        realign_after_first(sub)
    from apps.tracking.services import cycle_paid as track_payment

    track_payment(sub, cycle, payment, first=first_payment)  # só registra; nunca falha nem espera a Meta


def _generate_kit_now(cycle: Cycle) -> None:
    """Kit entra na curadoria assim que o pagamento confirma, sem esperar a rotina horária.

    Roda num savepoint: se a sugestão falhar (sem composição, catálogo incompleto), o pagamento
    continua confirmado e a rotina diária tenta de novo.
    """
    from apps.curation.services import generate_kit

    try:
        with transaction.atomic():
            generate_kit(cycle)
    except Exception:  # noqa: BLE001 - nunca derruba a confirmação do pagamento
        logger.exception("Sugestão imediata do kit falhou para o ciclo %s; a rotina tenta de novo", cycle.code)


def on_cycle_overdue(payment) -> None:
    """ASS-03: cobrança recusada/vencida mantém o ciclo não liberado."""
    with transaction.atomic():
        sub = Subscription.objects.select_for_update().get(pk=payment.subscription_id)
        if payment.cycle_id:
            Cycle.objects.filter(pk=payment.cycle_id, paid_at__isnull=True).update(status=Cycle.Status.PAYMENT_FAILED)
        if sub.status == Subscription.Status.ACTIVE:
            sub.status = Subscription.Status.PAST_DUE
            sub.save(update_fields=["status", "updated_at"])
        log_event(sub, "payment_overdue", payment=payment.external_id)
        from apps.notifications import services as emails

        emails.payment_failed(sub, payment)
    raise_alert(OperationalAlert.Kind.PAYMENT, f"Cobrança vencida da assinatura {sub.number}", obj=sub,
                dedupe_key=f"overdue:{payment.external_id}")


# ---------------- Alterações (ASS-02, RAC-02) ----------------


def commitment_end(start: date, months: int) -> date:
    """Último dia de um período de `months` cobranças mensais a partir de `start`."""
    return add_months(start, months) - timedelta(days=1)


def in_regret_window(sub: Subscription) -> bool:
    return sub.created_at is not None and timezone.now() - sub.created_at <= timedelta(days=REGRET_DAYS)


def in_commitment(sub: Subscription, today: date | None = None) -> bool:
    """Fidelidade vigente: 3, 6 ou 12 meses contratados e ainda não terminados (regra do Felipe, 01/12/2026)."""
    today = today or date.today()
    return (sub.kind == Subscription.Kind.KIT and sub.commitment_ends_on is not None
            and today <= sub.commitment_ends_on)


def _schedule_end_of_commitment(sub: Subscription, *, actor, reason: str) -> dict:
    end = sub.commitment_ends_on
    if sub.cancel_requested_at and sub.cancel_effective_date:
        return {"effective_date": sub.cancel_effective_date,
                "message": f"O cancelamento já está registrado para o fim da fidelidade, em {end:%d/%m/%Y}."}
    if sub.asaas_subscription_id:
        try:
            get_client().update_subscription(sub.asaas_subscription_id, endDate=end.isoformat())
        except AsaasError as exc:
            raise DomainError(f"O provedor não confirmou o agendamento: {exc}. Tente novamente.", status_code=502) from exc
    with transaction.atomic():
        sub = Subscription.objects.select_for_update().get(pk=sub.pk)
        sub.cancel_requested_at = timezone.now()
        sub.cancel_effective_date = end + timedelta(days=1)
        sub.save(update_fields=["cancel_requested_at", "cancel_effective_date", "updated_at"])
        sub.box_changes.filter(status="scheduled", effective_on__gt=end).update(
            status="canceled", note="Cancelada: a assinatura termina antes da troca.")
        log_event(sub, "cancel_scheduled_end_of_commitment", actor=actor, reason=reason, effective=str(sub.cancel_effective_date))
    audit(actor, "subscription_cancel_scheduled", sub, reason=reason, changes={"commitment_ends_on": str(end)})
    result = {
        "effective_date": sub.cancel_effective_date,
        "message": (f"Sua assinatura tem fidelidade até {end:%d/%m/%Y}. O cancelamento foi registrado e vale ao fim "
                    "desse período: as cobranças mensais e as entregas seguem até lá, e ela não será renovada."),
    }
    from apps.notifications import services as emails

    emails.subscription_canceled(sub, result["message"])
    return result


def _provider_missing(exc: AsaasError) -> bool:
    """404 do Asaas: o id não existe (ou não pertence a esta conta), então não há cobrança futura a interromper lá."""
    return exc.status == 404


def cancel_subscription(sub: Subscription, *, actor, reason: str = "", override: bool = False) -> dict:
    """H07: antes do corte, nenhuma cobrança futura; depois do corte, o ciclo já processado é entregue.

    Fidelidade: com 3, 6 ou 12 meses contratados, o pedido vale no fim do período (as cobranças seguem até lá).
    Exceções: arrependimento em até 7 dias da contratação e liberação do Gestor, com justificativa (`override`).
    """
    if sub.status in (Subscription.Status.CANCELED, Subscription.Status.ENDED):
        return {"effective_date": sub.cancel_effective_date, "message": "Esta assinatura já está cancelada."}
    if override:
        if not has_role(actor, Roles.GESTOR) or not reason.strip():
            raise DomainError("Só o Gestor libera o cancelamento antes do fim da fidelidade, com justificativa.",
                              code="commitment_override_denied", status_code=403)
    regret = in_regret_window(sub)
    if not override and not regret and in_commitment(sub):
        return _schedule_end_of_commitment(sub, actor=actor, reason=reason)
    if regret and sub.kind == Subscription.Kind.KIT and sub.cycles.filter(paid_at__isnull=False).exists():
        raise_alert(OperationalAlert.Kind.PAYMENT, f"Arrependimento em até 7 dias: estornar {sub.number}",
                    detail="Cancelamento no prazo de arrependimento com ciclo pago. Estornar o valor e, se o kit já "
                           "saiu, combinar a devolução.", obj=sub, dedupe_key=f"regret:{sub.pk}")
    today = date.today()
    client = get_client()
    before_cutoff = sub.next_billing_date is None or today < cutoff_for(sub.next_billing_date) or sub.status == Subscription.Status.PENDING

    provider_missing = False
    from .billing_change import drop_checkout

    drop_checkout(sub)  # página de cartão do Asaas ainda aberta: não deixa pagar depois do cancelamento
    with transaction.atomic():
        sub = Subscription.objects.select_for_update().get(pk=sub.pk)
        sub.cancel_requested_at = timezone.now()
        if before_cutoff:
            if sub.asaas_subscription_id:
                try:
                    client.cancel_subscription(sub.asaas_subscription_id)
                except AsaasError as exc:
                    if not _provider_missing(exc):
                        raise DomainError(f"O provedor não confirmou o cancelamento: {exc}. Tente novamente.", status_code=502) from exc
                    provider_missing = True
            sub.status = Subscription.Status.CANCELED
            sub.cancel_effective_date = today
            sub.cycles.filter(status=Cycle.Status.AWAITING_PAYMENT).update(status=Cycle.Status.CANCELED)
            message = "Assinatura cancelada. Nenhuma nova cobrança será feita. Ciclos já pagos serão entregues."
        else:
            effective = sub.next_billing_date
            if sub.asaas_subscription_id:
                try:
                    client.update_subscription(sub.asaas_subscription_id, endDate=effective.isoformat())
                except AsaasError as exc:
                    if not _provider_missing(exc):
                        raise DomainError(f"O provedor não confirmou o cancelamento: {exc}. Tente novamente.", status_code=502) from exc
                    provider_missing = True
            sub.cancel_effective_date = effective
            message = (
                f"Cancelamento registrado. O ciclo de {effective:%d/%m/%Y} já passou da data de corte e será cobrado e "
                "entregue normalmente; depois dele, nenhuma nova cobrança."
            )
        sub.save()
        extra = {"provider_missing": True, "asaas_subscription_id": sub.asaas_subscription_id} if provider_missing else {}
        log_event(sub, "canceled", actor=actor, reason=reason, effective=str(sub.cancel_effective_date), **extra)
    changes = {"effective_date": str(sub.cancel_effective_date)}
    if provider_missing:
        # O Asaas respondeu 404: a assinatura não existe mais lá (removida no provedor ou criada em modo simulado).
        # Sem nada para cancelar no provedor, o cancelamento vale só aqui e fica registrado na auditoria.
        changes["provider"] = f"assinatura {sub.asaas_subscription_id} não encontrada no Asaas (HTTP 404); cancelada só na PetVila"
        logger.warning("Assinatura %s sem correspondente no Asaas (404); cancelada localmente", sub.number)
    audit(actor, "subscription_canceled", sub, reason=reason, changes=changes)
    from apps.notifications import services as emails

    emails.subscription_canceled(sub, message)
    return {"effective_date": sub.cancel_effective_date, "message": message}


def pause_subscription(sub: Subscription, *, actor, reason: str = "") -> dict:
    if sub.status != Subscription.Status.ACTIVE:
        raise DomainError("Só assinaturas ativas podem ser pausadas.")
    if in_commitment(sub) and not has_role(actor, Roles.GESTOR, Roles.ATENDIMENTO):
        raise DomainError(
            f"Durante a fidelidade (até {sub.commitment_ends_on:%d/%m/%Y}) a pausa é feita só pelo atendimento. "
            "Fale com a gente em Minha Vila > Atendimento.", code="pause_in_commitment")
    assisted = False
    try:
        if sub.asaas_subscription_id:
            get_client().update_subscription(sub.asaas_subscription_id, status="INACTIVE")
    except AsaasError:
        assisted = True
        raise_alert(OperationalAlert.Kind.PAYMENT, f"Pausar cobrança no Asaas: {sub.number}",
                    detail="O provedor não aceitou a pausa automática. Execute no painel do Asaas e registre.", obj=sub)
    sub.status = Subscription.Status.PAUSED
    sub.paused_at = timezone.now()
    sub.save(update_fields=["status", "paused_at", "updated_at"])
    log_event(sub, "paused", actor=actor, reason=reason, assisted=assisted)
    audit(actor, "subscription_paused", sub, reason=reason)
    return {"message": "Assinatura pausada. Outras assinaturas seguem normalmente." + (
        " A pausa da cobrança será confirmada pela nossa equipe." if assisted else "")}


def resume_subscription(sub: Subscription, *, actor) -> dict:
    if sub.status != Subscription.Status.PAUSED:
        raise DomainError("Esta assinatura não está pausada.")
    next_date = max(date.today() + timedelta(days=1), sub.next_billing_date or date.today())
    if sub.delivery_day:
        # Volta alinhado ao dia de receber: a próxima cobrança é a do primeiro dia escolhido que ainda dá tempo.
        from . import delivery_day as dd

        transit = sub.delivery_transit_days if sub.delivery_transit_days is not None else dd.reserve_transit_days()
        delivery = dd.first_delivery(sub.delivery_day, sub.kind, transit, not_before=date.today() + timedelta(days=1))
        next_date = max(date.today() + timedelta(days=1), dd.schedule(delivery, sub.kind, transit)["billing_on"])
    if sub.commitment_ends_on and sub.paused_at:
        # A pausa não conta como período cumprido: a fidelidade anda junto com os dias pausados.
        sub.commitment_ends_on += date.today() - sub.paused_at.date()
    try:
        if sub.asaas_subscription_id:
            get_client().update_subscription(sub.asaas_subscription_id, status="ACTIVE", nextDueDate=next_date.isoformat())
    except AsaasError:
        raise_alert(OperationalAlert.Kind.PAYMENT, f"Retomar cobrança no Asaas: {sub.number}", obj=sub)
    sub.status = Subscription.Status.ACTIVE
    sub.paused_at = None
    sub.next_billing_date = next_date
    sub.save(update_fields=["status", "paused_at", "next_billing_date", "commitment_ends_on", "updated_at"])
    log_event(sub, "resumed", actor=actor)
    audit(actor, "subscription_resumed", sub)
    return {"message": f"Assinatura retomada. Próxima cobrança em {next_date:%d/%m/%Y}."}


def apply_scheduled_cancellations() -> int:
    today = date.today()
    qs = Subscription.objects.filter(cancel_effective_date__lt=today, status__in=OPEN_STATUSES)
    count = 0
    for sub in qs:
        sub.status = Subscription.Status.CANCELED
        sub.save(update_fields=["status", "updated_at"])
        log_event(sub, "cancellation_effective")
        count += 1
    return count


def renew_commitments(today: date | None = None) -> int:
    """Fim da fidelidade sem pedido de cancelamento: renova na mesma modalidade (novo período)."""
    today = today or date.today()
    count = 0
    qs = Subscription.objects.filter(kind=Subscription.Kind.KIT, commitment_ends_on__lt=today, cancel_requested_at__isnull=True,
                                     status__in=[Subscription.Status.ACTIVE, Subscription.Status.PAST_DUE])
    for sub in qs:
        with transaction.atomic():
            sub = Subscription.objects.select_for_update().get(pk=sub.pk)
            old = sub.commitment_ends_on
            while sub.commitment_ends_on < today:
                sub.commitment_ends_on = commitment_end(sub.commitment_ends_on + timedelta(days=1), sub.commitment_months)
            sub.save(update_fields=["commitment_ends_on", "updated_at"])
            log_event(sub, "commitment_renewed", previous_end=str(old), new_end=str(sub.commitment_ends_on))
        count += 1
    return count
