"""Conversas do WhatsApp: recebimento pelo webhook, resposta do bot, passagem para a equipe e boas-vindas.

Regras:
- Texto livre só nas 24 horas seguintes à última mensagem do cliente (regra da Meta). Fora disso, só template.
- A PetVila só inicia conversa com quem marcou o aceite de WhatsApp, uma vez por número. Não há envio em massa.
- Com uma pessoa na conversa, o bot fica quieto até alguém devolver a conversa a ele.
- WHATSAPP_BOT_ENABLED=false no servidor impede qualquer envio; as mensagens recebidas continuam guardadas.
"""

from __future__ import annotations

import logging
import re
import subprocess
import sys
import time
import unicodedata
from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.core.exceptions import DomainError
from apps.core.services import get_setting
from apps.marketing import crm
from apps.marketing.models import Contact

from . import bot, client
from .models import Conversation, Message

log = logging.getLogger(__name__)

WINDOW = timedelta(hours=24)
BUSY = timedelta(minutes=4)  # maior que o tempo máximo de uma resposta (IA + envio)
STALE = timedelta(minutes=30)
MAX_BOT_REPLIES_PER_DAY = 40
STATUS_RANK = {"sending": 0, "accepted": 1, "sent": 2, "delivered": 3, "read": 4}
OPT_OUT_WORDS = {"sair", "parar", "pare", "stop", "descadastrar", "descadastro", "cancelar mensagens",
                 "nao quero receber", "nao quero receber mensagens", "nao quero mais receber mensagens"}
MEDIA_LABEL = {"audio": "[áudio]", "image": "[imagem]", "video": "[vídeo]", "document": "[documento]",
               "sticker": "[figurinha]", "location": "[localização]", "contacts": "[contato]"}
OPT_OUT_REPLY = "Pronto, você não vai mais receber novidades da PetVila por aqui. Se precisar de algo, é só chamar."
MEDIA_REPLY = ("Por enquanto eu só consigo ler mensagens de texto. Pode me escrever o que você precisa? "
               "Se preferir, peça para falar com uma pessoa da equipe.")
FALLBACK_REPLY = "Vou chamar uma pessoa da equipe para continuar com você por aqui."


# ---- telefones ---------------------------------------------------------------------------------------------------

def local_phone(wa_id: str) -> str:
    """Número da Meta para o formato do CRM. A Meta pode omitir o nono dígito de celulares brasileiros."""
    digits = re.sub(r"\D", "", wa_id or "")
    if digits.startswith("55") and len(digits) in (12, 13):
        digits = digits[2:]
        if len(digits) == 10 and digits[2] in "6789":
            digits = digits[:2] + "9" + digits[2:]
    return digits


def contacts_for(phone: str):
    variants = {phone}
    if len(phone) == 11 and phone[2] == "9":
        variants.add(phone[:2] + phone[3:])
    return Contact.objects.filter(phone__in=variants)


def _conversation(phone: str, wa_id: str, name: str = "", contact: Contact | None = None) -> Conversation:
    if contact is None:
        contact = contacts_for(phone).order_by("-whatsapp_opt_in", "-last_seen_at").first()
    conv, _ = Conversation.objects.get_or_create(phone=phone, defaults={
        "wa_id": wa_id, "name": ((contact.name if contact else "") or name)[:160], "contact": contact})
    return conv


# ---- processo separado -------------------------------------------------------------------------------------------

def spawn(*args: str) -> None:
    """Responde em outro processo: a Meta precisa do 200 em segundos e a IA pode demorar mais que isso."""
    manage = Path(settings.BASE_DIR) / "manage.py"
    subprocess.Popen([sys.executable, str(manage), "whatsapp_worker", *args],
                     stdout=subprocess.DEVNULL, stderr=None, start_new_session=True)


# ---- webhook -----------------------------------------------------------------------------------------------------

def handle_webhook(payload: dict) -> None:
    for entry in payload.get("entry") or []:
        for change in entry.get("changes") or []:
            value = change.get("value") or {}
            number = str((value.get("metadata") or {}).get("phone_number_id") or "")
            if change.get("field") != "messages" or number != settings.WHATSAPP_PHONE_NUMBER_ID:
                continue
            names = {str(c.get("wa_id")): str((c.get("profile") or {}).get("name") or "")
                     for c in value.get("contacts") or []}
            for msg in value.get("messages") or []:
                receive(msg, names.get(str(msg.get("from")), ""))
            for st in value.get("statuses") or []:
                apply_status(st)


