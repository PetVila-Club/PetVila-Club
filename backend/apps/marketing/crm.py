"""CRM central (PDR pré-lançamento, 19/12/2026): contatos, interesses, lista de espera e conversão.

Regras:
- Um contato por e-mail normalizado. Telefone igual com e-mail diferente NÃO junta pessoas (fica para revisão).
- Cadastro repetido soma interesses e atualiza nome/telefone, sem apagar origem, opt-ins, descadastro ou histórico.
- Opt-in só sobe pelo formulário com a caixa marcada; descadastro só sai por ação explícita.
- Cadastro nunca cria assinatura, cobra, reserva vaga nem transforma lead em cliente.
- Ligação com a conta da loja só quando o e-mail da conta já foi confirmado.
- Conversão (lista de espera → assinante) só no 1º pagamento confirmado do box, nunca no clique.
"""

from __future__ import annotations

import re

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.core.exceptions import DomainError

from .models import Contact, ContactEvent, Lead, WaitlistEntry

INTERESTS = {c.value for c in Contact.Interest}
PLANS = {"happy", "essential", "care", "undecided"}
# "Por onde você conheceu a PetVila?" (formulários da LP e do site). Mesmos códigos em src/lib/leads/schema.ts
# e frontend/src/lib/heardFrom.ts. Serve para saber quem veio de um lugar com cupom próprio (ex.: condomínio).
HEARD_FROM = {
    "instagram": "Instagram",
    "indicacao": "Indicação de alguém",
    "condominio": "Meu condomínio",
    "qr_code": "Placa ou panfleto (QR Code)",
    "google": "Google",
    "outro": "Outro",
}
UTM_KEYS = ("utm_source", "utm_medium", "utm_campaign", "utm_content", "utm_term")

PRIVACY_VERSION = "2026-12-19"
PRIVACY_TEXT = ("Li o Aviso de Privacidade e autorizo a PetVila Club a guardar meu nome, e-mail e WhatsApp para "
                "registrar meu interesse e me avisar sobre o Club e a Store.")


def normalize_email(value: str | None) -> str:
    return (value or "").strip().lower()


def normalize_phone(value: str | None) -> str:
    digits = re.sub(r"\D", "", value or "")
    if len(digits) in (12, 13) and digits.startswith("55"):
        digits = digits[2:]
    return digits if len(digits) in (10, 11) else ""


def clean_interests(values) -> list[str]:
    if isinstance(values, str):
        values = [values]
    return sorted({v for v in (values or []) if v in INTERESTS})


def _confirmed_user(email: str):
    user = get_user_model().objects.filter(email__iexact=email).first()
    if user is None or getattr(user, "email_confirmation_pending", False):
        return None
    return user


def _event(contact: Contact, kind: str, *, when=None, dedupe_key: str | None = None, **fields) -> ContactEvent | None:
    when = when or timezone.now()
    if dedupe_key:
        if ContactEvent.objects.filter(dedupe_key=dedupe_key).exists():
            return None
        try:
            with transaction.atomic():
                return ContactEvent.objects.create(contact=contact, kind=kind, created_at=when, dedupe_key=dedupe_key,
                                                   **fields)
        except IntegrityError:
            return None
    return ContactEvent.objects.create(contact=contact, kind=kind, created_at=when, **fields)


