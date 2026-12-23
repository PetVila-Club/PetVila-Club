"""Registro das visitas (chamado só pelo endpoint público, que engole qualquer erro)."""

from __future__ import annotations

import re
from datetime import timedelta
from urllib.parse import urlsplit

from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.backoffice.auth import is_team_member
from apps.marketing.services import clean_visitor, device_of

from .models import Visit, VisitEvent, VisitorCart

Kind = VisitEvent.Kind
MAX_EVENTS = 20
MAX_ITEMS = 50
KEEP_DAYS = 395  # 13 meses: dá para comparar com o mesmo mês do ano anterior
_BOT_RE = re.compile(r"bot|crawl|spider|slurp|preview|headless|lighthouse|facebookexternalhit|curl|python|monitor", re.I)

_SOURCES = [
    ("Instagram", ("instagram", "ig")), ("Facebook", ("facebook", "fb", "messenger")), ("TikTok", ("tiktok",)),
    ("WhatsApp", ("whatsapp", "wa.me")), ("YouTube", ("youtube", "youtu.be")), ("Google", ("google",)),
    ("Bing", ("bing",)), ("E-mail", ("email", "e-mail", "newsletter")),
]
# Voltar do pagamento ou navegar entre os próprios endereços não é uma origem.
_OWN_HOSTS = ("petvilaclub.com.br", "asaas.com", "localhost", "127.0.0.1")


def is_bot(request) -> bool:
    ua = request.META.get("HTTP_USER_AGENT") or ""
    return not ua or bool(_BOT_RE.search(ua))


def _named(value: str) -> str:
    parts = set(re.split(r"[^a-z0-9]+", value))
    for name, keys in _SOURCES:
        if any(k in parts or (len(k) > 4 and k in value) for k in keys):
            return name
    return ""


def _host_in(host: str, domains) -> bool:
    return any(host == d or host.endswith("." + d) for d in domains)


def classify_source(*, utm_source: str = "", utm_medium: str = "", referrer: str = "", user_agent: str = "") -> str:
    """UTM vale mais que o site anterior, que vale mais que o aplicativo (Instagram e TikTok não mandam o site)."""
    utm_source, utm_medium = utm_source.strip().lower(), utm_medium.strip().lower()
    if utm_medium == "qr":
        return "QR Code"
    if utm_source:
        return _named(utm_source) or utm_source[:60]
    try:
        host = (urlsplit(referrer).hostname or "").lower()
    except ValueError:
        host = ""
    if host and not _host_in(host, _OWN_HOSTS):
        return _named(host) or host.removeprefix("www.")[:60]
    ua = user_agent.lower()
    if "instagram" in ua:
        return "Instagram"
    if "fban" in ua or "fbav" in ua:
        return "Facebook"
    if "tiktok" in ua or "musical_ly" in ua:
        return "TikTok"
    return "Direto"


def clean_path(raw) -> str:
    """Só o caminho, sem parâmetros; o número do pedido e as telas da conta não são guardados."""
    path = str(raw or "").split("?")[0].split("#")[0].strip()
    if not path.startswith("/") or path.startswith("//"):
        return ""
    path = path.rstrip("/") or "/"
    for private in ("/pedido", "/minha-vila", "/pagamento-simulado"):
        if path == private or path.startswith(private + "/"):
            return private
    return path[:200]


def kind_for(path: str) -> str:
    if path.startswith("/loja/"):
        return Kind.PRODUCT
    if path == "/checkout":
        return Kind.CHECKOUT
    if path == "/club":
        return Kind.CLUB
    if path.startswith("/assinar/"):
        return Kind.SUBSCRIBE
    return Kind.PAGE


def _ids(raw) -> list[int]:
    raw = raw if isinstance(raw, list) else []
    return [int(v) for v in raw[:20] if str(v).isascii() and str(v).isdigit() and int(v) < 2**62]


def _text(raw, size: int) -> str:
    return (raw if isinstance(raw, str) else "").replace("\x00", "")[:size]


def record(request) -> None:
    data = request.data if isinstance(request.data, dict) else {}
    visitor, session = clean_visitor(_text(data.get("visitor"), 60)), clean_visitor(_text(data.get("session"), 60))
    events = data.get("events")
    if not visitor or not session or not isinstance(events, list) or is_bot(request):
        return
    now = timezone.now()
    user = request.user if request.user.is_authenticated else None
    visit = _visit(request, data, visitor, session, user, now)
    for event in events[:MAX_EVENTS]:
        if not isinstance(event, dict):
            continue
        kind = event.get("type")
        if kind == "page":
            _page(visit, event, now)
        elif kind == "cart":
            _cart(visit, event.get("items"), now)
        elif kind == "purchase" and user is not None:
            _purchase(visit, user, _ids(event.get("orders")), _ids(event.get("subscriptions")), now)
    touch = {"active_at": now, **({"user": user} if user else {})}
    VisitorCart.objects.filter(visitor=visitor, status=VisitorCart.Status.OPEN).update(**touch)


def _visit(request, data, visitor, session, user, now) -> Visit:
    visit = Visit.objects.filter(session=session).first()
    if visit is None:
        src = data.get("source") if isinstance(data.get("source"), dict) else {}
        visit, _ = Visit.objects.get_or_create(session=session, defaults={
            "visitor": visitor, "started_at": now, "user": user,
            "source": classify_source(utm_source=_text(src.get("utm_source"), 80),
                                      utm_medium=_text(src.get("utm_medium"), 80),
                                      referrer=_text(src.get("referrer"), 500),
                                      user_agent=request.META.get("HTTP_USER_AGENT") or ""),
            "campaign": _text(src.get("utm_campaign"), 80), "landing": clean_path(_text(src.get("landing"), 300)),
            "device": device_of(request),
            # Navegador que já entrou com conta da equipe continua fora dos números.
            "internal": Visit.objects.filter(visitor=visitor, internal=True).exists(),
        })
    if user is not None and visit.user_id != user.pk:
        visit.user = user
        visit.save(update_fields=["user"])
    if user is not None and not visit.internal and is_team_member(user):
        visit.internal = True
        Visit.objects.filter(visitor=visit.visitor).update(internal=True)
        VisitorCart.objects.filter(visitor=visit.visitor).update(internal=True)
    return visit


