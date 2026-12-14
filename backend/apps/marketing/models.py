"""Atribuição de campanhas: leituras do QR / visitas, leads deixados na chegada e conversões (cadastro, pedido,
assinatura) ligadas à campanha que trouxe o visitante.

O visitante é identificado por um id aleatório guardado no navegador (sem cookie de terceiros). A campanha vem do
utm_campaign do link; o QR impresso aponta para /q/<código>, que registra a leitura e redireciona com as UTMs.
"""

from __future__ import annotations

from django.conf import settings
from django.db import models
from django.db.models import Q

from apps.core.models import TimeStampedModel


class CampaignVisit(models.Model):
    campaign = models.ForeignKey("backoffice.Campaign", on_delete=models.CASCADE, related_name="visits",
                                 verbose_name="campanha")
    visitor = models.CharField("visitante", max_length=40, db_index=True)
    via_qr = models.BooleanField("leitura do QR", default=False)
    landing = models.CharField("página de chegada", max_length=200, blank=True)
    device = models.CharField("aparelho", max_length=20, blank=True)
    created_at = models.DateTimeField("quando", auto_now_add=True, db_index=True)

    class Meta:
        verbose_name = "visita de campanha"
        verbose_name_plural = "visitas de campanha"
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["campaign", "created_at"])]

    def __str__(self):
        return f"{self.campaign} · {self.created_at:%d/%m %H:%M}"


class Lead(TimeStampedModel):
    """Contato deixado no convite da campanha (nome, WhatsApp, e-mail) com o consentimento LGPD registrado."""

    campaign = models.ForeignKey("backoffice.Campaign", null=True, blank=True, on_delete=models.SET_NULL,
                                 related_name="leads", verbose_name="campanha")
    visitor = models.CharField("visitante", max_length=40, blank=True, db_index=True)
    name = models.CharField("nome", max_length=160)
    email = models.EmailField("e-mail", db_index=True)
    phone = models.CharField("WhatsApp", max_length=20, blank=True)
    email_opt_in = models.BooleanField("aceita e-mail de ofertas", default=False)
    whatsapp_opt_in = models.BooleanField("aceita WhatsApp de ofertas", default=False)
    consent_version = models.CharField("versão do aviso de privacidade", max_length=20, blank=True)
    consent_text = models.TextField("texto aceito", blank=True)
    consented_at = models.DateTimeField("aceite em", null=True, blank=True)
    ip = models.GenericIPAddressField("IP", null=True, blank=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                             related_name="marketing_leads", verbose_name="cliente")
    coupon_code = models.CharField("cupom entregue", max_length=40, blank=True)
    gift = models.CharField("brinde prometido", max_length=160, blank=True)
    gift_delivered_at = models.DateTimeField("brinde entregue em", null=True, blank=True)
    contacted_at = models.DateTimeField("contatado em", null=True, blank=True)
    notes = models.TextField("observações", blank=True)

    class Meta:
        verbose_name = "lead"
        verbose_name_plural = "leads"
        ordering = ["-created_at"]
        constraints = [models.UniqueConstraint(fields=["campaign", "email"], name="lead_unique_campaign_email")]

    def __str__(self):
        return f"{self.name} <{self.email}>"

    def save(self, *args, **kwargs):
        self.email = (self.email or "").strip().lower()
        super().save(*args, **kwargs)


class Conversion(models.Model):
    """Cadastro, pedido ou assinatura feitos por um visitante que chegou pela campanha (último toque, 30 dias)."""

    class Kind(models.TextChoices):
        SIGNUP = "signup", "Cadastro"
        ORDER = "order", "Pedido da loja"
        SUBSCRIPTION = "subscription", "Assinatura"

    campaign = models.ForeignKey("backoffice.Campaign", on_delete=models.CASCADE, related_name="conversions",
                                 verbose_name="campanha")
    visitor = models.CharField("visitante", max_length=40, blank=True)
    kind = models.CharField("tipo", max_length=20, choices=Kind.choices)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                             related_name="+", verbose_name="cliente")
    order = models.ForeignKey("orders.Order", null=True, blank=True, on_delete=models.CASCADE, related_name="+")
    subscription = models.ForeignKey("subscriptions.Subscription", null=True, blank=True, on_delete=models.CASCADE,
                                     related_name="+")
    created_at = models.DateTimeField("quando", auto_now_add=True, db_index=True)

    class Meta:
        verbose_name = "conversão de campanha"
        verbose_name_plural = "conversões de campanha"
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(fields=["order"], condition=Q(order__isnull=False), name="conversion_one_per_order"),
            models.UniqueConstraint(fields=["subscription"], condition=Q(subscription__isnull=False),
                                    name="conversion_one_per_subscription"),
            models.UniqueConstraint(fields=["campaign", "user"], condition=Q(kind="signup"),
                                    name="conversion_one_signup_per_user"),
        ]

    def __str__(self):
        return f"{self.get_kind_display()} · {self.campaign}"


class SubscriptionPromo(models.Model):
    """Desconto da campanha na assinatura do box: valor cheio guardado para voltar a ele depois dos meses de promoção."""

    subscription = models.OneToOneField("subscriptions.Subscription", on_delete=models.CASCADE, related_name="campaign_promo",
                                        verbose_name="assinatura")
    campaign = models.ForeignKey("backoffice.Campaign", on_delete=models.PROTECT, related_name="subscription_promos",
                                 verbose_name="campanha")
    percent_bp = models.PositiveIntegerField("desconto (centésimos de %)")
    months = models.PositiveSmallIntegerField("meses com desconto", help_text="0 = enquanto durar a assinatura.")
    full_price_cents = models.PositiveIntegerField("mensalidade cheia (centavos)")
    discounted_price_cents = models.PositiveIntegerField("mensalidade com desconto (centavos)")
    paid_cycles = models.PositiveSmallIntegerField("mensalidades pagas com desconto", default=0)
    ended_at = models.DateTimeField("desconto encerrado em", null=True, blank=True)
    created_at = models.DateTimeField("quando", auto_now_add=True)

    class Meta:
        verbose_name = "desconto de campanha na assinatura"
        verbose_name_plural = "descontos de campanha nas assinaturas"

    def __str__(self):
        return f"{self.subscription} · {self.percent_bp / 100:g}%"
