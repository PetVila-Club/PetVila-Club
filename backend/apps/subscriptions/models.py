from django.conf import settings
from django.db import models

from apps.catalog.models import SKU
from apps.core.models import TimeStampedModel
from apps.pets.models import Dog
from apps.plans.models import OfferVersion, Plan


class Subscription(TimeStampedModel):
    """ASS-01/PET-03: cada cão atendido tem o seu vínculo. Ração é uma recorrência independente (RAC-02)."""

    class Kind(models.TextChoices):
        KIT = "kit", "Kit PetVila"
        FOOD = "food", "Ração recorrente"

    class Status(models.TextChoices):
        PENDING = "pending", "Pendente (aguardando 1º pagamento)"
        ACTIVE = "active", "Ativa"
        PAST_DUE = "past_due", "Inadimplente"
        PAUSED = "paused", "Pausada"
        CANCELED = "canceled", "Cancelada"
        ENDED = "ended", "Encerrada"

    class BillingType(models.TextChoices):
        PIX = "PIX", "Pix"
        BOLETO = "BOLETO", "Boleto"
        CREDIT_CARD = "CREDIT_CARD", "Cartão de crédito"

    class PixAuto(models.TextChoices):
        """Pix Automático (débito automático do Pix) oferecido pelo Asaas nas assinaturas por Pix."""

        NONE = "", "Sem Pix Automático"
        CREATED = "created", "Aguardando o cliente autorizar no banco"
        ACTIVE = "active", "Débito automático ativo"
        CANCELLED = "cancelled", "Autorização cancelada"
        EXPIRED = "expired", "Autorização expirada"
        REFUSED = "refused", "Autorização recusada"

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="subscriptions", verbose_name="tutor")
    kind = models.CharField("tipo", max_length=10, choices=Kind.choices)
    status = models.CharField("situação", max_length=20, choices=Status.choices, default=Status.PENDING)
    dog = models.ForeignKey(Dog, null=True, blank=True, on_delete=models.PROTECT, related_name="subscriptions", verbose_name="cão")

    # Kit
    plan = models.ForeignKey(Plan, null=True, blank=True, on_delete=models.PROTECT, related_name="subscriptions", verbose_name="plano")
    offer = models.ForeignKey(OfferVersion, null=True, blank=True, on_delete=models.PROTECT, related_name="subscriptions",
                              verbose_name="oferta contratada")
    commitment_months = models.PositiveSmallIntegerField("modalidade (meses de fidelidade)", null=True, blank=True,
                                                         help_text="1 = Mensal, sem fidelidade. 3, 6 ou 12 = fidelidade.")
    commitment_ends_on = models.DateField(
        "fidelidade até", null=True, blank=True,
        help_text="Último dia do período contratado. Cancelamento pedido antes vale nesta data; sem pedido, renova "
                  "na mesma modalidade. Uma troca de box não altera esta data.",
    )

    # Ração
    sku = models.ForeignKey(SKU, null=True, blank=True, on_delete=models.PROTECT, related_name="food_subscriptions", verbose_name="SKU")
    quantity = models.PositiveSmallIntegerField("quantidade por entrega", default=1)
    frequency_days = models.PositiveSmallIntegerField("frequência (dias)", default=30)

    # Dia de receber (18/12/2026): o assinante escolhe o dia do mês em que quer receber, entre os dias liberados
    # no /admin. A cobrança no Asaas e o despacho são calculados para trás a partir desse dia.
    delivery_day = models.PositiveSmallIntegerField(
        "dia de receber", null=True, blank=True,
        help_text="Dia do mês (1 a 28) em que o assinante quer receber. Vazio = sem dia escolhido (cobrança no dia "
                  "da contratação, como antes).")
    delivery_transit_days = models.PositiveSmallIntegerField(
        "prazo do frete (dias úteis)", null=True, blank=True,
        help_text="Prazo de entrega para o CEP do assinante, calculado na escolha do dia.")

    price_cents = models.PositiveIntegerField("valor por ciclo contratado (centavos)")
    shipping_cents = models.PositiveIntegerField("frete por ciclo (centavos)", default=0)
    currency = models.CharField(max_length=3, default="BRL")
    billing_type = models.CharField("meio de pagamento", max_length=20, choices=BillingType.choices)
    shipping_address = models.JSONField("endereço de entrega")
    started_at = models.DateTimeField("início", null=True, blank=True)
    next_billing_date = models.DateField("próxima cobrança", null=True, blank=True)
    cancel_requested_at = models.DateTimeField("cancelamento solicitado em", null=True, blank=True)
    cancel_effective_date = models.DateField("cancelamento efetivo em", null=True, blank=True)
    paused_at = models.DateTimeField(null=True, blank=True)

    accepted_terms = models.JSONField("aceite da oferta", default=dict)
    asaas_subscription_id = models.CharField("ID da assinatura no Asaas", max_length=40, unique=True, null=True, blank=True)
    pix_auto_status = models.CharField("Pix Automático", max_length=12, choices=PixAuto.choices, blank=True, default="",
                                       help_text="Só em assinaturas por Pix. Ativo = mensalidade debitada sozinha no banco.")
    pix_auto_authorization_id = models.CharField("ID da autorização do Pix Automático", max_length=64, blank=True,
                                                 default="")
    pix_auto_updated_at = models.DateTimeField("Pix Automático conferido em", null=True, blank=True)
    card_last4 = models.CharField("final do cartão", max_length=4, blank=True, default="",
                                  help_text="Só os 4 últimos dígitos, informados pelo Asaas depois do pagamento.")
    card_brand = models.CharField("bandeira do cartão", max_length=20, blank=True, default="")
    card_refused_at = models.DateTimeField(
        "cartão recusado em", null=True, blank=True,
        help_text="Última recusa do cartão numa mensalidade ainda não paga. Some quando paga ou o cartão é trocado.")
    asaas_checkout_id = models.CharField(
        "checkout de cartão em aberto no Asaas", max_length=64, blank=True, default="",
        help_text="Página de assinatura do Asaas que o cliente abriu para pagar ou trocar o cartão. Quando ele paga, "
                  "a assinatura nova do Asaas é ligada a esta (e a antiga, se houver, é cancelada lá).")
    checkout_expires_at = models.DateTimeField("checkout expira em", null=True, blank=True)
    checkout_key = models.CharField(max_length=120, null=True, blank=True)

    class Meta:
        verbose_name = "assinatura"
        verbose_name_plural = "assinaturas"
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(fields=["user", "checkout_key", "dog", "kind"], name="subscription_checkout_idempotent"),
        ]

    def __str__(self):
        target = self.plan.name if self.plan else (self.sku.display_name if self.sku else "")
        who = f" · {self.dog.name}" if self.dog else ""
        return f"{self.number} {target}{who}"

    @property
    def number(self) -> str:
        return f"AS-{self.pk:06d}" if self.pk else "AS-novo"

    @property
    def pix_auto_active(self) -> bool:
        return self.billing_type == self.BillingType.PIX and self.pix_auto_status == self.PixAuto.ACTIVE

    @property
    def total_per_cycle_cents(self) -> int:
        return self.price_cents + self.shipping_cents


