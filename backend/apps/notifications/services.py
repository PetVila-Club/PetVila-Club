"""E-mails transacionais (avisos necessários à execução do contrato; não dependem do opt-in de marketing).

Uso: `notify(OutboundEmail.Kind.ORDER_PAID, user, dedupe_key=..., **contexto)` dentro ou fora de transação.
A linha entra na fila na hora; o envio acontece logo após o commit e, se falhar, a rotina horária tenta de novo
(até MAX_ATTEMPTS). Uma falha de envio nunca derruba o fluxo que chamou (pagamento, expedição etc.).
"""

from __future__ import annotations

import logging
from datetime import timedelta

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.db import IntegrityError, transaction
from django.template.loader import render_to_string
from django.utils import timezone

from apps.core import contacts

from .models import OutboundEmail

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 5

K = OutboundEmail.Kind

# Variáveis que o gestor pode usar no assunto e no texto principal: {nome} → chave do contexto do aviso.
PLACEHOLDERS = {
    "nome": ("first_name", "Primeiro nome do cliente"),
    "pedido": ("order_number", "Número do pedido"),
    "total": ("total", "Total pago"),
    "prazo_dias": ("eta_days", "Prazo de entrega em dias úteis"),
    "assinatura": ("subscription_name", "Nome da assinatura (ex.: Care do Thor)"),
    "numero_assinatura": ("subscription_number", "Número da assinatura"),
    "cao": ("dog_name", "Nome do cão"),
    "valor": ("value", "Valor cobrado"),
    "proxima_cobranca": ("next_billing", "Data da próxima cobrança"),
    "entrega_prevista": ("expected_delivery", "Entrega prevista deste ciclo (dia de receber do assinante)"),
    "dia_de_receber": ("delivery_day", "Dia do mês que o assinante escolheu para receber"),
    "envio": ("what", "O que foi enviado (ex.: O box do Thor)"),
    "referencia": ("reference", "Número do pedido ou ciclo enviado"),
    "transportadora": ("carrier", "Transportadora"),
    "rastreio": ("tracking_code", "Código de rastreio"),
    "data_efetiva": ("effective", "Data em que o cancelamento vale"),
    "validade_horas": ("valid_hours", "Horas de validade do link"),
    "validade_dias": ("valid_days", "Dias de validade do link"),
    "motivo": ("reason", "Motivo informado pela equipe"),
    "cupom": ("coupon_code", "Cupom entregue ao lead"),
    "brinde": ("gift", "Brinde prometido a quem assinar"),
    "campanha": ("campaign_name", "Nome da campanha"),
    "vencimento": ("due_date", "Data de vencimento da cobrança"),
}

