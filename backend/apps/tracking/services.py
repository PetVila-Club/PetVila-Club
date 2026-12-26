"""Registro da origem dos visitantes e dos eventos de conversão.

Regra principal: nada aqui pode atrapalhar uma compra. As funções chamadas pelos fluxos de pedido, assinatura, pagamento
e cadastro (`capture`, `order_paid`, `cycle_paid`, `lead`, `registration`) rodam em savepoint, engolem qualquer erro e
não fazem chamada de rede. Quem fala com a Meta é o serviço de rotinas (dispatch.py), depois.
"""

from __future__ import annotations

import hmac
import logging
import re
from datetime import timedelta
from functools import wraps

from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from apps.backoffice.auth import is_team_member
from apps.core.services import get_setting
from apps.marketing.services import clean_visitor
from apps.visits.services import classify_source, clean_path, is_bot

from . import meta, products
from .models import Acquisition, Delivery, Event, MetaConfig, Touch, Visitor

logger = logging.getLogger(__name__)

VISITOR_HEADER = "X-PV-Visitor"
CONSENT_VERSION = "2026-12-26"
ATTRIBUTION_DAYS = 30   # sem nova origem, a anterior vale por este tempo
RAW_DAYS = 30           # IP, navegador e identificadores da Meta na conversão
VISITOR_DAYS = 90       # navegador que não volta
BROWSE_EVENT_DAYS = 90  # produto visto, busca, carrinho, checkout
CONVERSION_DAYS = 395   # compra, assinatura, cadastro (13 meses, como as visitas)

VIEW_CONTENT, SEARCH, ADD_TO_CART, INITIATE_CHECKOUT = "ViewContent", "Search", "AddToCart", "InitiateCheckout"
ADD_PAYMENT_INFO, PURCHASE, SUBSCRIBE = "AddPaymentInfo", "Purchase", "Subscribe"
LEAD, COMPLETE_REGISTRATION, RENEWAL = "Lead", "CompleteRegistration", "SubscriptionRenewal"
BROWSER_EVENTS = {VIEW_CONTENT, SEARCH, ADD_TO_CART, INITIATE_CHECKOUT}
CONVERSIONS = {ADD_PAYMENT_INFO, PURCHASE, SUBSCRIBE, LEAD, COMPLETE_REGISTRATION, RENEWAL}

_FBP_RE = re.compile(r"^fb\.\d\.\d{10,16}\.\d{1,20}$")
_FBC_RE = re.compile(r"^fb\.\d\.\d{10,16}\.[A-Za-z0-9_-]{5,500}$")
_CLICK_RE = re.compile(r"^[A-Za-z0-9_.-]{5,500}$")
_LIMITS = {"utm_source": 120, "utm_medium": 120, "utm_campaign": 120, "utm_content": 120, "utm_term": 120}


def enabled() -> bool:
    """Chave geral, no painel. Nasce desligada: sem ela, nem a origem das vendas é registrada."""
    return bool(get_setting("conversion_tracking_enabled"))


def safely(fn):
    """O fluxo de compra segue igual aconteça o que acontecer aqui dentro."""

    @wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            with transaction.atomic():
                if enabled():
                    return fn(*args, **kwargs)
        except Exception:  # noqa: BLE001
            logger.exception("Medição de conversões: falha em %s", fn.__name__)
        return None

    return wrapper


def text(raw, size: int) -> str:
    return (raw if isinstance(raw, str) else "").replace("\x00", "").strip()[:size]


def client_context(request) -> dict:
    from apps.orders.views import client_ip

    return {"client_ip": text(client_ip(request), 45), "user_agent": text(request.META.get("HTTP_USER_AGENT"), 500)}


# ------------------------------------------------------------------ visitante, origem e consentimento


def is_tester(cfg: MetaConfig, key) -> bool:
    """O link de teste só vale no modo Teste. Em produção, esse navegador volta a ser um visitante comum."""
    return bool(cfg.mode == MetaConfig.Mode.TEST and cfg.tester_key and isinstance(key, str) and hmac.compare_digest(cfg.tester_key.encode(), key.encode()))


def channel(cfg: MetaConfig, *, tester: bool) -> str:
    """Se este navegador (ou evento) fala com a Meta agora: "test", "live" ou "" (não).

    No modo Teste, só testadores. No modo Produção, só o que não nasceu em teste.
    """
    if cfg.mode == MetaConfig.Mode.TEST:
        return "test" if tester else ""
    return "live" if not tester and meta.live_allowed() else ""


