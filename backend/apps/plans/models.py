from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone

from apps.catalog.models import SKU, Category
from apps.core.models import TimeStampedModel


class Plan(TimeStampedModel):
    """Box do Club (Vila Happy, Vila Essential, Vila Care). O cliente é assinante do Club, não de um box."""

    code = models.SlugField("código", unique=True)
    name = models.CharField("nome", max_length=80)
    tagline = models.CharField("frase", max_length=160, blank=True, help_text='Propósito do box. Ex.: "Para brincar."')
    purpose = models.CharField("tema", max_length=80, blank=True, help_text='Ex.: "Diversão e enriquecimento ambiental".')
    description = models.TextField("descrição", blank=True)
    base_item_count = models.PositiveSmallIntegerField(
        "itens de referência (interno)", null=True, blank=True,
        help_text="Só referência para a curadoria. A quantidade de itens não é exibida nem prometida ao cliente.",
    )
    max_cost_cents = models.PositiveIntegerField(
        "custo máximo interno de composição (centavos)", null=True, blank=True,
        help_text="Teto de custo por box. Interno: nunca exibido ao cliente.",
    )
    eligible_categories = models.ManyToManyField(
        Category, blank=True, related_name="box_plans", limit_choices_to={"is_kit_category": True},
        verbose_name="categorias elegíveis",
        help_text="Categorias que podem compor este box. Uma categoria pertence a um único box, salvo exceção marcada na categoria.",
    )
    # Caixa do box vazia (embalagem de envio): o peso do envio é esta caixa + o peso com embalagem de cada item.
    box_weight_g = models.PositiveIntegerField("peso da caixa vazia (g)", null=True, blank=True,
                                               help_text="Somado ao peso dos itens no frete e na etiqueta.")
    box_length_cm = models.DecimalField("comprimento da caixa (cm)", max_digits=6, decimal_places=1, null=True, blank=True)
    box_width_cm = models.DecimalField("largura da caixa (cm)", max_digits=6, decimal_places=1, null=True, blank=True)
    box_height_cm = models.DecimalField("altura da caixa (cm)", max_digits=6, decimal_places=1, null=True, blank=True)
    hidden_commitments = models.JSONField(
        "modalidades fora da loja", default=list, blank=True,
        help_text="Meses das modalidades (1, 3, 6, 12) que não aparecem na loja nem no checkout. "
                  "Assinaturas já contratadas nessas modalidades não mudam.",
    )
    highlight = models.BooleanField("destaque", default=False)
    extras = models.JSONField("destaques extras (ex.: Originals)", default=list, blank=True)
    is_active = models.BooleanField("ativo", default=True)
    sort = models.PositiveSmallIntegerField("ordem", default=0)

    class Meta:
        verbose_name = "plano"
        verbose_name_plural = "planos"
        ordering = ["sort"]

    def __str__(self):
        return self.name

    def current_offer(self, at=None) -> "OfferVersion | None":
        at = at or timezone.now()
        return (
            self.offers.filter(status=OfferVersion.Status.PUBLISHED, valid_from__lte=at)
            .filter(Q(valid_until__isnull=True) | Q(valid_until__gt=at))
            .order_by("-valid_from", "-version")
            .first()
        )

    def sells_commitment(self, commitment_months: int | None) -> bool:
        """A modalidade está à venda na loja? Sem modalidade informada vale o Mensal (1)."""
        return (commitment_months or 1) not in (self.hidden_commitments or [])

    def store_price_table(self, offer: "OfferVersion") -> list[dict]:
        """Tabela de preços da oferta só com as modalidades ligadas para a loja."""
        return [row for row in offer.price_table() if self.sells_commitment(row["commitment_months"])]

    def current_composition(self, at=None) -> "CompositionVersion | None":
        at = at or timezone.now()
        return (
            self.compositions.filter(status=CompositionVersion.Status.PUBLISHED, valid_from__lte=at)
            .order_by("-valid_from", "-version")
            .first()
        )


