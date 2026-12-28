from django.db import models

from apps.core.models import TimeStampedModel

# Ração recorrente: frequências que cada ração pode oferecer (dias entre entregas). 14 = quinzenal no Asaas
# (BIWEEKLY, a cada 14 dias), 30 = mensal, 60 = a cada 60 dias (BIMONTHLY).
FOOD_FREQUENCY_LABELS = {14: "Quinzenal (a cada 14 dias)", 30: "Todo mês", 60: "A cada 60 dias"}
DEFAULT_FOOD_FREQUENCIES = [30]


def default_food_frequencies() -> list[int]:
    return list(DEFAULT_FOOD_FREQUENCIES)


class DogSize(models.TextChoices):
    PEQUENO = "pequeno", "Pequeno"
    MEDIO = "medio", "Médio"
    GRANDE = "grande", "Grande"


class BiteIntensity(models.TextChoices):
    LEVE = "leve", "Leve"
    MODERADA = "moderada", "Moderada"
    FORTE = "forte", "Forte (destruidor)"


class LifeStage(models.TextChoices):
    FILHOTE = "filhote", "Filhote (até 1 ano)"
    ADULTO = "adulto", "Adulto"
    SENIOR = "senior", "Sênior (8 anos ou mais)"


class Temperament(models.TextChoices):
    CALMO = "calmo", "Calmo"
    EQUILIBRADO = "equilibrado", "Equilibrado"
    AGITADO = "agitado", "Agitado"


def life_stage_for(age_years: int | None) -> str | None:
    if age_years is None:
        return None
    if age_years < 1:
        return LifeStage.FILHOTE
    if age_years >= 8:
        return LifeStage.SENIOR
    return LifeStage.ADULTO


class Category(TimeStampedModel):
    """Categoria de produto: fonte única (14/12/2026) para loja/menu, boxes, curadoria, precificação, NF-e e financeiro.

    Árvore de dois níveis: departamento (sem `parent`) › subcategoria. O produto aponta para uma subcategoria (ou
    direto para um departamento sem subcategorias). Boxes, margens, desconto de assinante e prefixo do SKU valem
    para a categoria e para as subcategorias dela; a subcategoria pode sobrescrever (vazio = herda do departamento).
    """

    parent = models.ForeignKey("self", null=True, blank=True, on_delete=models.PROTECT, related_name="children",
                               verbose_name="departamento (vazio = é um departamento)")
    slug = models.SlugField(unique=True)
    shortcut_icon = models.ImageField(upload_to="department-icons/", blank=True)
    name = models.CharField("nome", max_length=80)
    description = models.CharField("descrição", max_length=255, blank=True)
    is_kit_category = models.BooleanField("usada na composição de kits", default=False)
    shared_between_boxes = models.BooleanField(
        "pode compor mais de um box", default=False,
        help_text="Por padrão cada categoria pertence a um único box (Happy, Essential ou Care). Marque só para "
                  "exceções aprovadas.",
    )
    show_in_store = models.BooleanField("exibir na loja", default=True)
    sort = models.PositiveIntegerField("ordem", default=0)
    # Precificação de produtos (Financeiro): vazio = vale a meta padrão da loja.
    margin_target_bp = models.PositiveIntegerField("meta de margem (bp)", null=True, blank=True)
    margin_min_bp = models.PositiveIntegerField("margem mínima aceitável (bp)", null=True, blank=True)
    # Desconto de membro próprio da categoria. Vazio = o do departamento ou, também vazio, o da loja (member_pricing).
    member_discount_bp = models.PositiveIntegerField("desconto de membro (bp)", null=True, blank=True)
    sku_prefix = models.CharField("prefixo do SKU", max_length=6, blank=True,
                                  help_text="Usado no código dos SKUs novos: PREFIXO-00001. Vazio = gerado pelo nome.")
    # Categorias de box antigas (antes da árvore única) ficam arquivadas: o histórico de kits aponta para elas.
    is_archived = models.BooleanField("arquivada", default=False)

    INHERITED = ("margin_target_bp", "margin_min_bp", "member_discount_bp")

    class Meta:
        verbose_name = "categoria"
        verbose_name_plural = "categorias"
        ordering = ["sort", "name"]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        from .member_pricing import apply_to

        new, fields = self._state.adding, kwargs.get("update_fields")
        super().save(*args, **kwargs)
        # Desconto de membro ou departamento mudou: refaz os preços de membro automáticos da categoria.
        if not new and (fields is None or {"member_discount_bp", "parent", "parent_id"} & set(fields)):
            apply_to(SKU.objects.filter(models.Q(product__category_id=self.pk)
                                        | models.Q(product__category__parent_id=self.pk)))

    @property
    def path(self) -> str:
        """Departamento › Subcategoria (ou só o nome, para departamento)."""
        return f"{self.parent.name} › {self.name}" if self.parent_id else self.name

    @property
    def department(self) -> "Category":
        return self.parent if self.parent_id else self

    @property
    def visible_in_store(self) -> bool:
        if not self.show_in_store or self.is_archived:
            return False
        return self.parent.show_in_store and not self.parent.is_archived if self.parent_id else True

    def effective(self, field: str):
        """Valor da regra (margem, desconto, prefixo): o da própria categoria ou, vazio, o do departamento."""
        value = getattr(self, field)
        if value in (None, "") and self.parent_id:
            return getattr(self.parent, field)
        return value

    def box_plans_effective(self):
        """Boxes em que os produtos desta categoria podem entrar (os dela ou, sem nenhum, os do departamento)."""
        own = list(self.box_plans.all())
        if own or not self.parent_id:
            return own
        return list(self.parent.box_plans.all())

    @staticmethod
    def expand_ids(ids) -> set[int]:
        """As categorias dadas e todas as subcategorias delas (a vaga “Brinquedos” aceita qualquer subcategoria)."""
        ids = {i for i in ids if i}
        if not ids:
            return set()
        return ids | set(Category.objects.filter(parent_id__in=ids).values_list("pk", flat=True))

    @staticmethod
    def store_visible_q(prefix: str = ""):
        """Filtro de produtos/categorias que aparecem na loja (categoria e departamento exibidos e não arquivados)."""
        p = prefix
        return (models.Q(**{f"{p}show_in_store": True, f"{p}is_archived": False})
                & (models.Q(**{f"{p}parent__isnull": True})
                   | models.Q(**{f"{p}parent__show_in_store": True, f"{p}parent__is_archived": False})))