def browser_config(key) -> dict:
    """O que a loja precisa saber. Só o ID do Pixel, que é público por natureza; nunca o token."""
    cfg = MetaConfig.load()
    tester = is_tester(cfg, key)
    where = channel(cfg, tester=tester) if enabled() else ""
    pixel = meta.credentials(cfg).pixel_id if where and cfg.pixel_enabled else ""
    return {"tracking": enabled(), "active": bool(pixel or (where and cfg.capi_enabled)), "pixel_id": pixel,
            "test": where == "test", "consent_version": CONSENT_VERSION}


def _click_ids(raw, now) -> dict:
    raw = raw if isinstance(raw, dict) else {}
    out = {k: v for k in ("fbclid", "gclid") if _CLICK_RE.match(v := text(raw.get(k), 500))}
    if _FBP_RE.match(fbp := text(raw.get("fbp"), 100)):
        out["fbp"] = fbp
    if _FBC_RE.match(fbc := text(raw.get("fbc"), 600)):
        out["fbc"] = fbc
    elif out.get("fbclid"):
        out["fbc"] = f"fb.1.{int(now.timestamp() * 1000)}.{out['fbclid']}"
    return out


def save_touch(request) -> None:
    """Guarda de onde o navegador veio e a escolha dele sobre cookies de marketing.

    Quem recusou fica só com a recusa registrada: sem origem, campanha ou identificador. A recusa vale mesmo com a
    medição desligada, para o que ainda estiver na fila não sair depois.
    """
    data = request.data if isinstance(request.data, dict) else {}
    visitor = clean_visitor(text(data.get("visitor"), 60))
    if not visitor or is_bot(request):
        return
    now = timezone.now()
    if not enabled() and (data.get("consent") != Visitor.Consent.DENIED
                          or not Visitor.objects.filter(visitor=visitor).exists()):
        return
    row, _ = Visitor.objects.get_or_create(visitor=visitor, defaults={"seen_at": now})
    row = Visitor.objects.select_for_update().get(pk=row.pk)
    row.seen_at = now
    row.tester = is_tester(MetaConfig.load(), data.get("test_key"))

    choice = data.get("consent")
    if choice in (Visitor.Consent.GRANTED, Visitor.Consent.DENIED) and choice != row.consent:
        row.consent, row.consent_at, row.consent_version = choice, now, CONSENT_VERSION
        if choice == Visitor.Consent.DENIED:
            _withdraw(row)

    if row.consent == Visitor.Consent.DENIED:
        row.save()
        return
    _apply_touch(row, data.get("touch"), now)
    if row.consent == Visitor.Consent.GRANTED:
        clicks = _click_ids(data.get("clicks"), now)
        if clicks.get("fbclid") and clicks["fbclid"] == row.fbclid and row.fbc:
            clicks.pop("fbc", None)  # mesmo clique: mantém o carimbo da primeira vez
        for key, value in clicks.items():
            setattr(row, key, value)
    row.save()


def _apply_touch(row: Visitor, raw, now) -> None:
    if not isinstance(raw, dict):
        return
    from urllib.parse import urlsplit

    new = {k: text(raw.get(k), size) for k, size in _LIMITS.items()}
    try:
        new["referrer"] = (urlsplit(text(raw.get("referrer"), 500)).hostname or "")[:120]
    except ValueError:
        new["referrer"] = ""
    new["landing"] = clean_path(text(raw.get("landing"), 300))
    source = classify_source(utm_source=new["utm_source"], utm_medium=new["utm_medium"],
                             referrer=f"https://{new['referrer']}" if new["referrer"] else "")
    expired = row.touched_at is None or row.touched_at < now - timedelta(days=ATTRIBUTION_DAYS)
    # Acesso direto não apaga a campanha que trouxe a pessoa dias antes.
    if source == "Direto" and not new["utm_campaign"] and not expired:
        return
    if expired:
        row.first_touch = {}
        for key in Touch.CLICK_IDS:
            setattr(row, key, "")
    for key, value in new.items():
        setattr(row, key, value)
    row.touched_at = now
    if not row.first_touch:
        row.first_touch = {**{k: v for k, v in new.items() if v}, "at": now.isoformat()}


