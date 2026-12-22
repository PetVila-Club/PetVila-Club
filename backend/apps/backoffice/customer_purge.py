"""Excluir ou anonimizar o cadastro de um cliente pelo painel de gestão.

Dois caminhos, escolhidos pelo que existe no cadastro:

- **Excluir de vez** (cadastros de teste e clientes sem dinheiro real): apaga o cliente e tudo o que só existe por causa
  dele (endereços, cães, assinaturas, ciclos, boxes montados, pedidos, cobranças, estornos, créditos, envios, notas,
  avaliações, atendimentos e e-mails enviados). Antes, para o Asaas parar de cobrar, cancela lá as assinaturas ainda
  abertas e remove as cobranças em aberto; libera as reservas de estoque que os pedidos e boxes dele seguravam. Uma
  cópia completa (JSON) fica em PurgeSnapshot e a ação vai para a auditoria, como na exclusão de produtos de teste.

- **Anonimizar** (cliente real com cobrança paga no Asaas em produção): pedidos, cobranças e notas são registros
  fiscais e contábeis que a lei manda guardar (LGPD art. 16, I), então ficam; o que identifica a pessoa sai (nome,
  e-mail, celular, CPF, endereços cadastrados, nome e observações dos cães, histórico de e-mails) e o login é
  bloqueado. Exige que nenhuma assinatura esteja aberta: cancele antes pelo fluxo normal.

Produtos, boxes do Club, cupons, categorias, estoque e contas da equipe nunca são apagados por aqui.
"""

from __future__ import annotations

from django.apps import apps as django_apps
from django.conf import settings
from django.core import serializers
from django.db import transaction

from apps.core.exceptions import DomainError
from apps.core.services import audit

from . import purge
from .purge import CONFIRM_WORD

OPEN_SUBS = ("pending", "active", "past_due", "paused")
OPEN_PAYMENTS = ("PENDING", "OVERDUE", "AWAITING_RISK_ANALYSIS")

# Daqui para cima nada sai: catálogo, estoque, boxes do Club, cupons e o que é da equipe.
NEVER = (purge.NEVER - {"accounts.user", "accounts.address", "pets.dog", "pets.dogprofileversion"}) | {
    "catalog.product", "catalog.sku", "catalog.productimage", "inventory.stocklevel", "inventory.lot",
    "inventory.stockmovement", "backoffice.agentapikey", "backoffice.purgesnapshot", "notifications.emailtemplate",
}

LABELS = [
    ("accounts.user", "Cadastro do cliente"), ("accounts.address", "Endereços"), ("pets.dog", "Cães"),
    ("subscriptions.subscription", "Assinaturas"), ("subscriptions.cycle", "Ciclos de assinatura"),
    ("curation.cyclekit", "Boxes montados"), ("orders.order", "Pedidos da loja"), ("payments.payment", "Cobranças"),
    ("payments.refund", "Estornos"), ("orders.storecreditentry", "Lançamentos de crédito"),
    ("logistics.shipment", "Envios"), ("logistics.incident", "Ocorrências de entrega"),
    ("fiscal.fiscaldocument", "Notas fiscais"), ("reviews.review", "Avaliações"), ("support.ticket", "Atendimentos"),
    ("notifications.outboundemail", "E-mails enviados"), ("subscriptions.boxchange", "Trocas de box"),
]
QUIET = purge.QUIET | {"support.ticketmessage", "pets.dogprofileversion", "payments.paymentevent"}


def _asaas_env() -> str:
    return getattr(settings, "ASAAS_ENV", "sandbox")


def _models():
    get = django_apps.get_model
    return (get("payments", "Payment"), get("subscriptions", "Subscription"), get("notifications", "OutboundEmail"))


def collect(user) -> dict:
    _payment, _sub, OutboundEmail = _models()
    bag = purge.collect_from(type(user), [user.pk], NEVER)
    # E-mails guardam o endereço e os dados do aviso, mas o vínculo com o cliente é "deixa em branco" (SET_NULL).
    emails = set(OutboundEmail.objects.filter(user=user).values_list("pk", flat=True))
    if emails:
        bag[OutboundEmail] |= emails
    return bag


