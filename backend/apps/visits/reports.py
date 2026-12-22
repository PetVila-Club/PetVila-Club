"""Números da tela Visitas e funil (/admin/funil). Conta pessoas (navegadores), não cliques."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, time, timedelta

from django.db.models import Count, Min, Q
from django.db.models.functions import TruncDate
from django.utils import timezone

from apps.catalog.models import SKU, Product
from apps.marketing.models import Lead
from apps.orders.models import Order
from apps.orders.pricing import unit_price
from apps.subscriptions.models import Subscription

from .models import Visit, VisitEvent, VisitorCart

Kind = VisitEvent.Kind
ABANDONED_AFTER = timedelta(hours=1)
CART_LIMIT = 300
PERIODS = (1, 7, 30, 90)

STORE_STEPS = [("visited", "Entraram no site"), ("product", "Viram um produto"), ("cart", "Puseram no carrinho"),
               ("checkout", "Abriram o checkout"), ("order", "Fizeram o pedido"), ("paid", "Pagaram")]
CLUB_STEPS = [("visited", "Entraram no site"), ("club", "Viram a página do Club"), ("subscribe", "Abriram a assinatura"),
              ("subscribed", "Confirmaram a assinatura"), ("paid", "Pagaram")]
_LOST_ORDERS = [Order.Status.CANCELED, Order.Status.REFUNDED]


def _window(days: int):
    today = timezone.localdate()
    first = today - timedelta(days=days - 1)
    tz = timezone.get_current_timezone()
    start = datetime.combine(first, time.min, tzinfo=tz)
    return first, today, start, datetime.combine(today + timedelta(days=1), time.min, tzinfo=tz)


def _events(start, end):
    return VisitEvent.objects.filter(created_at__gte=start, created_at__lt=end, visit__internal=False)


def _visits(start, end):
    return Visit.objects.filter(started_at__gte=start, started_at__lt=end, internal=False)


def _purchases(start, end) -> list[dict]:
    """Pedidos e assinaturas ligados a uma visita, com o que já foi pago."""
    rows = []
    events = _events(start, end).filter(Q(order__isnull=False) | Q(subscription__isnull=False)) \
        .select_related("visit", "order", "subscription")
    for e in events:
        if e.order_id:
            paid = e.order.paid_at is not None and e.order.status not in _LOST_ORDERS
            cents = e.order.total_cents
        else:
            paid = e.subscription.started_at is not None
            cents = e.subscription.price_cents + e.subscription.shipping_cents
        rows.append({"visitor": e.visit.visitor, "kind": e.kind, "paid": paid, "cents": cents if paid else 0,
                     "day": timezone.localtime(e.created_at).date()})
    return rows


def _steps(steps, reached: dict[str, set]) -> list[dict]:
    """Quem chegou a um passo conta nos anteriores (ex.: carrinho montado ontem e checkout aberto hoje)."""
    out, later = [], set()
    for key, label in reversed(steps):
        later = later | reached.get(key, set())
        out.append({"key": key, "label": label, "people": len(later)})
    out.reverse()
    for prev, step in zip(out, out[1:]):
        step["rate"] = round(step["people"] / prev["people"], 4) if prev["people"] else None
    return out


def _sources(start, end, everyone: set, purchases, carted: set) -> list[dict]:
    """Cada pessoa conta uma vez, pela primeira origem conhecida no período (acesso direto só se não houver outra)."""
    source: dict[str, str] = {}
    for visitor, name in _visits(start, end).order_by("started_at").values_list("visitor", "source"):
        if source.get(visitor, "Direto") == "Direto":
            source[visitor] = name
    rows: dict = defaultdict(lambda: {"people": 0, "cart": 0, "buyers": 0, "revenue_cents": 0})
    buyers = {p["visitor"] for p in purchases if p["paid"]}
    for visitor in everyone:
        row = rows[source.get(visitor, "Direto")]
        row["people"] += 1
        row["cart"] += visitor in carted
        row["buyers"] += visitor in buyers
    for p in purchases:
        rows[source.get(p["visitor"], "Direto")]["revenue_cents"] += p["cents"]
    return sorted(({"source": k, **v} for k, v in rows.items()), key=lambda r: (-r["people"], r["source"]))


def _products(start, end) -> list[dict]:
    rows = list(_events(start, end).filter(product__isnull=False).values("product_id").annotate(
        views=Count("id", filter=Q(kind=Kind.PRODUCT)),
        people=Count("visit__visitor", distinct=True, filter=Q(kind=Kind.PRODUCT)),
        cart=Count("visit__visitor", distinct=True, filter=Q(kind=Kind.CART)),
    ).order_by("-people", "-cart", "product_id")[:15])
    names = dict(Product.objects.filter(pk__in=[r["product_id"] for r in rows]).values_list("pk", "name"))
    return [{"id": r["product_id"], "name": names.get(r["product_id"], "—"), "views": r["views"], "people": r["people"],
             "cart": r["cart"]} for r in rows]


def _pages(start, end) -> list[dict]:
    return list(_events(start, end).exclude(path="").exclude(kind=Kind.PRODUCT).values("path").annotate(
        views=Count("id"), people=Count("visit__visitor", distinct=True)).order_by("-people", "-views", "path")[:15])


def _abandoned(start, end, now) -> dict:
    carts = VisitorCart.objects.filter(internal=False, active_at__gte=start, active_at__lt=end)
    open_carts = carts.filter(status=VisitorCart.Status.OPEN)
    rows = list(open_carts.filter(active_at__lt=now - ABANDONED_AFTER).select_related("user").order_by("-active_at"))
    # Terminou a compra em outro aparelho ou navegador: não é abandono.
    user_ids = {c.user_id for c in rows if c.user_id}
    bought = defaultdict(list)
    for uid, at in Order.objects.filter(user_id__in=user_ids).values_list("user_id", "created_at"):
        bought[uid].append(at)
    rows = [c for c in rows if not any(at >= c.created_at for at in bought.get(c.user_id, []))]

    skus = {s.pk: s for s in SKU.objects.select_related("product").filter(
        pk__in={i["sku_id"] for c in rows for i in c.items})}
    leads = {}
    for lead in Lead.objects.filter(visitor__in=[c.visitor for c in rows if not c.user_id]).order_by("created_at"):
        leads[lead.visitor] = lead
    out, total = [], 0
    for cart in rows:
        items, value = [], 0
        for item in cart.items:
            sku = skus.get(item["sku_id"])
            if sku is None:
                continue
            cents = unit_price(sku, False) * item["quantity"] if sku.price_cents is not None else 0
            value += cents
            items.append({"name": sku.display_name, "quantity": item["quantity"], "recurring": item["recurring"],
                          "total_cents": cents})
        total += value
        if len(out) < CART_LIMIT:
            out.append({"id": cart.pk, "items": items, "value_cents": value, "created_at": cart.created_at,
                        "active_at": cart.active_at, "reached_checkout": cart.checkout_at is not None,
                        "contact": _contact(cart, leads.get(cart.visitor))})
    ordered = carts.filter(status=VisitorCart.Status.ORDERED).count()
    closed = len(rows) + ordered
    return {"count": len(rows), "value_cents": total, "rate": round(len(rows) / closed, 4) if closed else None,
            "with_contact": sum(1 for c in rows if c.user_id or c.visitor in leads),
            "active_now": open_carts.filter(active_at__gte=now - ABANDONED_AFTER).count(), "rows": out}


def _contact(cart, lead) -> dict | None:
    if cart.user:
        u = cart.user
        return {"name": u.full_name, "email": u.email, "phone": u.phone, "customer_id": u.pk,
                "marketing_opt_in": u.marketing_opt_in}
    if lead:
        return {"name": lead.name, "email": lead.email, "phone": lead.phone, "customer_id": lead.user_id,
                "marketing_opt_in": lead.email_opt_in or lead.whatsapp_opt_in}
    return None


def funnel_report(days: int) -> dict:
    now = timezone.now()
    first, last, start, end = _window(days)
    visits, events = _visits(start, end), _events(start, end)
    reached: dict[str, set] = defaultdict(set)
    for visitor, kind in events.values_list("visit__visitor", "kind").distinct().order_by():
        reached[kind].add(visitor)
    everyone = set(visits.values_list("visitor", flat=True)).union(*reached.values())
    purchases = _purchases(start, end)
    store = {**{k: reached[k] for k in ("product", "cart", "checkout")}, "visited": everyone,
             "order": {p["visitor"] for p in purchases if p["kind"] == Kind.ORDER},
             "paid": {p["visitor"] for p in purchases if p["kind"] == Kind.ORDER and p["paid"]}}
    club = {"visited": everyone, "club": reached["club"], "subscribe": reached["subscribe"],
            "subscribed": {p["visitor"] for p in purchases if p["kind"] == Kind.SUBSCRIBED},
            "paid": {p["visitor"] for p in purchases if p["kind"] == Kind.SUBSCRIBED and p["paid"]}}
    buyers = {p["visitor"] for p in purchases if p["paid"]}

    people_by_day: dict = defaultdict(set)
    day_rows = events.annotate(day=TruncDate("created_at")).values_list("day", "visit__visitor").distinct().order_by()
    for day, visitor in day_rows:
        people_by_day[day].add(visitor)
    buyers_by_day: dict = defaultdict(set)
    for p in purchases:
        if p["paid"]:
            buyers_by_day[p["day"]].add(p["visitor"])
    daily = [{"day": d.isoformat(), "people": len(people_by_day[d]), "buyers": len(buyers_by_day[d])}
             for d in (first + timedelta(days=i) for i in range(days))]

    since = Visit.objects.aggregate(at=Min("started_at"))["at"]
    before = None
    prev_start = start - timedelta(days=days)
    if since and since <= prev_start and days > 1:
        before = _events(prev_start, start).values("visit__visitor").distinct().count()
    paid_orders = Order.objects.filter(created_at__gte=start, created_at__lt=end, paid_at__isnull=False) \
        .exclude(status__in=_LOST_ORDERS)
    paid_subs = Subscription.objects.filter(created_at__gte=start, created_at__lt=end, started_at__isnull=False)
    linked = events.filter(Q(order__in=paid_orders) | Q(subscription__in=paid_subs)).count()
    devices = dict(visits.values_list("device").annotate(n=Count("visitor", distinct=True)).order_by())
    return {
        "days": days, "from": first, "to": last, "measuring_since": since,
        "kpis": {"people": len(everyone), "people_before": before, "visits": visits.count(),
                 "page_views": events.exclude(path="").count(), "buyers": len(buyers),
                 "conversion": round(len(buyers) / len(everyone), 4) if everyone else None},
        # Vendas do período sem visita ligada (bloqueador no navegador, equipe ou compra anterior à medição).
        "sales": {"total": paid_orders.count() + paid_subs.count(),
                  "unlinked": paid_orders.count() + paid_subs.count() - linked},
        "daily": daily,
        "store_funnel": _steps(STORE_STEPS, store), "club_funnel": _steps(CLUB_STEPS, club),
        "sources": _sources(start, end, everyone, purchases, reached["cart"]),
        "products": _products(start, end), "pages": _pages(start, end),
        "devices": [{"device": k or "outro", "people": v} for k, v in sorted(devices.items(), key=lambda x: -x[1])],
        "carts": _abandoned(start, end, now),
    }
