from django.conf import settings
from django.db import models

from apps.catalog.models import SKU
from apps.core.models import TimeStampedModel


class ShippingPackage(TimeStampedModel):
    """Embalagem de expedição da loja. Medidas internas dizem o que cabe; as externas e o peso vão para o frete."""

    class Kind(models.TextChoices):
        BOX = "box", "Caixa de papelão"
        ENVELOPE = "envelope", "Envelope"
        FLEXIBLE = "flexible", "Embalagem flexível"
        SPECIAL = "special", "Embalagem especial"

    name = models.CharField("nome", max_length=80)
    code = models.CharField("código", max_length=40, unique=True)
    kind = models.CharField("tipo", max_length=10, choices=Kind.choices, default=Kind.BOX)
    weight_g = models.PositiveIntegerField("peso da embalagem vazia (g)")
    inner_length_cm = models.DecimalField("comprimento interno (cm)", max_digits=6, decimal_places=1)
    inner_width_cm = models.DecimalField("largura interna (cm)", max_digits=6, decimal_places=1)
    inner_height_cm = models.DecimalField("altura interna (cm)", max_digits=6, decimal_places=1)
    outer_length_cm = models.DecimalField("comprimento externo (cm)", max_digits=6, decimal_places=1)
    outer_width_cm = models.DecimalField("largura externa (cm)", max_digits=6, decimal_places=1)
    outer_height_cm = models.DecimalField("altura externa (cm)", max_digits=6, decimal_places=1)
    max_weight_g = models.PositiveIntegerField("aguenta até (g)")
    cost_cents = models.PositiveIntegerField("custo unitário (centavos)", default=0)
    needs_protection = models.BooleanField("sempre leva proteção", default=False)
    protection_weight_g = models.PositiveIntegerField("peso da proteção (g)", default=0)
    protection_cost_cents = models.PositiveIntegerField("custo da proteção (centavos)", default=0)
    protection_clearance_cm = models.DecimalField("folga da proteção em cada lado (cm)", max_digits=4, decimal_places=1,
                                                  default=1)
    # Insumo do estoque que representa esta embalagem: com a baixa de insumos ligada, sai do estoque no envio.
    supply_sku = models.ForeignKey(SKU, null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
                                   verbose_name="insumo no estoque")
    is_active = models.BooleanField("ativa", default=True)

    class Meta:
        verbose_name = "embalagem de expedição"
        verbose_name_plural = "embalagens de expedição"
        ordering = ["-is_active", "name"]

    def __str__(self):
        return f"{self.name} ({self.code})"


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
    # Os campos label_* acima resumem as etiquetas ativas; o histórico completo está em ShipmentLabel.
    label_busy_until = models.DateTimeField("etiqueta em operação até", null=True, blank=True)
    # Conferência de expedição (loja avulsa): o estimado fica aqui e o real em ShipmentVolume.
    packing_estimate = models.JSONField("composição logística estimada", null=True, blank=True)
    packing_confirmed_at = models.DateTimeField("embalagem conferida em", null=True, blank=True)
    packing_confirmed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                             related_name="+", verbose_name="embalagem conferida por")
    packing_quote_cents = models.PositiveIntegerField("frete recotado na conferência (centavos)", null=True, blank=True)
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

    def trackings(self) -> list[dict]:
        """Rastreios que o cliente pode ver: um por volume, só de etiquetas ativas e já emitidas."""
        rows = [{"volume": label.volume_position, "carrier": label.carrier, "tracking_code": label.tracking_code,
                 "tracking_url": label.tracking_url, "delivered": label.external_status == "delivered"}
                for label in sorted(self.labels.all(), key=lambda label: label.volume_position)
                if label.canceled_at is None and label.issued_at]
        if rows and self.label_registered_at:
            return rows
        if not self.tracking_code:
            return []
        return [{"volume": 1, "carrier": self.carrier, "tracking_code": self.tracking_code,
                 "tracking_url": self.tracking_url, "delivered": self.status == self.Status.DELIVERED}]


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