class OfferVersion(TimeStampedModel):
    """COM-01/02: condição comercial versionada, separada do custo."""

    class Status(models.TextChoices):
        DRAFT = "draft", "Rascunho"
        IN_REVIEW = "in_review", "Em revisão"
        APPROVED = "approved", "Aprovada"
        PUBLISHED = "published", "Publicada"
        ARCHIVED = "archived", "Arquivada"

    plan = models.ForeignKey(Plan, on_delete=models.PROTECT, related_name="offers", verbose_name="plano")
    version = models.PositiveIntegerField("versão")
    status = models.CharField("situação", max_length=20, choices=Status.choices, default=Status.DRAFT)
    price_cents = models.PositiveIntegerField("preço mensal (centavos)", null=True, blank=True,
                                              help_text="Vazio = preço pendente. Não pode ser publicada sem preço aprovado.")
    currency = models.CharField(max_length=3, default="BRL")
    billing_cycle = models.CharField("periodicidade da cobrança", max_length=20, default="MONTHLY", editable=False)
    commitment_options = models.JSONField("ciclos de permanência (meses)", default=list, blank=True)
    shipping_cents = models.PositiveIntegerField("frete por entrega (centavos)", default=0)
    benefits = models.TextField("benefícios aprovados", blank=True)
    terms = models.TextField("condições de contratação", blank=True)
    internal_notes = models.TextField("observações internas (não publicadas)", blank=True)
    valid_from = models.DateTimeField("vigência a partir de", null=True, blank=True)
    valid_until = models.DateTimeField("vigência até", null=True, blank=True)
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+",
                                    verbose_name="aprovada por")
    approved_at = models.DateTimeField("aprovada em", null=True, blank=True)
    approval_note = models.TextField("registro da aprovação", blank=True)
    published_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+",
                                     verbose_name="publicada por")
    published_at = models.DateTimeField("publicada em", null=True, blank=True)

    class Meta:
        verbose_name = "oferta (versão comercial)"
        verbose_name_plural = "ofertas (versões comerciais)"
        unique_together = [("plan", "version")]
        ordering = ["plan", "-version"]

    def __str__(self):
        return f"{self.plan.name} · oferta v{self.version} ({self.get_status_display()})"

    def price_for(self, commitment_months: int | None) -> int | None:
        """Valor mensal da modalidade (1 = Mensal, sem fidelidade). Sem tabela, vale o preço de referência."""
        if commitment_months:
            row = next((p for p in self.prices.all() if p.commitment_months == commitment_months), None)
            if row is not None:
                return row.price_cents
        return self.price_cents

    def price_table(self) -> list[dict]:
        options = self.commitment_options or sorted(p.commitment_months for p in self.prices.all())
        return [{"commitment_months": m, "price_cents": self.price_for(m)} for m in options]

    def snapshot(self) -> dict:
        return {
            "offer_id": self.pk,
            "prices": self.price_table(),
            "plan": self.plan.code,
            "version": self.version,
            "price_cents": self.price_cents,
            "currency": self.currency,
            "billing_cycle": self.billing_cycle,
            "shipping_cents": self.shipping_cents,
            "commitment_options": self.commitment_options,
            "benefits": self.benefits,
            "terms": self.terms,
        }


class OfferPrice(models.Model):
    """Preço mensal por modalidade de contratação dentro de uma oferta."""

    class Commitment(models.IntegerChoices):
        MENSAL = 1, "Mensal (sem fidelidade)"
        TRIMESTRAL = 3, "Trimestral"
        SEMESTRAL = 6, "Semestral"
        ANUAL = 12, "Anual"

    offer = models.ForeignKey(OfferVersion, on_delete=models.CASCADE, related_name="prices", verbose_name="oferta")
    commitment_months = models.PositiveSmallIntegerField("modalidade", choices=Commitment.choices)
    price_cents = models.PositiveIntegerField("valor mensal (centavos)")

    class Meta:
        verbose_name = "preço por modalidade"
        verbose_name_plural = "preços por modalidade"
        unique_together = [("offer", "commitment_months")]
        ordering = ["commitment_months"]

    def __str__(self):
        return f"{self.get_commitment_months_display()}: {self.price_cents}"


