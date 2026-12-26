"""Conversões e integrações de mídia (Meta Ads, 26/12/2026).

Duas camadas separadas:
- `Event`: o que aconteceu (compra, assinatura, carrinho...), sem depender de plataforma.
- `Delivery`: o envio daquele acontecimento a um destino (hoje só a Meta). GA4 ou Google Ads entram aqui depois, como
  outro destino, sem mexer em quem registra os eventos.

Nada aqui participa da compra: se esta parte falhar, a loja e o pagamento seguem iguais.
"""

from django.conf import settings
from django.db import models
from django.db.models import Q


class MetaConfig(models.Model):
    """Configuração da Meta (uma linha só). O token fica cifrado e nunca sai do servidor."""

    class Mode(models.TextChoices):
        TEST = "test", "Teste (só navegadores com o link de teste)"
        LIVE = "live", "Produção (visitantes que aceitaram os cookies)"

    mode = models.CharField("modo", max_length=8, choices=Mode.choices, default=Mode.TEST)
    pixel_enabled = models.BooleanField("Pixel ligado", default=False)
    capi_enabled = models.BooleanField("Conversions API ligada", default=False)
    catalog_enabled = models.BooleanField("catálogo publicado", default=False)
    send_renewals = models.BooleanField(
        "enviar renovações", default=False,
        help_text="Renovações vão como evento próprio (SubscriptionRenewal), nunca como Purchase.")
    pixel_id = models.CharField("ID do Pixel", max_length=20, blank=True)
    token_cipher = models.TextField(blank=True)
    test_event_code = models.CharField("código de eventos de teste", max_length=40, blank=True)
    tester_key = models.CharField("chave do link de teste", max_length=40, blank=True)
    catalog_key = models.CharField("chave do endereço do catálogo", max_length=40, blank=True)
    checked_at = models.DateTimeField("conexão conferida em", null=True, blank=True)
    check_ok = models.BooleanField("conexão funcionando", null=True)
    check_message = models.CharField("resultado da conferência", max_length=300, blank=True)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name="+", verbose_name="alterado por")
    updated_at = models.DateTimeField("alterado em", auto_now=True)

    class Meta:
        verbose_name = "integração Meta Ads"
        verbose_name_plural = "integração Meta Ads"

    def __str__(self):
        return f"Meta Ads ({self.get_mode_display()})"

    @classmethod
    def load(cls) -> "MetaConfig":
        """Sem gravar nada: a linha só nasce quando alguém salva no /admin."""
        return cls.objects.filter(pk=1).first() or cls(pk=1)


class Touch(models.Model):
    """Campos de origem compartilhados pelo visitante e pela conversão."""

    utm_source = models.CharField(max_length=120, blank=True)
    utm_medium = models.CharField(max_length=120, blank=True)
    utm_campaign = models.CharField(max_length=120, blank=True)
    utm_content = models.CharField(max_length=120, blank=True)
    utm_term = models.CharField(max_length=120, blank=True)
    referrer = models.CharField("site anterior", max_length=120, blank=True, help_text="Só o domínio.")
    landing = models.CharField("página de chegada", max_length=200, blank=True)
    # Identificadores de clique e de navegador: só com o aceite de cookies de marketing.
    fbclid = models.CharField(max_length=500, blank=True)
    gclid = models.CharField(max_length=500, blank=True)
    fbp = models.CharField(max_length=100, blank=True)
    fbc = models.CharField(max_length=600, blank=True)

    TOUCH = ("utm_source", "utm_medium", "utm_campaign", "utm_content", "utm_term", "referrer", "landing")
    CLICK_IDS = ("fbclid", "gclid", "fbp", "fbc")

    class Meta:
        abstract = True


