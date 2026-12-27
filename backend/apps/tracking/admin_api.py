"""/admin › Marketing › Campanhas › Meta Ads: configuração, situação dos envios e indicadores."""

from __future__ import annotations

import re
import secrets
from collections import Counter

from django.conf import settings
from django.db import transaction
from django.db.models import Count, Max, Min, Q
from django.utils import timezone
from rest_framework.decorators import api_view
from rest_framework.response import Response

from apps.core.exceptions import DomainError
from apps.core.models import OperationalSetting
from apps.core.services import DEFAULT_SETTINGS, Roles, audit, require_role
from apps.marketing.admin_api import MARKETING_VIEW
from apps.visits import reports

from . import catalog as feed
from . import crypto, dispatch, meta, services
from .models import Acquisition, Delivery, Event, MetaConfig

PAGE = 50
FLAGS = ("pixel_enabled", "capi_enabled", "catalog_enabled", "send_renewals")
_PIXEL_RE = re.compile(r"^\d{10,20}$")
_CODE_RE = re.compile(r"^[A-Za-z0-9_-]{3,40}$")
_TOKEN_RE = re.compile(r"^[A-Za-z0-9_|.-]{40,1000}$")


def _token_info(env_token: str, cipher: str) -> dict:
    """Situação do token, sem o token: só os 4 últimos caracteres."""
    token = env_token or crypto.decrypt(cipher)
    return {"set": bool(token), "last4": token[-4:] if token else "", "from_env": bool(env_token),
            "unreadable": bool(cipher and not token)}


def _config(cfg: MetaConfig, *, editor: bool) -> dict:
    site = settings.FRONTEND_URL.rstrip("/")
    return {
        "mode": cfg.mode, **{f: getattr(cfg, f) for f in FLAGS},
        "pixel_id": settings.META_PIXEL_ID or cfg.pixel_id,
        "test_event_code": settings.META_TEST_EVENT_CODE or cfg.test_event_code,
        "from_env": {"pixel_id": bool(settings.META_PIXEL_ID), "test_event_code": bool(settings.META_TEST_EVENT_CODE)},
        "token": _token_info(settings.META_CAPI_ACCESS_TOKEN, cfg.token_cipher),
        "graph_version": settings.META_GRAPH_VERSION, "live_allowed": meta.live_allowed(),
        "tracking_enabled": services.enabled(),
        "tester_link": f"{site}/?meta_teste={cfg.tester_key}"
                       if editor and cfg.tester_key and cfg.mode == MetaConfig.Mode.TEST else "",
        "catalog_url": f"{site}/api/v1/tracking/catalog/meta.csv?key={cfg.catalog_key}"
                       if editor and cfg.catalog_key and cfg.catalog_enabled else "",
        "checked_at": cfg.checked_at, "check_ok": cfg.check_ok, "check_message": cfg.check_message,
        "updated_at": cfg.updated_at, "updated_by": cfg.updated_by.full_name if cfg.updated_by_id else "",
    }


def _can_edit(user) -> bool:
    from apps.core.services import has_role

    return has_role(user, Roles.GESTOR)


REVENUE = {"store": "Store, compra avulsa", "club_new": "Club, primeira mensalidade",
           "club_renewal": "Club, renovações", "food_new": "Ração recorrente, primeira cobrança",
           "food_renewal": "Ração recorrente, renovações", "adjustment": "Diferença de troca de box"}


