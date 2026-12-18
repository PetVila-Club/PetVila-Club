"""Compras: fornecedores, NF-e de entrada, recebimento físico, histórico de custo e contas a pagar.

A nota de compra é a porta de entrada das mercadorias. Este app guarda os documentos e as decisões; quem mexe em
saldo é `apps.inventory.services`, quem calcula preço é `apps.backoffice.product_pricing` e quem fecha o resultado é
`apps.backoffice.finance`. Nada aqui calcula preço ou altera saldo por conta própria.
"""

from __future__ import annotations

from django.conf import settings
from django.db import models

from apps.catalog.models import Purpose
from apps.core.models import TimeStampedModel


class Supplier(TimeStampedModel):
    legal_name = models.CharField("razão social", max_length=160)
    trade_name = models.CharField("nome fantasia", max_length=160, blank=True)
    cnpj = models.CharField("CNPJ", max_length=14, unique=True, null=True, blank=True,
                            help_text="Só números. Vazio para fornecedor sem CNPJ (pessoa física).")
    cpf = models.CharField("CPF", max_length=11, blank=True)
    state_registration = models.CharField("inscrição estadual", max_length=20, blank=True)
    street = models.CharField("logradouro", max_length=160, blank=True)
    number = models.CharField("número", max_length=20, blank=True)
    complement = models.CharField("complemento", max_length=80, blank=True)
    district = models.CharField("bairro", max_length=80, blank=True)
    city = models.CharField("cidade", max_length=80, blank=True)
    state = models.CharField("UF", max_length=2, blank=True)
    zip_code = models.CharField("CEP", max_length=8, blank=True)
    phone = models.CharField("telefone", max_length=20, blank=True)
    email = models.EmailField("e-mail", blank=True)
    contact_name = models.CharField("contato", max_length=120, blank=True)
    payment_terms = models.CharField("condições de pagamento", max_length=200, blank=True)
    notes = models.TextField("observações", blank=True)
    is_active = models.BooleanField("ativo", default=True)

    class Meta:
        verbose_name = "fornecedor"
        verbose_name_plural = "fornecedores"
        ordering = ["trade_name", "legal_name"]

    def __str__(self):
        return self.display_name

    @property
    def display_name(self) -> str:
        return self.trade_name or self.legal_name


# Destinação da mercadoria: a mesma escolha que fica gravada no SKU (catalog.Purpose).
Destination = Purpose

SELLABLE_DESTINATIONS = (Destination.STORE, Destination.STORE_BOX, Destination.MEMBERS)
BOX_DESTINATIONS = (Destination.BOX, Destination.STORE_BOX, Destination.MEMBERS)
NON_COMMERCIAL_DESTINATIONS = (Destination.OPERATIONAL, Destination.PROMO, Destination.INTERNAL)


class Allocation(models.TextChoices):
    VALUE = "value", "Proporcional ao valor dos produtos"
    QUANTITY = "quantity", "Proporcional à quantidade"
    WEIGHT = "weight", "Proporcional ao peso"
    MANUAL = "manual", "Distribuição manual"