def _content(msg: dict) -> tuple[str, str]:
    kind = str(msg.get("type") or "unknown")[:20]
    if kind == "text":
        return kind, str((msg.get("text") or {}).get("body") or "")
    if kind == "button":
        return "text", str((msg.get("button") or {}).get("text") or "")
    if kind == "interactive":
        data = msg.get("interactive") or {}
        chosen = data.get("button_reply") or data.get("list_reply") or {}
        return "text", str(chosen.get("title") or "")
    caption = str((msg.get(kind) or {}).get("caption") or "") if isinstance(msg.get(kind), dict) else ""
    return kind, f"{MEDIA_LABEL.get(kind, '[mensagem não suportada]')} {caption}".strip()


def receive(msg: dict, name: str = "") -> None:
    wa_id, wamid = str(msg.get("from") or ""), str(msg.get("id") or "")
    if not wa_id.isdigit() or not wamid or msg.get("type") in ("reaction", "system"):
        return
    kind, text = _content(msg)
    phone, now = local_phone(wa_id), timezone.now()
    start = False
    with transaction.atomic():
        conv = Conversation.objects.select_for_update().get(pk=_conversation(phone, wa_id, name).pk)
        try:
            with transaction.atomic():
                Message.objects.create(conversation=conv, author=Message.Author.CUSTOMER, kind=kind, text=text,
                                       status=Message.Status.RECEIVED, wamid=wamid)
        except IntegrityError:
            return  # a Meta reenvia o mesmo aviso
        conv.wa_id, conv.last_inbound_at, conv.last_message_at = wa_id, now, now
        conv.name = conv.name or name[:160]
        if conv.mode == Conversation.Mode.BOT and bot_active():
            conv.bot_pending = True
            start = conv.bot_busy_until is None or conv.bot_busy_until < now
        elif conv.waiting_team_since is None:
            conv.waiting_team_since = now
            conv.waiting_reason = conv.waiting_reason or "Mensagem nova"
        conv.save()
        if start:
            pk = str(conv.pk)
            transaction.on_commit(lambda: spawn("--reply", pk))
    if wants_opt_out(text):  # vale mesmo com o bot desligado ou com uma pessoa na conversa
        opt_out(conv)


def apply_status(st: dict) -> None:
    status = str(st.get("status") or "")
    if status != "failed" and status not in STATUS_RANK:
        return
    with transaction.atomic():
        msg = Message.objects.select_for_update().filter(wamid=str(st.get("id") or "")).first()
        if msg is None or msg.status == Message.Status.FAILED or msg.author == Message.Author.CUSTOMER:
            return
        if status == "failed":
            err = (st.get("errors") or [{}])[0]
            _mark_failed(msg, f"{err.get('code', '')}: {err.get('title') or err.get('message') or 'não entregue'}")
        elif STATUS_RANK[status] > STATUS_RANK.get(msg.status, 0):
            msg.status = status
            msg.save(update_fields=["status"])


def _mark_failed(msg: Message, error: str) -> None:
    msg.status, msg.error, msg.dedupe_key = Message.Status.FAILED, error[:300], None
    msg.save(update_fields=["status", "error", "dedupe_key"])


# ---- envio -------------------------------------------------------------------------------------------------------

def bot_active() -> bool:
    return bool(get_setting("whatsapp_bot_active")) and client.can_send() and bool(settings.ANTHROPIC_API_KEY)


def window_open(conv: Conversation) -> bool:
    return conv.last_inbound_at is not None and timezone.now() - conv.last_inbound_at < WINDOW


def _deliver(msg: Message, call) -> bool:
    try:
        wamid = call()
    except client.WhatsAppError as exc:
        log.warning("WhatsApp: envio da mensagem %s falhou: %s", msg.pk, exc)
        _mark_failed(msg, str(exc))
        return False
    msg.wamid, msg.status = wamid, Message.Status.ACCEPTED
    msg.save(update_fields=["wamid", "status"])
    Conversation.objects.filter(pk=msg.conversation_id).update(last_message_at=timezone.now())
    return True


def _send_text(conv: Conversation, text: str, author: str, sent_by=None) -> Message:
    msg = Message.objects.create(conversation=conv, author=author, text=text, status=Message.Status.SENDING,
                                 sent_by=sent_by)
    _deliver(msg, lambda: client.send_text(conv.wa_id, text))
    return msg


# ---- descadastro -------------------------------------------------------------------------------------------------

def wants_opt_out(text: str) -> bool:
    plain = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z ]", "", plain).strip() in OPT_OUT_WORDS


