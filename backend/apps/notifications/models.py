from django.conf import settings
from django.db import models

from apps.core.models import TimeStampedModel


class OutboundEmail(TimeStampedModel):
    """Fila de e-mails transacionais: cada aviso vira uma linha, enviada logo após o commit e reenviada pela rotina."""

    class Kind(models.TextChoices):
        EMAIL_CONFIRMATION = "email_confirmation", "Confirmação de e-mail"
        WELCOME = "welcome", "Boas-vindas"
        ACCOUNT_CREATED = "account_created", "Conta criada no checkout"
        PASSWORD_RESET = "password_reset", "Recuperação de senha"
        ORDER_PAID = "order_paid", "Pedido confirmado"
        ORDER_CANCELED = "order_canceled", "Pedido cancelado"
        SUBSCRIPTION_STARTED = "subscription_started", "Assinatura ativada"
        CYCLE_PAID = "cycle_paid", "Mensalidade confirmada"
        PAYMENT_FAILED = "payment_failed", "Cobrança não aprovada"
        CARD_REFUSED = "card_refused", "Cartão recusado na mensalidade"
        SUBSCRIPTION_PIX_DUE = "subscription_pix_due", "Pix da mensalidade"
        SHIPPED = "shipped", "Pedido enviado"
        SUBSCRIPTION_CANCELED = "subscription_canceled", "Assinatura cancelada"
        COMMUNITY_APPROVED = "community_approved", "Foto aprovada no Mural da Vila"
        COMMUNITY_REJECTED = "community_rejected", "Foto não aprovada"
        LEAD_WELCOME = "lead_welcome", "Convite da campanha (QR Code)"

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


class EmailTemplate(models.Model):
    """Ajustes do gestor sobre um aviso: ligar/desligar, assunto e texto principal. Em branco = texto padrão."""

    kind = models.CharField("aviso", max_length=30, choices=OutboundEmail.Kind.choices, unique=True)
    enabled = models.BooleanField("ativo", default=True)
    subject = models.CharField("assunto", max_length=200, blank=True)
    intro = models.TextField("texto principal", blank=True)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name="+", verbose_name="alterado por")
    updated_at = models.DateTimeField("alterado em", auto_now=True)

    class Meta:
        verbose_name = "modelo de e-mail"
        verbose_name_plural = "modelos de e-mail"

    def __str__(self):
        return self.get_kind_display()


class EmailBrand(models.Model):
    """Visual de todos os e-mails (logo, cores, assinatura, rodapé e redes). Linha única, editada em /admin/emails."""

    options = models.JSONField("ajustes", default=dict, blank=True,
                                help_text="Só o que difere do padrão da marca; o resto vem de brand.DEFAULTS.")
    logo_image = models.ImageField("logo próprio", upload_to="emails/", blank=True)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name="+", verbose_name="alterado por")
    updated_at = models.DateTimeField("alterado em", auto_now=True)

    class Meta:
        verbose_name = "visual dos e-mails"
        verbose_name_plural = "visual dos e-mails"

    def __str__(self):
        return "Visual dos e-mails"

    @classmethod
    def current(cls) -> "EmailBrand":
        return cls.objects.filter(pk=1).first() or cls(pk=1)
