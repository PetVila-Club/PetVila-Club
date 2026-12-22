from django.conf import settings
from django.db import models

from apps.core.models import TimeStampedModel


class Conversation(TimeStampedModel):
    """Conversa 1:1 com um número. `mode` diz quem responde: o bot ou uma pessoa da equipe."""

    class Mode(models.TextChoices):
        BOT = "bot", "Bot"
        HUMAN = "human", "Equipe"

    phone = models.CharField("WhatsApp", max_length=20, unique=True, help_text="Só dígitos, com DDD e nono dígito.")
    wa_id = models.CharField("número na Meta", max_length=20, help_text="Como a Meta identifica o número (com 55).")
    name = models.CharField("nome", max_length=160, blank=True)
    contact = models.ForeignKey("marketing.Contact", null=True, blank=True, on_delete=models.SET_NULL,
                                related_name="whatsapp_conversations", verbose_name="contato do CRM")
    mode = models.CharField("quem responde", max_length=10, choices=Mode.choices, default=Mode.BOT)
    waiting_team_since = models.DateTimeField("esperando a equipe desde", null=True, blank=True, db_index=True)
    waiting_reason = models.CharField("motivo", max_length=200, blank=True)
    last_inbound_at = models.DateTimeField("última mensagem do cliente", null=True, blank=True)
    last_message_at = models.DateTimeField("última mensagem", null=True, blank=True, db_index=True)
    # Fila do bot: há mensagem do cliente sem resposta, e até quando um processo está cuidando dela.
    bot_pending = models.BooleanField("aguardando o bot", default=False)
    bot_busy_until = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "conversa do WhatsApp"
        verbose_name_plural = "conversas do WhatsApp"
        ordering = ["-last_message_at", "-pk"]

    def __str__(self):
        return f"{self.name or 'Sem nome'} · final {self.phone[-4:]}"


class Message(models.Model):
    class Author(models.TextChoices):
        CUSTOMER = "customer", "Cliente"
        BOT = "bot", "Bot"
        TEAM = "team", "Equipe"

    class Status(models.TextChoices):
        RECEIVED = "received", "Recebida"
        SENDING = "sending", "Enviando"
        ACCEPTED = "accepted", "Aceita pela Meta"
        SENT = "sent", "Enviada"
        DELIVERED = "delivered", "Entregue"
        READ = "read", "Lida"
        FAILED = "failed", "Falhou"

    conversation = models.ForeignKey(Conversation, on_delete=models.CASCADE, related_name="messages",
                                     verbose_name="conversa")
    author = models.CharField("autor", max_length=10, choices=Author.choices)
    kind = models.CharField("tipo", max_length=20, default="text")
    text = models.TextField("texto", blank=True)
    status = models.CharField("situação", max_length=12, choices=Status.choices)
    error = models.CharField("erro", max_length=300, blank=True)
    wamid = models.CharField("ID na Meta", max_length=200, unique=True, null=True, blank=True)
    # "welcome:<telefone>": uma mensagem de boas-vindas por número. Falha libera a chave para tentar de novo.
    dedupe_key = models.CharField(max_length=60, unique=True, null=True, blank=True)
    sent_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                related_name="+", verbose_name="enviada por")
    created_at = models.DateTimeField("quando", auto_now_add=True, db_index=True)

    class Meta:
        verbose_name = "mensagem do WhatsApp"
        verbose_name_plural = "mensagens do WhatsApp"
        ordering = ["pk"]

    def __str__(self):
        return f"{self.get_author_display()} · {self.get_status_display()}"
