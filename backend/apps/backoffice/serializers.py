from django.db.models import Sum
from django.utils.text import slugify
from rest_framework import serializers

from apps.catalog import member_pricing
from apps.catalog.models import SKU, BiteIntensity, DogSize, LifeStage, Product, Tag
from apps.inventory.models import StockLevel

from .coupons import club_uses_qs, describe, uses_of
from .models import CostItemChange, Campaign, CostItem, Coupon, ProjectionScenario


class CostItemSerializer(serializers.ModelSerializer):
    category_label = serializers.CharField(source="get_category_display", read_only=True)
    kind_label = serializers.CharField(source="get_kind_display", read_only=True)
    operation_label = serializers.CharField(source="get_operation_display", read_only=True)
    value_format_label = serializers.CharField(source="get_value_format_display", read_only=True)
    payment_method_label = serializers.CharField(source="get_payment_method_display", read_only=True)
    plan_name = serializers.CharField(source="plan.name", read_only=True, default=None)
    nature = serializers.CharField(read_only=True)
    allocation_method_label = serializers.CharField(source="get_allocation_method_display", read_only=True)
    previous_name = serializers.CharField(source="previous.name", read_only=True, default=None)
    change_reason = serializers.CharField(write_only=True, required=False, allow_blank=True, max_length=500)

    class Meta:
        model = CostItem
        fields = ["id", "name", "description", "category", "category_label", "kind", "kind_label", "nature",
                  "operation", "operation_label", "value_format", "value_format_label", "amount_cents", "rate_bp",
                  "payment_method", "payment_method_label", "included_quantity", "is_optional", "plan", "plan_name",
                  "starts_on", "ends_on", "notes", "is_active", "previous", "previous_name", "updated_at",
                  "allocation_method", "allocation_method_label", "allocation_subscriptions_bp", "change_reason"]
        read_only_fields = ["previous"]

    def validate(self, attrs):
        from django.core.exceptions import ValidationError as DjangoValidationError

        fields = ["name", "category", "kind", "operation", "value_format", "amount_cents", "rate_bp", "payment_method",
                  "included_quantity", "plan", "starts_on", "ends_on", "is_active", "allocation_method",
                  "allocation_subscriptions_bp"]
        data = {f: getattr(self.instance, f) for f in fields} if self.instance else {}
        data.update({k: v for k, v in attrs.items() if k in fields})
        probe = CostItem(**data)
        try:
            probe.clean()
        except DjangoValidationError as exc:
            raise serializers.ValidationError({"detail": " ".join(exc.messages)}) from exc
        if probe.value_format != attrs.get("value_format", probe.value_format):
            attrs["value_format"] = probe.value_format
        return attrs

    def create(self, validated_data):
        validated_data.pop("change_reason", None)
        return super().create(validated_data)

    def update(self, instance, validated_data):
        validated_data.pop("change_reason", None)
        return super().update(instance, validated_data)


class CostItemChangeSerializer(serializers.ModelSerializer):
    action_label = serializers.CharField(source="get_action_display", read_only=True)
    actor_name = serializers.SerializerMethodField()
    changed_fields = serializers.ListField(read_only=True)

    class Meta:
        model = CostItemChange
        fields = ["id", "cost_item", "cost_name", "action", "action_label", "before", "after", "changed_fields",
                  "reason", "effective_from", "actor_name", "created_at"]

    def get_actor_name(self, obj):
        return (obj.actor.full_name or obj.actor.email) if obj.actor else None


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
                  "first_order_only", "combine_with_member_price", "valid_in_store", "valid_in_club", "club_months",
                  "is_active", "summary", "stats", "created_at"]

    def get_summary(self, obj):
        return describe(obj)

    def get_stats(self, obj):
        return {**_order_stats(obj.orders.all()), "uses": uses_of(obj),
                "subscriptions": club_uses_qs(obj).count()}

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
    qr_url = serializers.SerializerMethodField()
    link_url = serializers.SerializerMethodField()
    funnel = serializers.SerializerMethodField()
    offer_preview = serializers.SerializerMethodField()

    class Meta:
        model = Campaign
        fields = ["id", "name", "channel", "channel_label", "status", "status_label", "objective", "starts_on", "ends_on",
                  "budget_cents", "spent_cents", "target_subscriptions", "utm_campaign", "notes", "coupons", "stats",
                  "created_at", "qr_code", "destination", "lead_capture", "lead_title", "lead_text", "lead_coupon",
                  "lead_gift", "subscription_discount_bp", "subscription_discount_months", "qr_url", "link_url",
                  "funnel", "offer_preview"]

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

    def get_qr_url(self, obj):
        from apps.notifications.services import site_url

        return site_url(f"/q/{obj.qr_code}") if obj.qr_code else None

    def get_link_url(self, obj):
        from apps.marketing.services import destination_url
        from apps.notifications.services import site_url

        return site_url(destination_url(obj, "link"))

    def get_funnel(self, obj):
        from apps.marketing.services import funnel

        f = funnel(obj)
        f.pop("daily", None)
        return f

    def get_offer_preview(self, obj):
        from apps.marketing.services import lead_offer

        return lead_offer(obj)

    def validate_qr_code(self, value):
        value = slugify(value or "")[:40]
        return value or None

    def validate_destination(self, value):
        from apps.marketing.services import safe_destination

        return safe_destination(value)

    def validate_lead_coupon(self, value):
        if value is not None and not value.is_active:
            raise serializers.ValidationError("Escolha um cupom ativo.")
        return value

    def save(self, **kwargs):
        from apps.marketing.services import ensure_qr_code

        obj = super().save(**kwargs)
        ensure_qr_code(obj)
        return obj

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
        fields = ["id", "name", "inputs", "notes", "use_in_overview", "created_by_name", "updated_at"]

    def get_created_by_name(self, obj):
        return (obj.created_by.full_name or obj.created_by.email) if obj.created_by else None