class PurchaseInvoice(TimeStampedModel):
    """NF-e de compra (modelo 55) importada pelo XML. A chave de acesso é o identificador único."""

    class Status(models.TextChoices):
        ERROR = "error", "Com erro"
        IMPORTED = "imported", "Importada"
        IN_REVIEW = "in_review", "Em conferência"
        APPROVED = "approved", "Aprovada"
        PARTIAL = "partial", "Recebida parcialmente"
        RECEIVED = "received", "Recebida"
        CANCELED = "canceled", "Cancelada"

    access_key = models.CharField("chave de acesso", max_length=44, unique=True)
    number = models.CharField("número", max_length=12)
    series = models.CharField("série", max_length=5, blank=True)
    model = models.CharField("modelo", max_length=2, default="55")
    issued_at = models.DateTimeField("emissão", null=True, blank=True)
    entry_date = models.DateField("data de entrada", null=True, blank=True,
                                  help_text="Data do primeiro recebimento físico.")
    nature_of_operation = models.CharField("natureza da operação", max_length=120, blank=True)
    protocol = models.CharField("protocolo de autorização", max_length=20, blank=True)
    authorized_at = models.DateTimeField("autorizada em", null=True, blank=True)
    environment = models.CharField("ambiente", max_length=1, blank=True, help_text="1 produção, 2 homologação")
    supplier = models.ForeignKey(Supplier, null=True, blank=True, on_delete=models.PROTECT, related_name="invoices",
                                 verbose_name="fornecedor")
    supplier_data = models.JSONField("emitente no XML", default=dict, blank=True)
    recipient_document = models.CharField("CNPJ/CPF do destinatário", max_length=14, blank=True)
    status = models.CharField("situação", max_length=12, choices=Status.choices, default=Status.IMPORTED, db_index=True)

    products_cents = models.BigIntegerField("valor dos produtos", default=0)
    discount_cents = models.BigIntegerField("descontos", default=0)
    freight_cents = models.BigIntegerField("frete", default=0)
    insurance_cents = models.BigIntegerField("seguro", default=0)
    other_cents = models.BigIntegerField("outras despesas", default=0)
    ipi_cents = models.BigIntegerField("IPI", default=0)
    icms_st_cents = models.BigIntegerField("ICMS ST", default=0)
    fcp_st_cents = models.BigIntegerField("FCP ST", default=0)
    icms_cents = models.BigIntegerField("ICMS", default=0)
    pis_cents = models.BigIntegerField("PIS", default=0)
    cofins_cents = models.BigIntegerField("COFINS", default=0)
    ii_cents = models.BigIntegerField("imposto de importação", default=0)
    ipi_devol_cents = models.BigIntegerField("IPI devolvido", default=0)
    icms_deson_cents = models.BigIntegerField("ICMS desonerado deduzido", default=0,
                                              help_text="Só o desonerado que a nota abateu do total (vICMSDeson).")
    total_cents = models.BigIntegerField("valor total da nota", default=0)
    payment = models.JSONField("pagamento e duplicatas", default=dict, blank=True)
    additional_info = models.TextField("informações complementares", blank=True)

    # Custos de aquisição fora da nota (ex.: CT-e de frete pago à transportadora), rateados entre os itens.
    extra_freight_cents = models.BigIntegerField("frete de aquisição fora da nota", default=0)
    extra_other_cents = models.BigIntegerField("outros custos de aquisição fora da nota", default=0)
    allocation_method = models.CharField("rateio das despesas", max_length=10, choices=Allocation.choices,
                                         default=Allocation.VALUE)
    costing = models.JSONField("cálculo de custo", default=dict, blank=True)

    # XML original guardado no banco (entra no backup do banco; nunca fica na pasta pública /media).
    xml_content = models.TextField("XML original", blank=True)
    xml_sha256 = models.CharField("hash do XML", max_length=64, blank=True)
    xml_size = models.PositiveIntegerField("tamanho do XML", default=0)
    # Nota lida do DANFE em PDF (13/12/2026): o PDF fica no banco; xml_content fica vazio até o XML chegar.
    source = models.CharField("origem", max_length=4, choices=[("xml", "XML"), ("pdf", "PDF (DANFE)")], default="xml")
    pdf_content = models.BinaryField("PDF original", blank=True, default=b"", editable=False)
    warnings = models.JSONField("avisos", default=list, blank=True)
    error = models.TextField("erro", blank=True)
    attempts = models.PositiveIntegerField("tentativas", default=1)

    imported_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                    related_name="+", verbose_name="importada por")
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                    related_name="+", verbose_name="aprovada por")
    approved_at = models.DateTimeField("aprovada em", null=True, blank=True)
    canceled_reason = models.CharField("motivo do cancelamento", max_length=500, blank=True)

    class Meta:
        verbose_name = "nota fiscal de compra"
        verbose_name_plural = "notas fiscais de compra"
        ordering = ["-issued_at", "-id"]

    def __str__(self):
        return f"NF-e {self.number}/{self.series} · {self.supplier or self.supplier_data.get('legal_name', '')}"

    @property
    def is_locked(self) -> bool:
        """Depois de aprovada, os dados comerciais da nota ficam travados (mudança só por estorno)."""
        return self.status in (self.Status.APPROVED, self.Status.PARTIAL, self.Status.RECEIVED, self.Status.CANCELED)