def _paid_payments(user) -> int:
    Payment, _sub, _mail = _models()
    return Payment.objects.filter(user=user, confirmed_at__isnull=False).count()


def preview(user) -> dict:
    Payment, Subscription, _mail = _models()
    bag = collect(user)
    by_label = {purge._label(m): (m, pks) for m, pks in bag.items() if pks}
    groups = []
    for label, title in LABELS:
        if label in by_label:
            m, pks = by_label.pop(label)
            examples = purge._describe(m, pks) if label not in ("accounts.user", "notifications.outboundemail") else []
            groups.append({"key": label, "label": title, "count": len(pks), "examples": examples})
    for label, (m, pks) in sorted(by_label.items()):
        if label not in QUIET:
            groups.append({"key": label, "label": str(m._meta.verbose_name_plural).capitalize(), "count": len(pks),
                           "examples": []})

    production = _asaas_env() == "production"
    open_subs = Subscription.objects.filter(user=user, status__in=OPEN_SUBS)
    paid = _paid_payments(user)
    blockers, notes = [], []
    if production and paid:
        blockers.append(f"Este cliente tem {paid} cobrança(s) paga(s) com o Asaas em produção. Pedidos e cobranças "
                        "pagas são registros fiscais e precisam ser guardados, então o cadastro não pode ser apagado. "
                        "Use \"Anonimizar\": os dados pessoais saem e o histórico de vendas fica sem identificar a pessoa.")
    if production and open_subs.exists():
        blockers.append("Há assinatura aberta. Cancele pelo fluxo normal (aba Assinaturas e pedidos) antes de excluir.")
    if not production:
        n_subs = open_subs.exclude(asaas_subscription_id="").count()
        if n_subs:
            notes.append(f"{n_subs} assinatura(s) aberta(s) serão canceladas no Asaas ({_asaas_env()}) antes de excluir.")
        n_pay = Payment.objects.filter(user=user, status__in=OPEN_PAYMENTS).count()
        if n_pay:
            notes.append(f"{n_pay} cobrança(s) em aberto serão removidas no Asaas antes de excluir.")
    if paid and not production:
        notes.append(f"{paid} cobrança(s) paga(s) no ambiente de testes do Asaas ({_asaas_env()}), sem dinheiro real.")

    anonymize_blockers = []
    if open_subs.exists():
        anonymize_blockers.append("Há assinatura aberta. Cancele antes pelo fluxo normal.")
    return {
        "customer": {"id": user.pk, "name": user.full_name or user.email, "email": user.email},
        "groups": groups, "blockers": blockers, "notes": notes, "confirm_word": CONFIRM_WORD,
        "asaas_env": _asaas_env(), "can_delete": not blockers,
        "can_anonymize": not anonymize_blockers and not _is_anonymized(user),
        "anonymize_blockers": anonymize_blockers, "suggest_anonymize": production and paid > 0,
    }


def _check_confirm(confirm: str) -> None:
    if (confirm or "").strip().upper() != CONFIRM_WORD:
        raise DomainError(f"Para confirmar, digite {CONFIRM_WORD}.")


def _stop_provider(user) -> None:
    """Asaas para de cobrar antes do banco apagar. Um 404 é aceito (não existe lá); outro erro aborta sem apagar."""
    from apps.payments.asaas import AsaasError, get_client

    Payment, Subscription, _mail = _models()
    client = get_client()
    for sub in Subscription.objects.filter(user=user, status__in=OPEN_SUBS).exclude(asaas_subscription_id=""):
        try:
            client.cancel_subscription(sub.asaas_subscription_id)
        except AsaasError as exc:
            if exc.status != 404:
                raise DomainError(f"O Asaas não confirmou o cancelamento da assinatura {sub.number}: {exc}. "
                                  "Nada foi excluído; tente de novo.", status_code=502) from exc
    for payment in Payment.objects.filter(user=user, status__in=OPEN_PAYMENTS):
        try:
            client.delete_payment(payment.external_id)
        except AsaasError as exc:
            if exc.status != 404:
                raise DomainError(f"O Asaas não removeu a cobrança {payment.external_id}: {exc}. "
                                  "Nada foi excluído; tente de novo.", status_code=502) from exc