def _page(visit, event, now) -> None:
    from apps.catalog.models import Product

    path = clean_path(_text(event.get("path"), 300))
    if not path or path.startswith("/admin"):
        return
    kind, product = kind_for(path), None
    if kind == Kind.PRODUCT:
        product = Product.objects.filter(slug=path.removeprefix("/loja/")).values_list("pk", flat=True).first()
        if product is None:
            kind = Kind.PAGE
    VisitEvent.objects.create(visit=visit, kind=kind, path=path, product_id=product, created_at=now)
    if kind == Kind.CHECKOUT:
        VisitorCart.objects.filter(visitor=visit.visitor, status=VisitorCart.Status.OPEN, checkout_at__isnull=True) \
            .update(checkout_at=now)


def _clean_items(raw) -> list[dict]:
    out: dict[int, dict] = {}
    for item in (raw if isinstance(raw, list) else [])[:MAX_ITEMS]:
        if not isinstance(item, dict):
            continue
        sku, qty = item.get("sku_id"), item.get("quantity")
        if type(sku) is int and type(qty) is int and 0 < sku < 2**62 and qty > 0:
            out[sku] = {"sku_id": sku, "quantity": min(qty, 50), "recurring": bool(item.get("recurring"))}
    return list(out.values())


def _cart(visit, raw, now) -> None:
    from apps.catalog.models import SKU

    items = _clean_items(raw)
    products = dict(SKU.objects.filter(pk__in=[i["sku_id"] for i in items]).values_list("pk", "product_id"))
    items = [i for i in items if i["sku_id"] in products]
    carts = VisitorCart.objects.select_for_update()
    cart = carts.filter(visitor=visit.visitor, status=VisitorCart.Status.OPEN).first()
    if not items:
        if cart:
            cart.status, cart.active_at = VisitorCart.Status.EMPTIED, now
            cart.save(update_fields=["status", "active_at"])
        return
    if cart is None:
        cart, created = carts.get_or_create(
            visitor=visit.visitor, status=VisitorCart.Status.OPEN,
            defaults={"items": items, "created_at": now, "active_at": now, "user": visit.user, "internal": visit.internal})
        before = {} if created else {i["sku_id"]: i["quantity"] for i in cart.items}
    else:
        before = {i["sku_id"]: i["quantity"] for i in cart.items}
    if cart.items != items:
        cart.items = items
        cart.save(update_fields=["items"])
    added = {products[i["sku_id"]] for i in items if i["quantity"] > before.get(i["sku_id"], 0)}
    VisitEvent.objects.bulk_create([VisitEvent(visit=visit, kind=Kind.CART, product_id=pk, created_at=now)
                                    for pk in sorted(added)])


def _purchase(visit, user, order_ids, subscription_ids, now) -> None:
    """Liga o pedido ou a assinatura à visita. Só vale o que é da própria conta e acabou de ser feito."""
    from apps.orders.models import Order
    from apps.subscriptions.models import Subscription

    recent = now - timedelta(days=1)
    rows = [(Kind.ORDER, {"order_id": pk}) for pk in
            Order.objects.filter(user=user, pk__in=order_ids, created_at__gte=recent).values_list("pk", flat=True)]
    for pk, sub_kind in Subscription.objects.filter(user=user, pk__in=subscription_ids, created_at__gte=recent) \
            .values_list("pk", "kind"):
        # Ração recorrente sai do carrinho da loja; box é o funil do Club.
        rows.append((Kind.SUBSCRIBED if sub_kind == Subscription.Kind.KIT else Kind.ORDER, {"subscription_id": pk}))
    from_cart = False
    for kind, ref in rows:
        try:
            with transaction.atomic():
                VisitEvent.objects.create(visit=visit, kind=kind, created_at=now, **ref)
        except IntegrityError:
            continue  # já registrado (página recarregada)
        from_cart = from_cart or kind == Kind.ORDER
    if not from_cart:
        return
    # A loja esvazia o carrinho ao fechar o pedido: o aviso de "vazio" pode chegar antes deste.
    cart = VisitorCart.objects.filter(visitor=visit.visitor, active_at__gte=now - timedelta(minutes=10)) \
        .exclude(status=VisitorCart.Status.ORDERED).order_by("-active_at", "-pk").first() \
        or VisitorCart.objects.filter(visitor=visit.visitor, status=VisitorCart.Status.OPEN).first()
    if cart:
        cart.status, cart.user, cart.active_at = VisitorCart.Status.ORDERED, user, now
        cart.save(update_fields=["status", "user", "active_at"])


def forget_user(user) -> None:
    """LGPD: o cadastro excluído ou anonimizado deixa de estar ligado às visitas (ficam só como número)."""
    Visit.objects.filter(user=user).update(user=None)
    VisitorCart.objects.filter(user=user).update(user=None)


def purge_old() -> int:
    limit = timezone.now() - timedelta(days=KEEP_DAYS)
    deleted, _ = Visit.objects.filter(started_at__lt=limit).delete()
    VisitorCart.objects.filter(active_at__lt=limit).delete()
    return deleted
