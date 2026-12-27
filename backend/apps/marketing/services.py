"""Regras de atribuição e o relatório das campanhas com QR Code / link."""

from __future__ import annotations

import logging
import re
from collections import defaultdict
from urllib.parse import urlencode

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.db.models import Count, Q
from django.db.models.functions import TruncDate
from django.utils.text import slugify

from apps.backoffice.models import Campaign

from .models import CampaignVisit, Conversion, Lead

logger = logging.getLogger(__name__)

REF_HEADER = "X-PV-Ref"
_VISITOR_RE = re.compile(r"^[A-Za-z0-9-]{8,40}$")
_CODE_RE = re.compile(r"^[a-z0-9_-]{1,80}$")
CONSENT_VERSION = "2026-12-14"
CONSENT_TEXT = ("Li o Aviso de Privacidade e autorizo a PetVila Club a guardar meu nome, WhatsApp e e-mail para me "
                "enviar o benefício desta ação. Ofertas e novidades só nos canais que eu marcar; posso sair quando "
                "quiser.")


# ------------------------------------------------------------------ campanha, link e QR


def campaign_code(campaign: Campaign) -> str:
    return campaign.qr_code or campaign.utm_campaign or slugify(campaign.name)[:40]


def ensure_qr_code(campaign: Campaign) -> str:
    """Código curto do QR, único. Gerado do utm_campaign (ou nome) quando ainda não existe."""
    if campaign.qr_code:
        return campaign.qr_code
    base = (campaign.utm_campaign or slugify(campaign.name) or "campanha")[:34].strip("-") or "campanha"
    code, n = base, 1
    while Campaign.objects.filter(qr_code=code).exclude(pk=campaign.pk).exists():
        n += 1
        code = f"{base}-{n}"
    campaign.qr_code = code
    Campaign.objects.filter(pk=campaign.pk).update(qr_code=code)
    return code


def safe_destination(path: str | None) -> str:
    """Só caminhos da própria loja (evita redirecionar para outro site)."""
    path = (path or "").strip()
    if not path.startswith("/") or path.startswith("//") or "\\" in path:
        return "/planos"
    return path[:200]


def destination_url(campaign: Campaign, medium: str = "qr") -> str:
    path = safe_destination(campaign.destination)
    params = urlencode({"utm_source": campaign.channel or "evento", "utm_medium": medium,
                        "utm_campaign": campaign.utm_campaign or campaign_code(campaign)})
    return f"{path}{'&' if '?' in path else '?'}{params}"


def find_campaign(code: str | None) -> Campaign | None:
    code = (code or "").strip().lower()
    if not code or not _CODE_RE.match(code):
        return None
    return (Campaign.objects.filter(qr_code=code).first()
            or Campaign.objects.filter(utm_campaign=code).order_by("-starts_on").first())


def clean_visitor(value: str | None) -> str:
    value = (value or "").strip()
    return value if _VISITOR_RE.match(value) else ""


def device_of(request) -> str:
    ua = (request.META.get("HTTP_USER_AGENT") or "").lower()
    if not ua:
        return ""
    return "celular" if any(k in ua for k in ("iphone", "android", "mobile", "ipad")) else "computador"


def promo_label(campaign: Campaign) -> str:
    """Ex.: "20% off no primeiro box", "20% off nos 3 primeiros meses", "20% off na mensalidade"."""
    bp = campaign.subscription_discount_bp
    if not bp:
        return ""
    pct = f"{bp / 100:g}%".replace(".", ",")
    months = campaign.subscription_discount_months
    when = ("na mensalidade" if months == 0 else "no primeiro box" if months == 1
            else f"nos {months} primeiros meses")
    return f"{pct} off {when}"


