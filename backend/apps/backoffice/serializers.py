from django.db.models import Sum
from django.utils.text import slugify
from rest_framework import serializers

from apps.catalog.models import SKU, Product
from apps.inventory.models import StockLevel

from .coupons import describe, uses_of
from .models import Campaign, CostItem, Coupon, ProjectionScenario


class CostItemSerializer(serializers.ModelSerializer):
    category_label = serializers.CharField(source="get_category_display", read_only=True)
    kind_label = serializers.CharField(source="get_kind_display", read_only=True)
    plan_name = serializers.CharField(source="plan.name", read_only=True, default=None)

    class Meta:
        model = CostItem
        fields = ["id", "name", "category", "category_label", "kind", "kind_label", "amount_cents", "rate_bp", "plan",
                  "plan_name", "starts_on", "ends_on", "notes", "is_active", "updated_at"]

    def validate(self, attrs):
        fields = ["name", "category", "kind", "amount_cents", "rate_bp", "starts_on", "ends_on", "is_active"]
        data = {f: getattr(self.instance, f) for f in fields} if self.instance else {}
        data.update({k: v for k, v in attrs.items() if k in fields})
        CostItem(**data).clean()
        return attrs


def _order_stats(orders):
    from apps.orders.models import Order

    paid = orders.filter(paid_at__isnull=False).exclude(status__in=[Order.Status.CANCELED, Order.Status.REFUNDED])
    agg = paid.aggregate(rev=Sum("total_cents"), disc=Sum("coupon_discount_cents"))
    return {"orders": paid.count(), "revenue_cents": agg["rev"] or 0, "discount_cents": agg["disc"] or 0,
            "pending": orders.filter(status=Order.Status.PENDING_PAYMENT).count()}


class CouponSerializer(serializers.ModelSerializer):
    kind_label = serializers.CharField(source="get_kind_display", read_only=True)
    campaign_name = serializers.CharField(source="campaign.name", read_only=True, default=None)
    summary = serializers.SerializerMethodField()
    stats = serializers.SerializerMethodField()

    class Meta:
        model = Coupon
        fields = ["id", "code", "campaign", "campaign_name", "description", "kind", "kind_label", "percent_bp", "amount_cents",
                  "min_order_cents", "max_discount_cents", "valid_from", "valid_until", "max_uses", "max_uses_per_customer",
                  "first_order_only", "combine_with_member_price", "is_active", "summary", "stats", "created_at"]

    def get_summary(self, obj):
        return describe(obj)

    def get_stats(self, obj):
        return {**_order_stats(obj.orders.all()), "uses": uses_of(obj)}

    def validate_code(self, value):
        value = (value or "").strip().upper()
        if not value or not value.replace("-", "").replace("_", "").isalnum():
            raise serializers.ValidationError("Use letras, números, - ou _.")
        return value

    def validate(self, attrs):
        data = {**({f.name: getattr(self.instance, f.name) for f in Coupon._meta.concrete_fields if f.name != "campaign"}
                   if self.instance else {}), **{k: v for k, v in attrs.items() if k != "campaign"}}
        Coupon(**{k: v for k, v in data.items() if k not in ("id", "created_at", "updated_at")}).clean()
        return attrs


class CampaignSerializer(serializers.ModelSerializer):
    channel_label = serializers.CharField(source="get_channel_display", read_only=True)
    status_label = serializers.CharField(source="get_status_display", read_only=True)
    coupons = serializers.SerializerMethodField()
    stats = serializers.SerializerMethodField()

    class Meta:
        model = Campaign
        fields = ["id", "name", "channel", "channel_label", "status", "status_label", "objective", "starts_on", "ends_on",
                  "budget_cents", "spent_cents", "target_subscriptions", "utm_campaign", "notes", "coupons", "stats",
                  "created_at"]

    def get_coupons(self, obj):
        return [{"id": c.pk, "code": c.code, "is_active": c.is_active, "summary": describe(c)} for c in obj.coupons.all()]

    def get_stats(self, obj):
        from apps.orders.models import Order

        stats = _order_stats(Order.objects.filter(coupon__campaign=obj))
        spent = obj.spent_cents
        stats["roas"] = round(stats["revenue_cents"] / spent, 2) if spent else None
        stats["cost_per_order_cents"] = spent // stats["orders"] if stats["orders"] else None
        stats["budget_used"] = round(spent / obj.budget_cents, 4) if obj.budget_cents else None
        return stats

    def validate(self, attrs):
        starts = attrs.get("starts_on", getattr(self.instance, "starts_on", None))
        ends = attrs.get("ends_on", getattr(self.instance, "ends_on", None))
        if starts and ends and ends < starts:
            raise serializers.ValidationError("O fim da campanha não pode ser antes do início.")
        if not attrs.get("utm_campaign") and attrs.get("name") and not getattr(self.instance, "utm_campaign", ""):
            attrs["utm_campaign"] = slugify(attrs["name"])[:80]
        return attrs