class StoreCategory(TimeStampedModel):
    """OBSOLETO desde 14/12/2026: o menu da loja passou a ser a própria árvore de Category.

    Mantida só para leitura por uma versão (volta atrás segura). Não usar em código novo.
    """

    parent = models.ForeignKey("self", null=True, blank=True, on_delete=models.PROTECT, related_name="children",
                               verbose_name="departamento (vazio = é um departamento)")
    slug = models.SlugField(unique=True)
    name = models.CharField("nome", max_length=80)
    sort = models.PositiveIntegerField("ordem", default=0)
    is_active = models.BooleanField("exibir na loja", default=True)

    class Meta:
        verbose_name = "categoria da loja"
        verbose_name_plural = "categorias da loja (menu)"
        ordering = ["sort", "name"]

    def __str__(self):
        return f"{self.parent.name} › {self.name}" if self.parent_id else self.name


class Tag(models.Model):
    """Vocabulário de ingredientes, materiais e características usado em SKUs e cães (PET-02)."""

    class Kind(models.TextChoices):
        INGREDIENT = "ingredient", "Ingrediente"
        MATERIAL = "material", "Material"
        FEATURE = "feature", "Característica"
        HEALTH = "health", "Condição de saúde"

    code = models.SlugField("código", unique=True)
    name = models.CharField("nome", max_length=80)
    kind = models.CharField("tipo", max_length=20, choices=Kind.choices)

    class Meta:
        verbose_name = "atributo"
        verbose_name_plural = "atributos (ingredientes, materiais, características)"
        ordering = ["kind", "name"]

    def __str__(self):
        return f"{self.name} ({self.get_kind_display().lower()})"