class Cycle(TimeStampedModel):
    """Um ciclo por cobrança: vínculo único entre cobrança, kit e entrega (ASS-01)."""

    class Status(models.TextChoices):
        AWAITING_PAYMENT = "awaiting_payment", "Aguardando pagamento"
        PAYMENT_FAILED = "payment_failed", "Pagamento não confirmado"
        PAID = "paid", "Pago"
        CURATION = "curation", "Em curadoria"
        APPROVED = "approved", "Kit aprovado"
        RESERVED = "reserved", "Conteúdo fechado e reservado"
        PICKING = "picking", "Em separação"
        SHIPPED = "shipped", "Expedido"
        DELIVERED = "delivered", "Entregue"
        CANCELED = "canceled", "Cancelado"

    subscription = models.ForeignKey(Subscription, on_delete=models.PROTECT, related_name="cycles", verbose_name="assinatura")
    plan = models.ForeignKey(Plan, null=True, blank=True, on_delete=models.PROTECT, related_name="+", verbose_name="box",
                             help_text="Box congelado no ciclo: uma troca de box nunca muda um ciclo já criado.")
    number = models.PositiveIntegerField("nº do ciclo")
    status = models.CharField("situação", max_length=20, choices=Status.choices, default=Status.AWAITING_PAYMENT)
    billing_date = models.DateField("data de cobrança", null=True, blank=True)
    cutoff_date = models.DateField("data de corte", null=True, blank=True)
    ship_on = models.DateField("despachar em", null=True, blank=True,
                               help_text="Dia de postar para chegar no dia de receber do assinante.")
    expected_delivery_on = models.DateField("entrega prevista", null=True, blank=True)
    price_cents = models.PositiveIntegerField("valor do ciclo (centavos)")
    shipping_cents = models.PositiveIntegerField("frete (centavos)", default=0)
    offer_snapshot = models.JSONField("condição comercial aplicada", default=dict)
    external_payment_id = models.CharField("ID da cobrança no Asaas", max_length=40, unique=True, null=True, blank=True)
    paid_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "ciclo"
        verbose_name_plural = "ciclos"
        ordering = ["-created_at"]
        unique_together = [("subscription", "number")]

    def __str__(self):
        return f"{self.code} ({self.get_status_display()})"

    @property
    def code(self) -> str:
        return f"{self.subscription.number}-C{self.number:02d}"