CATALOG = {
    K.EMAIL_CONFIRMATION: {
        "trigger": "Quando um membro precisa confirmar o e-mail.",
        "subject": "Confirme seu e-mail na PetVila, {nome}",
        "intro": "Oi, {nome}. Confirme seu e-mail para liberar o acesso à Minha Vila. Se você não pediu este cadastro, ignore esta mensagem.",
        "vars": ["nome"],
        "required": True,
    },
    K.WELCOME: {
        "trigger": "Quando alguém cria conta na loja.",
        "subject": "Bem-vindo à Vila, {nome}!",
        "intro": "Sua conta na PetVila Club está criada. Na Minha Vila você cadastra seus cães, acompanha pedidos, "
                 "entregas e pagamentos.",
        "vars": ["nome"],
    },
    K.ACCOUNT_CREATED: {
        "trigger": "Quando alguém compra sem ter conta: a conta nasce com os dados do checkout e o cliente cria a "
                   "senha pelo link. Não pode ser desligado.",
        "subject": "Sua conta na PetVila está pronta, {nome}. Falta só a senha",
        "intro": "Oi, {nome}. Criamos sua conta na PetVila Club com os dados do seu pedido, para você não perder "
                 "tempo no checkout. Crie uma senha para entrar na Minha Vila e acompanhar pedidos, entregas e "
                 "pagamentos.",
        "vars": ["nome", "validade_dias"],
        "required": True,
    },
    K.PASSWORD_RESET: {
        "trigger": "Quando o cliente clica em Esqueci minha senha. Não pode ser desligado.",
        "subject": "Redefina sua senha da PetVila",
        "intro": "Oi, {nome}. Recebemos um pedido para redefinir a senha da sua conta na PetVila Club.",
        "vars": ["nome", "validade_horas"],
        "required": True,
    },
    K.ORDER_PAID: {
        "trigger": "Quando o pagamento de um pedido da loja é aprovado.",
        "subject": "Pedido {pedido} confirmado",
        "intro": "Oi, {nome}. O pagamento foi aprovado e já estamos separando seus itens. Avisamos por aqui quando sair.",
        "vars": ["nome", "pedido", "total", "prazo_dias"],
    },
    K.ORDER_CANCELED: {
        "trigger": "Quando um pedido é cancelado sem pagamento (Pix vencido ou cobrança cancelada).",
        "subject": "Pedido {pedido} cancelado",
        "intro": "Oi, {nome}. Cancelamos o pedido {pedido} porque o pagamento não foi concluído. Nenhum valor foi "
                 "cobrado e, se você usou crédito PetVila, ele voltou para a sua conta.",
        "vars": ["nome", "pedido"],
    },
    K.SUBSCRIPTION_STARTED: {
        "trigger": "Quando o primeiro pagamento de uma assinatura (box ou ração) é aprovado.",
        "subject": "Sua assinatura {assinatura} está ativa",
        "intro": "Oi, {nome}. O primeiro pagamento da assinatura {assinatura} ({numero_assinatura}) foi aprovado: {valor}.",
        "vars": ["nome", "assinatura", "numero_assinatura", "cao", "valor", "proxima_cobranca"],
    },
    K.CYCLE_PAID: {
        "trigger": "A cada mensalidade aprovada depois da primeira.",
        "subject": "Pagamento da assinatura {numero_assinatura} confirmado",
        "intro": "Oi, {nome}. Recebemos o pagamento de {valor} da assinatura {assinatura} ({numero_assinatura}).",
        "vars": ["nome", "assinatura", "numero_assinatura", "cao", "valor", "proxima_cobranca"],
    },
    K.PAYMENT_FAILED: {
        "trigger": "Quando a cobrança da assinatura vence ou o cartão é recusado.",
        "subject": "Não conseguimos cobrar sua assinatura {numero_assinatura}",
        "intro": "Oi, {nome}. A cobrança de {valor} da assinatura {assinatura} ({numero_assinatura}) ainda não foi "
                 "paga.",
        "vars": ["nome", "assinatura", "numero_assinatura", "valor"],
    },
    K.CARD_REFUSED: {
        "trigger": "Na primeira vez que o banco recusa o cartão numa mensalidade (o Asaas ainda tenta de novo).",
        "subject": "O cartão da assinatura {numero_assinatura} foi recusado",
        "intro": "Oi, {nome}. O banco recusou o cartão na mensalidade de {valor} da assinatura {assinatura} "
                 "({numero_assinatura}). Vamos tentar de novo nos próximos dias.",
        "vars": ["nome", "assinatura", "numero_assinatura", "cao", "valor"],
    },
    K.SUBSCRIPTION_PIX_DUE: {
        "trigger": "Assinatura por Pix sem débito automático: quando o Asaas gera a mensalidade do mês, ou quando o "
                   "débito do Pix Automático não passa no banco.",
        "subject": "Pix da mensalidade {numero_assinatura}: {valor}",
        "intro": "Oi, {nome}. A mensalidade de {valor} da assinatura {assinatura} ({numero_assinatura}) já está "
                 "disponível para pagamento por Pix.",
        "vars": ["nome", "assinatura", "numero_assinatura", "cao", "valor", "vencimento"],
    },
    K.SHIPPED: {
        "trigger": "Quando a expedição é marcada como enviada (pedido, box, ração ou reenvio).",
        "subject": "{envio} saiu para entrega",
        "intro": "Oi, {nome}. {envio} ({referencia}) já está a caminho.",
        "vars": ["nome", "envio", "referencia", "transportadora", "rastreio"],
    },
    K.SUBSCRIPTION_CANCELED: {
        "trigger": "Quando o cliente ou a equipe cancela uma assinatura.",
        "subject": "Cancelamento da assinatura {numero_assinatura}",
        "intro": "Oi, {nome}. Recebemos o cancelamento da assinatura {assinatura} ({numero_assinatura}).",
        "vars": ["nome", "assinatura", "numero_assinatura", "data_efetiva"],
    },
    K.COMMUNITY_APPROVED: {
        "trigger": "Quando a equipe aprova uma foto ou vídeo que o assinante enviou pela Minha Vila.",
        "subject": "A foto do {cao} entrou no Mural da Vila",
        "intro": "Oi, {nome}. A foto que você enviou foi aprovada e já está no Mural da Vila. Obrigado por "
                 "fazer parte da Vila!",
        "vars": ["nome", "cao"],
    },
    K.COMMUNITY_REJECTED: {
        "trigger": "Quando a equipe recusa uma foto ou vídeo enviado pelo assinante.",
        "subject": "Sobre a foto que você enviou",
        "intro": "Oi, {nome}. Desta vez não conseguimos publicar a foto que você enviou no Mural da Vila. "
                 "Você pode enviar outra quando quiser.",
        "vars": ["nome", "cao", "motivo"],
    },
    K.LEAD_WELCOME: {
        "trigger": "Quando alguém deixa nome, WhatsApp e e-mail no convite de uma campanha (QR Code ou link).",
        "subject": "{nome}, seu presente da PetVila chegou",
        "intro": "Oi, {nome}. Que bom que você passou pela PetVila! Guardamos o seu benefício aqui embaixo.",
        "vars": ["nome", "cupom", "brinde", "campanha"],
    },
}