class Visitor(Touch):
    """Último estado conhecido de um navegador: de onde veio e o que ele respondeu sobre cookies de marketing."""

    class Consent(models.TextChoices):
        UNKNOWN = "", "Ainda não respondeu"
        GRANTED = "granted", "Aceitou"
        DENIED = "denied", "Recusou"

    visitor = models.CharField("visitante", max_length=40, unique=True)
    consent = models.CharField("cookies de marketing", max_length=8, choices=Consent.choices, blank=True, default="")
    consent_version = models.CharField(max_length=20, blank=True)
    consent_at = models.DateTimeField(null=True, blank=True)
    touched_at = models.DateTimeField("última origem em", null=True, blank=True)
    first_touch = models.JSONField("primeira origem", default=dict, blank=True)
    tester = models.BooleanField("navegador de teste", default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    seen_at = models.DateTimeField("visto em", db_index=True)

    class Meta:
        verbose_name = "origem do visitante"
        verbose_name_plural = "origens dos visitantes"

    def __str__(self):
        return self.visitor


class Acquisition(Touch):
    """Origem congelada no momento da compra, da assinatura ou do cadastro. Uma linha por conversão."""

    visitor = models.CharField(max_length=40, blank=True, db_index=True)
    order = models.OneToOneField("orders.Order", null=True, blank=True, on_delete=models.CASCADE,
                                 related_name="acquisition")
    subscription = models.OneToOneField("subscriptions.Subscription", null=True, blank=True, on_delete=models.CASCADE,
                                        related_name="acquisition")
    signup = models.OneToOneField(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.CASCADE,
                                  related_name="acquisition", verbose_name="cadastro do cliente")
    source = models.CharField("origem", max_length=60, default="Direto")
    first_touch = models.JSONField("primeira origem", default=dict, blank=True)
    consent = models.BooleanField("aceitou cookies de marketing", default=False)
    tester = models.BooleanField("navegador de teste", default=False)
    # Contexto técnico que a Conversions API pede; só com aceite, apagado depois de RAW_DAYS.
    client_ip = models.CharField(max_length=45, blank=True)
    user_agent = models.CharField(max_length=500, blank=True)
    page = models.CharField("página", max_length=200, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        verbose_name = "origem da conversão"
        verbose_name_plural = "origens das conversões"

    def __str__(self):
        return f"{self.source} · {self.created_at:%d/%m/%Y}"


class Event(models.Model):
    """Uma ocorrência. `event_id` é o mesmo no navegador e no servidor: é ele que evita a contagem dupla."""

    class Origin(models.TextChoices):
        BROWSER = "browser", "Navegador"
        SERVER = "server", "Servidor"

    event_id = models.CharField(max_length=80, unique=True)
    name = models.CharField("evento", max_length=40)
    origin = models.CharField("quem registrou", max_length=8, choices=Origin.choices)
    occurred_at = models.DateTimeField("aconteceu em", db_index=True)
    vertical = models.CharField("negócio", max_length=8, blank=True)
    purchase_type = models.CharField("tipo de compra", max_length=24, blank=True)
    value_cents = models.PositiveIntegerField("valor (centavos)", null=True, blank=True)
    data = models.JSONField("dados do evento", default=dict, blank=True, help_text="Sem dados pessoais.")
    page = models.CharField("página", max_length=200, blank=True)
    visitor = models.CharField(max_length=40, blank=True, db_index=True)
    consent = models.BooleanField(default=False)
    tester = models.BooleanField("teste", default=False)
    order = models.ForeignKey("orders.Order", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    subscription = models.ForeignKey("subscriptions.Subscription", null=True, blank=True, on_delete=models.SET_NULL,
                                     related_name="+")
    payment = models.ForeignKey("payments.Payment", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    # Quando o Pixel confirmou o disparo no navegador. Depois de 48 h a Meta deixa de juntar as duas cópias.
    browser_at = models.DateTimeField("disparado no navegador em", null=True, blank=True)

    class Meta:
        verbose_name = "evento de conversão"
        verbose_name_plural = "eventos de conversão"
        ordering = ["-occurred_at", "-pk"]

    def __str__(self):
        return f"{self.name} · {self.event_id}"


class Delivery(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pendente"
        SENDING = "sending", "Enviando"
        SENT = "sent", "Enviado"
        FAILED = "failed", "Falhou"
        SKIPPED = "skipped", "Não enviado"

    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name="deliveries")
    destination = models.CharField("destino", max_length=12, default="meta")
    status = models.CharField("situação", max_length=8, choices=Status.choices, default=Status.PENDING)
    test = models.BooleanField("ambiente de teste", default=False)
    # Já com hash SHA-256 onde a Meta exige; apagado assim que o envio termina.
    user_data = models.JSONField(default=dict, blank=True)
    attempts = models.PositiveSmallIntegerField("tentativas", default=0)
    next_attempt_at = models.DateTimeField("próxima tentativa", null=True, blank=True)
    lease_until = models.DateTimeField(null=True, blank=True)
    last_attempt_at = models.DateTimeField("última tentativa", null=True, blank=True)
    sent_at = models.DateTimeField("enviado em", null=True, blank=True)
    message = models.CharField("resultado", max_length=300, blank=True)
    trace_id = models.CharField("fbtrace_id", max_length=60, blank=True)
    dataset = models.CharField("Pixel que recebeu", max_length=20, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "envio de evento"
        verbose_name_plural = "envios de eventos"
        ordering = ["-pk"]
        constraints = [models.UniqueConstraint(fields=["event", "destination"], name="one_delivery_per_destination")]
        indexes = [models.Index(fields=["next_attempt_at"], condition=Q(status__in=["pending", "sending"]),
                                name="tracking_delivery_queue")]

    def __str__(self):
        return f"{self.destination} · {self.get_status_display()}"