class Product(TimeStampedModel):
    name = models.CharField("nome", max_length=160)
    slug = models.SlugField(unique=True)
    category = models.ForeignKey(Category, on_delete=models.PROTECT, related_name="products", verbose_name="categoria")
    # OBSOLETO (14/12/2026): só leitura, guarda o menu antigo para volta atrás. A categoria única é `category`.
    store_category = models.ForeignKey(StoreCategory, null=True, blank=True, on_delete=models.SET_NULL,
                                       related_name="products", verbose_name="categoria na loja (antiga)")
    # Categorias extras (19/12/2026): o produto também aparece nelas na loja (menu, vitrine da categoria, busca).
    # Boxes, margem, desconto, prefixo do SKU, NF-e e financeiro continuam pela categoria principal (`category`).
    extra_categories = models.ManyToManyField(Category, blank=True, related_name="extra_products",
                                              verbose_name="também aparece em")
    short_description = models.CharField("resumo", max_length=200, blank=True)
    description = models.TextField("descrição", blank=True)
    conservation = models.TextField("instruções de conservação", blank=True)
    image = models.ImageField("foto", upload_to="products/", blank=True)
    image_url = models.CharField("URL da foto (alternativa)", max_length=400, blank=True)
    is_active = models.BooleanField("ativo", default=True)
    is_recurring_food = models.BooleanField(
        "pode virar pedido recorrente", default=False,
        help_text="Ração: ao pôr no carrinho, o cliente escolhe receber todo mês com o desconto de recorrência.")
    recurring_frequencies = models.JSONField(
        "frequências da recorrência", default=default_food_frequencies, blank=True,
        help_text="Dias entre entregas que o cliente pode escolher: 14 (quinzenal), 30 (mensal), 60.")
    is_originals = models.BooleanField("PetVila Originals", default=False)
    brand = models.CharField("marca", max_length=80, blank=True)
    supplier = models.CharField("fornecedor", max_length=120, blank=True)

    class Meta:
        verbose_name = "produto"
        verbose_name_plural = "produtos"
        ordering = ["category__sort", "name"]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        from .member_pricing import apply_to

        new, fields = self._state.adding, kwargs.get("update_fields")
        super().save(*args, **kwargs)
        # Trocou de categoria (ou virou ração recorrente): o desconto de membro pode ser outro.
        if not new and (fields is None or {"category", "category_id", "is_recurring_food"} & set(fields)):
            apply_to(self.skus.all())

    def store_categories(self) -> list[Category]:
        """Categoria principal e as extras, sem repetir (as extras na ordem do menu)."""
        extras = sorted((c for c in self.extra_categories.all() if c.pk != self.category_id),
                        key=lambda c: ((c.parent.sort, c.parent.name) if c.parent_id else (c.sort, c.name), c.sort, c.name))
        return [self.category, *extras]

    @property
    def offered_frequencies(self) -> list[int]:
        """Frequências válidas desta ração, em ordem (mensal quando nada válido foi marcado)."""
        valid = sorted({f for f in (self.recurring_frequencies or []) if f in FOOD_FREQUENCY_LABELS})
        return valid or list(DEFAULT_FOOD_FREQUENCIES)

    @property
    def default_frequency(self) -> int:
        offered = self.offered_frequencies
        return 30 if 30 in offered else offered[0]

    @property
    def picture(self) -> str:
        """Foto principal: a primeira da galeria; sem galeria, a foto antiga ou a URL alternativa."""
        gallery = self.gallery
        return gallery[0] if gallery else ""

    @property
    def gallery(self) -> list[str]:
        """Todas as fotos, na ordem definida no painel (até MAX_PRODUCT_IMAGES)."""
        urls = [img.image.url for img in self.images.all() if img.image]
        if urls:
            return urls
        if self.image:
            return [self.image.url]
        return [self.image_url] if self.image_url else []


MAX_PRODUCT_IMAGES = 5