def upsert_contact(*, email: str, name: str = "", phone: str = "", interests=(), plan: str = "",
                   source: str = "", page: str = "", campaign=None, utm: dict | None = None,
                   email_opt_in: bool = False, whatsapp_opt_in: bool = False, privacy: tuple | None = None,
                   heard_from: str = "", heard_from_detail: str = "",
                   seen_at=None, now=None) -> tuple[Contact, bool]:
    """Cria ou atualiza o contato. `seen_at` = data original do cadastro (importação); None = agora."""
    email = normalize_email(email)
    if not email or "@" not in email:
        raise DomainError("Informe um e-mail válido.", code="invalid_email")
    now = now or timezone.now()
    seen = seen_at or now
    utm = {k: str(v)[:120] for k, v in (utm or {}).items() if k in UTM_KEYS and v}
    with transaction.atomic():
        contact = Contact.objects.select_for_update().filter(email=email).first()
        created = contact is None
        if created:
            try:
                with transaction.atomic():
                    contact = Contact.objects.create(email=email)
            except IntegrityError:  # outro envio criou no mesmo instante
                created = False
            contact = Contact.objects.select_for_update().get(email=email)
        if name.strip():
            contact.name = name.strip()[:160]
        contact.phone = normalize_phone(phone) or contact.phone
        contact.interests = sorted(set(contact.interests or []) | set(clean_interests(interests)))
        if plan in PLANS:
            contact.preferred_plan = plan
        # "Como conheceu": vale a resposta mais recente (é a que decide o cupom da mensagem individual).
        if heard_from in HEARD_FROM:
            contact.heard_from = heard_from
            contact.heard_from_detail = (heard_from_detail or "").strip()[:120]
        # Origem: a primeira conhecida. Uma entrada mais antiga (importação) passa a ser a origem.
        older = seen_at is not None and (contact.first_seen_at is None or seen < contact.first_seen_at)
        if created or older:
            contact.first_seen_at = seen
            contact.first_source = source[:60] or contact.first_source
            contact.first_page = page[:200] or contact.first_page
            contact.first_campaign = campaign or contact.first_campaign
            contact.first_utm = utm or contact.first_utm
        if contact.last_seen_at is None or seen > contact.last_seen_at:
            contact.last_seen_at = seen
        if email_opt_in and not contact.email_opt_in:
            contact.email_opt_in, contact.email_opt_in_at = True, seen
            contact.unsubscribed_at = None
        if whatsapp_opt_in and not contact.whatsapp_opt_in:
            contact.whatsapp_opt_in, contact.whatsapp_opt_in_at = True, seen
            contact.unsubscribed_at = None
        if privacy:
            contact.privacy_version, contact.privacy_text, contact.privacy_accepted_at = privacy[0], privacy[1], seen
        if contact.user_id is None:
            contact.user = _confirmed_user(email)
        contact.save()
    return contact, created


def join_waitlist(contact: Contact, *, plan: str = "", source: str = "", now=None) -> tuple[WaitlistEntry, bool]:
    """Uma inscrição ativa por contato: repetir só atualiza o plano de interesse, sem mudar a data de entrada."""
    now = now or timezone.now()
    with transaction.atomic():
        Contact.objects.select_for_update().get(pk=contact.pk)
        entry = contact.waitlist.filter(status__in=[WaitlistEntry.Status.WAITING, WaitlistEntry.Status.INVITED]).first()
        if entry:
            if plan in PLANS and plan != entry.preferred_plan:
                entry.preferred_plan = plan
                entry.save(update_fields=["preferred_plan", "updated_at"])
            return entry, False
        entry = WaitlistEntry.objects.create(contact=contact, preferred_plan=plan if plan in PLANS else "",
                                             source=source[:60], joined_at=now)
        _event(contact, ContactEvent.Kind.WAITLIST_JOIN, when=now, source=source[:60], data={"plan": entry.preferred_plan})
    return entry, True


def signup(*, email: str, name: str, phone: str = "", interests=(), plan: str = "", waitlist: bool = False,
           email_opt_in: bool = False, whatsapp_opt_in: bool = False, source: str = "site", page: str = "",
           campaign=None, utm: dict | None = None, heard_from: str = "", heard_from_detail: str = "",
           now=None) -> dict:
    """Formulário público (home, /club, lista de espera). Devolve só o que a página precisa mostrar."""
    from apps.subscriptions import admission

    now = now or timezone.now()
    interests = clean_interests(interests) or ([Contact.Interest.CLUB] if waitlist else [Contact.Interest.NEWS])
    contact, created = upsert_contact(
        email=email, name=name, phone=phone, interests=interests, plan=plan, source=source, page=page,
        campaign=campaign, utm=utm, email_opt_in=email_opt_in, whatsapp_opt_in=whatsapp_opt_in,
        heard_from=heard_from, heard_from_detail=heard_from_detail,
        privacy=(PRIVACY_VERSION, PRIVACY_TEXT), now=now)
    _event(contact, ContactEvent.Kind.SIGNUP, when=now, source=source[:60], page=page[:200], campaign=campaign,
           data={"interests": interests, "plan": plan if plan in PLANS else "", "utm": utm or {},
                 "email_opt_in": email_opt_in, "whatsapp_opt_in": whatsapp_opt_in,
                 "heard_from": heard_from if heard_from in HEARD_FROM else "",
                 "heard_from_detail": (heard_from_detail or "").strip()[:120] if heard_from in HEARD_FROM else ""})
    on_waitlist = False
    st = admission.public_state()
    # Lista de espera do box escolhido (cada box esgota sozinho); sem box, vale o Club inteiro.
    if waitlist and not (st["plans"].get(plan) or st)["accepting"]:
        join_waitlist(contact, plan=plan, source=source, now=now)
        on_waitlist = True
    return {"contact": contact, "created": created, "waitlist": on_waitlist}