class ShipmentVolume(TimeStampedModel):
    """Volume real da expedição, como o operador fechou e pesou. É o que vai para a etiqueta."""

    class Kind(models.TextChoices):
        PACKAGE = "package", "Embalagem cadastrada"
        OWN = "own", "Embalagem original do produto"
        CUSTOM = "custom", "Embalagem avulsa"

    shipment = models.ForeignKey(Shipment, on_delete=models.CASCADE, related_name="volumes")
    position = models.PositiveSmallIntegerField("volume")
    kind = models.CharField("tipo", max_length=10, choices=Kind.choices, default=Kind.PACKAGE)
    package = models.ForeignKey(ShippingPackage, null=True, blank=True, on_delete=models.SET_NULL, related_name="volumes",
                                verbose_name="embalagem")
    package_code = models.CharField("código da embalagem", max_length=40, blank=True)
    package_name = models.CharField("nome da embalagem", max_length=80, blank=True)
    items = models.JSONField("produtos", default=list)
    products_weight_g = models.PositiveIntegerField("peso dos produtos (g)", default=0)
    package_weight_g = models.PositiveIntegerField("peso da embalagem (g)", default=0)
    protection_weight_g = models.PositiveIntegerField("peso da proteção (g)", default=0)
    gross_weight_g = models.PositiveIntegerField("peso bruto (g)")
    length_cm = models.DecimalField("comprimento externo (cm)", max_digits=6, decimal_places=1)
    width_cm = models.DecimalField("largura externa (cm)", max_digits=6, decimal_places=1)
    height_cm = models.DecimalField("altura externa (cm)", max_digits=6, decimal_places=1)
    package_cost_cents = models.PositiveIntegerField("custo da embalagem (centavos)", default=0)
    protection_cost_cents = models.PositiveIntegerField("custo da proteção (centavos)", default=0)
    from_stock = models.BooleanField("embalagem baixada do estoque de insumos", default=False)

    class Meta:
        verbose_name = "volume da expedição"
        verbose_name_plural = "volumes da expedição"
        ordering = ["shipment", "position"]
        constraints = [models.UniqueConstraint(fields=["shipment", "position"], name="one_volume_per_position")]

    def __str__(self):
        return f"{self.shipment.number} · volume {self.position}"


class ShipmentLabel(TimeStampedModel):
    """Cada etiqueta contratada no Melhor Envio, uma por volume. Nunca é apagada ao cancelar: fica no histórico."""

    class Refund(models.TextChoices):
        NONE = "none", "Sem reembolso"
        PENDING = "pending", "Reembolso pendente"
        CONFIRMED = "confirmed", "Reembolso confirmado"
        DENIED = "denied", "Não reembolsada"

    shipment = models.ForeignKey(Shipment, on_delete=models.CASCADE, related_name="labels")
    volume_position = models.PositiveSmallIntegerField("volume", default=1)
    package = models.JSONField("volume enviado ao Melhor Envio", default=dict, blank=True)
    external_id = models.CharField("id no Melhor Envio", max_length=80, unique=True)
    external_status = models.CharField("situação no Melhor Envio", max_length=40, blank=True)
    service_id = models.PositiveIntegerField("serviço (id)", null=True, blank=True)
    carrier = models.CharField("transportadora", max_length=80, blank=True)
    service = models.CharField("serviço", max_length=80, blank=True)
    cost_cents = models.PositiveIntegerField("custo contratado (centavos)", default=0)
    adjustment_cents = models.IntegerField("ajuste da transportadora (centavos)", default=0)
    adjustment_note = models.CharField("motivo do ajuste", max_length=255, blank=True)
    commercial = models.BooleanField("com NF-e", null=True, blank=True)
    tracking_code = models.CharField("rastreio", max_length=80, blank=True)
    tracking_url = models.URLField("link de rastreio", blank=True)
    print_url = models.URLField("link de impressão", max_length=500, blank=True)
    checkout_uncertain = models.BooleanField("pagamento sem resposta do provedor", default=False)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name="+", verbose_name="comprada por")
    paid_at = models.DateTimeField("paga em", null=True, blank=True)
    issued_at = models.DateTimeField("emitida em", null=True, blank=True)
    cancel_requested_at = models.DateTimeField("cancelamento pedido em", null=True, blank=True)
    canceled_at = models.DateTimeField("cancelada em", null=True, blank=True)
    canceled_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                    related_name="+", verbose_name="cancelada por")
    cancel_reason = models.CharField("motivo do cancelamento", max_length=255, blank=True)
    refund_status = models.CharField("reembolso", max_length=10, choices=Refund.choices, default=Refund.NONE)
    refund_cents = models.PositiveIntegerField("valor do reembolso (centavos)", default=0)
    refund_at = models.DateTimeField("reembolso resolvido em", null=True, blank=True)
    refund_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                  related_name="+", verbose_name="reembolso conferido por")

    class Meta:
        verbose_name = "etiqueta de envio"
        verbose_name_plural = "etiquetas de envio"
        ordering = ["-created_at", "-id"]
        constraints = [models.UniqueConstraint(fields=["shipment", "volume_position"],
                                               condition=models.Q(canceled_at__isnull=True),
                                               name="one_active_label_per_volume")]

    def __str__(self):
        return f"{self.shipment.number} · {self.external_id}"

    @property
    def total_cents(self) -> int:
        return max(0, self.cost_cents + self.adjustment_cents)

    @property
    def lost_cents(self) -> int:
        """Quanto uma etiqueta cancelada custou de verdade. Reembolso pendente ainda não é prejuízo."""
        if self.canceled_at is None or self.refund_status in (self.Refund.NONE, self.Refund.PENDING):
            return 0
        return max(0, self.total_cents - self.refund_cents)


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
    label = models.ForeignKey(ShipmentLabel, null=True, blank=True, on_delete=models.CASCADE, related_name="print_jobs",
                              verbose_name="etiqueta")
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