def _withdraw(row: Visitor) -> None:
    """Recusou ou mudou de ideia: apaga origem e identificadores do navegador e cancela o que ainda não foi enviado.

    O pedido já feito guarda só o canal e a campanha, sem nada que ligue ao navegador."""
    for key in (*Touch.TOUCH, *Touch.CLICK_IDS):
        setattr(row, key, "")
    row.first_touch, row.touched_at = {}, None
    Acquisition.objects.filter(visitor=row.visitor).update(consent=False, client_ip="", user_agent="", fbclid="",
                                                           gclid="", fbp="", fbc="", visitor="", landing="",
                                                           referrer="", first_touch={}, page="")
    events = Event.objects.filter(visitor=row.visitor)
    _cancel(Delivery.objects.filter(event__in=events), "O cliente retirou o aceite de cookies de marketing.")
    events.update(consent=False, visitor="", page="")


def _cancel(deliveries, message: str) -> None:
    deliveries.exclude(status=Delivery.Status.SENT).update(
        status=Delivery.Status.SKIPPED, message=message, user_data={}, next_attempt_at=None, lease_until=None)


def _visitor_row(request) -> Visitor | None:
    visitor = clean_visitor(request.headers.get(VISITOR_HEADER))
    # Quem recusou é tratado como quem não tem registro: a venda acontece, a origem não é guardada.
    return Visitor.objects.filter(visitor=visitor).exclude(consent=Visitor.Consent.DENIED).first() if visitor else None


# ------------------------------------------------------------------ origem congelada na conversão


@safely
def capture(request, *, user=None, order=None, subscriptions=()) -> None:
    """Chamada junto da atribuição de campanhas: pedido, assinatura ou cadastro recém-criado."""
    row = _visitor_row(request)
    context = client_context(request)
    if order is not None:
        acq = _acquire(row, context, "/checkout", order=order)
        if order.status == order.Status.PENDING_PAYMENT:
            _payment_info(f"order.{order.pk}", acq, products.order_data(order), order.total_cents, order.user, order=order)
    elif subscriptions:
        for sub in subscriptions:
            page = f"/assinar/{sub.plan.code}" if sub.kind == sub.Kind.KIT else "/checkout"
            acq = _acquire(row, context, page, subscription=sub)
            if sub.status == sub.Status.PENDING:
                _payment_info(f"subscription.{sub.pk}", acq,
                              products.subscription_data(sub, "subscription_initial"),
                              sub.price_cents + sub.shipping_cents, sub.user, subscription=sub)
    elif user is not None:
        _acquire(row, context, "/criar-conta", signup=user)


def _acquire(row: Visitor | None, context: dict, page: str, **target) -> Acquisition | None:
    if row is None:
        return None
    now = timezone.now()
    consent = row.consent == Visitor.Consent.GRANTED
    data: dict = {"page": page, "visitor": row.visitor, "consent": consent, "tester": row.tester}
    if row.touched_at and row.touched_at >= now - timedelta(days=ATTRIBUTION_DAYS):
        data.update({k: getattr(row, k) for k in Touch.TOUCH}, first_touch=row.first_touch)
        data["source"] = classify_source(utm_source=row.utm_source, utm_medium=row.utm_medium,
                                         referrer=f"https://{row.referrer}" if row.referrer else "")
    if consent:
        data.update({k: getattr(row, k) for k in Touch.CLICK_IDS}, **context)
    acq, _ = Acquisition.objects.update_or_create(**target, defaults=data)
    return acq


def _payment_info(key: str, acq, data, value_cents, user, **refs) -> None:
    _record(ADD_PAYMENT_INFO, f"pv.payinfo.{key}", acq=acq, data=data, value_cents=value_cents, user=user, **refs)


# ------------------------------------------------------------------ eventos


def _matching(source, user=None, *, email: str = "", phone: str = "", technical: bool = True) -> dict:
    data = {"email": user.email if user else email, "phone": user.phone if user else phone,
            "user_id": user.pk if user else None, "visitor": source.visitor}
    if technical:
        data.update(client_ip=source.client_ip, user_agent=source.user_agent, fbp=source.fbp, fbc=source.fbc)
    return meta.user_data(**data)