SAMPLE_CONTEXT = {
    "first_name": "Ana", "order_number": "P000123", "total": "R$ 104,63", "subtotal": "R$ 99,70",
    "discount": "R$ 9,97", "shipping": "R$ 14,90", "eta_days": 5,
    "lines": [{"name": "Bolinha Vila", "quantity": 1, "total": "R$ 39,90"},
              {"name": "Ossinho Carne", "quantity": 2, "total": "R$ 59,80"}],
    "address": "Av. Paulista, 1000 · Bela Vista · São Paulo/SP · 01310100",
    "subscription_name": "Care do Thor", "subscription_number": "A000045", "dog_name": "Thor", "is_food": False,
    "value": "R$ 189,90", "next_billing": "03/01/2027", "commitment_months": 3,
    "expected_delivery": "15/01/2027", "delivery_day": 15,
    "invoice_url": "https://www.asaas.com/i/exemplo", "what": "O box do Thor", "reference": "A000045-C01",
    "carrier": "Correios", "tracking_code": "BR123456789BR", "tracking_url": "", "is_resend": False,
    "message": "Assinatura cancelada. Nenhuma nova cobrança será feita. Ciclos já pagos serão entregues.",
    "effective": "03/12/2026", "valid_hours": 2, "valid_days": 7, "reason": "Pedido expirado sem pagamento",
    "credit": "",
    "coupon_code": "VILA10", "coupon_summary": "10% de desconto nos produtos", "gift": "um petisco extra",
    "campaign_name": "Ativação PetVila", "subscription_promo": "20% off na mensalidade",
    "due_date": "10/01/2027", "is_pix": True, "debit_refused": False, "pix_auto_offer": True,
    "pix_payload": "00020101021226820014br.gov.bcb.pix2560pix.exemplo.com/qr/v2/exemplo5204000053039865802BR",
}


class _Default(dict):
    def __missing__(self, key):
        return ""


def fill(text: str, context: dict) -> str:
    """Troca {nome}, {pedido}... pelos dados do aviso. Variável desconhecida fica vazia."""
    values = _Default({key: context.get(ctx_key, "") for key, (ctx_key, _) in PLACEHOLDERS.items()})
    try:
        return text.format_map(values)
    except (ValueError, IndexError):  # chave solta, ex.: "{" sem fechar
        return text


def unknown_placeholders(text: str) -> list[str]:
    import string

    try:
        names = [name for _, name, _, _ in string.Formatter().parse(text) if name]
    except ValueError:
        return ["chave sem fechar"]
    return [n for n in names if n not in PLACEHOLDERS]


def template_for(kind: str):
    from .models import EmailTemplate

    return EmailTemplate.objects.filter(kind=kind).first()


def effective_texts(kind: str, override=None) -> tuple[bool, str, str]:
    """(ativo, assunto, texto principal) valendo agora para o aviso."""
    tpl = override if override is not None else template_for(kind)
    base = CATALOG[kind]
    enabled = True if base.get("required") else (tpl.enabled if tpl else True)
    subject = (tpl.subject.strip() if tpl and tpl.subject.strip() else base["subject"])
    intro = (tpl.intro.strip() if tpl and tpl.intro.strip() else base["intro"])
    return enabled, subject, intro


def money(cents: int | None) -> str:
    value = (cents or 0) / 100
    return "R$ " + f"{value:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def site_url(path: str = "") -> str:
    return settings.FRONTEND_URL.rstrip("/") + path