class ProductImage(models.Model):
    """Fotos do produto. A de menor posição é a principal (vitrine, carrinho, painel)."""

    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="images", verbose_name="produto")
    image = models.ImageField("foto", upload_to="products/")
    position = models.PositiveSmallIntegerField("ordem", default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "foto do produto"
        verbose_name_plural = "fotos do produto"
        ordering = ["position", "id"]

    def __str__(self):
        return f"{self.product} #{self.position + 1}"


class PhotoImport(models.Model):
    """Foto enviada pelo importador em lote do /admin (Produtos › Importar fotos), à espera de virar foto de um produto.

    O sistema sugere o produto (EAN/SKU no nome do arquivo, código de barras lido na foto, nome parecido ou leitura do
    rótulo pela IA); a equipe confere, corrige e publica várias de uma vez. Ao publicar, o arquivo passa a ser uma
    ProductImage do produto escolhido (o mesmo arquivo, sem cópia).
    """

    class Status(models.TextChoices):
        PENDING = "pending", "Para revisar"
        PUBLISHED = "published", "Publicada"
        DISCARDED = "discarded", "Descartada"

    class Source(models.TextChoices):
        NONE = "", "Sem sugestão"
        BARCODE = "barcode", "Código de barras na foto"
        EAN = "ean", "EAN no nome do arquivo"
        SKU = "sku", "SKU no nome do arquivo"
        NAME = "name", "Nome do arquivo"
        VISION = "vision", "Rótulo lido pela IA"
        MANUAL = "manual", "Escolhido à mão"

    image = models.ImageField("foto", upload_to="products/import/")
    original_name = models.CharField("arquivo original", max_length=255)
    content_hash = models.CharField("hash do arquivo", max_length=64, db_index=True)
    codes = models.JSONField("códigos de barras lidos", default=list, blank=True)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PENDING, db_index=True)
    suggested_product = models.ForeignKey(Product, null=True, blank=True, on_delete=models.SET_NULL,
                                          related_name="+", verbose_name="produto sugerido")
    source = models.CharField("origem da sugestão", max_length=10, choices=Source.choices, blank=True, default="")
    confidence = models.PositiveSmallIntegerField("confiança (0-100)", default=0)
    note = models.CharField("observação", max_length=300, blank=True)
    alternatives = models.JSONField("outras opções", default=list, blank=True)
    vision_status = models.CharField("leitura do rótulo", max_length=10, blank=True, default="",
                                     help_text='"" não tentou, "done", "failed" ou "off" (sem chave da IA).')
    product = models.ForeignKey(Product, null=True, blank=True, on_delete=models.SET_NULL,
                                related_name="photo_imports", verbose_name="produto escolhido")
    published_image = models.ForeignKey(ProductImage, null=True, blank=True, on_delete=models.SET_NULL,
                                        related_name="+", verbose_name="foto publicada")
    uploaded_by = models.ForeignKey("accounts.User", null=True, blank=True, on_delete=models.SET_NULL,
                                    related_name="+", verbose_name="enviada por")
    published_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "foto importada"
        verbose_name_plural = "fotos importadas"
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return self.original_name