def lead_offer(campaign: Campaign) -> dict:
    """O que o convite mostra a quem chega. O código do cupom só é revelado depois que o lead é salvo."""
    from apps.backoffice.coupons import describe_store

    coupon = campaign.lead_coupon if campaign.lead_coupon_id and campaign.lead_coupon.is_active else None
    title = campaign.lead_title.strip() or "Que bom te ver por aqui!"
    perk = ("frete grátis" if coupon.kind == coupon.Kind.FREE_SHIPPING else describe_store(coupon)) if coupon else ""
    gift = campaign.lead_gift.strip()
    sub_promo = promo_label(campaign)
    if campaign.lead_text.strip():
        text = campaign.lead_text.strip()
    else:
        parts = []
        if coupon:
            parts.append(f"Deixe seu contato e ganhe {perk} na primeira compra da loja.")
        else:
            parts.append("Deixe seu contato para receber as novidades da Vila.")
        if sub_promo and gift:
            parts.append(f"Assinando o Club, você tem {sub_promo} e ganha {gift}.")
        elif sub_promo:
            parts.append(f"Assinando o Club por aqui, você tem {sub_promo}.")
        elif gift:
            parts.append(f"Se assinar o Club, ganha {gift} no primeiro box.")
        text = " ".join(parts)
    return {"enabled": bool(campaign.lead_capture), "title": title, "text": text,
            "has_coupon": bool(coupon), "gift": gift, "subscription_promo": sub_promo,
            "subscription_discount_bp": campaign.subscription_discount_bp,
            "subscription_discount_months": campaign.subscription_discount_months}


def record_visit(campaign: Campaign, *, visitor: str, via_qr: bool, landing: str = "", device: str = "") -> None:
    CampaignVisit.objects.create(campaign=campaign, visitor=visitor or "", via_qr=via_qr,
                                 landing=(landing or "")[:200], device=device)


# ------------------------------------------------------------------ lead


def save_lead(campaign: Campaign | None, *, name: str, email: str, phone: str, email_opt_in: bool,
              whatsapp_opt_in: bool, visitor: str, ip: str | None, now) -> tuple[Lead, bool]:
    email = email.strip().lower()
    with transaction.atomic():
        lead = Lead.objects.select_for_update().filter(campaign=campaign, email=email).first()
        created = lead is None
        lead = lead or Lead(campaign=campaign, email=email)
        lead.name = name.strip()[:160]
        lead.phone = phone or lead.phone
        # Opt-in só sobe pelo formulário; para sair, o cliente usa o descadastro ou fala com a equipe.
        lead.email_opt_in = lead.email_opt_in or email_opt_in
        lead.whatsapp_opt_in = lead.whatsapp_opt_in or whatsapp_opt_in
        lead.visitor = visitor or lead.visitor
        lead.consent_version, lead.consent_text, lead.consented_at = CONSENT_VERSION, CONSENT_TEXT, now
        lead.ip = ip or None
        if campaign is not None:
            coupon = campaign.lead_coupon if campaign.lead_coupon_id and campaign.lead_coupon.is_active else None
            lead.coupon_code = coupon.code if coupon else lead.coupon_code
            lead.gift = campaign.lead_gift.strip() or lead.gift
        lead.user = lead.user or get_user_model().objects.filter(email__iexact=email).first()
        lead.save()
    from .crm import record_campaign_lead

    record_campaign_lead(lead)  # CRM central: o lead da campanha também é um contato
    return lead, created


def link_user(user) -> None:
    """Liga ao cliente os leads deixados antes com o mesmo e-mail."""
    if user and user.email:
        Lead.objects.filter(email=user.email.strip().lower(), user__isnull=True).update(user=user)
        from .crm import link_user as link_contact

        link_contact(user)


# ------------------------------------------------------------------ atribuição (cadastro, pedido, assinatura)


def ref_from_request(request) -> tuple[str, Campaign | None]:
    raw = (request.headers.get(REF_HEADER) or "").strip()
    if "." not in raw:
        return "", None
    visitor, _, code = raw.partition(".")
    return clean_visitor(visitor), find_campaign(code)


