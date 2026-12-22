from rest_framework import serializers

from apps.core.services import get_setting
from apps.orders.pricing import (
    promo_applied,
    promo_off_pct,
    recurring_discount_rate,
    recurring_eligible,
    recurring_unit_price,
    unit_price,
)

from .models import CATALOG_PURPOSES, ON_DEMAND_MAX_PER_ORDER, SKU, STORE_PURPOSES, Category, Product, Tag


class TagSerializer(serializers.ModelSerializer):
    class Meta:
        model = Tag
        fields = ["id", "code", "name", "kind"]


class CategorySerializer(serializers.ModelSerializer):
    class Meta:
        model = Category
        fields = ["id", "slug", "name", "description", "is_kit_category"]


def category_ref(cat: Category | None) -> dict | None:
    """Categoria do produto como a loja mostra (subcategoria com o departamento)."""
    if cat is None:
        return None
    parent = {"slug": cat.parent.slug, "name": cat.parent.name} if cat.parent_id else None
    return {"slug": cat.slug, "name": cat.name, "parent": parent}


class StoreDepartmentSerializer(serializers.ModelSerializer):
    shortcut_icon = serializers.ImageField(read_only=True, use_url=True)
    children = serializers.SerializerMethodField()

    class Meta:
        model = Category
        fields = ["slug", "name", "children", "shortcut_icon"]

    def get_children(self, obj):
        return [{"slug": c.slug, "name": c.name} for c in obj.children.all() if c.show_in_store and not c.is_archived]


def product_exclusive(skus) -> str | None:
    """Exclusividade do produto na loja: None (vende para todos), "members" (só membro compra) ou "box" (só no box).

    Basta um SKU vendido para todos para o produto ser normal; as variantes exclusivas ficam marcadas no SKU.
    """
    purposes = {s.purpose for s in skus if s.is_active}
    if purposes & {"store", "store_box"}:
        return None
    if "members" in purposes:
        return "members"
    if "box" in purposes:
        return "box"
    return None



def food_summary(product, full: bool = False) -> dict | None:
    """Ficha da ração para os filtros da loja (e o texto completo na página do produto)."""
    try:
        food = product.food
    except Exception:  # noqa: BLE001 — produto sem ficha (não é ração)
        return None
    skus = [s for s in product.skus.all() if s.is_active and s.purpose in STORE_PURPOSES]
    out = {"brand": product.brand, "line": food.line, "flavor": food.flavor, "life_stages": food.life_stages or [],
           "sizes": food.sizes or [], "breed": food.breed, "features": food.features or [],
           "weights_g": sorted({s.net_weight_g for s in skus if s.net_weight_g})}
    if full:
        out.update({"composition": food.composition, "nutrition": food.nutrition, "feeding_guide": food.feeding_guide})
    return out