def _release_stock(bag, actor) -> None:
    """Reservas de estoque apontam para pedido/box/ciclo/envio por texto (não por chave estrangeira): libera as que
    ainda seguram unidades, para o saldo disponível não ficar preso em documento que vai sumir."""
    from apps.inventory import services as stock
    from apps.inventory.models import StockMovement

    refs = {}
    for model, pks in bag.items():
        if pks:
            refs[model._meta.label] = {str(pk) for pk in pks}
    if not refs:
        return
    for mv in StockMovement.objects.filter(kind=StockMovement.Kind.RESERVE, reference_type__in=list(refs)):
        if mv.reference_id in refs[mv.reference_type]:
            stock.release(mv.idempotency_key, actor=actor, reason="Cadastro do cliente excluído")


def delete_customer(user, actor, confirm: str) -> dict:
    _check_confirm(confirm)
    info = preview(user)
    if info["blockers"]:
        raise DomainError(" ".join(info["blockers"]))

    from .models import PurgeSnapshot

    _stop_provider(user)
    label = f"{user.full_name or '—'} <{user.email}>"
    with transaction.atomic():
        bag = collect(user)
        snapshot = []
        for model, pks in bag.items():
            snapshot.extend(serializers.serialize("python", model._base_manager.filter(pk__in=pks)))
        summary = {g["label"]: g["count"] for g in info["groups"]}
        record = PurgeSnapshot.objects.create(
            actor=actor if getattr(actor, "is_authenticated", False) else None,
            kind=PurgeSnapshot.Kind.CUSTOMER, summary=summary, products=[label], data=purge._to_json(snapshot))
        _release_stock(bag, actor)
        _delete_leads(user)
        purge._detach_inside(bag)
        purge._delete_all(bag)
        audit(actor, "customer_deleted", record, changes={"customer": label, "removed": summary})
    others = sum(v for k, v in summary.items() if k != "Cadastro do cliente")
    return {"result": "deleted", "snapshot_id": record.pk, "removed": summary,
            "message": f"Cadastro de {user.full_name or user.email} excluído, com {others} registro(s) ligados a ele. "
                       f"Cópia guardada (nº {record.pk})."}


ANON_DOMAIN = "clientes-removidos.petvilaclub.invalid"


def _delete_leads(user) -> None:
    """Contatos deixados no convite das campanhas (QR Code) também saem: mesmo cliente ou mesmo e-mail."""
    from django.db.models import Q

    from apps.marketing.models import Lead

    Lead.objects.filter(Q(user=user) | Q(email=(user.email or "").strip().lower())).delete()
    if user.phone:
        from apps.whatsapp.models import Conversation
        from apps.whatsapp.services import local_phone

        digits = "".join(ch for ch in user.phone if ch.isdigit())
        Conversation.objects.filter(phone=local_phone(digits if len(digits) > 11 else "55" + digits)).delete()


def _is_anonymized(user) -> bool:
    return user.email.endswith("@" + ANON_DOMAIN)


def anonymize_customer(user, actor, confirm: str) -> dict:
    _check_confirm(confirm)
    info = preview(user)
    if info["anonymize_blockers"]:
        raise DomainError(" ".join(info["anonymize_blockers"]))
    if _is_anonymized(user):
        raise DomainError("Este cadastro já foi anonimizado.")
    _payment, _sub, OutboundEmail = _models()
    with transaction.atomic():
        _delete_leads(user)
        user.full_name = "Cliente removido"
        user.email = f"removido-{user.pk}@{ANON_DOMAIN}"
        user.phone = ""
        user.cpf = ""
        user.marketing_opt_in = False
        user.is_active = False
        user.set_unusable_password()
        user.save()
        addresses = user.addresses.count()
        user.addresses.all().delete()
        user.dogs.update(name="Pet", notes="")
        emails, _ = OutboundEmail.objects.filter(user=user).delete()
        audit(actor, "customer_anonymized", user,
              changes={"addresses_removed": addresses, "emails_removed": emails})
    return {"result": "anonymized",
            "message": "Cadastro anonimizado: dados pessoais apagados e login bloqueado. Pedidos e cobranças ficam "
                       "no histórico sem identificar a pessoa."}