def attribute(request, kind: str, *, user=None, order=None, subscriptions=()) -> None:
    """Registra a conversão da campanha que trouxe o visitante. Nunca derruba o fluxo de compra/cadastro."""
    from apps.tracking.services import capture

    capture(request, user=user, order=order, subscriptions=subscriptions)
    try:
        if user is not None:
            link_user(user)
        visitor, campaign = ref_from_request(request)
        if campaign is None:
            return
        rows = []
        if kind == Conversion.Kind.SUBSCRIPTION:
            rows = [dict(subscription=s, user=s.user) for s in subscriptions]
        elif kind == Conversion.Kind.ORDER and order is not None:
            rows = [dict(order=order, user=order.user)]
        elif kind == Conversion.Kind.SIGNUP and user is not None:
            rows = [dict(user=user)]
        for row in rows:
            try:
                with transaction.atomic():
                    Conversion.objects.create(campaign=campaign, visitor=visitor, kind=kind, **row)
            except IntegrityError:
                pass  # já atribuído (mesmo pedido / assinatura / cadastro)
    except Exception:  # noqa: BLE001
        logger.exception("Falha ao registrar a atribuição da campanha")


# ------------------------------------------------------------------ relatório


def _paid_orders(user_ids):
    from apps.orders.models import Order

    return (Order.objects.filter(user_id__in=user_ids, paid_at__isnull=False)
            .exclude(status__in=[Order.Status.CANCELED, Order.Status.REFUNDED]))


def _started_subs(user_ids):
    from apps.subscriptions.models import Subscription

    return Subscription.objects.filter(user_id__in=user_ids, started_at__isnull=False)


def lead_statuses(leads: list[Lead]) -> dict[int, dict]:
    """Para cada lead: se cadastrou, comprou na loja ou assinou DEPOIS de deixar o contato."""
    user_ids = {lead.user_id for lead in leads if lead.user_id}
    orders, subs, joined = defaultdict(list), defaultdict(list), {}
    if user_ids:
        for o in _paid_orders(user_ids).only("id", "user_id", "created_at", "total_cents"):
            orders[o.user_id].append(o)
        for s in _started_subs(user_ids).only("id", "user_id", "created_at", "price_cents", "shipping_cents"):
            subs[s.user_id].append(s)
        joined = dict(get_user_model().objects.filter(pk__in=user_ids).values_list("pk", "date_joined"))
    out = {}
    for lead in leads:
        uid = lead.user_id
        o = [x for x in orders.get(uid, []) if x.created_at >= lead.created_at]
        s = [x for x in subs.get(uid, []) if x.created_at >= lead.created_at]
        if s:
            status, label = "subscribed", "Assinou"
        elif o:
            status, label = "bought", "Comprou na loja"
        elif uid:
            status, label = "account", "Tem conta, não comprou"
        else:
            status, label = "lead", "Não comprou"
        out[lead.pk] = {
            "status": status, "status_label": label,
            "orders": len(o), "subscriptions": len(s),
            "revenue_cents": sum(x.total_cents for x in o) + sum(x.price_cents + x.shipping_cents for x in s),
            "signed_up_after": bool(uid and joined.get(uid) and joined[uid] >= lead.created_at),
        }
    return out


