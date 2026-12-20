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
    contact = models.ForeignKey("Contact", null=True, blank=True, on_delete=models.SET_NULL, related_name="leads",
                                verbose_name="contato do CRM")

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
    """Desconto na assinatura do box, vindo de uma campanha (QR Code) ou de um cupom com "vale na assinatura do Club".
    O valor cheio fica guardado para voltar a ele depois dos meses de desconto."""

    subscription = models.OneToOneField("subscriptions.Subscription", on_delete=models.CASCADE, related_name="campaign_promo",
                                        verbose_name="assinatura")
    campaign = models.ForeignKey("backoffice.Campaign", null=True, blank=True, on_delete=models.PROTECT,
                                 related_name="subscription_promos", verbose_name="campanha")
    coupon = models.ForeignKey("backoffice.Coupon", null=True, blank=True, on_delete=models.PROTECT,
                               related_name="subscription_promos", verbose_name="cupom")
    percent_bp = models.PositiveIntegerField("desconto (centésimos de %)", default=0, help_text="0 em cupom de valor fixo.")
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
        off = self.full_price_cents - self.discounted_price_cents
        return f"{self.subscription} · {self.coupon or self.campaign} · −{off / 100:.2f}"


class Contact(TimeStampedModel):
    """CRM central (PDR pré-lançamento): uma pessoa por e-mail. Junta interesse no Club, na Store e em novidades,
    lista de espera, leads de campanha e a conta da loja, sem um status único que apague o histórico.

    Origem (first_*) é a da primeira entrada conhecida e não é sobrescrita por cadastros seguintes.
    Opt-in de e-mail e de WhatsApp são separados, desmarcados por padrão e nunca presumidos.
    """

    class Interest(models.TextChoices):
        CLUB = "club", "Club (assinatura)"
        STORE = "store", "Store (loja)"
        NEWS = "news", "Novidades"

    email = models.EmailField("e-mail", unique=True)
    name = models.CharField("nome", max_length=160, blank=True)
    phone = models.CharField("WhatsApp", max_length=20, blank=True, db_index=True, help_text="Só dígitos, com DDD.")
    interests = models.JSONField("interesses", default=list, blank=True)
    preferred_plan = models.CharField("plano de interesse", max_length=20, blank=True)
    first_seen_at = models.DateTimeField("primeiro cadastro", null=True, blank=True,
                                         help_text="Data original da primeira entrada. Vazia quando não se sabe.")
    first_source = models.CharField("origem", max_length=60, blank=True)
    first_page = models.CharField("página de origem", max_length=200, blank=True)
    first_campaign = models.ForeignKey("backoffice.Campaign", null=True, blank=True, on_delete=models.SET_NULL,
                                       related_name="+", verbose_name="campanha de origem")
    first_utm = models.JSONField("UTMs da origem", default=dict, blank=True)
    heard_from = models.CharField("como conheceu a PetVila", max_length=20, blank=True, db_index=True,
                                  help_text="Resposta do formulário (ex.: condominio). Vale a mais recente.")
    heard_from_detail = models.CharField("detalhe de como conheceu", max_length=120, blank=True,
                                         help_text="Ex.: nome do condomínio ou de quem indicou.")
    last_seen_at = models.DateTimeField("último cadastro", null=True, blank=True)
    email_opt_in = models.BooleanField("aceita e-mail de novidades", default=False)
    email_opt_in_at = models.DateTimeField("opt-in de e-mail em", null=True, blank=True)
    whatsapp_opt_in = models.BooleanField("aceita WhatsApp de novidades", default=False)
    whatsapp_opt_in_at = models.DateTimeField("opt-in de WhatsApp em", null=True, blank=True)
    unsubscribed_at = models.DateTimeField("descadastro de comunicações em", null=True, blank=True)
    privacy_version = models.CharField("versão do aviso de privacidade", max_length=20, blank=True)
    privacy_text = models.TextField("texto aceito", blank=True)
    privacy_accepted_at = models.DateTimeField("aceite em", null=True, blank=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                             related_name="crm_contacts", verbose_name="conta na loja")
    notes = models.TextField("observações", blank=True)

    class Meta:
        verbose_name = "contato do CRM"
        verbose_name_plural = "contatos do CRM"
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.name} <{self.email}>"

    def save(self, *args, **kwargs):
        self.email = (self.email or "").strip().lower()
        super().save(*args, **kwargs)