def first_name(user) -> str:
    return user.get_short_name() if user else ""


def notify(kind: str, user=None, *, to: str | None = None, dedupe_key: str | None = None,
           secret_context: dict | None = None, **context) -> OutboundEmail | None:
    """Enfileira um aviso e agenda o envio para depois do commit.

    `secret_context` (ex.: link de redefinição de senha) é usado só neste envio e não fica salvo no banco;
    por isso esse e-mail não é reenviado pela rotina.
    """
    to = to or (user.email if user else "")
    if not to:
        return None
    context = {"first_name": first_name(user), **context}
    enabled, subject, intro = effective_texts(kind)
    if not enabled:
        return None
    context["intro"] = fill(intro, context)
    try:
        with transaction.atomic():
            email = OutboundEmail.objects.create(
                user=user, to_email=to, kind=kind, context=context, dedupe_key=dedupe_key,
                retryable=not secret_context, subject=fill(subject, context)[:200],
            )
    except IntegrityError:
        return None  # já avisado (dedupe)
    transaction.on_commit(lambda: _safe_send(email.pk, secret_context))
    return email


def _safe_send(pk: int, secret_context: dict | None = None) -> None:
    try:
        send(OutboundEmail.objects.get(pk=pk), secret_context)
    except Exception:  # noqa: BLE001 - nunca derruba o fluxo de origem
        logger.exception("Falha inesperada ao enviar o e-mail %s", pk)


def render(email: OutboundEmail, secret_context: dict | None = None, brand_override: dict | None = None) -> tuple[str, str]:
    from . import brand

    ctx = {
        **email.context,
        **(secret_context or {}),
        "subject": email.subject,
        "site_url": site_url(),
        "help_url": site_url("/ajuda"),
        "support_email": contacts.reply_to_for(email.kind),
        "brand": brand.resolve(brand_override),
    }
    if not ctx.get("intro"):  # avisos gravados antes dos modelos editáveis
        ctx["intro"] = fill(CATALOG[email.kind]["intro"], ctx)
    html = render_to_string(f"emails/{email.kind}.html", ctx)
    text = render_to_string(f"emails/{email.kind}.txt", ctx)
    return html, text


def preview(kind: str, *, subject: str | None = None, intro: str | None = None, context: dict | None = None,
            brand_override: dict | None = None) -> dict:
    """Assunto e HTML do aviso com dados de exemplo (ou do `context` dado), usando o texto informado ou o vigente."""
    _, cur_subject, cur_intro = effective_texts(kind)
    ctx = {**SAMPLE_CONTEXT, "url": site_url("/minha-vila"), "plans_url": site_url("/planos"), **(context or {})}
    subject = fill((subject if subject is not None and subject.strip() else cur_subject), ctx)
    ctx["intro"] = fill((intro if intro is not None and intro.strip() else cur_intro), ctx)
    email = OutboundEmail(kind=kind, to_email="exemplo@petvilaclub.com.br", subject=subject, context=ctx)
    html, text = render(email, {"reset_url": site_url("/redefinir-senha?exemplo"),
                                "confirm_url": site_url("/confirmar-email?exemplo"),
                                "password_url": site_url("/criar-senha?exemplo")}, brand_override)
    return {"subject": subject, "html": html, "text": text}


def provider_name() -> str:
    backend = settings.EMAIL_BACKEND.rsplit(".", 1)[-1]
    return {"ResendEmailBackend": "resend", "EmailBackend": "smtp"}.get(backend, backend.lower()) \
        if "console" not in settings.EMAIL_BACKEND and "locmem" not in settings.EMAIL_BACKEND else "log"


def send_raw(to: str, subject: str, text: str, html: str, kind: str | None = None) -> None:
    message = EmailMultiAlternatives(subject=subject, body=text, from_email=settings.DEFAULT_FROM_EMAIL, to=[to],
                                     reply_to=[contacts.reply_to_for(kind)])
    message.attach_alternative(html, "text/html")
    message.send()


