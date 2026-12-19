from django.db.models import Exists, F, OuterRef, Prefetch, Q
from django.utils import timezone
from rest_framework import permissions, viewsets
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.response import Response

from apps.core.jwt import ScopedJWTAuthentication
from apps.orders.pricing import is_member

from .models import CATALOG_PURPOSES, SKU, STORE_PURPOSES, Category, Product, Tag
from .originals import hide_categories, hide_products
from .search import match_categories, rank_products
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


def in_section_q(slug: str) -> Q:
    """Produtos da categoria/departamento `slug`, pela categoria principal ou por uma das extras."""
    return Q(pk__in=Product.objects.filter(
        Q(category__slug=slug) | Q(category__parent__slug=slug)
        | Q(extra_categories__slug=slug, extra_categories__is_archived=False)
        | Q(extra_categories__parent__slug=slug, extra_categories__is_archived=False)).values("pk"))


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
            .select_related("category__parent", "food")
            .prefetch_related(Prefetch("skus", queryset=SKU.objects.select_related("stock", "product")
                                       .prefetch_related("contains", "supplier_links")),
                              "images", "category__box_plans", "category__parent__box_plans",
                              Prefetch("extra_categories", queryset=Category.objects.select_related("parent")))
        )
        qs = hide_products(qs)
        # Categoria ou seção do menu: vale a categoria principal e as extras ("também aparece em").
        for slug in filter(None, (self.request.query_params.get("category"), self.request.query_params.get("section"))):
            qs = qs.filter(in_section_q(slug))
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
        return qs

    def list(self, request, *args, **kwargs):
        # Busca do cabeçalho: nome, categoria, marca, descrição, acento, plural e erro de digitação, por relevância.
        search = (request.query_params.get("q") or "").strip()
        if not search:
            return super().list(request, *args, **kwargs)
        ranked = rank_products(self.get_queryset(), search)
        return Response(self.get_serializer(ranked, many=True).data)

    def get_serializer_class(self):
        return ProductDetailSerializer if self.action == "retrieve" else ProductListSerializer

    def get_serializer_context(self):
        ctx = super().get_serializer_context()
        ctx["is_member"] = is_member(self.request.user)
        ctx["food_full"] = self.action == "retrieve"
        return ctx


SUGGEST_PRODUCTS = 6


@api_view(["GET"])
@authentication_classes([OptionalJWTAuthentication])
@permission_classes([permissions.AllowAny])
def store_search(request):
    """Sugestões enquanto digita e destino do Enter na busca do cabeçalho.

    `section`: categoria que a busca nomeia (o Enter abre direto a categoria). `categories`: categorias
    relacionadas. `products`: os mais relevantes, com foto e preço. `total`: quantos produtos a busca acha.
    """
    q = (request.query_params.get("q") or "").strip()[:80]
    if not q:
        return Response({"q": "", "section": None, "categories": [], "products": [], "total": 0})
    categories = hide_categories(Category.objects.filter(Category.store_visible_q()).select_related("parent"))
    best, related = match_categories(categories, q)
    view = ProductViewSet(request=request, format_kwarg=None, action="list", kwargs={})
    ranked = rank_products(view.get_queryset(), q)
    ref = lambda c: {"slug": c.slug, "name": c.name, "department": c.parent.name if c.parent_id else None}  # noqa: E731
    cats = ([best] if best else []) + related
    return Response({
        "q": q,
        "section": ref(best) if best else None,
        "categories": [ref(c) for c in cats[:5]],
        "products": ProductListSerializer(ranked[:SUGGEST_PRODUCTS], many=True,
                                          context=view.get_serializer_context()).data,
        "total": len(ranked),
    })
