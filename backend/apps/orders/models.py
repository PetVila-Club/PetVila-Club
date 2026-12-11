from django.conf import settings
from django.db import models

from apps.catalog.models import SKU
from apps.core.models import TimeStampedModel


class ShippingZone(TimeStampedModel):
    """CHK-02: atendimento por faixa de CEP. CEP fora de faixa ativa bloqueia a compra."""

    name = models.CharField("nome", max_length=80)
    cep_start = models.CharField("CEP inicial", max_length=8)
    cep_end = models.CharField("CEP final", max_length=8)
    price_cents = models.PositiveIntegerField("frete (centavos)")
    eta_days = models.PositiveSmallIntegerField("prazo (dias úteis)")
    free_above_cents = models.PositiveIntegerField("frete grátis acima de (centavos)", null=True, blank=True)
    is_active = models.BooleanField("ativa", default=True)

    class Meta:
        verbose_name = "região de entrega"
        verbose_name_plural = "regiões de entrega"
        ordering = ["cep_start"]

    def __str__(self):
        return f"{self.name} ({self.cep_start}–{self.cep_end})"

    @classmethod
    def for_cep(cls, cep: str) -> "ShippingZone | None":
        digits = "".join(ch for ch in cep if ch.isdigit())
        if len(digits) != 8:
            return None
        return cls.objects.filter(is_active=True, cep_start__lte=digits, cep_end__gte=digits).order_by("price_cents").first()


class FreeShippingRule(TimeStampedModel):
    """Regra de frete grátis da loja avulsa, editável no /admin › Configurações › Frete.

    Uma opção de frete sai grátis quando TODAS as condições preenchidas da regra valem. Condições vazias não
    restringem. Basta uma regra ativa valer para a opção sair grátis; a PetVila absorve o valor cotado.
    """

    class Options(models.TextChoices):
        ALL = "all", "Todas as opções dentro das condições"
        CHEAPEST = "cheapest", "Só a opção mais barata"

    class Audience(models.TextChoices):
        ALL = "all", "Todos os clientes"
        MEMBERS = "members", "Só membros do Club"

    name = models.CharField("nome", max_length=80)
    is_active = models.BooleanField("ativa", default=True)
    max_quote_cents = models.PositiveIntegerField("frete cotado até (centavos)", null=True, blank=True,
                                                  help_text="Vazio = qualquer valor de frete.")
    min_merchandise_cents = models.PositiveIntegerField("pedido a partir de (centavos)", null=True, blank=True,
                                                        help_text="Valor dos produtos já com preço de membro. Vazio = qualquer pedido.")
    options = models.CharField("vale para", max_length=10, choices=Options.choices, default=Options.ALL)
    audience = models.CharField("clientes", max_length=10, choices=Audience.choices, default=Audience.ALL)
    cep_start = models.CharField("CEP inicial", max_length=8, blank=True, help_text="Vazio = todo o Brasil.")
    cep_end = models.CharField("CEP final", max_length=8, blank=True)
    starts_on = models.DateField("válida a partir de", null=True, blank=True)
    ends_on = models.DateField("válida até", null=True, blank=True)

    class Meta:
        verbose_name = "regra de frete grátis"
        verbose_name_plural = "regras de frete grátis"
        ordering = ["-is_active", "name"]

    def __str__(self):
        return self.name

    def in_period(self, today) -> bool:
        return (self.starts_on is None or self.starts_on <= today) and (self.ends_on is None or today <= self.ends_on)

    def matches(self, *, quote_cents: int, cheapest: bool, merchandise_cents: int, cep: str, member: bool, today) -> bool:
        if not self.is_active or not self.in_period(today):
            return False
        if self.options == self.Options.CHEAPEST and not cheapest:
            return False
        if self.max_quote_cents is not None and quote_cents > self.max_quote_cents:
            return False
        if self.min_merchandise_cents and merchandise_cents < self.min_merchandise_cents:
            return False
        if self.audience == self.Audience.MEMBERS and not member:
            return False
        if self.cep_start and self.cep_end:
            digits = "".join(ch for ch in cep or "" if ch.isdigit())
            if not (self.cep_start <= digits <= self.cep_end):
                return False
        return True

    def describe(self) -> str:
        """Frase curta da regra, para o /admin."""
        from apps.notifications.services import money

        parts = []
        if self.max_quote_cents is not None:
            parts.append(f"frete cotado até {money(self.max_quote_cents)}")
        if self.min_merchandise_cents:
            parts.append(f"pedido a partir de {money(self.min_merchandise_cents)}")
        if self.cep_start and self.cep_end:
            parts.append(f"CEP {self.cep_start} a {self.cep_end}")
        if self.audience == self.Audience.MEMBERS:
            parts.append("só membros do Club")
        scope = "a opção mais barata sai grátis" if self.options == self.Options.CHEAPEST else "sai grátis"
        return (("Com " + ", ".join(parts) + ": ") if parts else "Sempre: ") + scope


