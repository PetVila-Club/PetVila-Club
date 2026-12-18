"""Dia de receber (18/12/2026): o assinante escolhe o dia do mês em que quer receber o box ou a ração.

Como funciona, de trás para frente a partir do dia escolhido (D):

    despacho  = D − prazo do frete para o CEP (dias úteis, Melhor Envio ou frete de reserva)
    preparo   = despacho − dias de preparo (curadoria e montagem do box, ou separação da ração)
    cobrança  = preparo − folga de pagamento (tempo para um cartão recusado ou um Pix pago mais tarde)

Os dias úteis viram dias corridos com folga (5 úteis = 7 corridos) e o recuo total é fixo por assinatura. Assim
a cobrança cai sempre no mesmo dia do mês, que é como o Asaas repete uma assinatura mensal (`nextDueDate`): a
data de cobrança informada ao Asaas na contratação já é a do primeiro ciclo alinhado, e daí em diante o próprio
Asaas mantém o dia. A data mostrada ao cliente é "prevista" (chega até o dia D), nunca garantida.

Vale para o box (mensal) e para a ração mensal ou a cada 60 dias. A ração quinzenal (14 dias) não cabe num dia
do mês e segue sem dia escolhido.
"""

from __future__ import annotations

import calendar
import math
from datetime import date, timedelta

from apps.core.exceptions import DomainError
from apps.core.models import OperationalAlert
from apps.core.services import audit, get_setting, raise_alert

from .models import Subscription

MAX_DAY = 28  # até o dia 28: todo mês tem o dia escolhido
SETTING_KEYS = ("delivery_day_enabled", "delivery_days_allowed", "delivery_prep_days_kit", "delivery_prep_days_food",
                "delivery_payment_buffer_days", "delivery_change_min_days")


# ---------------------------------------------------------------- configuração (/admin › Configurações › Dia de receber)


def allowed_days() -> list[int]:
    days = set()
    for raw in get_setting("delivery_days_allowed") or []:
        try:
            day = int(raw)
        except (TypeError, ValueError):
            continue
        if 1 <= day <= MAX_DAY:
            days.add(day)
    return sorted(days)


def enabled() -> bool:
    return bool(get_setting("delivery_day_enabled")) and bool(allowed_days())


def config() -> dict:
    return {
        "enabled": bool(get_setting("delivery_day_enabled")),
        "days": allowed_days(),
        "prep_days_kit": int(get_setting("delivery_prep_days_kit") or 0),
        "prep_days_food": int(get_setting("delivery_prep_days_food") or 0),
        "payment_buffer_days": int(get_setting("delivery_payment_buffer_days") or 0),
        "change_min_days": int(get_setting("delivery_change_min_days") or 0),
    }


def supports(kind: str, frequency_days: int | None = None) -> bool:
    """Box mensal e ração mensal ou a cada 60 dias. Ração quinzenal não tem dia do mês."""
    if kind == Subscription.Kind.KIT:
        return True
    return int(frequency_days or 30) in (30, 60)


def months_step(kind: str, frequency_days: int | None = None) -> int:
    return 2 if kind == Subscription.Kind.FOOD and int(frequency_days or 30) == 60 else 1


# ---------------------------------------------------------------- prazos


def calendar_days(business_days: int) -> int:
    """Dias úteis em dias corridos, com folga para fim de semana: 1→3, 3→5, 5→7, 6→10, 10→14."""
    business_days = max(0, int(business_days))
    if business_days == 0:
        return 0
    return business_days + 2 * math.ceil(business_days / 5)


def reserve_transit_days() -> int:
    return int(get_setting("shipping_reserve_eta_days") or 5)


def transit_days(cep: str | None, *, plan=None, items: list[tuple] | None = None) -> int:
    """Prazo do frete (dias úteis, já com a separação do Melhor Envio) da opção mais barata para o CEP.

    Box: volume da caixa (peso da caixa vazia). Ração: os itens. Sem Melhor Envio ou se ele falhar, vale o prazo do
    frete de reserva (Configurações › Frete).
    """
    digits = "".join(ch for ch in (cep or "") if ch.isdigit())
    if len(digits) == 8 and (plan is not None or items):
        from apps.logistics import shipping as me_shipping
        from apps.logistics.melhorenvio import MelhorEnvioError

        if me_shipping.enabled():
            try:
                options = me_shipping.quote(digits, items or [], box=plan)
            except MelhorEnvioError:
                options = []
            etas = [o.eta_days for o in options if o.eta_days]
            if options and etas:
                cheapest = options[0]
                return int(cheapest.eta_days or max(etas))
    return reserve_transit_days()