COMMITMENT_LABELS = dict(OfferPrice.Commitment.choices)


class CompositionVersion(TimeStampedModel):
    """KIT-01/03: composição editável por plano, com ciclo de vida e vigência."""

    class Status(models.TextChoices):
        DRAFT = "draft", "Rascunho"
        IN_REVIEW = "in_review", "Em revisão"
        APPROVED = "approved", "Aprovada"
        PUBLISHED = "published", "Publicada"
        ARCHIVED = "archived", "Arquivada"

    plan = models.ForeignKey(Plan, on_delete=models.PROTECT, related_name="compositions", verbose_name="plano")
    version = models.PositiveIntegerField("versão")
    status = models.CharField("situação", max_length=20, choices=Status.choices, default=Status.DRAFT)
    notes = models.TextField("notas da versão", blank=True)
    valid_from = models.DateTimeField("vigência a partir de", null=True, blank=True)
    total_change_confirmed = models.BooleanField(
        "confirmo mudança do total prometido", default=False,
        help_text="Obrigatório quando a soma difere do total do plano; exige também revisão da oferta.",
    )
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+",
                                    verbose_name="aprovada por")
    approved_at = models.DateTimeField(null=True, blank=True)
    published_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+",
                                     verbose_name="publicada por")
    published_at = models.DateTimeField(null=True, blank=True)
    previous = models.ForeignKey("self", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
                                 verbose_name="versão anterior")

    class Meta:
        verbose_name = "composição do plano"
        verbose_name_plural = "composições dos planos"
        unique_together = [("plan", "version")]
        ordering = ["plan", "-version"]

    def __str__(self):
        return f"{self.plan.name} · composição v{self.version} ({self.get_status_display()})"

    @property
    def total_items(self) -> int:
        return sum(line.quantity for line in self.lines.all() if line.counts_toward_total)

    def snapshot(self) -> dict:
        """Registro interno (kit, auditoria). Não é exposto ao cliente com quantidades."""
        return {
            "composition_id": self.pk,
            "plan": self.plan.code,
            "version": self.version,
            "lines": [
                {"category": line.key, "category_name": line.display_name, "quantity": line.quantity,
                 "categories": [c.slug for c in line.categories()]}
                for line in self.ordered_lines()
            ],
            "total_items": self.total_items,
        }

    def ordered_lines(self) -> list["CompositionLine"]:
        lines = list(self.lines.select_related("category").prefetch_related("eligible_categories"))
        return sorted(lines, key=lambda line: (line.sort, line.pk or 0))