class ContactEvent(models.Model):
    """Histórico do contato: cada cadastro, entrada/saída da lista de espera, convite, conversão e importação."""

    class Kind(models.TextChoices):
        SIGNUP = "signup", "Cadastro de interesse"
        WAITLIST_JOIN = "waitlist_join", "Entrou na lista de espera"
        WAITLIST_LEAVE = "waitlist_leave", "Saiu da lista de espera"
        INVITED = "invited", "Convidado para assinar"
        CONVERTED = "converted", "Virou assinante"
        CAMPAIGN_LEAD = "campaign_lead", "Lead de campanha (QR)"
        IMPORTED = "imported", "Importado da landing"
        OPT_OUT = "opt_out", "Descadastro de comunicações"
        NOTE = "note", "Anotação"

    contact = models.ForeignKey(Contact, on_delete=models.CASCADE, related_name="events", verbose_name="contato")
    kind = models.CharField("tipo", max_length=20, choices=Kind.choices)
    source = models.CharField("origem", max_length=60, blank=True)
    page = models.CharField("página", max_length=200, blank=True)
    campaign = models.ForeignKey("backoffice.Campaign", null=True, blank=True, on_delete=models.SET_NULL,
                                 related_name="+", verbose_name="campanha")
    data = models.JSONField("detalhes", default=dict, blank=True)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                              related_name="+", verbose_name="feito por")
    dedupe_key = models.CharField(max_length=120, unique=True, null=True, blank=True)
    created_at = models.DateTimeField("quando", db_index=True)

    class Meta:
        verbose_name = "evento do contato"
        verbose_name_plural = "eventos do contato"
        ordering = ["-created_at", "-pk"]

    def __str__(self):
        return f"{self.get_kind_display()} · {self.contact_id}"


class WaitlistEntry(TimeStampedModel):
    """Inscrição na lista de espera do Club. Uma ativa (inscrito ou convidado) por contato; as antigas ficam."""

    class Status(models.TextChoices):
        WAITING = "waiting", "Inscrito"
        INVITED = "invited", "Convidado"
        CONVERTED = "converted", "Virou assinante"
        REMOVED = "removed", "Saiu da lista"

    contact = models.ForeignKey(Contact, on_delete=models.CASCADE, related_name="waitlist", verbose_name="contato")
    status = models.CharField("situação", max_length=20, choices=Status.choices, default=Status.WAITING,
                              db_index=True)
    preferred_plan = models.CharField("plano de interesse", max_length=20, blank=True)
    source = models.CharField("origem", max_length=60, blank=True)
    joined_at = models.DateTimeField("entrou em", db_index=True)
    invited_at = models.DateTimeField("convidado em", null=True, blank=True)
    converted_at = models.DateTimeField("virou assinante em", null=True, blank=True)
    removed_at = models.DateTimeField("saiu em", null=True, blank=True)
    subscription = models.ForeignKey("subscriptions.Subscription", null=True, blank=True, on_delete=models.SET_NULL,
                                     related_name="+", verbose_name="assinatura")

    class Meta:
        verbose_name = "inscrição na lista de espera"
        verbose_name_plural = "lista de espera"
        ordering = ["joined_at", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["contact"], condition=Q(status__in=["waiting", "invited"]),
                                    name="waitlist_one_active_per_contact"),
        ]

    def __str__(self):
        return f"{self.contact} · {self.get_status_display()}"
