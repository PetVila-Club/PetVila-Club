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
        # Só as modalidades ligadas no /admin (Boxes e preços) aparecem na loja e no checkout.
        prices = obj.store_price_table(offer)
        options = [m for m in (offer.commitment_options or []) if obj.sells_commitment(m)]
        price_cents = offer.price_cents if obj.sells_commitment(1) else (prices[0]["price_cents"] if prices else None)
        return {
            "id": offer.pk,
            "version": offer.version,
            "price_cents": price_cents,
            "prices": prices,
            "from_price_cents": min((row["price_cents"] for row in prices), default=price_cents),
            "currency": offer.currency,
            "billing_cycle": offer.billing_cycle,
            "shipping_cents": offer.shipping_cents,
            "commitment_options": options,
            "benefits": offer.benefits,
            "terms": offer.terms,
        }

    def get_extras(self, obj):
        from apps.catalog.originals import public_extras

        return public_extras(obj.extras)

    def get_composition(self, obj):
        """O que vem no box: cada vaga com a quantidade (ex.: 2 Brinquedos + 1 Mordedor resistente).

        Os produtos escolhidos para a vaga nunca saem daqui: a surpresa é o item, não a quantidade.
        `categories` segue só com os nomes, para o app e telas antigas.
        """
        comp = obj.current_composition()
        if comp is None:
            return None
        from apps.catalog.originals import is_originals_category, originals_enabled

        hide = not originals_enabled()
        lines = [
            line for line in comp.ordered_lines()
            if line.quantity > 0 and not (hide and line.categories() and all(is_originals_category(c) for c in line.categories()))
        ]
        items = [{"name": line.display_name, "quantity": line.quantity} for line in lines]
        return {"categories": [i["name"] for i in items], "items": items,
                "total_items": sum(line.quantity for line in lines if line.counts_toward_total)}

    def get_available(self, obj) -> bool:
        offer = self._offer(obj)
        return (bool(offer and offer.price_cents) and bool(obj.store_price_table(offer))
                and obj.current_composition() is not None)


class PlanViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = Plan.objects.filter(is_active=True).prefetch_related("offers__prices")
    serializer_class = PlanSerializer
    permission_classes = [permissions.AllowAny]
    authentication_classes = []
    lookup_field = "code"
