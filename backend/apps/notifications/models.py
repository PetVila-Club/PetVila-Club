from django.conf import settings
from django.db import models

from apps.core.models import TimeStampedModel


class OutboundEmail(TimeStampedModel):
    """Fila de e-mails transacionais: cada aviso vira uma linha, enviada logo após o commit e reenviada pela rotina."""

    class Kind(models.TextChoices):
        WELCOME = "welcome", "Boas-vindas"
        PASSWORD_RESET = "password_reset", "Recuperação de senha"
        ORDER_PAID = "order_paid", "Pedido confirmado"
        ORDER_CANCELED = "order_canceled", "Pedido cancelado"
        SUBSCRIPTION_STARTED = "subscription_started", "Assinatura ativada"
        CYCLE_PAID = "cycle_paid", "Mensalidade confirmada"
        PAYMENT_FAILED = "payment_failed", "Cobrança não aprovada"
        SHIPPED = "shipped", "Pedido enviado"
        SUBSCRIPTION_CANCELED = "subscription_canceled", "Assinatura cancelada"

    class Status(models.TextChoices):
        PENDING = "pending", "Na fila"
        SENT = "sent", "Enviado"
        FAILED = "failed", "Falhou"

    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                             related_name="emails", verbose_name="cliente")
    to_email = models.EmailField("para")
    kind = models.CharField("tipo", max_length=30, choices=Kind.choices)
    subject = models.CharField("assunto", max_length=200, blank=True)
    context = models.JSONField("dados do aviso", default=dict, blank=True)
    dedupe_key = models.CharField(max_length=160, unique=True, null=True, blank=True)
    retryable = models.BooleanField("pode reenviar", default=True,
                                    help_text="Falso quando o conteúdo tem link de uso único que não fica salvo.")
    status = models.CharField("situação", max_length=10, choices=Status.choices, default=Status.PENDING)
    attempts = models.PositiveSmallIntegerField("tentativas", default=0)
    provider_message_id = models.CharField("ID no provedor", max_length=120, blank=True)
    error = models.TextField("último erro", blank=True)
    sent_at = models.DateTimeField("enviado em", null=True, blank=True)

    class Meta:
        verbose_name = "e-mail enviado"
        verbose_name_plural = "e-mails enviados"
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["status", "created_at"])]

    def __str__(self):
        return f"{self.get_kind_display()} para {self.to_email}"
