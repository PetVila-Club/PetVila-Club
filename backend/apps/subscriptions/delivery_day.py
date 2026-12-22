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
                "delivery_payment_buffer_days", "delivery_change_min_days", "delivery_min_days_after_purchase")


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
        "min_days_after_purchase": int(get_setting("delivery_min_days_after_purchase") or 0),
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

    Box: a caixa fechada com o peso médio dos itens (a mesma cotação mostrada no checkout). Ração: os itens. Sem
    Melhor Envio ou se ele falhar, vale o prazo do frete de reserva (Configurações › Frete).
    """
    if plan is not None:
        from .box_shipping import cheapest_option

        option = cheapest_option(cep, plan)
        return int(option.eta_days) if option is not None and option.eta_days else reserve_transit_days()
    digits = "".join(ch for ch in (cep or "") if ch.isdigit())
    if len(digits) == 8 and items:
        from apps.logistics import shipping as me_shipping
        from apps.logistics.melhorenvio import MelhorEnvioError

        if me_shipping.enabled():
            try:
                options = me_shipping.quote(digits, items)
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
    transit = sub.delivery_transit_days if sub.delivery_transit_days is not None else reserve_transit_days()
    if ships_now(sub.kind) and cycle.number == 1:
        # 1ª entrega sai já, sem esperar o dia escolhido
        extra = first_extra_days([sub.sku]) if sub.kind == Subscription.Kind.FOOD and sub.sku_id else 0
        now = first_now_eta(sub.kind, transit, today=cycle.billing_date, first_extra=extra)
        delivery, plan = now["delivery_on"], {"ship_on": now["ship_on"]}
    else:
        delivery = delivery_for_billing(sub, cycle.billing_date)
        plan = schedule(delivery, sub.kind, transit)
    cycle.expected_delivery_on = delivery
    cycle.ship_on = plan["ship_on"]
    if save:
        type(cycle).objects.filter(pk=cycle.pk).update(expected_delivery_on=delivery, ship_on=plan["ship_on"])


# ---------------------------------------------------------------- escolha no checkout


def days_for_purchase(today: date | None = None) -> list[int]:
    """Dias que podem ser escolhidos numa compra feita hoje (regra do Felipe, 18/12/2026).

    O dia de receber vale a partir do mês seguinte e só pode ser um dia igual ou depois do dia da compra (mais a
    margem do /admin): quem compra no dia 18 escolhe o 20 ou o 25; quem compra até o dia 5 escolhe qualquer um.
    Quem compra depois do último dia liberado pode escolher qualquer dia, também a partir do mês seguinte.
    """
    today = today or date.today()
    margin = int(get_setting("delivery_min_days_after_purchase") or 0)
    days = [d for d in allowed_days() if d >= today.day + margin]
    return days or allowed_days()


def next_month_delivery(day: int, kind: str, transit: int, *, today: date, first_extra: int = 0,
                        months: int = 1) -> date:
    """Entrega no dia `day` do mês seguinte (ou do mês depois, se a cobrança daquele já passou)."""
    candidate = _add_months(today.replace(day=1), months, day)
    off = offsets(kind, transit)["billing"]
    earliest = today + timedelta(days=calendar_days(first_extra))
    while candidate - timedelta(days=off) < earliest:
        candidate = _add_months(candidate, 1, day)
    return candidate


def ships_now(kind: str) -> bool:
    """Decisão do Felipe (18/12/2026): box e ração não esperam o mês seguinte. A 1ª entrega sai já (em até 7 dias)
    e o dia escolhido vale a partir do mês seguinte."""
    return True


def first_now_eta(kind: str, transit: int, *, today: date, first_extra: int = 0) -> dict:
    """Primeira entrega que sai já: separação (+ fornecedor, se sob demanda) e frete, contados de hoje."""
    ship = today + timedelta(days=calendar_days(prep_days(kind) + first_extra))
    delivery = today + timedelta(days=calendar_days(prep_days(kind) + first_extra + transit))
    return {"ship_on": ship, "delivery_on": delivery}


def options(kind: str, transit: int, *, frequency_days: int | None = None, today: date | None = None,
            first_extra: int = 0) -> dict:
    """Dias que o cliente pode escolher hoje, com as datas de cada um, para o checkout mostrar.

    Box e ração: a 1ª entrega sai já e a 2ª cai no dia escolhido do mês seguinte (ração a cada 60 dias: dois meses
    depois). `first_extra`: dias úteis do fornecedor (ração sob demanda), só na 1ª entrega.
    """
    today = today or date.today()
    if not enabled() or not supports(kind, frequency_days):
        return {"enabled": False, "days": [], "transit_days": transit, "recommended": None}
    step = months_step(kind, frequency_days)
    now = first_now_eta(kind, transit, today=today, first_extra=first_extra) if ships_now(kind) else None
    rows = []
    for day in days_for_purchase(today):
        if now:
            nxt = next_month_delivery(day, kind, transit, today=today, months=step)
            plan = schedule(nxt, kind, transit)
            rows.append({"day": day, "first_delivery_on": now["delivery_on"], "first_ship_on": now["ship_on"],
                         "first_billing_on": today, "next_delivery_on": nxt, "next_billing_on": plan["billing_on"],
                         "charged_now": True})
        else:
            delivery = next_month_delivery(day, kind, transit, today=today, first_extra=first_extra)
            plan = schedule(delivery, kind, transit)
            rows.append({"day": day, "first_delivery_on": delivery, "first_billing_on": plan["billing_on"],
                         "first_ship_on": plan["ship_on"], "charged_now": plan["billing_on"] <= today})
    recommended = rows[0]["day"] if rows else None
    return {"enabled": True, "days": rows, "transit_days": transit, "recommended": recommended,
            "first_now": bool(now), "offsets": offsets(kind, transit), "first_extra_days": first_extra,
            "all_days": allowed_days()}


def check_day(day, kind: str, frequency_days: int | None = None, today: date | None = None) -> int | None:
    """Valida o dia pedido no checkout. None = sem dia (recurso desligado, ração quinzenal ou app antigo)."""
    if day in (None, "", 0, "0"):
        return None
    if not enabled() or not supports(kind, frequency_days):
        return None
    try:
        day = int(day)
    except (TypeError, ValueError):
        raise DomainError("Dia de receber inválido.")
    days = days_for_purchase(today)
    if day not in days:
        raise DomainError(f"Para uma compra feita hoje, escolha um destes dias: {', '.join(map(str, days))}.",
                          code="delivery_day_unavailable")
    return day


def _purchase_date(sub: Subscription) -> date:
    return sub.created_at.date() if sub.created_at else date.today()


def first_billing(sub: Subscription, today: date | None = None) -> date:
    """Vencimento da primeira cobrança no Asaas.

    Hoje, porque a 1ª entrega sai já; depois do pagamento, `realign_after_first` leva a cobrança seguinte para o dia
    escolhido do mês seguinte, e daí em diante o Asaas repete esse dia.
    """
    today = today or date.today()
    if not sub.delivery_day:
        return today
    if ships_now(sub.kind):
        return today
    transit = sub.delivery_transit_days if sub.delivery_transit_days is not None else reserve_transit_days()
    delivery = next_month_delivery(sub.delivery_day, sub.kind, transit, today=today)
    return max(today, schedule(delivery, sub.kind, transit)["billing_on"])


def aligned_second_billing(sub: Subscription, today: date | None = None) -> date | None:
    """Vencimento da 2ª cobrança, já alinhado ao dia escolhido (o mesmo que `realign_after_first` grava no Asaas).

    Serve para o aviso do 1º pagamento já mostrar a data certa, sem esperar o Asaas responder.
    """
    if not sub.delivery_day or not ships_now(sub.kind):
        return None
    if sub.accepted_terms.get("realigned"):
        return date.fromisoformat(sub.accepted_terms["realigned"])
    transit = sub.delivery_transit_days if sub.delivery_transit_days is not None else reserve_transit_days()
    step = months_step(sub.kind, sub.frequency_days)
    delivery = next_month_delivery(sub.delivery_day, sub.kind, transit, today=_purchase_date(sub), months=step)
    return max((today or date.today()) + timedelta(days=1), schedule(delivery, sub.kind, transit)["billing_on"])


def realign_after_first(sub: Subscription) -> str:
    """Depois da 1ª cobrança (paga no checkout), a próxima vence alinhada ao dia escolhido do mês seguinte.

    O Asaas gera as cobranças com até 40 dias de antecedência, então a 2ª normalmente já existe com o vencimento de
    um mês depois da compra: mudamos o vencimento dela e o `nextDueDate` da assinatura passa para o ciclo seguinte.
    """
    from apps.payments.asaas import AsaasError, get_client
    from apps.subscriptions.services import cutoff_for, log_event

    if not sub.delivery_day or not ships_now(sub.kind):
        return "noop"
    if sub.accepted_terms.get("realigned"):
        # Pix: a assinatura já nasceu alinhada; só devolve a data que o pagamento do 1º ciclo sobrescreveu
        aligned = date.fromisoformat(sub.accepted_terms["realigned"])
        if sub.next_billing_date != aligned:
            sub.next_billing_date = aligned
            sub.save(update_fields=["next_billing_date", "updated_at"])
        return "noop"
    transit = sub.delivery_transit_days if sub.delivery_transit_days is not None else reserve_transit_days()
    step = months_step(sub.kind, sub.frequency_days)
    delivery = next_month_delivery(sub.delivery_day, sub.kind, transit, today=_purchase_date(sub), months=step)
    billing = aligned_second_billing(sub)
    client = get_client()
    moved = ""
    try:
        if sub.asaas_subscription_id:
            pending = [p for p in client.list_subscription_payments(sub.asaas_subscription_id)
                       if p.get("status") == "PENDING" and p.get("dueDate")
                       and date.fromisoformat(p["dueDate"]) > date.today()]
            pending.sort(key=lambda p: p["dueDate"])
            if pending:
                moved = pending[0]["id"]
                if pending[0]["dueDate"] != billing.isoformat():
                    client.update_payment(moved, dueDate=billing.isoformat())
                client.update_subscription(sub.asaas_subscription_id,
                                           nextDueDate=_add_months(billing, step, billing.day).isoformat())
            else:
                client.update_subscription(sub.asaas_subscription_id, nextDueDate=billing.isoformat())
    except AsaasError as exc:
        log_event(sub, "delivery_day_realign_failed", error=str(exc))
        raise_alert(OperationalAlert.Kind.PAYMENT, f"Alinhar a 2ª cobrança ao dia de receber: {sub.number}",
                    detail=f"O Asaas recusou mudar o vencimento para {billing:%d/%m/%Y} (dia de receber {sub.delivery_day}). "
                           f"Erro: {exc}. Ajuste no painel do Asaas ou troque o dia pelo /admin.",
                    obj=sub, dedupe_key=f"delivery-day-realign:{sub.pk}")
        return "provider_error"
    from apps.payments.models import Payment

    local = Payment.objects.filter(external_id=moved).first() if moved else None
    if local is not None:
        Payment.objects.filter(pk=local.pk).update(due_date=billing)
        if local.cycle_id:
            cycle = local.cycle
            cycle.billing_date = billing
            cycle.cutoff_date = cutoff_for(billing)
            cycle.save(update_fields=["billing_date", "cutoff_date", "updated_at"])
            apply_to_cycle(cycle)
    sub.next_billing_date = billing
    sub.accepted_terms = {**sub.accepted_terms, "realigned": billing.isoformat()}
    sub.save(update_fields=["next_billing_date", "accepted_terms", "updated_at"])
    log_event(sub, "delivery_day_realigned", next_billing=billing.isoformat(), next_delivery=delivery.isoformat(),
              moved_payment=moved)
    return "realigned"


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