def send(email: OutboundEmail, secret_context: dict | None = None) -> bool:
    if email.status == OutboundEmail.Status.SENT:
        return True
    email.attempts += 1
    try:
        html, text = render(email, secret_context)
        message = EmailMultiAlternatives(
            subject=email.subject, body=text, from_email=settings.DEFAULT_FROM_EMAIL, to=[email.to_email],
            reply_to=[contacts.reply_to_for(email.kind)],
            headers={"Idempotency-Key": f"petvila-email-{email.pk}"},
        )
        message.attach_alternative(html, "text/html")
        message.send()
    except Exception as exc:  # noqa: BLE001
        email.error = f"{exc.__class__.__name__}: {exc}"[:2000]
        if email.attempts >= MAX_ATTEMPTS or not email.retryable:
            email.status = OutboundEmail.Status.FAILED
        email.save(update_fields=["attempts", "error", "status", "updated_at"])
        logger.warning("E-mail %s (%s) não enviado: %s", email.pk, email.kind, email.error)
        return False
    email.status = OutboundEmail.Status.SENT
    email.sent_at = timezone.now()
    email.error = ""
    email.provider_message_id = getattr(message, "provider_message_id", "") or ""
    email.save(update_fields=["attempts", "status", "sent_at", "error", "provider_message_id", "updated_at"])
    return True


def send_pending(limit: int = 200) -> dict:
    """Rotina: reenvia o que ficou na fila (provedor fora do ar, chave ausente etc.).

    Só tenta e-mails dos últimos 3 dias; aviso mais velho que isso não faz mais sentido.
    """
    since = timezone.now() - timedelta(days=3)
    qs = OutboundEmail.objects.filter(status=OutboundEmail.Status.PENDING, retryable=True, created_at__gte=since)
    sent = failed = 0
    for email in qs.order_by("created_at")[:limit]:
        if send(email):
            sent += 1
        else:
            failed += 1
    stale = OutboundEmail.objects.filter(status=OutboundEmail.Status.PENDING, created_at__lt=since).update(
        status=OutboundEmail.Status.FAILED, error="Expirado na fila sem envio.")
    return {"sent": sent, "failed": failed, "expired": stale}


# ---------------- Avisos de negócio ----------------


def _address_line(addr: dict | None) -> str:
    if not addr:
        return ""
    parts = [f"{addr.get('street', '')}, {addr.get('number', '')}".strip(", "), addr.get("complement", ""),
             addr.get("district", ""), f"{addr.get('city', '')}/{addr.get('state', '')}".strip("/"), addr.get("cep", "")]
    return " · ".join(p for p in parts if p)


def order_paid(order) -> None:
    lines = [{"name": line.product_name, "quantity": line.quantity, "total": money(line.total_cents)}
             for line in order.lines.all()]
    notify(OutboundEmail.Kind.ORDER_PAID, order.user, dedupe_key=f"order_paid:{order.pk}",
           order_number=order.number, lines=lines, subtotal=money(order.subtotal_cents),
           discount=money(order.discount_cents) if order.discount_cents else "",
           credit=money(order.credit_cents) if order.credit_cents else "",
           shipping=money(order.shipping_cents) if order.shipping_cents else "Grátis",
           total=money(order.total_cents - order.credit_cents), eta_days=order.eta_days,
           address=_address_line(order.shipping_address), url=site_url("/minha-vila/pedidos"))


def order_canceled(order, reason: str) -> None:
    notify(OutboundEmail.Kind.ORDER_CANCELED, order.user, dedupe_key=f"order_canceled:{order.pk}",
           order_number=order.number, reason=reason, url=site_url("/loja"))


def _subscription_name(sub) -> str:
    if sub.kind == "food" and sub.sku_id:
        return f"de ração {sub.sku.display_name}"
    plan = sub.plan.name if sub.plan_id else "Club"
    return f"{plan} do {sub.dog.name}" if sub.dog_id else plan


def cycle_paid(cycle, payment) -> None:
    sub = cycle.subscription
    first = not sub.cycles.filter(paid_at__isnull=False).exclude(pk=cycle.pk).exists()
    kind = OutboundEmail.Kind.SUBSCRIPTION_STARTED if first else OutboundEmail.Kind.CYCLE_PAID
    notify(kind, sub.user, dedupe_key=f"cycle_paid:{cycle.pk}",
           subscription_number=sub.number, subscription_name=_subscription_name(sub), is_food=sub.kind == "food",
           dog_name=sub.dog.name if sub.dog_id else "", value=money(payment.value_cents),
           next_billing=sub.next_billing_date.strftime("%d/%m/%Y") if sub.next_billing_date else "",
           expected_delivery=cycle.expected_delivery_on.strftime("%d/%m/%Y") if cycle.expected_delivery_on else "",
           delivery_day=sub.delivery_day or "",
           commitment_months=sub.commitment_months or 0, url=site_url("/minha-vila/assinaturas"))


