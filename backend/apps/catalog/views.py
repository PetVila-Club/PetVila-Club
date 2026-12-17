from django.db.models import Exists, F, OuterRef, Prefetch, Q
from django.utils import timezone
from rest_framework import permissions, viewsets

from apps.core.jwt import ScopedJWTAuthentication
from apps.orders.pricing import is_member

from .models import CATALOG_PURPOSES, SKU, STORE_PURPOSES, Category, Product, Tag
from .originals import hide_categories, hide_products
from .serializers import (CategorySerializer, ProductDetailSerializer, ProductListSerializer, StoreDepartmentSerializer,
                          TagSerializer)


class OptionalJWTAuthentication(ScopedJWTAuthentication):
    """Catálogo público: token inválido não bloqueia, só deixa de aplicar preço de assinante."""

    def authenticate(self, request):
        try:
            return super().authenticate(request)
        except Exception:
            return None


class CategoryViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = CategorySerializer
    permission_classes = [permissions.AllowAny]
    lookup_field = "slug"

    def get_queryset(self):
        return hide_categories(Category.objects.filter(Category.store_visible_q()))


class StoreDepartmentViewSet(viewsets.ReadOnlyModelViewSet):
    """Menu da loja: departamentos com as subcategorias exibidas (árvore única de categorias, 14/12/2026)."""

    serializer_class = StoreDepartmentSerializer
    permission_classes = [permissions.AllowAny]
    lookup_field = "slug"

    def get_queryset(self):
        return hide_categories(Category.objects.filter(parent__isnull=True, show_in_store=True, is_archived=False)
                               .prefetch_related("children"))


class TagViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = Tag.objects.all()
    serializer_class = TagSerializer
    permission_classes = [permissions.AllowAny]


class ProductViewSet(viewsets.ReadOnlyModelViewSet):
    permission_classes = [permissions.AllowAny]
    authentication_classes = [OptionalJWTAuthentication]
    lookup_field = "slug"

    def get_queryset(self):
        qs = (
            Product.objects.filter(Category.store_visible_q("category__"), is_active=True)
            # Insumo, brinde ou uso interno não aparece. Exclusivo do box e exclusivo para membros aparecem no catálogo
            # com selo (Felipe, 17/12/2026): o primeiro não vende avulso; o segundo só o membro do Club compra.
            .filter(Exists(SKU.objects.filter(product=OuterRef("pk"), purpose__in=CATALOG_PURPOSES)))
            .select_related("category__parent")
            .prefetch_related(Prefetch("skus", queryset=SKU.objects.select_related("stock", "product").prefetch_related("contains")),
                              "images", "category__box_plans", "category__parent__box_plans")
        )
        qs = hide_products(qs)
        category = self.request.query_params.get("category")
        if category:
            qs = qs.filter(Q(category__slug=category) | Q(category__parent__slug=category))
        section = self.request.query_params.get("section")
        if section:
            qs = qs.filter(Q(category__slug=section) | Q(category__parent__slug=section))
        if self.request.query_params.get("promo") == "1":
            # Vitrine de Promoções: produto com algum SKU da loja em promoção vigente (mesma regra de SKU.promo_active).
            now = timezone.now()
            promo_skus = (SKU.objects.filter(product=OuterRef("pk"), purpose__in=STORE_PURPOSES,
                                             promo_price_cents__isnull=False, price_cents__isnull=False,
                                             promo_price_cents__lt=F("price_cents"))
                          .filter(Q(promo_starts_at__isnull=True) | Q(promo_starts_at__lte=now))
                          .filter(Q(promo_ends_at__isnull=True) | Q(promo_ends_at__gt=now)))
            qs = qs.filter(Exists(promo_skus))
        if self.request.query_params.get("food") == "1":
            qs = qs.filter(is_recurring_food=True)
        search = self.request.query_params.get("q")
        if search:
            qs = qs.filter(name__icontains=search)
        return qs

    def get_serializer_class(self):
        return ProductDetailSerializer if self.action == "retrieve" else ProductListSerializer

    def get_serializer_context(self):
        ctx = super().get_serializer_context()
        ctx["is_member"] = is_member(self.request.user)
        return ctx