# ---------------------------------------------------------------- catálogo


class AdminSKUSerializer(serializers.ModelSerializer):
    # Indicação para o box: a curadoria só usa SKU com porte marcado e ingredientes/materiais conferidos.
    suitable_sizes = serializers.ListField(child=serializers.ChoiceField(choices=DogSize.choices), required=False)
    suitable_bite = serializers.ListField(child=serializers.ChoiceField(choices=BiteIntensity.choices), required=False)
    suitable_life_stages = serializers.ListField(child=serializers.ChoiceField(choices=LifeStage.choices), required=False)
    contains = serializers.SlugRelatedField(slug_field="code", queryset=Tag.objects.exclude(kind="health"), many=True,
                                            required=False)
    missing_box_data = serializers.SerializerMethodField()
    available = serializers.SerializerMethodField()
    physical = serializers.SerializerMethodField()
    reserved = serializers.SerializerMethodField()
    margin = serializers.SerializerMethodField()
    member_margin = serializers.SerializerMethodField()
    missing_sale_data = serializers.SerializerMethodField()
    recommended_data = serializers.SerializerMethodField()
    sellable = serializers.SerializerMethodField()
    promo_active = serializers.SerializerMethodField()
    member_discount_bp = serializers.SerializerMethodField()

    class Meta:
        model = SKU
        fields = ["id", "product", "code", "variant_name", "unit_description", "price_cents", "member_price_cents",
                  "member_price_auto", "member_discount_bp",
                  "cost_cents", "promo_price_cents", "promo_starts_at", "promo_ends_at", "min_price_cents", "promo_active",
                  "weight_g", "net_weight_g", "length_cm", "width_cm", "height_cm",
                  "can_rotate", "can_stack", "is_fragile", "needs_protection", "ships_in_own_package", "ships_alone",
                  "suitable_sizes",
                  "suitable_bite", "suitable_life_stages", "contains", "missing_box_data",
                  "attributes_complete", "requires_refrigeration", "tracks_lots", "ncm", "icms_origin", "is_active",
                  "gtin", "cest", "ncm_status", "purpose", "last_cost_cents",
                  "sellable_in_store", "available", "physical", "reserved", "margin", "member_margin", "missing_sale_data", "recommended_data", "sellable"]
        extra_kwargs = {"product": {"required": False}, "last_cost_cents": {"read_only": True}}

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

    def get_missing_box_data(self, obj):
        return obj.missing_box_data()

    def get_recommended_data(self, obj):
        return obj.recommended_data()

    def get_sellable(self, obj):
        return obj.is_sellable()

    def get_promo_active(self, obj):
        return obj.promo_active()

    def _member_rule(self):
        # Uma leitura por resposta: a lista de produtos serializa centenas de SKUs.
        if "member_rule" not in self.context:
            self.context["member_rule"] = member_pricing.load_rule()
        return self.context["member_rule"]

    def get_member_discount_bp(self, obj):
        """Desconto fixo de membro da categoria do produto; None com a regra desligada."""
        return member_pricing.discount_bp(obj.product.category, self._member_rule())

    def _apply_member_rule(self, attrs, values) -> None:
        """Regra ligada: o preço de membro automático sai da conta. Desligada: valor digitado tira o SKU da regra."""
        rule = member_pricing.load_rule()
        product = attrs.get("product") or getattr(self.instance, "product", None)
        if not rule.enabled:
            typed = attrs.get("member_price_cents")
            if "member_price_cents" in attrs and typed != getattr(self.instance, "member_price_cents", None):
                attrs["member_price_auto"] = not typed
            return
        if product is None or not attrs.get("member_price_auto", getattr(self.instance, "member_price_auto", True)):
            return
        member, _ = member_pricing.member_price(
            price_cents=values["price_cents"], min_price_cents=values["min_price_cents"],
            cost_cents=attrs.get("cost_cents", getattr(self.instance, "cost_cents", 0)),
            bp=member_pricing.discount_bp(product.category, rule) or 0, recurring=product.is_recurring_food, rule=rule)
        attrs["member_price_cents"] = values["member_price_cents"] = member

    def validate(self, attrs):
        if attrs.get("attributes_complete") and not attrs.get("suitable_sizes", getattr(self.instance, "suitable_sizes", None)):
            raise serializers.ValidationError("Indicação para o box: marque ao menos um porte antes de confirmar a conferência.")
        from .product_pricing import DATE_KEYS, PRICE_KEYS, validate_prices

        values = {k: attrs.get(k, getattr(self.instance, k, None)) for k in PRICE_KEYS + DATE_KEYS}
        self._apply_member_rule(attrs, values)
        if not values["price_cents"]:  # SKU ainda sem preço: só as regras de membro e promoção
            if values["promo_price_cents"]:
                raise serializers.ValidationError("Defina o preço público antes do promocional.")
            return attrs
        # Edição direta: o piso pelo custo vale para os preços que estão mudando (custo que subiu não trava o cadastro).
        # Abaixo do custo aqui é sempre bloqueado; a exceção é só por proposta aprovada pelo gestor.
        changed = [k for k in PRICE_KEYS if k in attrs and (self.instance is None or attrs[k] != getattr(self.instance, k))]
        recurring = bool(self.instance and self.instance.product.is_recurring_food)
        errors = validate_prices(values, attrs.get("cost_cents", getattr(self.instance, "cost_cents", 0)),
                                 changed=changed, recurring=recurring)
        if errors:
            raise serializers.ValidationError(" ".join(errors))
        return attrs