class SKUSerializer(serializers.ModelSerializer):
    price_cents = serializers.SerializerMethodField()
    list_price_cents = serializers.SerializerMethodField()
    member_price_cents = serializers.SerializerMethodField()
    exclusive = serializers.SerializerMethodField()
    locked = serializers.SerializerMethodField()
    available = serializers.SerializerMethodField()
    sellable = serializers.SerializerMethodField()
    contains = TagSerializer(many=True, read_only=True)
    recurring_price_cents = serializers.SerializerMethodField()
    recurring_member_price_cents = serializers.SerializerMethodField()
    promo_active = serializers.SerializerMethodField()
    promo_applied = serializers.SerializerMethodField()
    promo_ends_at = serializers.SerializerMethodField()
    max_quantity = serializers.SerializerMethodField()
    image = serializers.SerializerMethodField()

    class Meta:
        model = SKU
        fields = [
            "id", "code", "variant_name", "unit_description", "price_cents", "list_price_cents", "member_price_cents",
            "net_weight_g", "weight_g", "available", "sellable", "contains", "suitable_sizes",
            "recurring_price_cents", "recurring_member_price_cents", "promo_active", "promo_applied", "promo_ends_at",
            "exclusive", "locked", "max_quantity", "image",
        ]

    def get_max_quantity(self, obj) -> int:
        """Quanto dá para pôr no carrinho de uma vez. Estoque próprio: o saldo. Sob demanda: limite por pedido
        (não é saldo; a loja não mostra nada de "encomenda", decisão do Felipe em 18/12/2026)."""
        if obj.on_demand:
            return ON_DEMAND_MAX_PER_ORDER if obj.is_sellable() else 0
        return max(0, obj.available_quantity())

    def get_image(self, obj) -> str | None:
        return obj.image.url if obj.image else None

    def get_exclusive(self, obj) -> str | None:
        return obj.exclusive

    def get_locked(self, obj) -> bool:
        """Quem está vendo não pode comprar por exclusividade (só no box, ou só membro e a pessoa não é)."""
        return obj.exclusive == "box" or (obj.exclusive == "members" and not self.context.get("is_member", False))

    def get_list_price_cents(self, obj) -> int | None:
        # Exclusivo do box não tem preço na loja: o valor dele está no box.
        return None if obj.exclusive == "box" else obj.price_cents

    def get_member_price_cents(self, obj) -> int | None:
        """None também com o preço de membro desligado em Configurações: a loja não anuncia o que não vai cobrar."""
        if obj.exclusive == "box" or obj.member_price_cents is None or not get_setting("subscriber_price_enabled"):
            return None
        return obj.member_price_cents

    def get_promo_active(self, obj) -> bool:
        return obj.promo_active()

    def get_promo_applied(self, obj) -> bool:
        """Promoção vigente e é ela que vale para quem está vendo (loja mostra "de/por" riscado)."""
        return promo_applied(obj, self.context.get("is_member", False))

    def get_promo_ends_at(self, obj):
        return obj.promo_ends_at if obj.promo_active() else None

    def get_recurring_price_cents(self, obj) -> int | None:
        """Preço por unidade se a ração virar pedido recorrente mensal (desconto de recorrência do /admin)."""
        if not recurring_eligible(obj) or obj.exclusive == "box":
            return None
        return recurring_unit_price(obj, self.context.get("is_member", False))

    def get_recurring_member_price_cents(self, obj) -> int | None:
        """O mesmo, com preço de membro: usado quando a ração entra junto com a assinatura do Club."""
        return recurring_unit_price(obj, True) if recurring_eligible(obj) and obj.exclusive != "box" else None

    def get_price_cents(self, obj) -> int | None:
        """Preço exibido ao usuário atual; o servidor recalcula tudo de novo no checkout."""
        if obj.price_cents is None or obj.exclusive == "box":
            return None
        return unit_price(obj, self.context.get("is_member", False))

    def get_available(self, obj) -> int:
        return max(0, obj.available_quantity())

    def get_sellable(self, obj) -> bool:
        return obj.is_sellable()