def first_extra_days(skus) -> int:
    """Dias úteis a mais só na PRIMEIRA entrega: ração sob demanda, comprada do fornecedor depois da venda.

    Nas entregas seguintes a compra ao fornecedor é feita com antecedência (regra do Felipe, 18/12/2026), então
    nada se soma. Usa apps.purchasing.on_demand.extra_days_for quando existe; senão SKU.supply_lead_days().
    """
    skus = [s for s in skus or [] if s is not None]
    if not skus:
        return 0
    try:
        from apps.purchasing.on_demand import extra_days_for
    except ImportError:
        extra_days_for = None
    if extra_days_for is not None:
        return int(extra_days_for(skus) or 0)
    days = [getattr(s, "supply_lead_days", None) for s in skus]
    days = [int(d() if callable(d) else d) for d in days if d not in (None, 0)]
    days = [d for d in days if d]
    return max(days) + 1 if days else 0


def prep_days(kind: str) -> int:
    key = "delivery_prep_days_kit" if kind == Subscription.Kind.KIT else "delivery_prep_days_food"
    return int(get_setting(key) or 0)


def offsets(kind: str, transit: int) -> dict:
    """Recuos fixos, em dias corridos, a partir do dia de receber."""
    ship = calendar_days(transit)
    prep_start = calendar_days(transit + prep_days(kind))
    billing = prep_start + int(get_setting("delivery_payment_buffer_days") or 0)
    return {"ship": ship, "prep": prep_start, "billing": billing}


def schedule(delivery: date, kind: str, transit: int) -> dict:
    off = offsets(kind, transit)
    return {"delivery_on": delivery, "ship_on": delivery - timedelta(days=off["ship"]),
            "prep_on": delivery - timedelta(days=off["prep"]), "billing_on": delivery - timedelta(days=off["billing"])}


def _on_day(year: int, month: int, day: int) -> date:
    return date(year, month, min(day, calendar.monthrange(year, month)[1]))