class AdminProductSerializer(serializers.ModelSerializer):
    skus = AdminSKUSerializer(many=True, read_only=True)
    category_name = serializers.CharField(source="category.path", read_only=True)
    in_store_menu = serializers.BooleanField(source="category.visible_in_store", read_only=True)
    picture = serializers.CharField(read_only=True)
    images = serializers.SerializerMethodField()
    slug = serializers.SlugField(required=False)

    class Meta:
        model = Product
        fields = ["id", "name", "slug", "category", "category_name", "in_store_menu", "extra_categories",
                  "short_description", "description", "conservation", "image_url", "picture", "images", "is_active",
                  "is_recurring_food", "recurring_frequencies", "brand", "supplier", "skus", "updated_at"]

    def validate_recurring_frequencies(self, value):
        from apps.catalog.models import FOOD_FREQUENCY_LABELS

        if not isinstance(value, list) or any(isinstance(v, bool) or v not in FOOD_FREQUENCY_LABELS for v in value):
            raise serializers.ValidationError("Escolha entre quinzenal (14 dias), todo mês (30) e a cada 60 dias.")
        if not value:
            raise serializers.ValidationError("Marque ao menos uma frequência para a recorrência.")
        return sorted(set(value))

    def get_images(self, obj):
        imgs = [{"id": i.pk, "url": i.image.url} for i in obj.images.all() if i.image]
        if not imgs and obj.image:  # foto antiga ainda não migrada para a galeria
            imgs = [{"id": None, "url": obj.image.url}]
        return imgs

    def validate_category(self, value):
        if value.is_archived:
            raise serializers.ValidationError("Categoria arquivada. Escolha uma de Configurações › Categorias.")
        return value

    def validate_extra_categories(self, value):
        if any(c.is_archived for c in value):
            raise serializers.ValidationError("Categoria arquivada. Escolha uma de Configurações › Categorias.")
        return value

    def validate(self, attrs):
        # A principal não se repete nas extras (vale para quem troca a principal para uma que estava nas extras).
        if "extra_categories" in attrs or "category" in attrs:
            main = attrs.get("category") or getattr(self.instance, "category", None)
            extras = attrs["extra_categories"] if "extra_categories" in attrs else \
                (list(self.instance.extra_categories.all()) if self.instance else [])
            attrs["extra_categories"] = [c for c in extras if not main or c.pk != main.pk]
        if self.instance and attrs.get("is_active") and not self.instance.is_active \
                and any(s.on_demand for s in self.instance.skus.all()):
            # Ração sob demanda só vai ao ar com preço, pesos e fornecedor conferidos (mesma regra da aba Rações).
            from apps.purchasing.on_demand import publish_problems

            problems = publish_problems(self.instance)
            if problems:
                raise serializers.ValidationError("Antes de publicar, complete: " + "; ".join(problems) + ".")
        if not attrs.get("slug") and not self.instance:
            base = slugify(attrs.get("name", ""))[:45] or "produto"
            slug, i = base, 2
            while Product.objects.filter(slug=slug).exists():
                slug, i = f"{base}-{i}", i + 1
            attrs["slug"] = slug
        return attrs