class SubscriptionEvent(models.Model):
    subscription = models.ForeignKey(Subscription, on_delete=models.CASCADE, related_name="events")
    kind = models.CharField(max_length=60)
    detail = models.JSONField(default=dict, blank=True)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "histórico da assinatura"
        verbose_name_plural = "históricos de assinatura"

    def __str__(self):
        return f"{self.subscription.number} · {self.kind}"


class BoxChange(TimeStampedModel):
    """Troca de box agendada. Vale no início do próximo trimestre da assinatura e não reinicia a fidelidade."""

    class Status(models.TextChoices):
        SCHEDULED = "scheduled", "Agendada"
        PROVIDER_PENDING = "provider_pending", "Aguardando o provedor de pagamento"
        APPLIED = "applied", "Aplicada"
        CANCELED = "canceled", "Cancelada"

    class Adjustment(models.TextChoices):
        NONE = "none", "Sem diferença"
        CHARGE = "charge", "Cobrança complementar"
        CREDIT_OFFER = "credit_offer", "Diferença a devolver: aguardando escolha"
        CREDIT = "credit", "Crédito na loja"
        REFUND = "refund", "Estorno parcial"

    subscription = models.ForeignKey(Subscription, on_delete=models.PROTECT, related_name="box_changes", verbose_name="assinatura")
    status = models.CharField("situação", max_length=20, choices=Status.choices, default=Status.SCHEDULED)
    from_plan = models.ForeignKey(Plan, on_delete=models.PROTECT, related_name="+", verbose_name="box atual")
    to_plan = models.ForeignKey(Plan, on_delete=models.PROTECT, related_name="+", verbose_name="novo box")
    to_offer = models.ForeignKey(OfferVersion, on_delete=models.PROTECT, related_name="+", verbose_name="oferta do novo box")
    commitment_months = models.PositiveSmallIntegerField("modalidade", null=True, blank=True)
    from_price_cents = models.PositiveIntegerField("valor mensal atual (centavos)")
    to_full_price_cents = models.PositiveIntegerField("preço de tabela no pedido (centavos)", null=True, blank=True)
    to_price_cents = models.PositiveIntegerField("valor mensal novo (centavos)")
    effective_cycle_number = models.PositiveIntegerField("vale a partir do ciclo")
    effective_on = models.DateField("vale a partir da cobrança de")
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    applied_at = models.DateTimeField("aplicada em", null=True, blank=True)
    adjustment = models.CharField("diferença", max_length=20, choices=Adjustment.choices, default=Adjustment.NONE)
    adjustment_cents = models.PositiveIntegerField("valor da diferença (centavos)", default=0)
    adjustment_payment = models.ForeignKey("payments.Payment", null=True, blank=True, on_delete=models.PROTECT,
                                           related_name="+", verbose_name="cobrança complementar")
    adjustment_paid_at = models.DateTimeField(null=True, blank=True)
    note = models.CharField("observação", max_length=255, blank=True)

    class Meta:
        verbose_name = "troca de box"
        verbose_name_plural = "trocas de box"
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(fields=["subscription"], condition=models.Q(status__in=["scheduled", "provider_pending"]),
                                    name="one_open_box_change_per_subscription"),
        ]

    def __str__(self):
        return f"{self.subscription.number}: {self.from_plan.name} → {self.to_plan.name} ({self.get_status_display()})"