class PurchaseInvoiceItem(models.Model):
    class Action(models.TextChoices):
        LINK = "link", "Vincular a produto existente"
        CREATE = "create", "Cadastrar produto novo"
        IGNORE = "ignore", "Não dar entrada"

    class Match(models.TextChoices):
        NONE = "", "Sem correspondência"
        GTIN = "gtin", "Código de barras (EAN/GTIN)"
        GTIN_TAX = "gtin_tax", "Código de barras da unidade tributável"
        SUPPLIER_CODE = "supplier_code", "Código do fornecedor"
        PREVIOUS = "previous", "Associação anterior"
        MANUAL = "manual", "Escolhido na conferência"

    invoice = models.ForeignKey(PurchaseInvoice, on_delete=models.CASCADE, related_name="items")
    line = models.PositiveIntegerField("item (nItem)")
    supplier_code = models.CharField("código no fornecedor", max_length=60, blank=True)
    description = models.CharField("descrição original", max_length=255)
    gtin = models.CharField("EAN/GTIN", max_length=14, blank=True)
    gtin_tax = models.CharField("EAN/GTIN tributável", max_length=14, blank=True)
    ncm = models.CharField("NCM", max_length=8, blank=True)
    cest = models.CharField("CEST", max_length=7, blank=True)
    cfop = models.CharField("CFOP de aquisição", max_length=4, blank=True)
    origin = models.PositiveSmallIntegerField("origem", null=True, blank=True)
    commercial_unit = models.CharField("unidade comercial", max_length=6, blank=True)
    quantity = models.DecimalField("quantidade comercial", max_digits=15, decimal_places=4)
    unit_value = models.DecimalField("valor unitário comercial", max_digits=21, decimal_places=10)
    tax_unit = models.CharField("unidade tributável", max_length=6, blank=True)
    tax_quantity = models.DecimalField("quantidade tributável", max_digits=15, decimal_places=4, null=True, blank=True)
    total_cents = models.BigIntegerField("valor total")
    discount_cents = models.BigIntegerField("desconto", default=0)
    freight_cents = models.BigIntegerField("frete", default=0)
    insurance_cents = models.BigIntegerField("seguro", default=0)
    other_cents = models.BigIntegerField("outras despesas", default=0)
    ipi_cents = models.BigIntegerField("IPI", default=0)
    icms_st_cents = models.BigIntegerField("ICMS ST", default=0)
    fcp_st_cents = models.BigIntegerField("FCP ST", default=0)
    icms_cents = models.BigIntegerField("ICMS", default=0)
    pis_cents = models.BigIntegerField("PIS", default=0)
    cofins_cents = models.BigIntegerField("COFINS", default=0)
    ii_cents = models.BigIntegerField("II", default=0)
    ipi_devol_cents = models.BigIntegerField("IPI devolvido", default=0)
    icms_deson_cents = models.BigIntegerField("ICMS desonerado deduzido", default=0)
    taxes = models.JSONField("tributação da aquisição", default=dict, blank=True)
    weight_kg = models.DecimalField("peso (kg)", max_digits=12, decimal_places=3, null=True, blank=True)
    lots = models.JSONField("lotes no XML", default=list, blank=True)
    additional_info = models.CharField("informação adicional", max_length=500, blank=True)

    # Conferência
    action = models.CharField("ação", max_length=10, choices=Action.choices, default=Action.CREATE)
    sku = models.ForeignKey("catalog.SKU", null=True, blank=True, on_delete=models.PROTECT, related_name="purchase_items")
    match_method = models.CharField("como foi identificado", max_length=20, choices=Match.choices, blank=True)
    suggestions = models.JSONField("sugestões por nome", default=list, blank=True)
    conversion_factor = models.DecimalField("unidades vendáveis por unidade da nota", max_digits=12, decimal_places=4,
                                            default=1)
    destination = models.CharField("destinação", max_length=12, choices=Destination.choices, default=Destination.STORE_BOX)
    category = models.ForeignKey("catalog.Category", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    store_category = models.ForeignKey("catalog.StoreCategory", null=True, blank=True, on_delete=models.SET_NULL,
                                       related_name="+")
    commercial_name = models.CharField("nome comercial", max_length=160, blank=True)
    brand = models.CharField("marca", max_length=80, blank=True)
    manual_allocation_cents = models.BigIntegerField("rateio manual", null=True, blank=True)

    # Custo (centavos). O total efetivo do item fecha com a nota; o unitário é por unidade vendável.
    allocated_cents = models.BigIntegerField("despesas rateadas", default=0)
    credit_cents = models.BigIntegerField("créditos de imposto", default=0)
    effective_total_cents = models.BigIntegerField("custo efetivo total", default=0)
    effective_unit_cents = models.PositiveIntegerField("custo efetivo unitário", default=0)
    original_unit_cents = models.PositiveIntegerField("custo unitário da NF-e", default=0)
    pricing = models.JSONField("preços sugeridos", default=dict, blank=True)
    issues = models.JSONField("pendências", default=list, blank=True)
    received_units = models.PositiveIntegerField("unidades recebidas", default=0)

    class Meta:
        verbose_name = "item da nota de compra"
        verbose_name_plural = "itens da nota de compra"
        ordering = ["invoice", "line"]
        unique_together = [("invoice", "line")]

    def __str__(self):
        return f"{self.line}. {self.description}"

    @property
    def billed_units(self):
        """Unidades vendáveis faturadas (quantidade × fator). Pode vir fracionada: a conferência sinaliza."""
        return self.quantity * self.conversion_factor


class LeadUnit(models.TextChoices):
    HOURS = "hours", "Horas"
    DAYS = "days", "Dias"


class SupplierProductLink(TimeStampedModel):
    """Associação aprendida: código (ou EAN) de um fornecedor → SKU da PetVila, com o fator de conversão."""

    supplier = models.ForeignKey(Supplier, on_delete=models.CASCADE, related_name="product_links")
    supplier_code = models.CharField("código no fornecedor", max_length=60, blank=True)
    gtin = models.CharField("EAN/GTIN", max_length=14, blank=True)
    description = models.CharField("descrição no fornecedor", max_length=255, blank=True)
    sku = models.ForeignKey("catalog.SKU", on_delete=models.CASCADE, related_name="supplier_links")
    conversion_factor = models.DecimalField("unidades vendáveis por unidade do fornecedor", max_digits=12,
                                            decimal_places=4, default=1)
    last_cost_cents = models.PositiveIntegerField("último custo efetivo", null=True, blank=True)
    last_invoice = models.ForeignKey(PurchaseInvoice, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    # Oferta comercial do fornecedor (18/12/2026): usada pelos produtos sob demanda (rações). O vínculo aprendido pela
    # NF-e continua valendo como antes; estes campos ficam vazios para ele até alguém preencher.
    is_primary = models.BooleanField("fornecedor principal", default=False)
    is_active = models.BooleanField("vínculo ativo", default=True)
    cost_cents = models.PositiveIntegerField("custo de aquisição combinado (centavos)", null=True, blank=True)
    inbound_freight_cents = models.PositiveIntegerField("frete de abastecimento por unidade (centavos)", default=0)
    lead_time_value = models.PositiveIntegerField("prazo de fornecimento", default=72)
    lead_time_unit = models.CharField("unidade do prazo", max_length=6, choices=LeadUnit.choices, default=LeadUnit.HOURS)
    lead_time_business = models.BooleanField(
        "prazo em dias/horas úteis", default=True,
        help_text="Desmarcado = corridos. Na loja o prazo é sempre arredondado para cima em dias úteis.")
    available = models.BooleanField("fornecedor tem o produto", default=True)
    min_order_qty = models.PositiveIntegerField("pedido mínimo (unidades)", null=True, blank=True)
    commercial_terms = models.CharField("condições comerciais", max_length=300, blank=True)
    cost_updated_at = models.DateTimeField("custo atualizado em", null=True, blank=True)
    cost_updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                        related_name="+", verbose_name="custo atualizado por")

    class Meta:
        verbose_name = "produto do fornecedor"
        verbose_name_plural = "produtos dos fornecedores"
        constraints = [
            models.UniqueConstraint(fields=["supplier", "supplier_code"], condition=~models.Q(supplier_code=""),
                                    name="purch_link_supplier_code_unique"),
            models.UniqueConstraint(fields=["sku"], condition=models.Q(is_primary=True, is_active=True),
                                    name="purch_link_one_primary_per_sku"),
        ]

    def __str__(self):
        return f"{self.supplier} {self.supplier_code or self.gtin} → {self.sku.code}"

    @property
    def effective_cost_cents(self) -> int | None:
        """Custo por unidade posta na PetVila: custo combinado + frete de abastecimento."""
        return None if self.cost_cents is None else self.cost_cents + (self.inbound_freight_cents or 0)

    @property
    def lead_time_days(self) -> int:
        """Prazo em dias úteis, sempre arredondado para cima (72 h = 3 dias). Corridos contam como úteis: promete
        no máximo o que o fornecedor garante, nunca menos."""
        value = self.lead_time_value or 0
        if self.lead_time_unit == LeadUnit.HOURS:
            return -(-value // 24)
        return value

    @property
    def lead_time_label(self) -> str:
        unit = "h" if self.lead_time_unit == LeadUnit.HOURS else (" dia" if self.lead_time_value == 1 else " dias")
        kind = "úteis" if self.lead_time_business else "corridos"
        if self.lead_time_unit == LeadUnit.HOURS:
            return f"{self.lead_time_value} h {kind}"
        return f"{self.lead_time_value}{unit} {kind}"


class SupplierCostChange(models.Model):
    """Histórico do custo combinado com o fornecedor (cotação). Não mexe em pedidos já feitos: cada linha de pedido
    guarda o custo do momento da venda e a necessidade de compra guarda o custo previsto e o real."""

    link = models.ForeignKey(SupplierProductLink, on_delete=models.CASCADE, related_name="cost_changes")
    before_cents = models.PositiveIntegerField("custo antes", null=True, blank=True)
    after_cents = models.PositiveIntegerField("custo depois", null=True, blank=True)
    freight_before_cents = models.PositiveIntegerField("frete antes", default=0)
    freight_after_cents = models.PositiveIntegerField("frete depois", default=0)
    reason = models.CharField("motivo", max_length=255, blank=True)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        verbose_name = "mudança de custo do fornecedor"
        verbose_name_plural = "histórico de custos dos fornecedores"
        ordering = ["-created_at", "-id"]


class SupplyRequest(TimeStampedModel):
    """Necessidade de compra de um item sob demanda, criada quando o pagamento é confirmado.

    Uma por linha de pedido (ou por ciclo de ração recorrente): eventos de pagamento repetidos não duplicam a compra.
    Complementa a situação do pedido, sem substituí-la: o pedido continua "Pago"; a expedição só começa quando todos
    os itens sob demanda dele estão liberados.
    """

    class Status(models.TextChoices):
        AWAITING_PURCHASE = "awaiting_purchase", "Aguardando compra"
        REQUESTED = "requested", "Solicitado ao fornecedor"
        AWAITING_RECEIPT = "awaiting_receipt", "Aguardando recebimento"
        RECEIVED = "received", "Recebido"
        RELEASED = "released", "Liberado para expedição"
        PROBLEM = "problem", "Problema de abastecimento"
        CANCELED = "canceled", "Cancelado"

    class Problem(models.TextChoices):
        NONE = "", "—"
        SUPPLIER_OUT = "supplier_out", "Fornecedor sem o produto"
        LATE = "late", "Atraso do fornecedor"
        WRONG_PRODUCT = "wrong_product", "Produto incorreto"
        DAMAGED = "damaged", "Avaria"
        PARTIAL = "partial", "Recebimento parcial"
        OTHER = "other", "Outro"

    order = models.ForeignKey("orders.Order", null=True, blank=True, on_delete=models.PROTECT,
                              related_name="supply_requests", verbose_name="pedido")
    order_line = models.OneToOneField("orders.OrderLine", null=True, blank=True, on_delete=models.PROTECT,
                                      related_name="supply_request")
    food_cycle = models.OneToOneField("subscriptions.Cycle", null=True, blank=True, on_delete=models.PROTECT,
                                      related_name="supply_request", verbose_name="ciclo de ração recorrente")
    reserve_key = models.CharField("chave da reserva do item", max_length=120,
                                   help_text="A mesma da linha da expedição: ao receber, a ração fica reservada ao "
                                             "pedido por ela.")
    sku = models.ForeignKey("catalog.SKU", on_delete=models.PROTECT, related_name="supply_requests")
    quantity = models.PositiveIntegerField("quantidade")
    supplier = models.ForeignKey(Supplier, null=True, blank=True, on_delete=models.PROTECT,
                                 related_name="supply_requests", verbose_name="fornecedor")
    supplier_link = models.ForeignKey(SupplierProductLink, null=True, blank=True, on_delete=models.SET_NULL,
                                      related_name="+")
    supplier_code = models.CharField("código no fornecedor", max_length=60, blank=True)
    expected_unit_cost_cents = models.PositiveIntegerField("custo previsto por unidade", null=True, blank=True)
    actual_unit_cost_cents = models.PositiveIntegerField("custo real por unidade", null=True, blank=True)
    status = models.CharField("situação", max_length=20, choices=Status.choices, default=Status.AWAITING_PURCHASE,
                              db_index=True)
    sold_at = models.DateTimeField("venda confirmada em")
    due_at = models.DateTimeField("receber até", null=True, blank=True,
                                  help_text="Venda + prazo do fornecedor. Passou e não chegou = atraso.")
    requested_at = models.DateTimeField("solicitado ao fornecedor em", null=True, blank=True)
    supplier_order_ref = models.CharField("pedido no fornecedor", max_length=80, blank=True)
    expected_at = models.DateField("previsão de recebimento", null=True, blank=True)
    received_quantity = models.PositiveIntegerField("unidades recebidas", default=0)
    rejected_quantity = models.PositiveIntegerField("unidades recusadas (avaria/incorreto)", default=0)
    received_at = models.DateTimeField("recebido em", null=True, blank=True)
    invoice_ref = models.CharField("documento fiscal", max_length=80, blank=True)
    invoice = models.ForeignKey(PurchaseInvoice, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    lot_code = models.CharField("lote", max_length=60, blank=True)
    expires_on = models.DateField("validade", null=True, blank=True)
    released_at = models.DateTimeField("liberado em", null=True, blank=True)
    canceled_at = models.DateTimeField("cancelado em", null=True, blank=True)
    problem = models.CharField("problema", max_length=16, choices=Problem.choices, blank=True, default="")
    problem_note = models.CharField("detalhe do problema", max_length=500, blank=True)
    notes = models.CharField("observações", max_length=500, blank=True)
    history = models.JSONField("histórico", default=list, blank=True)

    class Meta:
        verbose_name = "necessidade de compra (sob demanda)"
        verbose_name_plural = "abastecimento sob demanda"
        ordering = ["sold_at", "id"]

    def __str__(self):
        return f"{self.quantity} × {self.sku.code} ({self.get_status_display()})"

    OPEN = ("awaiting_purchase", "requested", "awaiting_receipt", "problem")

    @property
    def is_late(self) -> bool:
        from django.utils import timezone

        if self.status not in self.OPEN:
            return False
        now = timezone.now()
        if self.expected_at and self.expected_at < timezone.localdate():
            return True
        return bool(self.due_at and self.due_at < now)

    @property
    def pending_quantity(self) -> int:
        return max(0, self.quantity - self.received_quantity)


class GoodsReceipt(models.Model):
    """Recebimento físico (total ou parcial) de uma nota. Só ele mexe em estoque e custo."""

    class Status(models.TextChoices):
        POSTED = "posted", "Lançado"
        REVERSED = "reversed", "Estornado"

    invoice = models.ForeignKey(PurchaseInvoice, on_delete=models.PROTECT, related_name="receipts")
    idempotency_key = models.CharField(max_length=80, unique=True)
    status = models.CharField("situação", max_length=10, choices=Status.choices, default=Status.POSTED)
    received_on = models.DateField("recebido em")
    notes = models.CharField("observações", max_length=500, blank=True)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                              related_name="+", verbose_name="responsável")
    created_at = models.DateTimeField(auto_now_add=True)
    reversed_at = models.DateTimeField(null=True, blank=True)
    reversed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                    related_name="+")
    reversal_reason = models.CharField("motivo do estorno", max_length=500, blank=True)

    class Meta:
        verbose_name = "recebimento"
        verbose_name_plural = "recebimentos"
        ordering = ["-created_at"]


class GoodsReceiptLine(models.Model):
    receipt = models.ForeignKey(GoodsReceipt, on_delete=models.CASCADE, related_name="lines")
    item = models.ForeignKey(PurchaseInvoiceItem, on_delete=models.PROTECT, related_name="receipt_lines")
    sku = models.ForeignKey("catalog.SKU", on_delete=models.PROTECT, related_name="+")
    units = models.PositiveIntegerField("unidades recebidas")
    unit_cost_cents = models.PositiveIntegerField("custo efetivo unitário")
    lot_code = models.CharField("lote", max_length=60, blank=True)
    expires_on = models.DateField("validade", null=True, blank=True)
    divergence_note = models.CharField("divergência", max_length=255, blank=True)
    movement = models.ForeignKey("inventory.StockMovement", null=True, blank=True, on_delete=models.PROTECT,
                                 related_name="+")
    reversal_movement = models.ForeignKey("inventory.StockMovement", null=True, blank=True, on_delete=models.PROTECT,
                                          related_name="+")


class SkuCostChange(models.Model):
    """Histórico do custo de cada SKU: de onde veio cada mudança do custo médio."""

    class Source(models.TextChoices):
        RECEIPT = "receipt", "Recebimento de nota"
        REVERSAL = "reversal", "Estorno de recebimento"
        MANUAL = "manual", "Ajuste manual"

    sku = models.ForeignKey("catalog.SKU", on_delete=models.CASCADE, related_name="cost_changes")
    source = models.CharField("origem", max_length=10, choices=Source.choices)
    supplier = models.ForeignKey(Supplier, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    invoice = models.ForeignKey(PurchaseInvoice, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    receipt_line = models.ForeignKey(GoodsReceiptLine, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    quantity = models.IntegerField("unidades", default=0)
    unit_cost_cents = models.PositiveIntegerField("custo da entrada", default=0)
    stock_before = models.IntegerField("saldo antes", default=0)
    avg_before_cents = models.PositiveIntegerField("custo médio antes", default=0)
    avg_after_cents = models.PositiveIntegerField("custo médio depois", default=0)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    reason = models.CharField("motivo", max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        verbose_name = "mudança de custo"
        verbose_name_plural = "histórico de custos"
        ordering = ["-created_at", "-id"]


class Payable(TimeStampedModel):
    """Conta a pagar (parcela). Pagar é sempre manual: o sistema só registra."""

    class Status(models.TextChoices):
        OPEN = "open", "Em aberto"
        PAID = "paid", "Paga"
        CANCELED = "canceled", "Cancelada"

    class Kind(models.TextChoices):
        STOCK = "stock", "Mercadoria para estoque"
        SUPPLIES = "supplies", "Insumos operacionais"
        EXPENSE = "expense", "Despesa"
        FREIGHT = "freight", "Frete de compra"

    supplier = models.ForeignKey(Supplier, null=True, blank=True, on_delete=models.PROTECT, related_name="payables")
    invoice = models.ForeignKey(PurchaseInvoice, null=True, blank=True, on_delete=models.PROTECT, related_name="payables")
    document = models.CharField("documento / duplicata", max_length=60, blank=True)
    description = models.CharField("descrição", max_length=200)
    kind = models.CharField("classificação", max_length=10, choices=Kind.choices, default=Kind.STOCK)
    operation = models.CharField("centro de resultado", max_length=20, default="all",
                                 help_text="Mesmos centros do Financeiro: all, subscriptions, store, corporate.")
    due_date = models.DateField("vencimento")
    amount_cents = models.BigIntegerField("valor")
    status = models.CharField("situação", max_length=10, choices=Status.choices, default=Status.OPEN, db_index=True)
    paid_on = models.DateField("pago em", null=True, blank=True)
    paid_cents = models.BigIntegerField("valor pago", null=True, blank=True)
    payment_note = models.CharField("como foi pago", max_length=200, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name="+")
    paid_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                related_name="+")

    class Meta:
        verbose_name = "conta a pagar"
        verbose_name_plural = "contas a pagar"
        ordering = ["due_date", "id"]
        constraints = [
            models.UniqueConstraint(fields=["invoice", "document"], condition=models.Q(invoice__isnull=False),
                                    name="purch_payable_invoice_doc_unique"),
        ]


class ConsumptionRule(models.Model):
    """Receita de embalagem: insumos baixados a cada box ou pedido expedido (D7)."""

    class Per(models.TextChoices):
        BOX = "box", "Por box expedido"
        ORDER = "order", "Por pedido da loja expedido"

    per = models.CharField("quando", max_length=6, choices=Per.choices)
    plan = models.ForeignKey("plans.Plan", null=True, blank=True, on_delete=models.CASCADE, related_name="+",
                             verbose_name="só neste box (vazio = todos)")
    sku = models.ForeignKey("catalog.SKU", on_delete=models.PROTECT, related_name="consumption_rules")
    quantity = models.PositiveIntegerField("unidades por envio", default=1)
    is_active = models.BooleanField("ativa", default=True)

    class Meta:
        verbose_name = "receita de embalagem"
        verbose_name_plural = "receitas de embalagem"
        ordering = ["per", "id"]