def _add_months(d: date, months: int, day: int) -> date:
    m = d.month - 1 + months
    return _on_day(d.year + m // 12, m % 12 + 1, day)


def first_delivery(day: int, kind: str, transit: int, *, not_before: date) -> date:
    """Primeiro dia `day` cuja cobrança ainda não passou (cobrança em `not_before` ou depois)."""
    off = offsets(kind, transit)["billing"]
    candidate = _on_day(not_before.year, not_before.month, day)
    while candidate - timedelta(days=off) < not_before:
        candidate = _add_months(candidate, 1, day)
    return candidate


def delivery_for_billing(sub: Subscription, billing: date) -> date | None:
    """Entrega prevista de um ciclo cobrado em `billing`: o dia de receber cujo cálculo dá a cobrança mais próxima.

    Robusto a meses curtos e a cobranças que o Asaas jogou um ou dois dias (ex.: vencimento no dia 30 em fevereiro).
    """
    if not sub.delivery_day:
        return None
    transit = sub.delivery_transit_days if sub.delivery_transit_days is not None else reserve_transit_days()
    off = offsets(sub.kind, transit)["billing"]
    target = billing + timedelta(days=off)
    candidates = [_add_months(target, delta, sub.delivery_day) for delta in (-1, 0, 1)]
    return min(candidates, key=lambda d: abs((d - target).days))


def apply_to_cycle(cycle, *, save: bool = True) -> None:
    """Grava no ciclo a entrega prevista e o dia de despacho (quando a assinatura tem dia de receber)."""
    sub = cycle.subscription
    if not sub.delivery_day or not cycle.billing_date:
        return
    delivery = delivery_for_billing(sub, cycle.billing_date)
    transit = sub.delivery_transit_days if sub.delivery_transit_days is not None else reserve_transit_days()
    plan = schedule(delivery, sub.kind, transit)
    cycle.expected_delivery_on = delivery
    cycle.ship_on = plan["ship_on"]
    if save:
        type(cycle).objects.filter(pk=cycle.pk).update(expected_delivery_on=delivery, ship_on=plan["ship_on"])


# ---------------------------------------------------------------- escolha no checkout


def options(kind: str, transit: int, *, frequency_days: int | None = None, today: date | None = None,
            first_extra: int = 0) -> dict:
    """Dias liberados com a primeira entrega prevista de cada um, para o checkout mostrar.

    `first_extra`: dias úteis a mais só na primeira entrega (ração sob demanda).
    """
    today = today or date.today()
    earliest = today + timedelta(days=calendar_days(first_extra))
    if not enabled() or not supports(kind, frequency_days):
        return {"enabled": False, "days": [], "transit_days": transit, "recommended": None}
    rows = []
    for day in allowed_days():
        delivery = first_delivery(day, kind, transit, not_before=earliest)
        plan = schedule(delivery, kind, transit)
        rows.append({"day": day, "first_delivery_on": delivery, "first_billing_on": plan["billing_on"],
                     "first_ship_on": plan["ship_on"], "charged_now": plan["billing_on"] <= today})
    recommended = min(rows, key=lambda r: r["first_delivery_on"])["day"] if rows else None
    return {"enabled": True, "days": rows, "transit_days": transit, "recommended": recommended,
            "offsets": offsets(kind, transit), "first_extra_days": first_extra}


def check_day(day, kind: str, frequency_days: int | None = None) -> int | None:
    """Valida o dia pedido no checkout. None = sem dia (recurso desligado, ração quinzenal ou app antigo)."""
    if day in (None, "", 0, "0"):
        return None
    if not enabled() or not supports(kind, frequency_days):
        return None
    try:
        day = int(day)
    except (TypeError, ValueError):
        raise DomainError("Dia de receber inválido.")
    if day not in allowed_days():
        raise DomainError(f"Escolha um dos dias de entrega disponíveis: {', '.join(map(str, allowed_days()))}.",
                          code="delivery_day_unavailable")
    return day


def first_billing(sub: Subscription, today: date | None = None) -> date:
    """Vencimento da primeira cobrança no Asaas: o do primeiro ciclo alinhado ao dia de receber."""
    today = today or date.today()
    if not sub.delivery_day:
        return today
    transit = sub.delivery_transit_days if sub.delivery_transit_days is not None else reserve_transit_days()
    extra = first_extra_days([sub.sku]) if sub.kind == Subscription.Kind.FOOD and sub.sku_id else 0
    delivery = first_delivery(sub.delivery_day, sub.kind, transit,
                              not_before=today + timedelta(days=calendar_days(extra)))
    return max(today, schedule(delivery, sub.kind, transit)["billing_on"])


# ---------------------------------------------------------------- troca do dia (Minha Vila e /admin)


def change_preview(sub: Subscription, day: int, today: date | None = None) -> dict:
    """Quando a próxima entrega cai no novo dia, sem duas cobranças muito próximas.

    A nova cobrança fica a pelo menos `delivery_change_min_days` de hoje e a pelo menos 2/3 do ciclo depois da
    última cobrança paga (20 dias no mensal, 40 no de 60 dias).
    """
    today = today or date.today()
    transit = sub.delivery_transit_days if sub.delivery_transit_days is not None else reserve_transit_days()
    step = months_step(sub.kind, sub.frequency_days)
    min_gap = 40 if step == 2 else 20
    last_paid = sub.cycles.filter(paid_at__isnull=False).order_by("-billing_date").values_list("billing_date", flat=True).first()
    not_before = today + timedelta(days=int(get_setting("delivery_change_min_days") or 0))
    if last_paid:
        not_before = max(not_before, last_paid + timedelta(days=min_gap))
    delivery = first_delivery(day, sub.kind, transit, not_before=not_before)
    plan = schedule(delivery, sub.kind, transit)
    return {"day": day, "next_delivery_on": delivery, "next_billing_on": plan["billing_on"], "next_ship_on": plan["ship_on"]}


def change_options(sub: Subscription) -> dict:
    if not enabled() or not supports(sub.kind, sub.frequency_days):
        return {"can_change": False, "days": []}
    can = sub.status in (Subscription.Status.ACTIVE, Subscription.Status.PAUSED) and not sub.cancel_requested_at
    days = [change_preview(sub, d) | {"current": d == sub.delivery_day} for d in allowed_days()] if can else []
    return {"can_change": can, "days": days,
            "pix_auto_warning": sub.pix_auto_active,
            "reason": "" if can else "O dia de receber pode ser trocado em assinaturas ativas ou pausadas."}


def _pending_payment(sub: Subscription):
    return (sub.payments.filter(status="PENDING", confirmed_at__isnull=True, due_date__isnull=False)
            .order_by("due_date").first())


def change_day(sub: Subscription, day, *, actor, admin: bool = False) -> dict:
    """Troca o dia de receber e leva a nova data ao Asaas.

    No Asaas, `nextDueDate` da assinatura vale só para a próxima cobrança AINDA NÃO GERADA (ele gera as cobranças
    com até 40 dias de antecedência). Por isso: se já existe a próxima cobrança pendente, mudamos o vencimento dela
    (POST /payments/{id}) e a assinatura passa a gerar as seguintes a partir do ciclo depois dela; se não existe,
    mudamos só o `nextDueDate`. Se o Asaas recusar, nada muda e o cliente vê o erro.
    """
    from django.db import transaction

    from apps.payments.asaas import AsaasError, get_client
    from apps.subscriptions.services import cutoff_for, log_event

    if not enabled() or not supports(sub.kind, sub.frequency_days):
        raise DomainError("Esta assinatura não tem dia de receber.")
    if sub.status not in (Subscription.Status.ACTIVE, Subscription.Status.PAUSED) or sub.cancel_requested_at:
        raise DomainError("O dia de receber pode ser trocado em assinaturas ativas ou pausadas.")
    try:
        day = int(day)
    except (TypeError, ValueError):
        raise DomainError("Dia de receber inválido.")
    if day not in allowed_days() and not (admin and 1 <= day <= MAX_DAY):
        raise DomainError(f"Escolha um dos dias de entrega disponíveis: {', '.join(map(str, allowed_days()))}.")
    if day == sub.delivery_day:
        return {"message": f"Você já recebe no dia {day}.", "changed": False}

    old_day = sub.delivery_day
    if sub.delivery_transit_days is None:
        sub.delivery_transit_days = transit_for_subscription(sub)
    preview = change_preview(sub, day)
    billing = preview["next_billing_on"]
    step = months_step(sub.kind, sub.frequency_days)
    pending = _pending_payment(sub)
    client = get_client()
    paused = sub.status == Subscription.Status.PAUSED
    try:
        if sub.asaas_subscription_id and not paused:
            if pending is not None:
                client.update_payment(pending.external_id, dueDate=billing.isoformat())
                following = _add_months(billing, step, billing.day)
                client.update_subscription(sub.asaas_subscription_id, nextDueDate=following.isoformat())
            else:
                client.update_subscription(sub.asaas_subscription_id, nextDueDate=billing.isoformat())
    except AsaasError as exc:
        log_event(sub, "delivery_day_change_failed", actor=actor, day=day, error=str(exc))
        raise_alert(OperationalAlert.Kind.PAYMENT, f"Troca do dia de receber recusada pelo Asaas: {sub.number}",
                    detail=f"Pedido: dia {old_day or '-'} → dia {day}. Erro do Asaas: {exc}. Nada foi alterado.",
                    obj=sub, dedupe_key=f"delivery-day-change:{sub.pk}")
        raise DomainError("Não conseguimos trocar o dia agora. Tente de novo mais tarde ou fale com a gente.",
                          code="provider_error", status_code=502) from exc

    with transaction.atomic():
        sub.delivery_day = day
        sub.next_billing_date = billing
        sub.save(update_fields=["delivery_day", "delivery_transit_days", "next_billing_date", "updated_at"])
        if pending is not None and not paused:
            type(pending).objects.filter(pk=pending.pk).update(due_date=billing)
            if pending.cycle_id:
                cycle = pending.cycle
                cycle.billing_date = billing
                cycle.cutoff_date = cutoff_for(billing)
                cycle.save(update_fields=["billing_date", "cutoff_date", "updated_at"])
                apply_to_cycle(cycle)
        log_event(sub, "delivery_day_changed", actor=actor, previous=old_day, day=day,
                  next_billing=billing.isoformat(), next_delivery=preview["next_delivery_on"].isoformat(),
                  moved_payment=pending.external_id if pending else "")
        audit(actor, "subscription_delivery_day_changed", sub, changes={"delivery_day": [old_day, day]})
    if sub.pix_auto_active:
        raise_alert(OperationalAlert.Kind.PAYMENT, f"Pix Automático pode precisar de nova autorização: {sub.number}",
                    detail="O dia de receber mudou e a data de cobrança foi alterada no Asaas. Confira se a "
                           "autorização do Pix Automático continua ativa.", obj=sub,
                    dedupe_key=f"pix-auto-day-change:{sub.pk}:{day}")
    when = preview["next_delivery_on"]
    message = (f"Pronto! Você passa a receber todo dia {day}. A próxima entrega está prevista até {when:%d/%m/%Y}"
               + ("." if paused else f", com cobrança em {billing:%d/%m/%Y}."))
    return {"message": message, "changed": True, **preview}


def transit_for_subscription(sub: Subscription) -> int:
    cep = (sub.shipping_address or {}).get("cep") or ""
    if sub.kind == Subscription.Kind.KIT:
        return transit_days(cep, plan=sub.plan)
    items = [(sub.sku, sub.quantity, sub.price_cents // max(sub.quantity, 1))] if sub.sku_id else []
    return transit_days(cep, items=items)


# ---------------------------------------------------------------- agenda da operação


def agenda(days_ahead: int = 45, today: date | None = None) -> dict:
    """Quantos boxes e rações sair por dia nas próximas semanas e quantos assinantes escolheram cada dia."""
    from apps.subscriptions.models import Cycle

    today = today or date.today()
    end = today + timedelta(days=days_ahead)
    by_ship: dict[date, dict] = {}
    seen_subs = set()

    def bump(d: date, kind: str, delivery: date | None):
        row = by_ship.setdefault(d, {"date": d, "kit": 0, "food": 0, "deliveries": set()})
        row[kind] += 1
        if delivery:
            row["deliveries"].add(delivery)

    # ciclos já criados (pagos ou aguardando) com despacho marcado
    for c in (Cycle.objects.filter(ship_on__gte=today - timedelta(days=7), ship_on__lte=end)
              .exclude(status__in=["canceled", "shipped", "delivered"]).select_related("subscription")):
        seen_subs.add((c.subscription_id, c.billing_date))
        bump(c.ship_on, c.subscription.kind, c.expected_delivery_on)
    # próximas entregas projetadas das assinaturas ativas
    subs = Subscription.objects.filter(delivery_day__isnull=False, status=Subscription.Status.ACTIVE,
                                       next_billing_date__isnull=False)
    counts: dict[int, dict] = {}
    for sub in subs:
        c = counts.setdefault(sub.delivery_day, {"day": sub.delivery_day, "kit": 0, "food": 0})
        c[sub.kind] += 1
        billing = sub.next_billing_date
        step = months_step(sub.kind, sub.frequency_days)
        while billing <= end:
            if (sub.pk, billing) not in seen_subs:
                delivery = delivery_for_billing(sub, billing)
                transit = sub.delivery_transit_days if sub.delivery_transit_days is not None else reserve_transit_days()
                ship = schedule(delivery, sub.kind, transit)["ship_on"]
                if today <= ship <= end:
                    bump(ship, sub.kind, delivery)
            billing = _add_months(billing, step, billing.day)
    rows = [{"date": r["date"], "kit": r["kit"], "food": r["food"],
             "deliveries": sorted(r["deliveries"])} for r in sorted(by_ship.values(), key=lambda r: r["date"])]
    without = Subscription.objects.filter(delivery_day__isnull=True, status=Subscription.Status.ACTIVE).count()
    return {"ship_days": rows, "by_day": sorted(counts.values(), key=lambda r: r["day"]),
            "without_day": without}
