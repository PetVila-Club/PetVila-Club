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

from .models import SKU, Category, Product, Tag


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


class SKUSerializer(serializers.ModelSerializer):
    price_cents = serializers.SerializerMethodField()
    list_price_cents = serializers.IntegerField(source="price_cents", read_only=True)
    member_price_cents = serializers.IntegerField(read_only=True)
    available = serializers.SerializerMethodField()
    sellable = serializers.SerializerMethodField()
    contains = TagSerializer(many=True, read_only=True)
    recurring_price_cents = serializers.SerializerMethodField()
    recurring_member_price_cents = serializers.SerializerMethodField()
    promo_active = serializers.SerializerMethodField()
    promo_applied = serializers.SerializerMethodField()
    promo_ends_at = serializers.SerializerMethodField()

    class Meta:
        model = SKU
        fields = [
            "id", "code", "variant_name", "unit_description", "price_cents", "list_price_cents", "member_price_cents",
            "net_weight_g", "weight_g", "available", "sellable", "contains", "suitable_sizes",
            "recurring_price_cents", "recurring_member_price_cents", "promo_active", "promo_applied", "promo_ends_at",
        ]

    def get_promo_active(self, obj) -> bool:
        return obj.promo_active()

    def get_promo_applied(self, obj) -> bool:
        """Promoção vigente e é ela que vale para quem está vendo (loja mostra "de/por" riscado)."""
        return promo_applied(obj, self.context.get("is_member", False))

    def get_promo_ends_at(self, obj):
        return obj.promo_ends_at if obj.promo_active() else None

    def get_recurring_price_cents(self, obj) -> int | None:
        """Preço por unidade se a ração virar pedido recorrente mensal (desconto de recorrência do /admin)."""
        if not recurring_eligible(obj):
            return None
        return recurring_unit_price(obj, self.context.get("is_member", False))

    def get_recurring_member_price_cents(self, obj) -> int | None:
        """O mesmo, com preço de membro: usado quando a ração entra junto com a assinatura do Club."""
        return recurring_unit_price(obj, True) if recurring_eligible(obj) else None

    def get_price_cents(self, obj) -> int | None:
        """Preço exibido ao usuário atual; o servidor recalcula tudo de novo no checkout."""
        if obj.price_cents is None:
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
    picture = serializers.CharField(read_only=True)
    from_price_cents = serializers.SerializerMethodField()
    from_list_price_cents = serializers.SerializerMethodField()
    from_member_price_cents = serializers.SerializerMethodField()
    on_promo = serializers.SerializerMethodField()
    promo = serializers.SerializerMethodField()
    sellable = serializers.SerializerMethodField()

    class Meta:
        model = Product
        fields = ["id", "slug", "name", "short_description", "category", "store_category", "picture", "is_recurring_food", "is_originals",
                  "from_price_cents", "from_list_price_cents", "from_member_price_cents", "on_promo", "promo", "sellable"]

    def get_store_category(self, obj):
        return category_ref(obj.category)

    def _skus(self, obj):
        return [s for s in obj.skus.all() if s.is_active and s.price_cents]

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
        skus = [s for s in obj.skus.all() if s.is_active]
        return SKUSerializer(skus, many=True, context=self.context).data
