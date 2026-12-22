from django.conf import settings
from django.db import models

from apps.catalog.models import SKU
from apps.core.models import TimeStampedModel


class Shipment(TimeStampedModel):
    """Ordem de separação e expedição (LOG-01/02). Um kit por cão, um envio por pedido avulso."""

    class Kind(models.TextChoices):
        STORE = "store", "Pedido avulso"
        KIT = "kit", "Kit do ciclo"
        FOOD = "food", "Ração recorrente"
        RESEND = "resend", "Reenvio"

    class Status(models.TextChoices):
        PENDING = "pending", "Aguardando separação"
        PICKING = "picking", "Em separação"
        DIVERGENT = "divergent", "Conferência com divergência"
        CHECKED = "checked", "Conferido"
        SHIPPED = "shipped", "Expedido"
        DELIVERED = "delivered", "Entregue"
        EXCEPTION = "exception", "Ocorrência"
        CANCELED = "canceled", "Cancelado"

    kind = models.CharField("tipo", max_length=10, choices=Kind.choices)
    status = models.CharField("situação", max_length=20, choices=Status.choices, default=Status.PENDING)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="shipments")
    order = models.ForeignKey("orders.Order", null=True, blank=True, on_delete=models.PROTECT, related_name="shipments")
    cycle = models.ForeignKey("subscriptions.Cycle", null=True, blank=True, on_delete=models.PROTECT, related_name="shipments")
    resend_of = models.ForeignKey("self", null=True, blank=True, on_delete=models.PROTECT, related_name="resends",
                                  verbose_name="reenvio de")
    shipping_address = models.JSONField("endereço")
    carrier = models.CharField("transportador", max_length=80, blank=True)
    service = models.CharField("serviço", max_length=80, blank=True)
    tracking_code = models.CharField("rastreio", max_length=80, blank=True)
    tracking_url = models.URLField("link de rastreio", blank=True)
    label_registered_at = models.DateTimeField("etiqueta registrada em", null=True, blank=True)
    divergences = models.JSONField("divergências da conferência", default=list, blank=True)
    checked_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
                                   verbose_name="conferido por")
    shipped_at = models.DateTimeField("expedido em", null=True, blank=True)
    delivered_at = models.DateTimeField("entregue em", null=True, blank=True)
    delivery_source = models.CharField("entrega informada por", max_length=20, blank=True)
    # Etiqueta comprada pela loja no Melhor Envio (vazio quando registrada à mão).
    label_provider = models.CharField("etiqueta por", max_length=20, blank=True)
    label_external_id = models.CharField("id da etiqueta no provedor", max_length=80, blank=True, db_index=True)
    label_external_status = models.CharField("situação da etiqueta no provedor", max_length=40, blank=True)
    label_service_id = models.PositiveIntegerField("serviço de frete (id)", null=True, blank=True)
    label_cost_cents = models.PositiveIntegerField("custo da etiqueta (centavos)", null=True, blank=True)
    label_print_url = models.URLField("link de impressão", max_length=500, blank=True)
    label_commercial = models.BooleanField("envio com NF-e", null=True, blank=True)
    archived_at = models.DateTimeField("arquivado (fora do board) em", null=True, blank=True)

    class Meta:
        verbose_name = "expedição"
        verbose_name_plural = "expedições"
        ordering = ["status", "created_at"]
        constraints = [
            models.UniqueConstraint(fields=["order"], condition=models.Q(resend_of__isnull=True, order__isnull=False),
                                    name="one_primary_shipment_per_order"),
            models.UniqueConstraint(fields=["cycle"], condition=models.Q(resend_of__isnull=True, cycle__isnull=False),
                                    name="one_primary_shipment_per_cycle"),
        ]

    def __str__(self):
        return f"{self.number} · {self.get_status_display()}"

    @property
    def number(self) -> str:
        return f"EX-{self.pk:06d}" if self.pk else "EX-novo"