class Order(TimeStampedModel):
    """Pedido avulso da loja. Assinaturas geram ciclos próprios; os fluxos não se misturam no MVP."""

    class Status(models.TextChoices):
        PENDING_PAYMENT = "pending_payment", "Aguardando pagamento"
        PAID = "paid", "Pago"
        FULFILLING = "fulfilling", "Em separação"
        SHIPPED = "shipped", "Expedido"
        DELIVERED = "delivered", "Entregue"
        CANCELED = "canceled", "Cancelado"
        REFUNDED = "refunded", "Estornado"

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="orders", verbose_name="cliente")
    status = models.CharField("situação", max_length=20, choices=Status.choices, default=Status.PENDING_PAYMENT)
    subtotal_cents = models.PositiveIntegerField("subtotal (centavos)")
    discount_cents = models.PositiveIntegerField("descontos (centavos)", default=0)
    shipping_cents = models.PositiveIntegerField("frete (centavos)", default=0)
    total_cents = models.PositiveIntegerField("total (centavos)")
    credit_cents = models.PositiveIntegerField("crédito PetVila usado (centavos)", default=0)
    coupon = models.ForeignKey("backoffice.Coupon", null=True, blank=True, on_delete=models.PROTECT, related_name="orders",
                               verbose_name="cupom")
    coupon_code = models.CharField("código do cupom", max_length=40, blank=True)
    coupon_discount_cents = models.PositiveIntegerField("desconto do cupom (centavos)", default=0,
                                                        help_text="Já incluído em descontos (ou no frete, se frete grátis).")
    currency = models.CharField(max_length=3, default="BRL")
    member_pricing = models.BooleanField("preço de assinante aplicado", default=False)
    shipping_address = models.JSONField("endereço de entrega")
    shipping_zone = models.CharField("região", max_length=80, blank=True)
    eta_days = models.PositiveSmallIntegerField("prazo (dias úteis)", null=True, blank=True)
    shipping_provider = models.CharField("frete calculado por", max_length=20, blank=True)
    shipping_service_id = models.PositiveIntegerField("serviço de frete escolhido (id)", null=True, blank=True)
    shipping_service = models.CharField("serviço de frete escolhido", max_length=120, blank=True)
    shipping_quoted_cents = models.PositiveIntegerField("frete cotado cheio (centavos)", default=0,
                                                        help_text="Valor da cotação antes do frete grátis.")
    free_shipping_rule = models.CharField("regra de frete grátis aplicada", max_length=80, blank=True)
    billing_type = models.CharField("meio de pagamento", max_length=20)
    accepted_terms = models.JSONField("aceite", default=dict)
    idempotency_key = models.CharField(max_length=120)
    paid_at = models.DateTimeField(null=True, blank=True)
    canceled_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField("expira em (sem pagamento)", null=True, blank=True)
    archived_at = models.DateTimeField("arquivado (fora do board) em", null=True, blank=True)

    class Meta:
        verbose_name = "pedido avulso"
        verbose_name_plural = "pedidos avulsos"
        ordering = ["-created_at"]
        constraints = [models.UniqueConstraint(fields=["user", "idempotency_key"], name="order_idempotency_per_user")]

    def __str__(self):
        return f"{self.number} ({self.get_status_display()})"

    @property
    def number(self) -> str:
        return f"PV-{self.pk:06d}" if self.pk else "PV-novo"


class OrderLine(models.Model):
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="lines")
    sku = models.ForeignKey(SKU, on_delete=models.PROTECT, related_name="order_lines")
    sku_code = models.CharField(max_length=40)
    product_name = models.CharField(max_length=160)
    variant_name = models.CharField(max_length=80, blank=True)
    quantity = models.PositiveIntegerField()
    list_price_cents = models.PositiveIntegerField("preço de tabela (centavos)")
    unit_price_cents = models.PositiveIntegerField("preço cobrado (centavos)")
    unit_cost_cents = models.PositiveIntegerField("custo no fechamento (centavos)", default=0)

    class Meta:
        verbose_name = "linha do pedido"
        verbose_name_plural = "linhas do pedido"

    def __str__(self):
        return f"{self.quantity} × {self.sku_code}"

    @property
    def total_cents(self) -> int:
        return self.unit_price_cents * self.quantity

    @property
    def reserve_key(self) -> str:
        return f"order:{self.order_id}:line:{self.pk}:reserve"


class StoreCreditEntry(models.Model):
    """Extrato de créditos PetVila do cliente (diferença de troca de box). Saldo = soma dos lançamentos."""

    class Kind(models.TextChoices):
        BOX_CHANGE = "box_change", "Crédito de troca de box"
        ORDER_USE = "order_use", "Usado em pedido da loja"
        ORDER_RETURN = "order_return", "Devolvido (pedido cancelado)"
        MANUAL = "manual", "Ajuste manual"

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="store_credits", verbose_name="cliente")
    kind = models.CharField("tipo", max_length=20, choices=Kind.choices)
    amount_cents = models.IntegerField("valor (centavos; negativo = uso)")
    box_change = models.ForeignKey("subscriptions.BoxChange", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    order = models.ForeignKey(Order, null=True, blank=True, on_delete=models.PROTECT, related_name="credit_entries")
    note = models.CharField("observação", max_length=255, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "crédito PetVila"
        verbose_name_plural = "créditos PetVila (extrato)"
        ordering = ["-created_at"]
        constraints = [
            # Um crédito por troca de box e um lançamento de cada tipo por pedido: evita crédito duplicado.
            models.UniqueConstraint(fields=["box_change"], condition=models.Q(box_change__isnull=False),
                                    name="one_credit_per_box_change"),
            models.UniqueConstraint(fields=["order", "kind"], condition=models.Q(order__isnull=False),
                                    name="one_credit_entry_per_order_kind"),
        ]

    def __str__(self):
        return f"{self.user} {self.amount_cents:+d} ({self.get_kind_display()})"

    @staticmethod
    def balance_for(user) -> int:
        from django.db.models import Sum

        return StoreCreditEntry.objects.filter(user=user).aggregate(s=Sum("amount_cents"))["s"] or 0