class LabelDraft(models.Model):
    """Texto do produto sugerido pela IA a partir das fotos do rótulo (/admin › Produtos › Descrições pelo rótulo).

    Fica como rascunho até alguém revisar e aplicar; aplicar copia os campos para o Product.
    """

    class Status(models.TextChoices):
        PENDING = "pending", "Para revisar"
        APPLIED = "applied", "Aplicada"
        DISCARDED = "discarded", "Descartada"

    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="label_drafts", verbose_name="produto")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING, db_index=True)
    brand = models.CharField("marca", max_length=80, blank=True)
    short_description = models.CharField("resumo", max_length=200, blank=True)
    description = models.TextField("descrição", blank=True)
    conservation = models.TextField("instruções de conservação", blank=True)
    missing = models.CharField("o que não deu para ler", max_length=300, blank=True)
    photos_used = models.PositiveSmallIntegerField("fotos lidas", default=0)
    model = models.CharField("modelo de IA", max_length=60, blank=True)
    created_by = models.ForeignKey("accounts.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    applied_by = models.ForeignKey("accounts.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    applied_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "descrição lida do rótulo"
        verbose_name_plural = "descrições lidas do rótulo"
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return f"{self.product} ({self.get_status_display()})"


class FiscalStatus(models.TextChoices):
    MISSING = "", "Sem NCM"
    SUPPLIER = "supplier", "Informado pelo fornecedor"
    VALIDATED = "validated", "Validado pelo fiscal"
    DIVERGENT = "divergent", "Divergente entre notas"


class Purpose(models.TextChoices):
    STORE = "store", "Venda avulsa na PetVila Store"
    BOX = "box", "Exclusivo do box (aparece no catálogo, não vende avulso)"
    STORE_BOX = "store_box", "Venda avulsa e boxes"
    MEMBERS = "members", "Exclusivo para membros do Club (loja e boxes)"
    OPERATIONAL = "operational", "Insumo operacional"
    PROMO = "promo", "Brinde ou material promocional"
    INTERNAL = "internal", "Uso interno"


# Exclusividades (Felipe, 17/12/2026): "box" volta a existir como "Exclusivo do box" (mostra no catálogo com selo e
# não vende avulso) e "members" é exclusivo para membros (todo mundo vê; só membro do Club compra).
BOX_PURPOSES = ("box", "store_box", "members")
STORE_PURPOSES = ("store", "store_box", "members")
CATALOG_PURPOSES = ("store", "store_box", "members", "box")


ON_DEMAND_MAX_PER_ORDER = 10


class SupplyMode(models.TextChoices):
    """Modelo de abastecimento (18/12/2026). Extensível: outros produtos podem passar a ser sob demanda."""

    STOCK = "stock", "Estoque próprio"
    ON_DEMAND = "on_demand", "Sob demanda (compra no fornecedor depois da venda)"


class CommercialStatus(models.TextChoices):
    """Disponibilidade comercial de um SKU sob demanda. Não tem relação com o saldo físico."""

    AVAILABLE = "available", "Disponível sob demanda"
    UNAVAILABLE = "unavailable", "Temporariamente indisponível"
    AWAITING = "awaiting", "Aguardando confirmação do fornecedor"
    INACTIVE = "inactive", "Inativo"


class SKU(TimeStampedModel):
    """Unidade vendável/entregue. Inativos permanecem no histórico (LOJ-01)."""

    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="skus", verbose_name="produto")
    code = models.CharField("SKU", max_length=40, unique=True)
    variant_name = models.CharField("variante", max_length=80, blank=True, help_text="Ex.: 300 g, tamanho M")
    unit_description = models.CharField("unidade comercial", max_length=80, default="1 unidade")

    price_cents = models.PositiveIntegerField("preço (centavos)", null=True, blank=True)
    member_price_cents = models.PositiveIntegerField("preço de assinante (centavos)", null=True, blank=True)
    # Ligado: com o desconto fixo de membro ativo, o preço acima é calculado (apps/catalog/member_pricing.py).
    member_price_auto = models.BooleanField("preço de assinante pela regra", default=True)
    cost_cents = models.PositiveIntegerField("custo atual (centavos)", default=0)
    # Preço promocional (loja avulsa): vale só dentro do período. Não entra na ração recorrente.
    promo_price_cents = models.PositiveIntegerField("preço promocional (centavos)", null=True, blank=True)
    promo_starts_at = models.DateTimeField("promoção a partir de", null=True, blank=True)
    promo_ends_at = models.DateTimeField("promoção até", null=True, blank=True)
    min_price_cents = models.PositiveIntegerField("preço mínimo (centavos)", null=True, blank=True,
                                                  help_text="Piso de preço: nenhum preço publicado fica abaixo dele.")

    weight_g = models.PositiveIntegerField("peso com embalagem (g)", null=True, blank=True)
    net_weight_g = models.PositiveIntegerField("peso líquido (g)", null=True, blank=True)
    length_cm = models.DecimalField("comprimento (cm)", max_digits=6, decimal_places=1, null=True, blank=True)
    width_cm = models.DecimalField("largura (cm)", max_digits=6, decimal_places=1, null=True, blank=True)
    height_cm = models.DecimalField("altura (cm)", max_digits=6, decimal_places=1, null=True, blank=True)
    # Acomodação na embalagem de expedição (apps/logistics/packing.py). Valem para a loja avulsa.
    can_rotate = models.BooleanField("pode tombar na caixa", default=True,
                                     help_text="Desligado: viaja sempre em pé (só gira sobre a base).")
    can_stack = models.BooleanField("pode ter outro produto em cima", default=True)
    is_fragile = models.BooleanField("frágil", default=False,
                                     help_text="Nada vai em cima e o volume leva material de proteção.")
    needs_protection = models.BooleanField("precisa de proteção extra", default=False)
    ships_in_own_package = models.BooleanField("pode ir na embalagem original", default=False,
                                               help_text="Vai sem caixa da PetVila, ex.: saco de ração de 10 kg.")
    ships_alone = models.BooleanField("vai sempre num volume só dele", default=False)

    # PET-02: compatibilidade. Lista vazia de portes = informação desconhecida (exige revisão).
    contains = models.ManyToManyField(Tag, blank=True, related_name="skus", verbose_name="contém (ingredientes/materiais)")
    suitable_sizes = models.JSONField("portes adequados", default=list, blank=True)
    suitable_bite = models.JSONField("intensidades de mordida adequadas", default=list, blank=True,
                                     help_text='Vazio = qualquer. Valores: "leve", "moderada", "forte".')
    suitable_life_stages = models.JSONField("fases de vida adequadas", default=list, blank=True,
                                            help_text='Vazio = qualquer. Valores: "filhote", "adulto", "senior".')
    suitable_temperaments = models.JSONField("temperamentos indicados", default=list, blank=True,
                                             help_text='Vazio = qualquer. Valores: "calmo", "equilibrado", "agitado". '
                                                       "Conta como preferência, não bloqueia.")
    attributes_complete = models.BooleanField(
        "informação de compatibilidade completa", default=False,
        help_text="Marque só depois de conferir ingredientes, materiais e porte. Sem isso o SKU vai para revisão humana.",
    )
    requires_refrigeration = models.BooleanField("exige refrigeração", default=False)
    tracks_lots = models.BooleanField("controla lote e validade", default=False)

    gtin = models.CharField("EAN/GTIN", max_length=14, blank=True, db_index=True,
                            help_text="Código de barras da unidade vendida pela PetVila.")
    ncm = models.CharField("NCM", max_length=10, blank=True)
    cest = models.CharField("CEST", max_length=7, blank=True)
    ncm_status = models.CharField("situação do NCM/CEST", max_length=12, choices=FiscalStatus.choices,
                                  default=FiscalStatus.MISSING, blank=True)
    icms_origin = models.PositiveSmallIntegerField(
        "origem da mercadoria", null=True, blank=True,
        help_text="Vazio = origem padrão das regras da NF-e. 0 nacional, 1 importado direto, 2 importado comprado no Brasil…")
    fiscal_notes = models.CharField("observações fiscais", max_length=200, blank=True)

    is_active = models.BooleanField("ativo", default=True)
    sellable_in_store = models.BooleanField("vendável na loja avulsa", default=True)
    purpose = models.CharField("destinação", max_length=12, choices=Purpose.choices, default=Purpose.STORE_BOX,
                               help_text="Insumo, brinde e uso interno nunca aparecem na loja nem nos boxes. Exclusivo do box aparece no "
                               "catálogo sem venda; exclusivo para membros só o membro do Club compra.")
    last_cost_cents = models.PositiveIntegerField("último custo de aquisição (centavos)", null=True, blank=True)

    # Abastecimento (18/12/2026). Estoque próprio = regra de sempre (saldo, reserva, baixa). Sob demanda = vende pela
    # disponibilidade comercial do fornecedor e gera a necessidade de compra depois do pagamento (apps.purchasing).
    supply_mode = models.CharField("modelo de abastecimento", max_length=10, choices=SupplyMode.choices,
                                   default=SupplyMode.STOCK)
    commercial_status = models.CharField("disponibilidade comercial", max_length=12, choices=CommercialStatus.choices,
                                         default=CommercialStatus.AWAITING,
                                         help_text="Só vale para SKU sob demanda. Sem confirmação, não vende.")
    commercial_status_at = models.DateTimeField("última confirmação de disponibilidade", null=True, blank=True)
    commercial_status_by = models.ForeignKey("accounts.User", null=True, blank=True, on_delete=models.SET_NULL,
                                             related_name="+", verbose_name="disponibilidade atualizada por")
    supply_notes = models.CharField("observações do abastecimento", max_length=300, blank=True)
    image = models.ImageField("foto da embalagem (opcional)", upload_to="products/skus/", blank=True)

    class Meta:
        verbose_name = "SKU"
        verbose_name_plural = "SKUs"
        ordering = ["product__name", "code"]

    PRICE_BASIS = {"price_cents", "cost_cents", "min_price_cents", "member_price_cents", "member_price_auto"}

    def save(self, *args, **kwargs):
        """Com o desconto fixo de membro ligado, o preço de membro acompanha preço, custo e mínimo (member_pricing)."""
        from .member_pricing import for_sku, load_rule

        fields = kwargs.get("update_fields")
        if self.member_price_auto and (fields is None or self.PRICE_BASIS & set(fields)):
            rule = load_rule()
            if rule.enabled:
                self.member_price_cents = for_sku(self, rule)[0]
                if fields is not None:
                    kwargs["update_fields"] = {*fields, "member_price_cents"}
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.code} · {self.product.name}{' ' + self.variant_name if self.variant_name else ''}"

    @property
    def display_name(self) -> str:
        # Evita repetir a variante quando ela já está no nome do produto (ex.: "Ração ... 2 kg · 2 kg").
        if not self.variant_name or self.variant_name in self.product.name:
            return self.product.name
        return f"{self.product.name} · {self.variant_name}"

    def missing_sale_data(self) -> list[str]:
        """O que impede a venda. Peso, medidas e descrição não bloqueiam (Felipe, 13/12/2026): o frete usa o pacote
        padrão do Melhor Envio enquanto não houver medidas, e a página do produto fica sem texto."""
        missing = []
        if self.price_cents is None or self.price_cents <= 0:
            missing.append("preço")
        if self.requires_refrigeration:
            missing.append("cadeia de refrigeração não homologada")
        return missing

    def missing_box_data(self) -> list[str]:
        """O que falta para a curadoria poder usar o SKU num box (informação desconhecida não é compatível)."""
        missing = []
        if not self.suitable_sizes:
            missing.append("porte")
        if not self.attributes_complete:
            missing.append("conferência")
        return missing

    def missing_logistics(self) -> list[str]:
        """O que falta para o frete da loja ser calculado com os dados reais (não bloqueia a venda)."""
        missing = [] if self.weight_g else ["peso"]
        if not (self.length_cm and self.width_cm and self.height_cm):
            missing.append("dimensões")
        return missing

    def recommended_data(self) -> list[str]:
        """Dados que faltam mas não bloqueiam a venda."""
        missing = self.missing_logistics()
        if not self.product.description:
            missing.append("descrição")
        return missing

    def promo_active(self, now=None) -> bool:
        from django.utils import timezone

        if not self.promo_price_cents or not self.price_cents or self.promo_price_cents >= self.price_cents:
            return False
        now = now or timezone.now()
        if self.promo_starts_at and now < self.promo_starts_at:
            return False
        if self.promo_ends_at and now >= self.promo_ends_at:
            return False
        return True

    @property
    def exclusive(self) -> str | None:
        """"box" (só no box), "members" (só membro compra) ou None (venda normal)."""
        return self.purpose if self.purpose in (Purpose.BOX, Purpose.MEMBERS) else None

    def available_quantity(self) -> int:
        level = getattr(self, "stock", None)
        return level.available if level else 0

    @property
    def on_demand(self) -> bool:
        return self.supply_mode == SupplyMode.ON_DEMAND

    def supplier_offers(self) -> list:
        """Vínculos ativos com fornecedor, o principal primeiro (usa o prefetch de supplier_links quando houver)."""
        links = [lk for lk in self.supplier_links.all() if lk.is_active]
        return sorted(links, key=lambda lk: (not lk.is_primary, lk.pk))

    def supply_offer(self):
        """Fornecedor que atende a venda sob demanda: o principal se estiver disponível, senão o primeiro alternativo
        disponível com custo. None quando nenhum fornecedor pode atender (o SKU não vende)."""
        for lk in self.supplier_offers():
            if lk.available and lk.cost_cents is not None:
                return lk
        return None

    def on_demand_ready(self) -> bool:
        return self.commercial_status == CommercialStatus.AVAILABLE and self.supply_offer() is not None

    def supply_lead_days(self) -> int | None:
        """Dias (úteis, arredondados para cima) do abastecimento sob demanda. None para estoque próprio."""
        if not self.on_demand:
            return None
        offer = self.supply_offer()
        return offer.lead_time_days if offer is not None else None

    def is_sellable(self) -> bool:
        from .originals import sku_blocked

        base = (
            not sku_blocked(self)
            and self.is_active
            and self.product.is_active
            and self.sellable_in_store
            and self.purpose in STORE_PURPOSES
            and not self.missing_sale_data()
        )
        if not base:
            return False
        # Sob demanda: vende pela disponibilidade confirmada do fornecedor, nunca por saldo fictício.
        if self.on_demand:
            return self.on_demand_ready()
        return self.available_quantity() > 0

    def snapshot(self) -> dict:
        return {
            "sku_id": self.pk,
            "sku_code": self.code,
            "product_name": self.product.name,
            "variant_name": self.variant_name,
            "unit_description": self.unit_description,
            "category": self.product.category.slug,
        }