class ShipmentLine(models.Model):
    shipment = models.ForeignKey(Shipment, on_delete=models.CASCADE, related_name="lines")
    sku = models.ForeignKey(SKU, on_delete=models.PROTECT)
    sku_code = models.CharField(max_length=40)
    product_name = models.CharField(max_length=200)
    quantity = models.PositiveIntegerField("quantidade")
    dog = models.ForeignKey("pets.Dog", null=True, blank=True, on_delete=models.PROTECT, related_name="+", verbose_name="cão destino")
    kit_line = models.ForeignKey("curation.KitLine", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    order_line = models.ForeignKey("orders.OrderLine", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    reserve_key = models.CharField(max_length=160)
    lot = models.ForeignKey("inventory.Lot", null=True, blank=True, on_delete=models.PROTECT, related_name="+")

    class Meta:
        verbose_name = "item da expedição"
        verbose_name_plural = "itens da expedição"

    def __str__(self):
        return f"{self.quantity} × {self.sku_code}" + (f" → {self.dog.name}" if self.dog_id else "")


class Incident(TimeStampedModel):
    """LOG-03: atraso, extravio, avaria, entrega parcial, devolução e reenvio."""

    class Kind(models.TextChoices):
        DELAY = "delay", "Atraso"
        LOST = "lost", "Extravio"
        DAMAGED = "damaged", "Avaria"
        PARTIAL = "partial", "Entrega parcial"
        RETURN = "return", "Devolução"
        COMPLAINT = "complaint", "Reclamação do tutor"

    class Source(models.TextChoices):
        CARRIER = "carrier", "Transportador"
        TUTOR = "tutor", "Tutor"
        OPERATION = "operation", "Operação"

    class Status(models.TextChoices):
        OPEN = "open", "Aberta"
        RESOLVED = "resolved", "Resolvida"

    shipment = models.ForeignKey(Shipment, on_delete=models.PROTECT, related_name="incidents")
    kind = models.CharField("tipo", max_length=20, choices=Kind.choices)
    source = models.CharField("origem", max_length=20, choices=Source.choices)
    status = models.CharField("situação", max_length=20, choices=Status.choices, default=Status.OPEN)
    description = models.TextField("descrição")
    resolution = models.TextField("solução", blank=True)
    resend = models.ForeignKey(Shipment, null=True, blank=True, on_delete=models.PROTECT, related_name="+", verbose_name="reenvio gerado")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        verbose_name = "ocorrência de entrega"
        verbose_name_plural = "ocorrências de entrega"
        ordering = ["status", "-created_at"]

    def __str__(self):
        return f"{self.get_kind_display()} · {self.shipment.number}"


class MelhorEnvioConfig(models.Model):
    """Conexão com o Melhor Envio (uma linha só): tokens do OAuth e dados do remetente da etiqueta.

    Os tokens nunca saem do servidor: o /admin mostra só se a conta está conectada e até quando.
    """

    environment = models.CharField("ambiente", max_length=20, default="sandbox")
    access_token = models.TextField(blank=True)
    refresh_token = models.TextField(blank=True)
    expires_at = models.DateTimeField("token vale até", null=True, blank=True)
    account_name = models.CharField("conta conectada", max_length=160, blank=True)
    account_email = models.CharField("e-mail da conta", max_length=160, blank=True)
    connected_at = models.DateTimeField("conectado em", null=True, blank=True)
    connected_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                     related_name="+", verbose_name="conectado por")
    sender = models.JSONField("remetente", default=dict, blank=True,
                              help_text="Nome, CNPJ, inscrição estadual, telefone, e-mail e endereço de postagem.")
    last_error = models.CharField("último erro", max_length=255, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "conexão Melhor Envio"
        verbose_name_plural = "conexão Melhor Envio"

    def __str__(self):
        return f"Melhor Envio ({self.environment})"

    @classmethod
    def load(cls) -> "MelhorEnvioConfig":
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj


class TrackingEvent(models.Model):
    """Avisos do webhook do Melhor Envio (ciclo de vida da etiqueta), guardados para auditoria e reprocesso."""

    shipment = models.ForeignKey(Shipment, null=True, blank=True, on_delete=models.SET_NULL, related_name="tracking_events")
    provider = models.CharField(max_length=20, default="melhorenvio")
    event = models.CharField("evento", max_length=40)
    external_id = models.CharField("etiqueta", max_length=80, blank=True)
    status = models.CharField("situação no provedor", max_length=40, blank=True)
    tracking = models.CharField("rastreio", max_length=80, blank=True)
    payload = models.JSONField(default=dict)
    error = models.CharField(max_length=255, blank=True)
    received_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "evento de rastreio"
        verbose_name_plural = "eventos de rastreio"
        ordering = ["-received_at"]

    def __str__(self):
        return f"{self.event} · {self.external_id}"


class LabelPrintSettings(models.Model):
    """Impressão das etiquetas na térmica da expedição pelo QZ Tray (uma linha só).

    O certificado vai para o QZ Tray do computador da expedição (override.crt); a chave privada fica só aqui
    (ou nas variáveis QZ_TRAY_* do servidor, que têm prioridade) e assina cada pedido de impressão.
    """

    class FileFormat(models.TextChoices):
        PDF = "pdf", "PDF (qualquer térmica com driver)"
        ZPL = "zpl", "ZPL (térmica compatível com Zebra)"

    auto_buy_on_invoice = models.BooleanField(
        "comprar a etiqueta sozinha quando a NF-e for autorizada", default=False)
    auto_print = models.BooleanField("imprimir sozinha quando a etiqueta for comprada", default=True)
    auto_print_danfe = models.BooleanField(
        "imprimir a DANFE simplificada logo depois da etiqueta", default=True)
    file_format = models.CharField("formato do arquivo", max_length=5, choices=FileFormat.choices,
                                   default=FileFormat.PDF)
    certificate_pem = models.TextField("certificado (público)", blank=True)
    private_key_pem = models.TextField(blank=True)
    certificate_created_at = models.DateTimeField("certificado gerado em", null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "impressão de etiquetas"
        verbose_name_plural = "impressão de etiquetas"

    def __str__(self):
        return "Impressão de etiquetas"

    @classmethod
    def load(cls) -> "LabelPrintSettings":
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj


class LabelPrintJob(TimeStampedModel):
    """Etiqueta de envio ou DANFE simplificada na fila da impressora térmica. O /admin aberto no computador da expedição busca e imprime."""

    class Status(models.TextChoices):
        PENDING = "pending", "Na fila"
        PRINTING = "printing", "Imprimindo"
        PRINTED = "printed", "Impressa"
        FAILED = "failed", "Falhou"
        CANCELED = "canceled", "Cancelada"

    class Source(models.TextChoices):
        AUTO = "auto", "Automática"
        MANUAL = "manual", "Pedida no /admin"

    class Kind(models.TextChoices):
        LABEL = "label", "Etiqueta de envio"
        DANFE = "danfe", "DANFE simplificada"

    shipment = models.ForeignKey(Shipment, on_delete=models.CASCADE, related_name="print_jobs")
    kind = models.CharField("documento", max_length=8, choices=Kind.choices, default=Kind.LABEL)
    status = models.CharField("situação", max_length=12, choices=Status.choices, default=Status.PENDING,
                              db_index=True)
    source = models.CharField("origem", max_length=8, choices=Source.choices, default=Source.MANUAL)
    attempts = models.PositiveSmallIntegerField("tentativas", default=0)
    printer = models.CharField("impressora", max_length=200, blank=True)
    error = models.CharField("erro", max_length=500, blank=True)
    claimed_at = models.DateTimeField("pega para imprimir em", null=True, blank=True)
    printed_at = models.DateTimeField("impressa em", null=True, blank=True)
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                     related_name="+", verbose_name="pedida por")
    printed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name="+", verbose_name="impressa no login de")

    class Meta:
        verbose_name = "etiqueta na fila de impressão"
        verbose_name_plural = "fila de impressão de etiquetas"
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.shipment.number} · {self.get_status_display()}"
