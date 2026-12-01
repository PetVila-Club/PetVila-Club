from rest_framework import permissions, serializers, viewsets

from .models import Plan


class PlanSerializer(serializers.ModelSerializer):
    offer = serializers.SerializerMethodField()
    composition = serializers.SerializerMethodField()
    available = serializers.SerializerMethodField()
    extras = serializers.SerializerMethodField()

    class Meta:
        model = Plan
        # Sem custo, teto ou quantidade de itens: só o que o cliente pode ver.
        fields = ["id", "code", "name", "tagline", "purpose", "description", "highlight", "extras",
                  "offer", "composition", "available"]

    def _offer(self, obj):
        if not hasattr(obj, "_offer_cache"):
            obj._offer_cache = obj.current_offer()
        return obj._offer_cache

    def get_offer(self, obj):
        """Só a oferta publicada (preço aprovado) é exposta. Preço pendente nunca aparece como oficial (COM-01)."""
        offer = self._offer(obj)
        if offer is None:
            return None
        return {
            "id": offer.pk,
            "version": offer.version,
            "price_cents": offer.price_cents,
            "prices": offer.price_table(),
            "from_price_cents": min((row["price_cents"] for row in offer.price_table()), default=offer.price_cents),
            "currency": offer.currency,
            "billing_cycle": offer.billing_cycle,
            "shipping_cents": offer.shipping_cents,
            "commitment_options": offer.commitment_options,
            "benefits": offer.benefits,
            "terms": offer.terms,
        }

    def get_extras(self, obj):
        from apps.catalog.originals import public_extras

        return public_extras(obj.extras)

    def get_composition(self, obj):
        """Categorias que o box pode trazer, sem quantidades (as quantidades são referência interna)."""
        comp = obj.current_composition()
        if comp is None:
            return None
        from apps.catalog.originals import is_originals_category, originals_enabled

        hide = not originals_enabled()
        names = [
            line.display_name for line in comp.ordered_lines()
            if line.quantity > 0 and not (hide and line.categories() and all(is_originals_category(c) for c in line.categories()))
        ]
        return {"categories": names}

    def get_available(self, obj) -> bool:
        offer = self._offer(obj)
        return bool(offer and offer.price_cents) and obj.current_composition() is not None


class PlanViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = Plan.objects.filter(is_active=True).prefetch_related("offers__prices")
    serializer_class = PlanSerializer
    permission_classes = [permissions.AllowAny]
    authentication_classes = []
    lookup_field = "code"