def record_campaign_lead(lead: Lead) -> Contact:
    """Lead do convite da campanha (QR): entra no contato central e fica ligado a ele."""
    contact, _ = upsert_contact(
        email=lead.email, name=lead.name, phone=lead.phone, interests=[Contact.Interest.STORE],
        source="campanha-qr", campaign=lead.campaign, email_opt_in=lead.email_opt_in,
        whatsapp_opt_in=lead.whatsapp_opt_in,
        privacy=(lead.consent_version, lead.consent_text) if lead.consent_version else None,
        seen_at=lead.created_at)
    if lead.contact_id != contact.pk:
        Lead.objects.filter(pk=lead.pk).update(contact=contact)
    _event(contact, ContactEvent.Kind.CAMPAIGN_LEAD, when=lead.created_at, source="campanha-qr",
           campaign=lead.campaign, dedupe_key=f"lead:{lead.pk}", data={"lead_id": lead.pk})
    return contact


def link_user(user) -> None:
    """Conta confirmada na loja: liga ao contato de mesmo e-mail (se houver)."""
    if user and user.email and not getattr(user, "email_confirmation_pending", False):
        Contact.objects.filter(email=normalize_email(user.email), user__isnull=True).update(user=user)


def on_subscriber(sub) -> None:
    """1º pagamento confirmado de um box (vaga confirmada): a inscrição ativa na lista de espera vira convertida."""
    user = sub.user
    contact = Contact.objects.filter(user=user).first() or Contact.objects.filter(
        email=normalize_email(user.email)).first()
    if contact is None:
        return
    if contact.user_id is None and not getattr(user, "email_confirmation_pending", False):
        Contact.objects.filter(pk=contact.pk).update(user=user)
    now = timezone.now()
    entry = contact.waitlist.filter(status__in=[WaitlistEntry.Status.WAITING, WaitlistEntry.Status.INVITED]).first()
    if entry is not None:
        entry.status, entry.converted_at, entry.subscription = WaitlistEntry.Status.CONVERTED, now, sub
        entry.save(update_fields=["status", "converted_at", "subscription", "updated_at"])
    _event(contact, ContactEvent.Kind.CONVERTED, when=now, source="checkout", dedupe_key=f"converted:{sub.pk}",
           data={"subscription": sub.number, "plan": sub.plan.code if sub.plan_id else "",
                 "from_waitlist": entry is not None})


# ---- ações do /admin ------------------------------------------------------------------------------------------

def invite(entry: WaitlistEntry, *, actor, note: str = "") -> WaitlistEntry:
    """Registra que o contato foi convidado (o envio é manual, fora do sistema, nesta fase)."""
    if entry.status != WaitlistEntry.Status.WAITING:
        raise DomainError("Só quem está inscrito pode ser marcado como convidado.")
    now = timezone.now()
    entry.status, entry.invited_at = WaitlistEntry.Status.INVITED, now
    entry.save(update_fields=["status", "invited_at", "updated_at"])
    _event(entry.contact, ContactEvent.Kind.INVITED, when=now, actor=actor, data={"note": note[:500]})
    return entry


def remove_from_waitlist(entry: WaitlistEntry, *, actor=None, reason: str = "") -> WaitlistEntry:
    """Sai da lista de espera. Não mexe nas preferências de comunicação (são coisas diferentes)."""
    if entry.status not in (WaitlistEntry.Status.WAITING, WaitlistEntry.Status.INVITED):
        raise DomainError("Esta inscrição já não está ativa.")
    now = timezone.now()
    entry.status, entry.removed_at = WaitlistEntry.Status.REMOVED, now
    entry.save(update_fields=["status", "removed_at", "updated_at"])
    _event(entry.contact, ContactEvent.Kind.WAITLIST_LEAVE, when=now, actor=actor, data={"reason": reason[:500]})
    return entry


def opt_out(contact: Contact, *, actor=None, channel: str = "all", reason: str = "") -> Contact:
    """Descadastro de comunicações (e-mail, WhatsApp ou ambos). Não tira da lista de espera."""
    now = timezone.now()
    fields = ["updated_at"]
    if channel in ("all", "email"):
        contact.email_opt_in = False
        fields.append("email_opt_in")
    if channel in ("all", "whatsapp"):
        contact.whatsapp_opt_in = False
        fields.append("whatsapp_opt_in")
    if channel == "all":
        contact.unsubscribed_at = now
        fields.append("unsubscribed_at")
    contact.save(update_fields=fields)
    _event(contact, ContactEvent.Kind.OPT_OUT, when=now, actor=actor, data={"channel": channel, "reason": reason[:500]})
    return contact