def funnel(campaign: Campaign) -> dict:
    """Números do funil: leituras → visitas → leads → cadastros → compras/assinaturas."""
    visits = CampaignVisit.objects.filter(campaign=campaign)
    agg = visits.aggregate(total=Count("id"), qr=Count("id", filter=Q(via_qr=True)),
                           visitors=Count("visitor", distinct=True))
    leads = list(Lead.objects.filter(campaign=campaign))
    statuses = lead_statuses(leads)
    conv = Conversion.objects.filter(campaign=campaign)

    signup_users = set(conv.filter(kind=Conversion.Kind.SIGNUP).values_list("user_id", flat=True))
    signup_users |= {lead.user_id for lead in leads if statuses[lead.pk]["signed_up_after"]}
    signup_users.discard(None)

    from apps.orders.models import Order
    from apps.subscriptions.models import Subscription

    order_ids = set(conv.filter(kind=Conversion.Kind.ORDER).values_list("order_id", flat=True))
    sub_ids = set(conv.filter(kind=Conversion.Kind.SUBSCRIPTION).values_list("subscription_id", flat=True))
    lead_users = {lead.user_id: lead.created_at for lead in leads if lead.user_id}
    if lead_users:
        for oid, uid, created in _paid_orders(lead_users).values_list("id", "user_id", "created_at"):
            if created >= lead_users[uid]:
                order_ids.add(oid)
        for sid, uid, created in _started_subs(lead_users).values_list("id", "user_id", "created_at"):
            if created >= lead_users[uid]:
                sub_ids.add(sid)
    paid_orders = (Order.objects.filter(pk__in=order_ids, paid_at__isnull=False)
                   .exclude(status__in=[Order.Status.CANCELED, Order.Status.REFUNDED]))
    started = Subscription.objects.filter(pk__in=sub_ids, started_at__isnull=False)
    orders_rev = sum(paid_orders.values_list("total_cents", flat=True))
    subs_rev = sum(p + s for p, s in started.values_list("price_cents", "shipping_cents"))
    buyers = set(paid_orders.values_list("user_id", flat=True)) | set(started.values_list("user_id", flat=True))

    daily = (visits.annotate(day=TruncDate("created_at")).values("day")
             .annotate(n=Count("id"), qr=Count("id", filter=Q(via_qr=True))).order_by("day"))
    lead_days = (Lead.objects.filter(campaign=campaign).annotate(day=TruncDate("created_at")).values("day")
                 .annotate(n=Count("id")).order_by("day"))
    by_day: dict = defaultdict(lambda: {"visits": 0, "scans": 0, "leads": 0})
    for row in daily:
        by_day[row["day"]]["visits"] = row["n"]
        by_day[row["day"]]["scans"] = row["qr"]
    for row in lead_days:
        by_day[row["day"]]["leads"] = row["n"]

    n_leads = len(leads)
    return {
        "scans": agg["qr"], "visits": agg["total"], "visitors": agg["visitors"],
        "leads": n_leads,
        "leads_email_opt_in": sum(1 for lead in leads if lead.email_opt_in),
        "leads_whatsapp_opt_in": sum(1 for lead in leads if lead.whatsapp_opt_in),
        "signups": len(signup_users),
        "orders": paid_orders.count(), "orders_revenue_cents": orders_rev,
        "subscriptions": started.count(), "subscriptions_revenue_cents": subs_rev,
        "revenue_cents": orders_rev + subs_rev,
        "buyers": len(buyers),
        "leads_not_bought": sum(1 for v in statuses.values() if v["status"] in ("lead", "account")),
        "pending_orders": Order.objects.filter(pk__in=order_ids, status=Order.Status.PENDING_PAYMENT).count(),
        "lead_rate": round(n_leads / agg["visitors"], 4) if agg["visitors"] else None,
        "daily": [{"day": d.isoformat(), **v} for d, v in sorted(by_day.items())],
    }


def lead_row(lead: Lead, status: dict) -> dict:
    digits = re.sub(r"\D", "", lead.phone or "")
    if digits and len(digits) <= 11:
        digits = "55" + digits
    return {
        "id": lead.pk, "campaign": lead.campaign_id, "campaign_name": lead.campaign.name if lead.campaign else None,
        "name": lead.name, "email": lead.email, "phone": lead.phone,
        "email_opt_in": lead.email_opt_in, "whatsapp_opt_in": lead.whatsapp_opt_in,
        "whatsapp_url": f"https://wa.me/{digits}" if digits else None,
        "coupon_code": lead.coupon_code, "gift": lead.gift, "gift_delivered_at": lead.gift_delivered_at,
        "contacted_at": lead.contacted_at, "notes": lead.notes, "created_at": lead.created_at,
        "customer_id": lead.user_id, "consent_version": lead.consent_version, **status,
    }



# ------------------------------------------------------------------ desconto da campanha na assinatura do box