def _record(name: str, event_id: str, *, acq, data: dict, value_cents=None, user=None, matching=None, page=None,
            origin=Event.Origin.SERVER, **refs) -> Event | None:
    """Grava o evento uma vez só (event_id único) e, se for o caso, põe o envio na fila.

    Sem o aceite, o evento nem é gravado: os números do painel vêm dos pedidos e pagamentos, não daqui."""
    if not (acq and acq.consent):
        return None
    tester = acq.tester
    if user is not None and not tester and is_team_member(user):
        return None  # compra de alguém da equipe não vira resultado de anúncio
    try:
        with transaction.atomic():
            event = Event.objects.create(
                event_id=event_id, name=name, origin=origin, occurred_at=timezone.now(), data=data,
                vertical=data.get("business_vertical", ""), purchase_type=data.get("purchase_type", ""),
                value_cents=value_cents, page=(page if page is not None else acq.page) or "",
                visitor=acq.visitor, consent=True, tester=tester, **refs)
    except IntegrityError:
        return None  # já registrado: webhook repetido, página recarregada, clique duplo
    _queue(event, matching if matching is not None else lambda: _matching(acq, user))
    return event


def _queue(event: Event, matching) -> None:
    cfg = MetaConfig.load()
    where = channel(cfg, tester=event.tester)
    if not cfg.capi_enabled or not where or (event.name == RENEWAL and not cfg.send_renewals):
        return
    Delivery.objects.create(event=event, test=where == "test", next_attempt_at=event.occurred_at,
                            user_data=matching() if callable(matching) else matching)


# ------------------------------------------------------------------ cancelamento e estorno

_REVERSED = ("REFUND", "CHARGEBACK", "DELETED")


def paid_cents(payment) -> int:
    return payment.paid_value_cents or payment.value_cents


def net_cents(payment) -> int:
    """O que ficou com a loja: valor pago menos estornos. Estorno total, contestação ou cobrança desfeita = zero."""
    if payment.status.startswith(_REVERSED):
        return 0
    return max(0, paid_cents(payment) - payment.refunded_cents)


def still_counts(event: Event) -> bool:
    """Conferido na hora de mandar (Pixel e Conversions API). Cancelado ou estornado por inteiro antes disso: não vai.
    Estorno parcial antes do envio: vai o valor que ficou com a loja. Depois de enviado, a Meta não oferece ajuste."""
    order, payment, sub = event.order, event.payment, event.subscription
    if order and order.status in (order.Status.CANCELED, order.Status.REFUNDED):
        return False
    if event.name == SUBSCRIBE and sub and sub.status == sub.Status.CANCELED:
        return False
    if payment:
        net = net_cents(payment)
        if not net:
            return False
        if event.value_cents is not None:
            event.value_cents = net
    return True


# ------------------------------------------------------------------ conversões confirmadas no servidor


@safely
def order_paid(order, payment) -> None:
    """Compra avulsa com pagamento confirmado. Pedido pago só com crédito da loja não é receita nova."""
    if payment is None:
        return
    acq = Acquisition.objects.filter(order=order).first()
    _record(PURCHASE, f"pv.purchase.order.{order.pk}", acq=acq, data=products.order_data(order), user=order.user,
            value_cents=paid_cents(payment), order=order, payment=payment)


@safely
def cycle_paid(sub, cycle, payment, *, first: bool) -> None:
    """1º pagamento: Purchase com o valor pago e, no box do Club, Subscribe SEM valor (senão a receita conta duas vezes).

    Os pagamentos seguintes são renovação: nunca Purchase, nunca assinante novo.
    """
    acq = Acquisition.objects.filter(subscription=sub).first()
    value = paid_cents(payment)
    refs = {"user": sub.user, "subscription": sub, "payment": payment}
    if not first:
        data = {**products.subscription_data(sub, "subscription_renewal"), "order_id": cycle.code}
        _record(RENEWAL, f"pv.renewal.cycle.{cycle.pk}", acq=acq, data=data, value_cents=value,
                matching=(lambda: _matching(acq, sub.user, technical=False)), **refs)
        return
    data = {**products.subscription_data(sub, "subscription_initial"), "order_id": cycle.code}
    _record(PURCHASE, f"pv.purchase.subscription.{sub.pk}", acq=acq, data=data, value_cents=value, **refs)
    if sub.kind == sub.Kind.KIT:
        _record(SUBSCRIBE, f"pv.subscribe.{sub.pk}", acq=acq, data=data, **refs)


class _Live:
    """Origem lida na hora do pedido, para eventos que não têm conversão guardada (contato deixado, navegação)."""

    def __init__(self, row: Visitor | None, context: dict, page: str):
        self.visitor = row.visitor if row else ""
        self.consent = bool(row and row.consent == Visitor.Consent.GRANTED)
        self.tester = bool(row and row.tester)
        self.page = page
        self.fbp, self.fbc = (row.fbp, row.fbc) if row else ("", "")
        self.client_ip, self.user_agent = context["client_ip"], context["user_agent"]