def opt_out(conv: Conversation) -> None:
    """Tira o aceite de WhatsApp de todos os contatos com esse número. O atendimento continua se a pessoa chamar."""
    for contact in contacts_for(conv.phone).filter(whatsapp_opt_in=True):
        crm.opt_out(contact, channel="whatsapp", reason="Pedido pelo WhatsApp")


# ---- resposta do bot ---------------------------------------------------------------------------------------------

def _answer(conv: Conversation, last: Message) -> bot.Answer:
    if wants_opt_out(last.text):
        return bot.Answer(OPT_OUT_REPLY, opt_out=True)
    if last.kind != "text":
        return bot.Answer(MEDIA_REPLY)
    since = timezone.now() - timedelta(days=1)
    if conv.messages.filter(author=Message.Author.BOT, created_at__gte=since).count() >= MAX_BOT_REPLIES_PER_DAY:
        return bot.Answer(FALLBACK_REPLY, handoff=True, reason="Muitas mensagens no mesmo dia")
    try:
        return bot.ask(conv)
    except Exception as exc:  # noqa: BLE001 - rede, cota ou resposta fora do formato: a equipe assume
        log.warning("WhatsApp: a IA não respondeu à conversa %s (%s)", conv.pk, type(exc).__name__)
        return bot.Answer(FALLBACK_REPLY, handoff=True, reason="O bot não conseguiu responder")


def _claim(pk: int) -> bool:
    now = timezone.now()
    with transaction.atomic():
        conv = Conversation.objects.select_for_update().filter(pk=pk).first()
        if conv is None or not conv.bot_pending or (conv.bot_busy_until and conv.bot_busy_until > now):
            return False
        conv.bot_busy_until = now + BUSY
        conv.save(update_fields=["bot_busy_until", "updated_at"])
    return True


def reply(pk: int, *, pause: float = 4.0) -> None:
    """Responde às mensagens pendentes. A pausa junta mensagens mandadas em sequência numa resposta só."""
    if not _claim(pk):
        return
    try:
        while True:
            time.sleep(pause)
            conv = Conversation.objects.get(pk=pk)
            last = conv.messages.filter(author=Message.Author.CUSTOMER).last()
            if last is None or not _still_bot(conv):
                Conversation.objects.filter(pk=pk).update(bot_pending=False, bot_busy_until=None)
                return
            answer = _answer(conv, last)
            if _finish(pk, last, answer):
                return
            Conversation.objects.filter(pk=pk).update(bot_busy_until=timezone.now() + BUSY)
    except Exception:
        # Só aqui: depois de uma resposta enviada, outro processo já pode estar cuidando da próxima mensagem.
        Conversation.objects.filter(pk=pk).update(bot_busy_until=None)
        raise


def _still_bot(conv: Conversation) -> bool:
    return conv.mode == Conversation.Mode.BOT and bot_active() and window_open(conv)


def _finish(pk: int, last: Message, answer: bot.Answer) -> bool:
    """Envia, se nada mudou enquanto a IA pensava. False = chegou mensagem nova, é preciso responder de novo."""
    with transaction.atomic():
        conv = Conversation.objects.select_for_update().get(pk=pk)
        if conv.mode != Conversation.Mode.BOT:  # alguém da equipe assumiu
            conv.bot_pending, conv.bot_busy_until = False, None
            conv.save(update_fields=["bot_pending", "bot_busy_until", "updated_at"])
            return True
        if conv.messages.filter(author=Message.Author.CUSTOMER, pk__gt=last.pk).exists():
            return False
        conv.bot_pending, conv.bot_busy_until = False, None
        if answer.handoff:
            conv.mode = Conversation.Mode.HUMAN
            conv.waiting_team_since, conv.waiting_reason = timezone.now(), answer.reason or "Pediu atendimento"
        conv.save()
        msg = Message.objects.create(conversation=conv, author=Message.Author.BOT, text=answer.reply,
                                     status=Message.Status.SENDING)
    if answer.opt_out:
        opt_out(conv)
    if not _deliver(msg, lambda: client.send_text(conv.wa_id, answer.reply)) and not answer.handoff:
        Conversation.objects.filter(pk=pk).update(waiting_team_since=timezone.now(),
                                                  waiting_reason="A resposta do bot não foi enviada")
        notify_team(conv, "A resposta do bot não foi enviada")
    if answer.handoff:
        notify_team(conv, conv.waiting_reason)
    return True


