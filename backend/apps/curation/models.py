from django.conf import settings
from django.db import models

from apps.catalog.models import SKU, Category
from apps.core.models import TimeStampedModel
from apps.pets.models import Dog, DogProfileVersion
from apps.plans.models import CompositionLine, CompositionVersion, KitModel, Plan
from apps.subscriptions.models import Cycle


class BoxTemplate(TimeStampedModel):
    """Modelo de box: uma composição que a curadoria já validou e quer reusar (Felipe, 23/12/2026).

    É só uma lista de produtos com nome. Custo, valor na loja e estoque são sempre os do dia, calculados na hora, e as
    vagas saem da composição vigente do box. A sugestão automática não olha para os modelos: alguém aplica no kit.
    """

    plan = models.ForeignKey(Plan, on_delete=models.PROTECT, related_name="box_templates", verbose_name="box")
    name = models.CharField("nome", max_length=80)
    notes = models.TextField("observação", blank=True)
    skus = models.ManyToManyField(SKU, related_name="box_templates", verbose_name="produtos")
    is_active = models.BooleanField("ativo", default=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
                                   verbose_name="criado por")

    class Meta:
        verbose_name = "modelo de box"
        verbose_name_plural = "modelos de box"
        ordering = ["plan__sort", "name"]

    def __str__(self):
        return f"{self.plan.name} · {self.name}"


class CycleKit(TimeStampedModel):
    """
    Kit de um cão em um ciclo (KIT-04). Ao fechar, guarda cópia imutável de plano,
    composição, modelo, perfil, SKUs, quantidades e valores.
    """

    class Status(models.TextChoices):
        SUGGESTED = "suggested", "Sugestão pronta"
        NEEDS_REVIEW = "needs_review", "Exige revisão"
        APPROVED = "approved", "Aprovado pela curadoria"
        REJECTED = "rejected", "Rejeitado"
        CLOSED = "closed", "Fechado e reservado"

    cycle = models.OneToOneField(Cycle, on_delete=models.PROTECT, related_name="kit", verbose_name="ciclo")
    dog = models.ForeignKey(Dog, on_delete=models.PROTECT, related_name="kits", verbose_name="cão")
    status = models.CharField("situação", max_length=20, choices=Status.choices, default=Status.SUGGESTED)
    group_key = models.CharField("grupo sugerido", max_length=160, blank=True, db_index=True)
    profile_version = models.ForeignKey(DogProfileVersion, on_delete=models.PROTECT, related_name="+", verbose_name="versão do perfil")
    composition = models.ForeignKey(CompositionVersion, on_delete=models.PROTECT, related_name="+", verbose_name="composição")
    kit_model = models.ForeignKey(KitModel, null=True, blank=True, on_delete=models.PROTECT, related_name="+", verbose_name="modelo")
    box_template = models.ForeignKey(BoxTemplate, null=True, blank=True, on_delete=models.SET_NULL, related_name="kits",
                                     verbose_name="modelo de box aplicado")
    engine_version = models.CharField("versão das regras", max_length=20)
    trace = models.JSONField("rastro da sugestão", default=dict, blank=True)
    review_reasons = models.JSONField("motivos de revisão", default=list, blank=True)
    snapshot = models.JSONField("cópia imutável no fechamento", default=dict, blank=True)
    decision_note = models.TextField("justificativa da curadoria", blank=True)
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+",
                                    verbose_name="aprovado por")
    approved_at = models.DateTimeField("aprovado em", null=True, blank=True)
    closed_at = models.DateTimeField("fechado em", null=True, blank=True)
    archived_at = models.DateTimeField("arquivado (fora do board) em", null=True, blank=True)

    class Meta:
        verbose_name = "kit do ciclo"
        verbose_name_plural = "curadoria · kits dos ciclos"
        ordering = ["status", "-created_at"]

    def __str__(self):
        return f"Kit {self.cycle.code} · {self.dog.name}"

    @property
    def active_lines(self):
        return self.lines.filter(status=KitLine.Status.ACTIVE)


class KitLine(models.Model):
    """Linha do kit. Substituição nunca apaga: a linha antiga fica registrada como substituída."""

    class Status(models.TextChoices):
        ACTIVE = "active", "Vigente"
        SUBSTITUTED = "substituted", "Substituída"
        REMOVED = "removed", "Removida"

    kit = models.ForeignKey(CycleKit, on_delete=models.CASCADE, related_name="lines")
    category = models.ForeignKey(Category, on_delete=models.PROTECT, verbose_name="categoria")
    slot = models.ForeignKey(CompositionLine, null=True, blank=True, on_delete=models.PROTECT, related_name="+",
                             verbose_name="vaga do box")
    sku = models.ForeignKey(SKU, on_delete=models.PROTECT, verbose_name="SKU")
    quantity = models.PositiveSmallIntegerField("quantidade")
    unit_cost_cents = models.PositiveIntegerField("custo no fechamento (centavos)", default=0)
    # Valor na loja congelado no fechamento (PDR complementar, 21/12/2026): a análise do box montado não muda se o
    # preço do produto mudar depois. Nulo = produto sem preço na loja nessa base (exclusivo) ou kit fechado antes.
    unit_public_cents = models.PositiveIntegerField("preço público no fechamento (centavos)", null=True, blank=True)
    unit_member_cents = models.PositiveIntegerField("preço de membro no fechamento (centavos)", null=True, blank=True)
    # Referência fiscal aprovada pela contadora, só para produto sem preço público (rateio da NF-e, 22/12/2026).
    unit_fiscal_ref_cents = models.PositiveIntegerField("referência fiscal no fechamento (centavos)", null=True, blank=True)
    prices_frozen_at = models.DateTimeField("preços congelados em", null=True, blank=True)
    status = models.CharField("situação", max_length=20, choices=Status.choices, default=Status.ACTIVE)
    replaces = models.ForeignKey("self", null=True, blank=True, on_delete=models.PROTECT, related_name="replaced_by",
                                 verbose_name="substitui")
    justification = models.TextField("justificativa", blank=True)
    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
                                   verbose_name="decidido por")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "linha do kit"
        verbose_name_plural = "linhas do kit"
        ordering = ["category__sort", "id"]

    def __str__(self):
        return f"{self.quantity} × {self.sku.code} ({self.get_status_display()})"

    @property
    def reserve_key(self) -> str:
        return f"kitline:{self.pk}:reserve"