@safely
def lead(request, key: str, *, email: str, phone: str = "", interest: str = "", page: str = "", plan: str = "") -> None:
    """Contato deixado no convite, no "Faça parte da Vila" ou na lista de espera."""
    source = _Live(_visitor_row(request), client_context(request), clean_path(page))
    data = {"content_category": interest or "contato"}
    if plan:
        data.update(business_vertical="club", plan_id=plan)
    _record(LEAD, f"pv.lead.{key}", acq=source, data=data, matching=lambda: _matching(source, email=email, phone=phone))


@safely
def registration(user) -> None:
    acq = Acquisition.objects.filter(signup=user).first()
    _record(COMPLETE_REGISTRATION, f"pv.registration.{user.pk}", acq=acq, data={"status": "completed"}, user=user)


# ------------------------------------------------------------------ eventos de navegação

_EVENT_ID_RE = re.compile(r"^[A-Za-z0-9-]{16,40}$")
_PRIVATE_SEARCH_RE = re.compile(r"@|\d{8,}|\d{3}[.\s-]\d{3}")


def _browser_data(event: dict, user) -> tuple[dict, int | None] | None:
    """O navegador diz o que aconteceu; nome, código e preço saem do banco."""
    from apps.catalog.models import SKU, Category
    from apps.orders.pricing import is_member, unit_price
    from apps.plans.models import Plan

    name = event.get("name")
    if name == SEARCH:
        term = " ".join(text(event.get("search"), 80).split()).lower()
        if len(term) < 2 or _PRIVATE_SEARCH_RE.search(term):
            return None  # e-mail, telefone ou CPF digitado na busca não sai daqui
        return {"business_vertical": "store", "search_string": term}, None
    if event.get("plan") is not None:
        plans = Plan.objects.filter(is_active=True)
        if event["plan"] == "*" and name == VIEW_CONTENT:
            plans = list(plans)
            if not plans:
                return None
            ids = [products.plan_content_id(p.code) for p in plans]
            return {"business_vertical": "club", "content_type": "product", "content_ids": ids,
                    "contents": [{"id": i, "quantity": 1} for i in ids], "content_name": "Planos do Club"}, None
        plan = plans.filter(code=text(event["plan"], 50)).first()
        return (products.plan_data(plan), None) if plan and name in (VIEW_CONTENT, INITIATE_CHECKOUT) else None

    wanted = {}
    items = event.get("items")
    for item in (items if isinstance(items, list) else [])[:50]:
        if isinstance(item, dict) and type(item.get("sku_id")) is int and 0 < item["sku_id"] < 2**62:
            qty = item.get("quantity")
            wanted[item["sku_id"]] = min(max(qty, 1), 50) if type(qty) is int else 1
    member = bool(user) and is_member(user)
    found = SKU.objects.select_related("product").filter(
        Category.store_visible_q("product__category__"), pk__in=wanted, price_cents__isnull=False,
        product__is_active=True)
    rows = [(sku, wanted[sku.pk], unit_price(sku, member)) for sku in found]
    if not rows:
        return None
    value = sum(qty * price for _sku, qty, price in rows)
    if name in (VIEW_CONTENT, ADD_TO_CART):
        sku, qty, price = rows[0]
        return products.sku_data(sku, price_cents=price, quantity=qty), qty * price
    ids = [products.sku_content_id(sku.pk) for sku, _q, _p in rows]
    return {"business_vertical": "store", "content_type": "product", "content_ids": ids,
            "contents": [{"id": i, "quantity": q, "item_price": round(p / 100, 2)}
                         for i, (_s, q, p) in zip(ids, rows)],
            "num_items": sum(q for _s, q, _p in rows)}, value


def browser_event(request) -> Event | None:
    """Evento de navegação. Só existe com o aceite do visitante; devolve o que o Pixel deve disparar."""
    data = request.data if isinstance(request.data, dict) else {}
    visitor = clean_visitor(text(data.get("visitor"), 60))
    name, event_id = data.get("name"), text(data.get("event_id"), 60)
    if name not in BROWSER_EVENTS or not visitor or is_bot(request) or not _EVENT_ID_RE.match(event_id):
        return None
    row = Visitor.objects.filter(visitor=visitor, consent=Visitor.Consent.GRANTED).first()
    if row is None or not channel(MetaConfig.load(), tester=row.tester):
        return None
    user = request.user if request.user.is_authenticated else None
    built = _browser_data(data, user)
    if built is None:
        return None
    source = _Live(row, client_context(request), clean_path(text(data.get("page"), 300)))
    now = timezone.now()
    event = _record(name, f"pv.web.{event_id}", acq=source, data=built[0], value_cents=built[1], user=user,
                    origin=Event.Origin.BROWSER)
    if event is not None and data.get("pixel") is True:
        Event.objects.filter(pk=event.pk).update(browser_at=now)
    return event


