"""Banners do carrossel da home da loja: cadastro no /admin e leitura pública pela loja."""

from __future__ import annotations

from django.db import transaction
from django.utils import timezone
from rest_framework import parsers, permissions, serializers, viewsets
from rest_framework.decorators import action, api_view, authentication_classes, permission_classes
from rest_framework.response import Response

from apps.catalog.models import Product
from apps.core.exceptions import DomainError
from apps.core.models import OperationalSetting
from apps.core.services import DEFAULT_SETTINGS, Roles, audit, get_setting, require_role

from .models import HomeBanner

AUTOPLAY_KEY = "home_banners_autoplay_seconds"
AUTOPLAY_CHOICES = (0, 5, 7, 10, 15)
EDIT_ROLES = (Roles.GESTOR,)
VIEW_ROLES = (Roles.GESTOR, Roles.FINANCEIRO, Roles.ATENDIMENTO, Roles.OPERACAO, Roles.CURADOR)


def autoplay_seconds() -> int:
    try:
        value = int(get_setting(AUTOPLAY_KEY, 0) or 0)
    except (TypeError, ValueError):
        return 0
    return value if value >= 3 else 0


def status_of(banner: HomeBanner, now=None) -> tuple[str, str]:
    now = now or timezone.now()
    if not banner.is_active:
        return "off", "Desativado"
    if banner.ends_at and now >= banner.ends_at:
        return "ended", "Encerrado"
    if banner.starts_at and now < banner.starts_at:
        return "scheduled", "Agendado"
    if banner.needs_picture and not banner.picture:
        return "no_picture", "Sem foto (não aparece)"
    return "live", "No ar"


class HomeBannerSerializer(serializers.ModelSerializer):
    picture = serializers.CharField(read_only=True)
    image = serializers.ImageField(read_only=True)
    status = serializers.SerializerMethodField()
    status_label = serializers.SerializerMethodField()
    product_name = serializers.CharField(source="product.name", read_only=True, default=None)
    campaign_name = serializers.CharField(source="campaign.name", read_only=True, default=None)
    theme_label = serializers.CharField(source="get_theme_display", read_only=True)
    visual_label = serializers.CharField(source="get_visual_display", read_only=True)

    class Meta:
        model = HomeBanner
        fields = ["id", "name", "is_active", "position", "starts_at", "ends_at", "title", "emphasis", "intro",
                  "description", "cta_label", "cta_url", "secondary_label", "secondary_url", "theme", "theme_label",
                  "visual", "visual_label", "image", "picture", "product", "product_name", "image_alt", "campaign",
                  "campaign_name", "status", "status_label", "updated_at"]
        read_only_fields = ["position"]

    def get_status(self, obj):
        return status_of(obj)[0]

    def get_status_label(self, obj):
        return status_of(obj)[1]

    def validate(self, attrs):
        for key in ("title", "emphasis", "intro", "description", "cta_label", "cta_url", "secondary_label",
                    "secondary_url", "name", "image_alt"):
            if isinstance(attrs.get(key), str):
                attrs[key] = attrs[key].strip()
        fields = [f.name for f in HomeBanner._meta.concrete_fields if f.name not in ("id", "created_at", "updated_at")]
        data = {f: getattr(self.instance, f) for f in fields} if self.instance else {}
        data.update({k: v for k, v in attrs.items() if k in fields})
        from django.core.exceptions import ValidationError

        try:
            HomeBanner(**data).clean()
        except ValidationError as exc:
            raise serializers.ValidationError(" ".join(exc.messages))
        return attrs


class PublicBannerSerializer(serializers.ModelSerializer):
    picture = serializers.CharField(read_only=True)

    class Meta:
        model = HomeBanner
        fields = ["id", "title", "emphasis", "intro", "description", "cta_label", "cta_url", "secondary_label",
                  "secondary_url", "theme", "visual", "picture", "image_alt"]


def live_banners():
    now = timezone.now()
    qs = HomeBanner.objects.filter(is_active=True).select_related("product").prefetch_related("product__images")
    return [b for b in qs if b.is_live(now)]


@api_view(["GET"])
@authentication_classes([])
@permission_classes([permissions.AllowAny])
def public_banners(request):
    """Carrossel da home: banners no ar, na ordem do painel, e o intervalo da passagem automática."""
    return Response({"autoplay_seconds": autoplay_seconds(),
                     "banners": PublicBannerSerializer(live_banners(), many=True).data})