def notify_team(conv: Conversation, reason: str) -> None:
    """E-mail para o Atendimento. Sem telefone nem texto da conversa: o detalhe fica no /admin."""
    from django.utils.html import escape, linebreaks

    from apps.core import contacts
    from apps.notifications.services import send_raw

    link = f"{settings.ADMIN_URL}/admin/atendimento/whatsapp"
    text = f"Uma conversa do WhatsApp espera a equipe.\nMotivo: {reason}\nAbrir: {link}"
    try:
        send_raw(contacts.email("atendimento"), "WhatsApp: conversa esperando a equipe", text, linebreaks(escape(text)))
    except Exception as exc:  # noqa: BLE001 - o aviso é um extra; a conversa já está marcada no painel
        log.warning("WhatsApp: aviso à equipe falhou (%s)", type(exc).__name__)


def retry_stuck() -> int:
    """Rotina: conversa que ficou sem resposta porque o processo caiu. A equipe assume, em vez de responder tarde."""
    limit = timezone.now() - STALE
    stuck = list(Conversation.objects.filter(bot_pending=True, last_inbound_at__lt=limit))
    for conv in stuck:
        Conversation.objects.filter(pk=conv.pk).update(
            bot_pending=False, bot_busy_until=None, mode=Conversation.Mode.HUMAN,
            waiting_team_since=timezone.now(), waiting_reason="O bot não conseguiu responder")
        notify_team(conv, "O bot não conseguiu responder")
    return len(stuck)


# ---- boas-vindas (template) ----------------------------------------------------------------------------------------

def send_welcome(contact: Contact, *, sent_by=None) -> Message:
    """Uma mensagem de boas-vindas, pelo template aprovado, a quem marcou o aceite de WhatsApp."""
    if not contact.whatsapp_opt_in:
        raise DomainError("Este contato não aceitou receber mensagens pelo WhatsApp.")
    phone = local_phone("55" + contact.phone) if contact.phone else ""
    if not phone:
        raise DomainError("Este contato não tem um WhatsApp válido.")
    if not client.can_send(template=True):
        raise DomainError("O envio pelo WhatsApp ainda não está ligado no servidor.")
    conv = _conversation(phone, "55" + phone, contact=contact)
    first = (contact.name.split() or ["tudo bem"])[0][:60]
    try:
        with transaction.atomic():
            msg = Message.objects.create(
                conversation=conv, author=Message.Author.TEAM if sent_by else Message.Author.BOT, kind="template",
                text=f"[Boas-vindas enviadas para {first}]", status=Message.Status.SENDING, sent_by=sent_by,
                dedupe_key=f"welcome:{phone}")
    except IntegrityError:
        raise DomainError("As boas-vindas já foram enviadas para este número.") from None
    _deliver(msg, lambda: client.send_welcome(conv.wa_id, first))
    return msg


def welcome_new_signup(contact: Contact) -> None:
    """Cadastro novo no site: manda as boas-vindas sozinho, se o gestor ligou essa opção no /admin."""
    if contact.whatsapp_opt_in and contact.phone and get_setting("whatsapp_welcome_active") \
            and client.can_send(template=True):
        pk = str(contact.pk)
        transaction.on_commit(lambda: spawn("--welcome", pk))


# ---- ações da equipe ---------------------------------------------------------------------------------------------

def team_reply(conv: Conversation, text: str, actor) -> Message:
    text = (text or "").strip()
    if not text:
        raise DomainError("Escreva a mensagem.")
    if len(text) > 4000:
        raise DomainError("A mensagem pode ter até 4.000 caracteres.")
    if not client.can_send():
        raise DomainError("O envio pelo WhatsApp ainda não está ligado no servidor.")
    if not window_open(conv):
        raise DomainError("Passaram 24 horas da última mensagem do cliente. A Meta só deixa responder depois que "
                          "ele escrever de novo.")
    take(conv)
    msg = _send_text(conv, text, Message.Author.TEAM, sent_by=actor)
    if msg.status == Message.Status.FAILED:
        raise DomainError(f"A mensagem não foi enviada. {msg.error}")
    Conversation.objects.filter(pk=conv.pk).update(waiting_team_since=None, waiting_reason="")
    return msg


def take(conv: Conversation) -> None:
    Conversation.objects.filter(pk=conv.pk).update(mode=Conversation.Mode.HUMAN, bot_pending=False)


def release(conv: Conversation) -> None:
    """Devolve ao bot. Ele volta a responder na próxima mensagem do cliente."""
    Conversation.objects.filter(pk=conv.pk).update(mode=Conversation.Mode.BOT, waiting_team_since=None,
                                                   waiting_reason="")