class ProductListSerializer(serializers.ModelSerializer):
    category = CategorySerializer(read_only=True)
    # Mesmo formato de antes (departamento › subcategoria), agora vindo da categoria única.
    store_category = serializers.SerializerMethodField()
    # Outras categorias em que o produto também aparece na loja (ex.: mordedor que também é brinquedo).
    also_in = serializers.SerializerMethodField()
    picture = serializers.CharField(read_only=True)
    from_price_cents = serializers.SerializerMethodField()
    from_list_price_cents = serializers.SerializerMethodField()
    from_member_price_cents = serializers.SerializerMethodField()
    on_promo = serializers.SerializerMethodField()
    promo = serializers.SerializerMethodField()
    sellable = serializers.SerializerMethodField()
    exclusive = serializers.SerializerMethodField()
    locked = serializers.SerializerMethodField()
    boxes = serializers.SerializerMethodField()
    recurring_frequencies = serializers.SerializerMethodField()
    food = serializers.SerializerMethodField()

    class Meta:
        model = Product
        fields = ["id", "slug", "name", "short_description", "category", "store_category", "also_in", "picture",
                  "is_recurring_food",
                  "recurring_frequencies", "is_originals",
                  "from_price_cents", "from_list_price_cents", "from_member_price_cents", "on_promo", "promo", "sellable",
                  "exclusive", "locked", "boxes", "food"]

    def get_food(self, obj) -> dict | None:
        return food_summary(obj, full=self.context.get("food_full", False))

    def get_recurring_frequencies(self, obj) -> list[int]:
        """Dias entre entregas que a ração oferece (14, 30, 60); vazio quando não pode virar recorrência."""
        return obj.offered_frequencies if obj.is_recurring_food else []

    def get_store_category(self, obj):
        return category_ref(obj.category)

    def get_also_in(self, obj) -> list[dict]:
        return [category_ref(c) for c in obj.store_categories()[1:] if c.visible_in_store]

    def get_exclusive(self, obj) -> str | None:
        return product_exclusive(obj.skus.all())

    def get_locked(self, obj) -> bool:
        """A pessoa vê o produto, mas não compra: só no box, ou exclusivo para membros e ela ainda não é membro."""
        exclusive = self.get_exclusive(obj)
        return exclusive == "box" or (exclusive == "members" and not self.context.get("is_member", False))

    def get_boxes(self, obj) -> list[dict]:
        """Boxes do Club em que o produto pode vir (pela categoria). Só para os exclusivos: alimenta o "Vem no box"."""
        if not self.get_exclusive(obj):
            return []
        plans = [p for p in obj.category.box_plans_effective() if p.is_active]
        return [{"code": p.code, "name": p.name} for p in sorted(plans, key=lambda p: (p.sort, p.name))]

    def _skus(self, obj):
        # Preço exibido só de SKU vendido na loja (exclusivo do box não tem preço na vitrine).
        return [s for s in obj.skus.all() if s.is_active and s.price_cents and s.purpose in STORE_PURPOSES]

    def get_from_price_cents(self, obj):
        prices = [unit_price(s, self.context.get("is_member", False)) for s in self._skus(obj)]
        return min(prices) if prices else None

    def get_from_list_price_cents(self, obj):
        prices = [s.price_cents for s in self._skus(obj)]
        return min(prices) if prices else None

    def get_from_member_price_cents(self, obj):
        """Menor preço de membro (SKU a SKU), para mostrar o benefício do Club a quem ainda não é membro."""
        if not get_setting("subscriber_price_enabled"):
            return None
        prices = [unit_price(s, True) for s in self._skus(obj)
                  if s.member_price_cents and s.member_price_cents < unit_price(s, False)]
        return min(prices) if prices else None

    def get_on_promo(self, obj) -> bool:
        return any(s.promo_active() for s in self._skus(obj))

    def get_promo(self, obj):
        """Promoção que vale para quem está vendo, no estilo campanha: "de R$ X por R$ Y, -N%".

        Usa o SKU com o maior desconto, para o preço riscado e o promocional serem do mesmo item.
        None quando não há promoção vigente ou quando o preço de membro já é menor que ela.
        """
        member = self.context.get("is_member", False)
        best = None
        for s in self._skus(obj):
            if not promo_applied(s, member):
                continue
            off = promo_off_pct(s.price_cents, s.promo_price_cents)
            if best is None or off > best["off_pct"]:
                best = {"list_price_cents": s.price_cents, "price_cents": s.promo_price_cents, "off_pct": off,
                        "ends_at": s.promo_ends_at.isoformat() if s.promo_ends_at else None}
        return best

    def get_sellable(self, obj) -> bool:
        return any(s.is_sellable() for s in obj.skus.all())


class ProductDetailSerializer(ProductListSerializer):
    skus = serializers.SerializerMethodField()
    images = serializers.ListField(source="gallery", child=serializers.CharField(), read_only=True)
    recurring_discount_rate = serializers.SerializerMethodField()

    class Meta(ProductListSerializer.Meta):
        fields = ProductListSerializer.Meta.fields + ["description", "conservation", "skus", "images",
                                                      "recurring_discount_rate"]

    def get_recurring_discount_rate(self, obj) -> float | None:
        return recurring_discount_rate() if obj.is_recurring_food else None

    def get_skus(self, obj):
        skus = [s for s in obj.skus.all() if s.is_active and s.purpose in CATALOG_PURPOSES]
        return SKUSerializer(skus, many=True, context=self.context).data