def _promo_eligible(campaign: Campaign | None, today) -> bool:
    if campaign is None or not campaign.subscription_discount_bp:
        return False
    if campaign.status in (Campaign.Status.PAUSED, Campaign.Status.FINISHED):
        return False
    return not (campaign.ends_on and campaign.ends_on < today)  # o início não trava: a placa pode circular antes


def promo_campaign(request, user=None) -> Campaign | None:
    """Campanha cujo desconto na assinatura vale para este cliente. Vale quem chegou pela campanha (QR ou link, com
    visita registrada para o mesmo id do navegador) ou quem deixou o contato nela com o mesmo e-mail (assina depois,
    de outro aparelho). Campanha não pausada/encerrada nem vencida, e o cliente ainda não teve box."""
    from django.utils import timezone

    today = timezone.localdate()
    authenticated = user is not None and getattr(user, "is_authenticated", False)
    if authenticated:
        from apps.subscriptions.models import Subscription

        if Subscription.objects.filter(user=user, kind=Subscription.Kind.KIT, started_at__isnull=False).exists():
            return None
    visitor, campaign = ref_from_request(request)
    if (_promo_eligible(campaign, today) and visitor
            and CampaignVisit.objects.filter(campaign=campaign, visitor=visitor).exists()):
        return campaign
    if authenticated and user.email:
        for lead in (Lead.objects.filter(email=user.email.strip().lower(), campaign__isnull=False)
                     .select_related("campaign").order_by("-created_at")):
            if _promo_eligible(lead.campaign, today):
                return lead.campaign
    return None


def promo_offer(campaign: Campaign | None) -> dict | None:
    if campaign is None or not campaign.subscription_discount_bp:
        return None
    return {"percent_bp": campaign.subscription_discount_bp, "months": campaign.subscription_discount_months,
            "campaign": campaign.name}


def discounted(price_cents: int, percent_bp: int) -> int:
    return max(0, price_cents - round(price_cents * percent_bp / 10000))


def register_promos(subscriptions, campaign: Campaign) -> None:
    from .models import SubscriptionPromo

    for sub in subscriptions:
        if sub.kind != "kit" or sub.offer_id is None:
            continue
        full = sub.offer.price_for(sub.commitment_months) or sub.price_cents
        if sub.price_cents >= full:
            continue
        SubscriptionPromo.objects.get_or_create(subscription=sub, defaults=dict(
            campaign=campaign, percent_bp=campaign.subscription_discount_bp,
            months=campaign.subscription_discount_months, full_price_cents=full,
            discounted_price_cents=sub.price_cents))


def on_promo_cycle_paid(sub) -> None:
    """Conta a mensalidade paga com desconto. Ao fim dos meses da promoção, a recorrência volta ao preço cheio."""
    from django.utils import timezone

    from .models import SubscriptionPromo

    promo = SubscriptionPromo.objects.select_for_update().filter(subscription=sub, ended_at__isnull=True).first()
    if promo is None:
        return
    if sub.price_cents != promo.discounted_price_cents:  # troca de box mudou o valor: promoção acabou ali
        promo.ended_at = timezone.now()
        promo.save(update_fields=["ended_at"])
        return
    promo.paid_cycles += 1
    fields = ["paid_cycles"]
    if promo.months and promo.paid_cycles >= promo.months:
        from apps.payments.asaas import AsaasError, get_client

        try:
            if sub.asaas_subscription_id:
                get_client().update_subscription(sub.asaas_subscription_id,
                                                 value=(promo.full_price_cents + sub.shipping_cents) / 100,
                                                 updatePendingPayments=True)
        except AsaasError:
            logger.exception("Não foi possível voltar a assinatura %s ao preço cheio no Asaas", sub.pk)
            promo.save(update_fields=fields)  # tenta de novo na próxima mensalidade paga
            return
        sub.price_cents = promo.full_price_cents
        sub.save(update_fields=["price_cents", "updated_at"])
        promo.ended_at = timezone.now()
        fields.append("ended_at")
    promo.save(update_fields=fields)