def _revenue(start, end, team) -> tuple[list[dict], dict, dict]:
    """O que ficou com a loja das cobranças pagas no período: cada cobrança entra uma vez, menos os estornos dela,
    mesmo que feitos depois. (O DRE desconta o estorno no mês em que ele aconteceu.)

    Devolve as linhas por tipo e o líquido por pedido e por assinatura, para saber quais vendas valeram.
    """
    from apps.payments.models import Payment

    payments = list(Payment.objects.filter(confirmed_at__gte=start, confirmed_at__lt=end)
                    .exclude(pk__in=Payment.objects.filter(team).values("pk")).select_related("subscription"))
    first = dict(Payment.objects.filter(subscription__in={p.subscription_id for p in payments if p.subscription_id},
                                        confirmed_at__isnull=False).order_by().values_list("subscription")
                 .annotate(at=Min("confirmed_at")))
    rows = {key: {"key": key, "label": label, "count": 0, "gross_cents": 0, "refunded_cents": 0, "net_cents": 0}
            for key, label in REVENUE.items()}
    by_order: Counter = Counter()
    by_sub: Counter = Counter()
    for p in payments:
        gross, net = services.paid_cents(p), services.net_cents(p)
        if p.purpose == Payment.Purpose.ORDER:
            key = "store"
            by_order[p.order_id] += net
        elif p.purpose == Payment.Purpose.ADJUSTMENT or p.subscription is None:
            key = "adjustment"
        else:
            new = p.confirmed_at == first.get(p.subscription_id)
            key = f"{'club' if p.subscription.kind == p.subscription.Kind.KIT else 'food'}_{'new' if new else 'renewal'}"
            if new:
                by_sub[p.subscription_id] += net
        row = rows[key]
        row["count"] += 1
        row["gross_cents"] += gross
        row["refunded_cents"] += gross - net
        row["net_cents"] += net
    return [r for r in rows.values() if r["count"]], by_order, by_sub


def _indicators(days: int) -> dict:
    """Pessoas no funil vêm da medição própria do site; vendas e assinaturas, dos pagamentos confirmados.

    Venda cancelada ou estornada por inteiro não conta. Estorno parcial conta pelo que ficou."""
    from apps.orders.models import Order
    from apps.subscriptions.models import Subscription

    _first, _today, start, end = reports._window(days)
    funnel = reports.funnel_report(days)
    team = Q(user__is_superuser=True) | Q(user__groups__name__in=Roles.ALL)
    orders = (Order.objects.filter(paid_at__gte=start, paid_at__lt=end).exclude(status__in=reports._LOST_ORDERS)
              .exclude(pk__in=Order.objects.filter(team).values("pk")))
    subs = (Subscription.objects.filter(started_at__gte=start, started_at__lt=end)
            .exclude(pk__in=Subscription.objects.filter(team).values("pk")))
    revenue, order_net, sub_net = _revenue(start, end, team)
    # Líquido zero com cobrança no período: devolvido. Sem cobrança: pago com crédito da loja, segue sendo venda.
    order_ids = {pk for pk in orders.values_list("pk", flat=True) if order_net.get(pk, 1) > 0}
    sub_rows = {pk: (kind, status) for pk, kind, status in subs.values_list("pk", "kind", "status")
                if sub_net.get(pk, 1) > 0}
    sub_ids = {pk: kind for pk, (kind, _status) in sub_rows.items()}
    known = Acquisition.objects.filter(Q(order__in=order_ids) | Q(subscription__in=sub_ids))
    origins: Counter = Counter()
    campaigns: Counter = Counter()
    money: Counter = Counter()
    seen = 0
    for source, campaign, order, sub in known.values_list("source", "utm_campaign", "order", "subscription"):
        seen += 1
        net = order_net[order] if order else sub_net[sub]
        origins[source] += 1
        money["origin", source] += net
        if campaign:
            campaigns[campaign] += 1
            money["campaign", campaign] += net
    missing = len(order_ids) + len(sub_ids) - seen
    if missing > 0:
        origins["Sem registro de origem"] += missing
        total = sum(order_net[pk] for pk in order_ids) + sum(sub_net[pk] for pk in sub_ids)
        money["origin", "Sem registro de origem"] = total - sum(v for (kind, _n), v in money.items() if kind == "origin")
    steps = {key: {s["key"]: s["people"] for s in funnel[f"{key}_funnel"]} for key in ("store", "club")}
    kits = sum(kind == Subscription.Kind.KIT for kind in sub_ids.values())
    return {
        "days": days, "product_views": steps["store"].get("product", 0), "carts": steps["store"].get("cart", 0),
        "checkouts": steps["store"].get("checkout", 0), "purchases": len(order_ids), "subscriptions": kits,
        "food_subscriptions": len(sub_ids) - kits,
        "canceled_subscriptions": sum(kind == Subscription.Kind.KIT and status == Subscription.Status.CANCELED
                                      for kind, status in sub_rows.values()),
        "revenue": {"rows": revenue, **{k: sum(r[k] for r in revenue)
                                        for k in ("gross_cents", "refunded_cents", "net_cents")}},
        "conversion": {key: {"visitors": s.get("visited", 0), "buyers": s.get("paid", 0),
                             "rate": round(s["paid"] / s["visited"], 4) if s.get("visited") and "paid" in s else None}
                       for key, s in steps.items()},
        "origins": [{"name": k, "count": n, "net_cents": money["origin", k]} for k, n in origins.most_common(12)],
        "campaigns": [{"name": k, "count": n, "net_cents": money["campaign", k]} for k, n in campaigns.most_common(12)],
    }