def _check_image(f) -> None:
    from django.core.exceptions import ValidationError
    from django.forms import ImageField as ImageFormField

    if f.size > 8 * 1024 * 1024:
        raise DomainError("A foto pode ter até 8 MB.")
    try:
        ImageFormField().clean(f)
    except ValidationError:
        raise DomainError(f"{getattr(f, 'name', 'Arquivo')} não é uma imagem válida (use JPG, PNG ou WebP).")
    f.seek(0)


class HomeBannerViewSet(viewsets.ModelViewSet):
    serializer_class = HomeBannerSerializer
    queryset = HomeBanner.objects.select_related("product", "campaign").prefetch_related("product__images")

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        require_role(request.user, *(VIEW_ROLES if request.method in ("GET", "HEAD", "OPTIONS") else EDIT_ROLES))

    def list(self, request, *args, **kwargs):
        return Response({"autoplay_seconds": autoplay_seconds(), "autoplay_choices": AUTOPLAY_CHOICES,
                         "banners": self.get_serializer(self.get_queryset(), many=True).data})

    def perform_create(self, serializer):
        last = HomeBanner.objects.order_by("-position").values_list("position", flat=True).first()
        banner = serializer.save(position=(last + 1) if last is not None else 0)
        audit(self.request.user, "home_banner_created", banner)

    def perform_update(self, serializer):
        banner = serializer.save()
        audit(self.request.user, "home_banner_changed", banner,
              changes={k: v for k, v in self.request.data.items() if k != "image"})

    def perform_destroy(self, instance):
        name = instance.image.name if instance.image else ""
        audit(self.request.user, "home_banner_deleted", instance)
        instance.delete()
        if name:
            transaction.on_commit(lambda: instance.image.storage.delete(name))

    def _fresh(self, pk):
        return Response(self.get_serializer(self.get_queryset().get(pk=pk)).data)

    @action(detail=True, methods=["post", "delete"], url_path="image",
            parser_classes=[parsers.MultiPartParser, parsers.FormParser, parsers.JSONParser])
    def image(self, request, pk=None):
        """POST com o arquivo em `image` troca a foto; DELETE remove (volta para a foto do produto ou a arte)."""
        banner = self.get_object()
        old = banner.image.name if banner.image else ""
        if request.method == "POST":
            f = request.FILES.get("image")
            if not f:
                raise DomainError("Escolha uma foto.")
            _check_image(f)
            banner.image = f
        else:
            banner.image = None
        banner.save(update_fields=["image", "updated_at"])
        if old and old != (banner.image.name if banner.image else ""):
            storage = HomeBanner._meta.get_field("image").storage
            transaction.on_commit(lambda: storage.delete(old))
        audit(request.user, "home_banner_image_changed", banner, changes={"removed": request.method == "DELETE"})
        return self._fresh(banner.pk)

    @action(detail=False, methods=["post"], url_path="order")
    def order(self, request):
        """Nova ordem do carrossel: {"ids": [...]}, o primeiro aparece primeiro."""
        banners = {b.pk: b for b in HomeBanner.objects.all()}
        try:
            ids = [int(x) for x in request.data.get("ids") or []]
        except (TypeError, ValueError):
            raise DomainError("Ordem inválida.")
        if sorted(ids) != sorted(banners):
            raise DomainError("A nova ordem precisa conter todos os banners.")
        with transaction.atomic():
            for pos, pk in enumerate(ids):
                if banners[pk].position != pos:
                    banners[pk].position = pos
                    banners[pk].save(update_fields=["position"])
        if ids:
            audit(request.user, "home_banners_reordered", banners[ids[0]], changes={"ids": ids})
        return self.list(request)

    @action(detail=False, methods=["post"], url_path="autoplay")
    def autoplay(self, request):
        """{"seconds": 0|5|7|10|15}: intervalo da passagem automática (0 = desligada)."""
        try:
            seconds = int(request.data.get("seconds"))
        except (TypeError, ValueError):
            raise DomainError("Intervalo inválido.")
        if seconds not in AUTOPLAY_CHOICES:
            raise DomainError("Escolha um dos intervalos disponíveis.")
        obj, _ = OperationalSetting.objects.update_or_create(
            key=AUTOPLAY_KEY, defaults={"value": seconds, "description": DEFAULT_SETTINGS[AUTOPLAY_KEY][1]})
        audit(request.user, "setting_changed", obj, changes={"value": seconds})
        return self.list(request)

    @action(detail=False, methods=["get"], url_path="products")
    def products(self, request):
        """Produtos ativos com foto, para escolher a imagem do banner."""
        qs = Product.objects.filter(is_active=True).prefetch_related("images").order_by("name")
        return Response([{"id": p.pk, "name": p.name, "picture": p.picture} for p in qs if p.picture])