class ClubAdmission(models.Model):
    """Vagas do Club para novas assinaturas de box (PDR pré-lançamento, 19/12/2026). Linha única, editada no /admin.

    Conta POR BOX: cada cão assinado ocupa uma vaga (decisão do Felipe, 19/12/2026), e cada box (Happy, Essential,
    Care) tem o seu limite (PlanAdmission, pedido do Felipe em 19/12/2026: "esgota Vila Essential, abre a fila").
    A contagem é acumulada: uma vaga confirmada continua ocupada mesmo se a assinatura for cancelada depois; para
    abrir mais, o gestor aumenta o limite daquele box. Renovação, troca de box, ração e loja não passam por aqui.
    """

    class Mode(models.TextChoices):
        OFF = "off", "Sem controle de vagas (venda livre)"
        PRE_LAUNCH = "pre_launch", "Pré-lançamento (só cadastro de interesse)"
        OPEN = "open", "Aberto (aceita novas assinaturas até o limite)"
        PAUSED = "paused", "Pausado (lista de espera)"

    mode = models.CharField("modo", max_length=20, choices=Mode.choices, default=Mode.OFF)
    include_preexisting = models.BooleanField(
        "contar assinaturas anteriores ao controle", default=True,
        help_text="Boxes já ativos quando o controle foi criado entram na conta das vagas.")
    card_reservation_minutes = models.PositiveIntegerField(
        "reserva no cartão (minutos)", default=180,
        help_text="Quanto tempo a vaga fica segura enquanto o cliente paga na página do Asaas.")
    pix_reservation_hours = models.PositiveIntegerField(
        "reserva no Pix (horas)", default=48,
        help_text="Quanto tempo a vaga fica segura esperando o Pix da 1ª mensalidade.")
    reason = models.CharField("motivo da última mudança", max_length=255, blank=True)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name="+", verbose_name="alterado por")
    updated_at = models.DateTimeField("alterado em", auto_now=True)

    class Meta:
        verbose_name = "vagas do Club"
        verbose_name_plural = "vagas do Club"

    def __str__(self):
        return f"Vagas do Club: {self.get_mode_display()}"


class PlanAdmission(models.Model):
    """Limite de vagas de um box (pedido do Felipe, 19/12/2026): quando as confirmadas chegam ao limite, só esse box
    fica esgotado e mostra a lista de espera; os outros seguem abertos. Editado no /admin › Planos › Vagas."""

    plan = models.OneToOneField(Plan, on_delete=models.CASCADE, related_name="admission", verbose_name="box")
    limit = models.PositiveIntegerField("limite de vagas", default=50)
    sold_out_at = models.DateTimeField("esgotou em", null=True, blank=True,
                                       help_text="Registro de quando as confirmadas chegaram ao limite.")
    updated_at = models.DateTimeField("alterado em", auto_now=True)

    class Meta:
        verbose_name = "vagas do box"
        verbose_name_plural = "vagas dos boxes"

    def __str__(self):
        return f"Vagas do {self.plan.name}: {self.limit}"


class AdmissionSlot(TimeStampedModel):
    """Uma vaga do Club: reservada no checkout, confirmada no 1º pagamento do box. Uma por assinatura de box."""

    class Status(models.TextChoices):
        RESERVED = "reserved", "Reservada (aguardando pagamento)"
        CONFIRMED = "confirmed", "Confirmada"
        RELEASED = "released", "Liberada"
        EXCEPTION = "exception", "Pago sem vaga (decidir no /admin)"

    subscription = models.OneToOneField(Subscription, on_delete=models.CASCADE, related_name="admission_slot",
                                        verbose_name="assinatura")
    status = models.CharField("situação", max_length=20, choices=Status.choices, default=Status.RESERVED,
                              db_index=True)
    expires_at = models.DateTimeField("reserva vale até", null=True, blank=True)
    confirmed_at = models.DateTimeField("confirmada em", null=True, blank=True)
    released_at = models.DateTimeField("liberada em", null=True, blank=True)
    release_reason = models.CharField("motivo da liberação", max_length=120, blank=True)
    preexisting = models.BooleanField("anterior ao controle de vagas", default=False)
    extra = models.BooleanField("vaga extra liberada pelo gestor", default=False)

    class Meta:
        verbose_name = "vaga do Club"
        verbose_name_plural = "vagas do Club (reservas)"
        ordering = ["-created_at"]

    def __str__(self):
        return f"Vaga {self.get_status_display()} · {self.subscription}"