def _status(days: int) -> dict:
    _first, _today, start, end = reports._window(days)
    rows = Delivery.objects.filter(event__occurred_at__gte=start, event__occurred_at__lt=end)
    counts = Counter(dict(rows.values_list("status").annotate(n=Count("pk")).order_by()))
    by_event: dict = {}
    for name, status, n in rows.values_list("event__name", "status").annotate(n=Count("pk")).order_by("event__name"):
        by_event.setdefault(name, {"name": name, "sent": 0, "failed": 0, "pending": 0, "skipped": 0})
        by_event[name]["pending" if status == Delivery.Status.SENDING else status] += n
    return {"sent": counts["sent"], "failed": counts["failed"], "pending": counts["pending"] + counts["sending"],
            "skipped": counts["skipped"], "last_sent_at": Delivery.objects.aggregate(at=Max("sent_at"))["at"],
            "by_event": list(by_event.values())}


@api_view(["GET"])
def overview(request):
    require_role(request.user, *MARKETING_VIEW)
    raw = request.query_params.get("days") or ""
    days = int(raw) if raw in {str(p) for p in reports.PERIODS} else 7
    editor = _can_edit(request.user)
    return Response({"config": _config(MetaConfig.load(), editor=editor), "can_edit": editor, "status": _status(days),
                     "indicators": _indicators(days)})


def _clean(data: dict) -> dict:
    """Valida só o que veio. Token vazio mantém o atual; para apagar, `clear_token`."""
    out: dict = {f: bool(data[f]) for f in FLAGS if f in data}
    if "mode" in data:
        if data["mode"] not in MetaConfig.Mode.values:
            raise DomainError("Escolha o modo Teste ou Produção.")
        out["mode"] = data["mode"]
    if "pixel_id" in data:
        value = str(data["pixel_id"] or "").strip()
        if value and not _PIXEL_RE.match(value):
            raise DomainError("O ID do Pixel tem só números. Copie do Gerenciador de Eventos da Meta.")
        out["pixel_id"] = value
    if "test_event_code" in data:
        value = str(data["test_event_code"] or "").strip()
        if value and not _CODE_RE.match(value):
            raise DomainError("O código de eventos de teste é parecido com TEST12345.")
        out["test_event_code"] = value
    token = str(data.get("token") or "").strip()
    if data.get("clear_token"):
        out["token_cipher"] = ""
    elif token:
        if not _TOKEN_RE.match(token):
            raise DomainError("O token parece incompleto. Gere e copie de novo no Gerenciador de Eventos.")
        out["token_cipher"] = crypto.encrypt(token)
    return out


def _set_tracking(actor, on: bool) -> None:
    key = "conversion_tracking_enabled"
    setting, _ = OperationalSetting.objects.update_or_create(
        key=key, defaults={"value": on, "description": DEFAULT_SETTINGS[key][1]})
    audit(actor, "setting_changed", setting, changes={"value": on})


def _check(cfg: MetaConfig) -> None:
    if cfg.mode == MetaConfig.Mode.LIVE and not meta.live_allowed():
        raise DomainError("O modo Produção só liga com o Asaas em produção.")
    creds = meta.credentials(cfg)
    if (cfg.pixel_enabled or cfg.capi_enabled) and not creds.pixel_id:
        raise DomainError("Informe o ID do Pixel antes de ligar.")
    if cfg.capi_enabled and not creds.token:
        raise DomainError("Informe o token da Conversions API antes de ligar.")
    if cfg.capi_enabled and creds.test and not creds.test_event_code:
        raise DomainError("No modo Teste, a Conversions API só liga com o código de eventos de teste.")