def payment_failed(sub, payment) -> None:
    notify(OutboundEmail.Kind.PAYMENT_FAILED, sub.user, dedupe_key=f"payment_failed:{payment.external_id}",
           subscription_number=sub.number, subscription_name=_subscription_name(sub), value=money(payment.value_cents),
           is_pix=payment.billing_type == "PIX", invoice_url=payment.invoice_url or "",
           url=site_url("/minha-vila/pagamentos"))


def card_refused(sub, payment) -> None:
    notify(OutboundEmail.Kind.CARD_REFUSED, sub.user, dedupe_key=f"card_refused:{payment.external_id}",
           subscription_number=sub.number, subscription_name=_subscription_name(sub),
           dog_name=sub.dog.name if sub.dog_id else "", value=money(payment.value_cents),
           pix_enabled=_recurring_pix_enabled(), url=site_url("/minha-vila/assinaturas"))


def _recurring_pix_enabled() -> bool:
    from apps.payments import methods

    return "PIX" in methods.allowed("recurring")


def subscription_pix_due(sub, payment, *, debit_refused: bool = False) -> None:
    """Pix do mês para quem assina por Pix sem débito automático (ou quando o débito automático não passou)."""
    from apps.subscriptions.pix_auto import TERMINAL

    kind = "refused" if debit_refused else "due"
    notify(OutboundEmail.Kind.SUBSCRIPTION_PIX_DUE, sub.user, dedupe_key=f"pix_due:{kind}:{payment.external_id}",
           subscription_number=sub.number, subscription_name=_subscription_name(sub),
           dog_name=sub.dog.name if sub.dog_id else "", value=money(payment.value_cents),
           due_date=payment.due_date.strftime("%d/%m/%Y") if payment.due_date else "",
           pix_payload=payment.pix_payload or "", invoice_url=payment.invoice_url or "", debit_refused=debit_refused,
           pix_auto_offer=not debit_refused and sub.pix_auto_status not in TERMINAL,
           url=site_url("/minha-vila/pagamentos"))


def shipped(shipment) -> None:
    if shipment.resend_of_id:
        what = "O reenvio combinado"
        ref = shipment.order.number if shipment.order_id else (shipment.cycle.code if shipment.cycle_id else shipment.number)
    elif shipment.order_id:
        what, ref = f"Seu pedido {shipment.order.number}", shipment.order.number
    elif shipment.cycle_id:
        sub = shipment.cycle.subscription
        what = f"O box do {sub.dog.name}" if sub.dog_id and sub.kind == "kit" else "Sua entrega da assinatura"
        ref = shipment.cycle.code
    else:
        what, ref = "Sua entrega", shipment.number
    codes = ", ".join(t["tracking_code"] for t in shipment.trackings()) or shipment.tracking_code
    notify(OutboundEmail.Kind.SHIPPED, shipment.user, dedupe_key=f"shipped:{shipment.pk}",
           what=what, reference=ref, carrier=shipment.carrier, tracking_code=codes,
           tracking_url=shipment.tracking_url or "", is_resend=bool(shipment.resend_of_id),
           address=_address_line(shipment.shipping_address), url=site_url("/minha-vila/entregas"))


def community_reviewed(media) -> None:
    """Avisa o assinante quando a foto que ele enviou é aprovada ou recusada (envios da equipe não avisam)."""
    if media.source != "subscriber" or not media.customer_id:
        return
    approved = media.status == "approved"
    if not approved and media.status != "rejected":
        return
    kind = OutboundEmail.Kind.COMMUNITY_APPROVED if approved else OutboundEmail.Kind.COMMUNITY_REJECTED
    notify(kind, media.customer, dedupe_key=f"{kind}:{media.pk}",
           dog_name=media.dog.name if media.dog_id else "seu cão", reason=media.rejection_reason,
           in_store=bool(media.is_public), url=site_url("/minha-vila/mural" if approved else "/minha-vila/fotos"))


def subscription_canceled(sub, message: str) -> None:
    effective = sub.cancel_effective_date
    notify(OutboundEmail.Kind.SUBSCRIPTION_CANCELED, sub.user,
           dedupe_key=f"subscription_canceled:{sub.pk}:{effective or ''}",
           subscription_number=sub.number, subscription_name=_subscription_name(sub), message=message,
           effective=effective.strftime("%d/%m/%Y") if effective else "", url=site_url("/minha-vila/assinaturas"))