class FoodDetails(TimeStampedModel):
    """Ficha da ração (18/12/2026): dados do pet e do fabricante, para filtros da loja e o perfil dos cães.

    Fica ao lado do Product (um para um): o produto principal, as fotos, a categoria e os SKUs (pesos) continuam no
    catálogo de sempre. Nada aqui é inventado na importação: campo sem informação fica vazio.
    """

    class Species(models.TextChoices):
        DOG = "dog", "Cães"

    product = models.OneToOneField(Product, on_delete=models.CASCADE, related_name="food", verbose_name="produto")
    line = models.CharField("linha", max_length=80, blank=True)
    flavor = models.CharField("sabor", max_length=80, blank=True)
    species = models.CharField("espécie", max_length=10, choices=Species.choices, default=Species.DOG)
    life_stages = models.JSONField("fases da vida", default=list, blank=True,
                                   help_text='Valores: "filhote", "adulto", "senior".')
    sizes = models.JSONField("portes", default=list, blank=True,
                             help_text='Valores: "mini", "pequeno", "medio", "grande", "gigante", "todos".')
    breed = models.CharField("raça específica", max_length=80, blank=True)
    features = models.JSONField("características especiais", default=list, blank=True,
                                help_text="Ex.: castrados, ambientes internos, pele sensível, sem transgênicos.")
    composition = models.TextField("composição", blank=True)
    nutrition = models.TextField("informações nutricionais (níveis de garantia)", blank=True)
    feeding_guide = models.TextField("orientações de consumo do fabricante", blank=True)
    source_code = models.CharField("código-base do catálogo", max_length=20, blank=True, db_index=True,
                                   help_text="Ex.: RAC-RC-01. Cada peso vira o SKU código-base + gramas.")

    class Meta:
        verbose_name = "ficha da ração"
        verbose_name_plural = "fichas das rações"

    def __str__(self):
        return f"Ficha de {self.product}"


FOOD_SIZE_LABELS = {"mini": "Mini", "pequeno": "Pequeno", "medio": "Médio", "grande": "Grande", "gigante": "Gigante",
                    "todos": "Todos os portes"}
FOOD_STAGE_LABELS = {"filhote": "Filhote", "adulto": "Adulto", "senior": "Sênior"}


def category_options(*, with_boxes_only: bool = False) -> list[dict]:
    """Categorias ativas em ordem de árvore (departamento e logo depois as subcategorias), para os selects do painel."""
    cats = list(Category.objects.filter(is_archived=False).select_related("parent")
                .prefetch_related("box_plans", "parent__box_plans", "children"))
    roots = sorted([c for c in cats if not c.parent_id], key=lambda c: (c.sort, c.name))
    out = []
    for root in roots:
        kids = sorted([c for c in cats if c.parent_id == root.pk], key=lambda c: (c.sort, c.name))
        for c in [root, *kids]:
            boxes = [p.name for p in c.box_plans_effective()]
            if with_boxes_only and not boxes:
                continue
            out.append({"id": c.pk, "name": c.path, "parent": c.parent_id, "has_children": bool(kids) and c is root,
                        "in_store": c.visible_in_store, "boxes": boxes})
    return out