class CompositionLine(models.Model):
    """Vaga do box: quantidade de referência preenchida por qualquer uma das categorias elegíveis.

    Ex.: "1 brinquedo de estímulo sensorial ou cognitivo" = uma vaga com as categorias de estímulo cognitivo e de
    enriquecimento ambiental. Linhas antigas usam só `category`.
    """

    composition = models.ForeignKey(CompositionVersion, on_delete=models.CASCADE, related_name="lines")
    label = models.CharField("vaga", max_length=120, blank=True, help_text="Ex.: Brinquedo interativo")
    category = models.ForeignKey(Category, null=True, blank=True, on_delete=models.PROTECT,
                                 limit_choices_to={"is_kit_category": True}, verbose_name="categoria",
                                 help_text="Uma categoria só. Para mais de uma, use as categorias elegíveis.")
    eligible_categories = models.ManyToManyField(Category, blank=True, related_name="+",
                                                 limit_choices_to={"is_kit_category": True},
                                                 verbose_name="categorias elegíveis da vaga")
    quantity = models.IntegerField("quantidade de referência (unidades)")
    skus = models.ManyToManyField(
        SKU, blank=True, related_name="box_slots", verbose_name="produtos do estoque escolhidos para a vaga",
        help_text="Seleção do mês feita no /admin a partir do estoque. A curadoria usa estes primeiro (se servirem "
                  "para o cão e houver estoque); vazio = qualquer produto em estoque das categorias da vaga.",
    )
    counts_toward_total = models.BooleanField("conta no total", default=True)
    sort = models.PositiveSmallIntegerField("ordem", default=0)
    # Inteligência financeira da composição (PDR complementar, 21/12/2026). Referências para a curadoria, nunca regra:
    # não entram na escolha de produtos do cão nem mudam quantidade, restrição ou adequação ao perfil.
    budget_cents = models.PositiveIntegerField(
        "orçamento de custo da vaga (centavos)", null=True, blank=True,
        help_text="Referência por vaga (todas as unidades). Pode passar, se outra vaga compensar dentro do orçamento do box.",
    )
    planned_units = models.JSONField(
        "distribuição planejada", default=dict, blank=True,
        help_text="Unidades previstas de cada produto no mês ({sku_id: unidades}). Com ela, custo e valor da vaga saem "
                  "pela média ponderada; sem ela, pela média simples.",
    )

    class Meta:
        verbose_name = "vaga da composição"
        verbose_name_plural = "vagas da composição"
        ordering = ["sort", "id"]

    def __str__(self):
        return f"{self.quantity} × {self.display_name}"

    def categories(self) -> list[Category]:
        cats = list(self.eligible_categories.all()) if self.pk else []
        if self.category_id and all(c.pk != self.category_id for c in cats):
            cats.insert(0, self.category)
        return cats

    def matching_category_ids(self) -> set[int]:
        """Categorias cujos produtos podem ocupar a vaga: as da vaga e as subcategorias delas."""
        return Category.expand_ids(c.pk for c in self.categories())

    @property
    def display_name(self) -> str:
        if self.label:
            return self.label
        return " ou ".join(c.name for c in self.categories()) or "Vaga sem categoria"

    @property
    def key(self) -> str:
        if self.category_id and not self.label:
            return self.category.slug
        from django.utils.text import slugify

        return slugify(self.label) or f"vaga-{self.pk}"


class KitModel(TimeStampedModel):
    """KIT-02: alternativas de seleção dentro de um plano (não são novos planos)."""

    class Status(models.TextChoices):
        ACTIVE = "active", "Ativo"
        ARCHIVED = "archived", "Arquivado"

    plan = models.ForeignKey(Plan, on_delete=models.PROTECT, related_name="kit_models", verbose_name="plano")
    name = models.CharField("nome", max_length=80)
    description = models.TextField("descrição", blank=True)
    status = models.CharField("situação", max_length=20, choices=Status.choices, default=Status.ACTIVE)
    skus = models.ManyToManyField(SKU, blank=True, related_name="kit_models", verbose_name="SKUs elegíveis",
                                  help_text="Vazio = todos os SKUs ativos das categorias da composição.")

    class Meta:
        verbose_name = "modelo de kit"
        verbose_name_plural = "modelos de kit"
        ordering = ["plan", "name"]

    def __str__(self):
        return f"{self.plan.name} · {self.name}"

    def clean(self):
        from django.core.exceptions import ValidationError

        from apps.core.exceptions import DomainError

        from .services import check_kit_model_limit

        if self.status == self.Status.ACTIVE and self.plan_id:
            was_active = self.pk and KitModel.objects.filter(pk=self.pk, status=self.Status.ACTIVE).exists()
            if not was_active:
                try:
                    check_kit_model_limit(self.plan, exclude_pk=self.pk)
                except DomainError as exc:
                    raise ValidationError(exc.message) from exc