def pixel_payload(event: Event) -> dict:
    data = dict(event.data)
    if event.value_cents is not None:
        data.update(value=round(event.value_cents / 100, 2), currency="BRL")
    return {"name": event.name, "event_id": event.event_id, "data": data}


def _waiting(visitor: str):
    """Conversões feitas no servidor que o Pixel deste navegador ainda não disparou."""
    since = timezone.now() - timedelta(hours=24)
    return Event.objects.filter(visitor=visitor, origin=Event.Origin.SERVER, consent=True, browser_at__isnull=True,
                                occurred_at__gte=since).exclude(name=RENEWAL) \
        .select_related("order", "payment", "subscription").order_by("occurred_at", "pk")


def waiting_conversions(raw_visitor) -> list[dict]:
    visitor = clean_visitor(text(raw_visitor, 60))
    if not visitor:
        return []
    row = Visitor.objects.filter(visitor=visitor, consent=Visitor.Consent.GRANTED).first()
    if row is None or not channel(MetaConfig.load(), tester=row.tester):
        return []
    return [pixel_payload(e) for e in _waiting(visitor)[:20] if still_counts(e)]


def claim_conversions(raw_visitor, ids) -> list[str]:
    """Reserva para este disparo. Duas abas abertas pedem ao mesmo tempo e só uma recebe cada evento."""
    visitor = clean_visitor(text(raw_visitor, 60))
    ids = [i for i in ids[:20] if isinstance(i, str)] if isinstance(ids, list) else []
    if not visitor or not ids:
        return []
    now = timezone.now()
    return [i for i in ids if _waiting(visitor).filter(event_id=i).order_by().update(browser_at=now)]


# ------------------------------------------------------------------ retenção e LGPD


def forget_user(user) -> None:
    """Cadastro excluído ou anonimizado: some tudo o que ligava a pessoa ao navegador ou à Meta."""
    from apps.marketing.models import Lead as MarketingLead

    mine = Q(order__user=user) | Q(subscription__user=user)
    acquisitions = Acquisition.objects.filter(mine | Q(signup=user))
    visitors = set(acquisitions.exclude(visitor="").values_list("visitor", flat=True))
    visitors |= set(MarketingLead.objects.filter(user=user).exclude(visitor="").values_list("visitor", flat=True))
    events = Event.objects.filter(mine | Q(payment__user=user) | Q(visitor__in=visitors)
                                  | Q(event_id=f"pv.registration.{user.pk}"))
    _cancel(Delivery.objects.filter(event__in=events), "Cadastro removido a pedido do cliente.")
    events.update(visitor="", consent=False, page="")
    Visitor.objects.filter(visitor__in=visitors).delete()
    acquisitions.filter(signup=user).delete()
    acquisitions.update(visitor="", consent=False, client_ip="", user_agent="", fbclid="", gclid="", fbp="", fbc="",
                        landing="", referrer="", first_touch={})


def purge_old() -> None:
    from .dispatch import forget_failed

    forget_failed()
    now = timezone.now()
    raw = now - timedelta(days=RAW_DAYS)
    Acquisition.objects.filter(created_at__lt=raw).exclude(client_ip="", user_agent="", fbclid="", fbp="", fbc="") \
        .update(client_ip="", user_agent="", fbclid="", fbp="", fbc="")
    Acquisition.objects.filter(created_at__lt=now - timedelta(days=VISITOR_DAYS)).exclude(gclid="").update(gclid="")
    Visitor.objects.filter(seen_at__lt=now - timedelta(days=VISITOR_DAYS)).delete()
    Event.objects.filter(name__in=BROWSER_EVENTS, occurred_at__lt=now - timedelta(days=BROWSE_EVENT_DAYS)).delete()
    old = now - timedelta(days=CONVERSION_DAYS)
    Event.objects.filter(occurred_at__lt=old).delete()
    # Com o pedido fica só o canal e a campanha; o que liga ao navegador sai.
    Acquisition.objects.filter(created_at__lt=old).exclude(visitor="", landing="", referrer="", page="") \
        .update(visitor="", landing="", referrer="", page="", first_touch={})