@api_view(["POST"])
@transaction.atomic
def save_config(request):
    require_role(request.user, Roles.GESTOR)
    MetaConfig.objects.get_or_create(pk=1)
    cfg = MetaConfig.objects.select_for_update().get(pk=1)
    data = request.data if isinstance(request.data, dict) else {}
    changes = _clean(data)
    if "tracking_enabled" in data and bool(data["tracking_enabled"]) != services.enabled():
        _set_tracking(request.user, bool(data["tracking_enabled"]))
    # Desligar a chave geral com o Pixel marcado é permitido: é o botão de emergência.
    if any(changes.get(f) and not getattr(cfg, f) for f in ("pixel_enabled", "capi_enabled")) and not services.enabled():
        raise DomainError("Ligue antes a medição de origem e conversões: o Pixel e a Conversions API dependem dela.")
    changed = [k for k, v in changes.items() if getattr(cfg, k) != v]
    for key, value in changes.items():
        setattr(cfg, key, value)
    if not cfg.tester_key or data.get("new_tester_link"):
        cfg.tester_key = secrets.token_urlsafe(18)
    if not cfg.catalog_key or data.get("new_catalog_link"):
        cfg.catalog_key = secrets.token_urlsafe(24)
    if changes.keys() & {"mode", "pixel_id", "token_cipher"} & set(changed):
        cfg.checked_at, cfg.check_ok, cfg.check_message = None, None, ""
    _check(cfg)
    cfg.updated_by = request.user
    cfg.save()
    if "mode" in changed and cfg.mode == MetaConfig.Mode.LIVE:
        dispatch.drop_tests()
    # Na auditoria vai o nome do campo do token, nunca o conteúdo.
    audit(request.user, "meta_ads_config", cfg, changes={
        k: "alterado" if k.endswith("cipher") else getattr(cfg, k) for k in changed})
    return Response(_config(cfg, editor=True))


@api_view(["POST"])
def test_connection(request):
    require_role(request.user, Roles.GESTOR)
    cfg = MetaConfig.load()
    if cfg.mode == MetaConfig.Mode.LIVE and not meta.live_allowed():
        raise DomainError("O modo Produção só funciona com o Asaas em produção.")
    ok, message = dispatch.test_connection(cfg, request)
    MetaConfig.objects.filter(pk=1).update(checked_at=timezone.now(), check_ok=ok, check_message=message)
    audit(request.user, "meta_ads_test", cfg, changes={"mode": cfg.mode, "ok": ok})
    return Response({"ok": ok, "message": message})


def _row(d: Delivery) -> dict:
    e = d.event
    return {"id": d.pk, "event": e.name, "event_id": e.event_id, "occurred_at": e.occurred_at,
            "vertical": e.vertical, "purchase_type": e.purchase_type, "value_cents": e.value_cents,
            "reference": e.data.get("order_id", ""), "status": d.status, "status_label": d.get_status_display(),
            "test": d.test, "attempts": d.attempts, "sent_at": d.sent_at, "next_attempt_at": d.next_attempt_at,
            "message": d.message, "trace_id": d.trace_id, "pixel_fired": e.browser_at is not None,
            "can_reprocess": dispatch.can_reprocess(d)}


@api_view(["GET"])
def deliveries(request):
    require_role(request.user, *MARKETING_VIEW)
    p = request.query_params
    qs = Delivery.objects.select_related("event")
    if p.get("status") == Delivery.Status.PENDING:
        qs = qs.filter(status__in=dispatch.OPEN)
    elif p.get("status") in Delivery.Status.values:
        qs = qs.filter(status=p["status"])
    if p.get("event"):
        qs = qs.filter(event__name=p["event"])
    page = int(p["page"]) if (p.get("page") or "").isdecimal() and len(p["page"]) < 6 else 1
    page = max(1, page)
    total = qs.count()
    return Response({"results": [_row(d) for d in qs[(page - 1) * PAGE:page * PAGE]], "total": total, "page": page,
                     "pages": max(1, -(-total // PAGE)),
                     "events": sorted(Event.objects.filter(deliveries__isnull=False).order_by()
                                      .values_list("name", flat=True).distinct())})


@api_view(["POST"])
def reprocess(request):
    require_role(request.user, Roles.GESTOR)
    ids = request.data.get("ids") if isinstance(request.data, dict) else None
    ids = [i for i in ids if type(i) is int][:PAGE] if isinstance(ids, list) else []
    done = dispatch.reprocess(ids)
    if done:
        audit(request.user, "meta_ads_reprocess", MetaConfig.load(), changes={"ids": ids, "queued": done})
    return Response({"queued": done, "ignored": len(ids) - done})


@api_view(["GET"])
def catalog(request):
    require_role(request.user, *MARKETING_VIEW)
    return Response(feed.summary())