class ScenarioSerializer(serializers.ModelSerializer):
    created_by_name = serializers.SerializerMethodField()

    class Meta:
        model = ProjectionScenario
        fields = ["id", "name", "inputs", "notes", "created_by_name", "updated_at"]

    def get_created_by_name(self, obj):
        return (obj.created_by.full_name or obj.created_by.email) if obj.created_by else None


# ---------------------------------------------------------------- catálogo


class AdminSKUSerializer(serializers.ModelSerializer):
    available = serializers.SerializerMethodField()
    physical = serializers.SerializerMethodField()
    reserved = serializers.SerializerMethodField()
    margin = serializers.SerializerMethodField()
    member_margin = serializers.SerializerMethodField()
    missing_sale_data = serializers.SerializerMethodField()
    sellable = serializers.SerializerMethodField()

    class Meta:
        model = SKU
        fields = ["id", "product", "code", "variant_name", "unit_description", "price_cents", "member_price_cents",
                  "cost_cents", "weight_g", "net_weight_g", "length_cm", "width_cm", "height_cm", "suitable_sizes",
                  "attributes_complete", "requires_refrigeration", "tracks_lots", "ncm", "icms_origin", "is_active",
                  "sellable_in_store", "available", "physical", "reserved", "margin", "member_margin", "missing_sale_data", "sellable"]
        extra_kwargs = {"product": {"required": False}}

    def _level(self, obj):
        try:
            return obj.stock
        except StockLevel.DoesNotExist:
            return None

    def get_available(self, obj):
        lv = self._level(obj)
        return lv.available if lv else 0

    def get_physical(self, obj):
        lv = self._level(obj)
        return lv.physical if lv else 0

    def get_reserved(self, obj):
        lv = self._level(obj)
        return lv.reserved if lv else 0

    @staticmethod
    def _margin(price, cost):
        if not price:
            return None
        return round((price - (cost or 0)) / price, 4)

    def get_margin(self, obj):
        return self._margin(obj.price_cents, obj.cost_cents)

    def get_member_margin(self, obj):
        return self._margin(obj.member_price_cents, obj.cost_cents)

    def get_missing_sale_data(self, obj):
        return obj.missing_sale_data()

    def get_sellable(self, obj):
        return obj.is_sellable()

    def validate(self, attrs):
        price = attrs.get("price_cents", getattr(self.instance, "price_cents", None))
        member = attrs.get("member_price_cents", getattr(self.instance, "member_price_cents", None))
        if price and member and member > price:
            raise serializers.ValidationError("O preço de membro não pode ser maior que o preço normal.")
        return attrs


class AdminProductSerializer(serializers.ModelSerializer):
    skus = AdminSKUSerializer(many=True, read_only=True)
    category_name = serializers.CharField(source="category.name", read_only=True)
    store_category_name = serializers.SerializerMethodField()
    picture = serializers.CharField(read_only=True)
    images = serializers.SerializerMethodField()
    slug = serializers.SlugField(required=False)

    class Meta:
        model = Product
        fields = ["id", "name", "slug", "category", "category_name", "store_category", "store_category_name",
                  "short_description", "description", "conservation", "image_url", "picture", "images", "is_active",
                  "is_recurring_food", "skus", "updated_at"]

    def get_store_category_name(self, obj):
        return str(obj.store_category) if obj.store_category else None

    def get_images(self, obj):
        imgs = [{"id": i.pk, "url": i.image.url} for i in obj.images.all() if i.image]
        if not imgs and obj.image:  # foto antiga ainda não migrada para a galeria
            imgs = [{"id": None, "url": obj.image.url}]
        return imgs

    def validate(self, attrs):
        if not attrs.get("slug") and not self.instance:
            base = slugify(attrs.get("name", ""))[:45] or "produto"
            slug, i = base, 2
            while Product.objects.filter(slug=slug).exists():
                slug, i = f"{base}-{i}", i + 1
            attrs["slug"] = slug
        return attrs
