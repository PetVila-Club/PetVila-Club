"""Banners da store (carrosséis de cada seção da loja): cadastro no /admin e leitura pública pela loja.

O modelo ainda se chama HomeBanner porque nasceu só para a home; hoje cada banner tem uma seção
(home, loja, club, produto, carrinho, ajuda, minha_vila) e, na Loja, um departamento opcional.
"""

from __future__ import annotations

from django.core.files.base import ContentFile
from django.db import transaction
from django.utils import timezone
from rest_framework import parsers, permissions, serializers, viewsets
from rest_framework.decorators import action, api_view, authentication_classes, permission_classes
from rest_framework.response import Response

from apps.catalog.models import Category, Product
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


PROMO_MENU_KEY = "store_promo_menu"
PROMO_VISIBILITY = {
    "auto": "Só quando houver produto em promoção",
    "always": "Sempre",
    "off": "Nunca (esconder o link)",
}
PROMO_MENU_DEFAULT = {
    "label": "Promoções",
    "visibility": "auto",
    "title": "Promoções",
    "emphasis": "da Vila.",
    "intro": "Por tempo limitado",
    "description": "Todos os produtos com preço promocional, num lugar só. Quando a promoção acaba, o produto sai daqui.",
}
PROMO_MENU_LIMITS = {"label": 30, "title": 60, "emphasis": 60, "intro": 60, "description": 300}


def promo_menu() -> dict:
    """Link Promoções do menu/rodapé da loja e cabeçalho padrão da vitrine, com o padrão onde não foi editado."""
    saved = get_setting(PROMO_MENU_KEY, {}) or {}
    data = dict(PROMO_MENU_DEFAULT)
    if isinstance(saved, dict):
        data.update({k: v for k, v in saved.items() if k in PROMO_MENU_DEFAULT and isinstance(v, str)})
    if data["visibility"] not in PROMO_VISIBILITY:
        data["visibility"] = "auto"
    if not data["label"].strip():
        data["label"] = PROMO_MENU_DEFAULT["label"]
    return data


HOME_HERO_KEY = "home_hero"
HOME_HERO_DEFAULT = {
    "label": "PetVila",
    "title": "Cuidado que faz parte",
    "emphasis": "da rotina.",
    "text": ("A PetVila é uma marca de cuidados para cães. No Club, um box com curadoria chega todo mês para o seu cão. "
             "Na Store, você escolhe produtos avulsos selecionados com o mesmo olhar."),
    "cta_label": "Conheça o Club",
    "cta_url": "/club",
    "secondary_label": "Explore a Store",
    "secondary_url": "/store",
}
HOME_HERO_LIMITS = {"label": 40, "title": 60, "emphasis": 60, "text": 400, "cta_label": 40, "cta_url": 300,
                    "secondary_label": 40, "secondary_url": 300}
# Vazios voltam ao padrão; os demais podem ficar vazios (sem etiqueta, sem destaque, sem segundo botão).
HOME_HERO_REQUIRED = ("title", "cta_label", "cta_url")


def home_hero() -> dict:
    """Topo da home do site (petvilaclub.com.br/) quando não há banner da aba Home no ar."""
    saved = get_setting(HOME_HERO_KEY, {}) or {}
    data = dict(HOME_HERO_DEFAULT)
    if isinstance(saved, dict):
        data.update({k: v for k, v in saved.items() if k in HOME_HERO_DEFAULT and isinstance(v, str)})
    for key in HOME_HERO_REQUIRED:
        if not data[key].strip():
            data[key] = HOME_HERO_DEFAULT[key]
    return data


def _valid_link(value: str) -> bool:
    return value.startswith("/") and not value.startswith("//") or value.startswith("https://")


@api_view(["GET"])
@authentication_classes([])
@permission_classes([permissions.AllowAny])
def public_home_hero(request):
    """Título, texto e botões do topo da home quando não há banner da aba Home no ar."""
    return Response(home_hero())


@api_view(["GET"])
@authentication_classes([])
@permission_classes([permissions.AllowAny])
def public_promo_menu(request):
    """Texto do link Promoções, quando ele aparece (auto/always/off) e o cabeçalho padrão da vitrine."""
    return Response(promo_menu())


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
    background_image = serializers.ImageField(read_only=True)
    background_image_mobile = serializers.ImageField(read_only=True)
    status = serializers.SerializerMethodField()
    status_label = serializers.SerializerMethodField()
    product_name = serializers.CharField(source="product.name", read_only=True, default=None)
    campaign_name = serializers.CharField(source="campaign.name", read_only=True, default=None)
    theme_label = serializers.CharField(source="get_theme_display", read_only=True)
    visual_label = serializers.CharField(source="get_visual_display", read_only=True)
    section_label = serializers.CharField(source="get_section_display", read_only=True)

    class Meta:
        model = HomeBanner
        fields = ["id", "name", "section", "section_label", "department", "is_active", "position", "starts_at", "ends_at", "title", "emphasis", "intro",
                  "description", "cta_label", "cta_url", "secondary_label", "secondary_url", "theme", "theme_label",
                  "visual", "visual_label", "image", "picture", "product", "product_name", "image_alt", "background_image",
                  "background_image_mobile", "bg_color", "text_color", "emphasis_color", "button_color",
                  "button_text_color", "campaign", "campaign_name", "status", "status_label", "updated_at"]
        read_only_fields = ["position"]

    def validate_department(self, value):
        value = (value or "").strip()
        if value and not Category.objects.filter(slug=value, parent__isnull=True, is_archived=False).exists():
            raise serializers.ValidationError("Departamento não encontrado.")
        return value

    def get_status(self, obj):
        return status_of(obj)[0]

    def get_status_label(self, obj):
        return status_of(obj)[1]

    def validate(self, attrs):
        for key in ("bg_color", "text_color", "emphasis_color", "button_color", "button_text_color"):
            if isinstance(attrs.get(key), str):
                attrs[key] = attrs[key].strip().lower()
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
    background = serializers.SerializerMethodField()
    background_mobile = serializers.SerializerMethodField()

    class Meta:
        model = HomeBanner
        fields = ["id", "title", "emphasis", "intro", "description", "cta_label", "cta_url", "secondary_label",
                  "secondary_url", "theme", "visual", "picture", "image_alt", "background", "background_mobile", "colors"]

    colors = serializers.SerializerMethodField()

    def get_colors(self, obj):
        return {k: getattr(obj, f).lower() for k, f in (("bg", "bg_color"), ("text", "text_color"),
                                                       ("emphasis", "emphasis_color"), ("button", "button_color"),
                                                       ("button_text", "button_text_color")) if getattr(obj, f)}

    def get_background(self, obj):
        return obj.background_image.url if obj.background_image else ""

    def get_background_mobile(self, obj):
        return obj.background_image_mobile.url if obj.background_image_mobile else ""


SECTIONS = [c for c, _ in HomeBanner.Section.choices]


def live_banners(section: str = HomeBanner.Section.HOME, department: str = ""):
    now = timezone.now()
    qs = (HomeBanner.objects.filter(is_active=True, section=section, department=department)
          .select_related("product").prefetch_related("product__images"))
    return [b for b in qs if b.is_live(now)]


def department_of(slug: str) -> str:
    """Slug do departamento de uma seção da loja (o próprio, ou o pai se for subcategoria)."""
    if not slug:
        return ""
    cat = Category.objects.filter(slug=slug).select_related("parent").first()
    if not cat:
        return ""
    return cat.parent.slug if cat.parent_id else cat.slug


@api_view(["GET"])
@authentication_classes([])
@permission_classes([permissions.AllowAny])
def public_banners(request):
    """Banners no ar de uma seção (`?section=`, padrão home), na ordem do painel, e o intervalo da passagem
    automática. Na Loja, `?department=` (departamento ou subcategoria) mostra os banners daquele departamento;
    se ele não tiver nenhum no ar, valem os da loja toda."""
    section = request.query_params.get("section") or HomeBanner.Section.HOME
    if section not in SECTIONS:
        raise DomainError("Seção desconhecida.")
    banners = []
    if section == HomeBanner.Section.LOJA:
        dept = department_of(request.query_params.get("department") or "")
        if dept:
            banners = live_banners(section, dept)
    if not banners:
        banners = live_banners(section)
    return Response({"section": section, "autoplay_seconds": autoplay_seconds(),
                     "banners": PublicBannerSerializer(banners, many=True).data})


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

    def _scope(self, data=None):
        """Seção e departamento pedidos (query string ou corpo). Sem seção: todos (compatível com o painel antigo)."""
        data = data if data is not None else self.request.query_params
        section = data.get("section") or ""
        if section and section not in SECTIONS:
            raise DomainError("Seção desconhecida.")
        department = (data.get("department") or "") if section == HomeBanner.Section.LOJA else ""
        return section, department

    def list(self, request, *args, **kwargs):
        return self._listing(*self._scope())

    def _listing(self, section: str, department: str):
        """Banners de uma seção (ou todos, sem seção) e os contadores de cada seção para as abas do painel."""
        now = timezone.now()
        counts = {s: {"total": 0, "live": 0} for s in SECTIONS}
        dept_counts: dict[str, dict] = {}
        for b in HomeBanner.objects.select_related("product").prefetch_related("product__images"):
            live = b.is_live(now)
            for bucket in [counts[b.section]] + ([dept_counts.setdefault(b.department, {"total": 0, "live": 0})]
                                                 if b.section == HomeBanner.Section.LOJA else []):
                bucket["total"] += 1
                bucket["live"] += int(live)
        qs = self.get_queryset()
        if section:
            qs = qs.filter(section=section, department=department)
        departments = [{"slug": c.slug, "name": c.name, **dept_counts.get(c.slug, {"total": 0, "live": 0})}
                       for c in Category.objects.filter(parent__isnull=True, show_in_store=True, is_archived=False)]
        return Response({"autoplay_seconds": autoplay_seconds(), "autoplay_choices": AUTOPLAY_CHOICES,
                         "promo_menu": promo_menu(), "home_hero": home_hero(),
                         "promo_visibility_choices": [{"value": k, "label": v} for k, v in PROMO_VISIBILITY.items()],
                         "sections": [{"value": v, "label": l, **counts[v]} for v, l in HomeBanner.Section.choices],
                         "departments": departments,
                         "all_store": dept_counts.get("", {"total": 0, "live": 0}),
                         "banners": self.get_serializer(qs, many=True).data})

    def perform_create(self, serializer):
        section = serializer.validated_data.get("section", HomeBanner.Section.HOME)
        department = serializer.validated_data.get("department", "")
        last = (HomeBanner.objects.filter(section=section, department=department)
                .order_by("-position").values_list("position", flat=True).first())
        banner = serializer.save(position=(last + 1) if last is not None else 0)
        audit(self.request.user, "home_banner_created", banner)

    def perform_update(self, serializer):
        banner = serializer.save()
        audit(self.request.user, "home_banner_changed", banner,
              changes={k: v for k, v in self.request.data.items() if k != "image"})

    def perform_destroy(self, instance):
        files = [f.name for f in (instance.image, instance.background_image, instance.background_image_mobile) if f]
        storage = HomeBanner._meta.get_field("image").storage
        audit(self.request.user, "home_banner_deleted", instance)
        instance.delete()
        for name in files:
            transaction.on_commit(lambda name=name: storage.delete(name))

    def _fresh(self, pk):
        return Response(self.get_serializer(self.get_queryset().get(pk=pk)).data)

    IMAGE_SLOTS = {"main": "image", "background": "background_image", "background_mobile": "background_image_mobile"}

    @action(detail=True, methods=["post", "delete"], url_path="image",
            parser_classes=[parsers.MultiPartParser, parsers.FormParser, parsers.JSONParser])
    def image(self, request, pk=None):
        """POST com o arquivo em `image` troca a foto; DELETE remove. `?slot=main|background|background_mobile`
        escolhe qual: foto principal (padrão), imagem de fundo ou imagem de fundo no celular."""
        field = self.IMAGE_SLOTS.get(request.query_params.get("slot") or "main")
        if field is None:
            raise DomainError("Imagem desconhecida.")
        banner = self.get_object()
        current = getattr(banner, field)
        old = current.name if current else ""
        if request.method == "POST":
            f = request.FILES.get("image")
            if not f:
                raise DomainError("Escolha uma imagem.")
            _check_image(f)
            setattr(banner, field, f)
        else:
            setattr(banner, field, None)
        banner.save(update_fields=[field, "updated_at"])
        new = getattr(banner, field)
        if old and old != (new.name if new else ""):
            storage = HomeBanner._meta.get_field(field).storage
            transaction.on_commit(lambda: storage.delete(old))
        audit(request.user, "home_banner_image_changed", banner,
              changes={"field": field, "removed": request.method == "DELETE"})
        return self._fresh(banner.pk)

    @action(detail=True, methods=["post"], url_path="copy")
    def copy(self, request, pk=None):
        """Cópia igual do banner em outra seção (ou na mesma): {"section", "department"}. Textos, cores, período e
        imagens vão juntos; cada imagem vira um arquivo próprio, para apagar um banner não levar a foto do outro.
        A cópia entra no fim do carrossel da seção de destino e responde com a listagem dela."""
        source = self.get_object()
        section = request.data.get("section") or ""
        if section not in SECTIONS:
            raise DomainError("Escolha para qual seção copiar.")
        department = (request.data.get("department") or "") if section == HomeBanner.Section.LOJA else ""
        last = (HomeBanner.objects.filter(section=section, department=department)
                .order_by("-position").values_list("position", flat=True).first())
        copy = HomeBanner.objects.get(pk=source.pk)
        copy.pk = copy.id = None
        copy._state.adding = True
        copy.section, copy.department = section, department
        copy.position = (last + 1) if last is not None else 0
        files = {}
        for field in self.IMAGE_SLOTS.values():
            f = getattr(source, field)
            setattr(copy, field, None)
            if f:
                with f.open("rb") as fh:
                    files[field] = (f.name.rsplit("/", 1)[-1], fh.read())
        copy.save()
        for field, (name, data) in files.items():
            getattr(copy, field).save(name, ContentFile(data), save=False)
        if files:
            copy.save(update_fields=list(files))
        audit(request.user, "home_banner_copied", copy, changes={"from": source.pk, "section": section,
                                                                 "department": department})
        return self._listing(section, department)

    @action(detail=False, methods=["post"], url_path="order")
    def order(self, request):
        """Nova ordem do carrossel de uma seção: {"section", "department", "ids": [...]}, o primeiro aparece
        primeiro. Sem seção, a ordem é de todos os banners (painel antigo)."""
        section, department = self._scope(request.data)
        qs = HomeBanner.objects.filter(section=section, department=department) if section else HomeBanner.objects.all()
        banners = {b.pk: b for b in qs}
        try:
            ids = [int(x) for x in request.data.get("ids") or []]
        except (TypeError, ValueError):
            raise DomainError("Ordem inválida.")
        if sorted(ids) != sorted(banners):
            raise DomainError("A nova ordem precisa conter todos os banners desta seção.")
        with transaction.atomic():
            for pos, pk in enumerate(ids):
                if banners[pk].position != pos:
                    banners[pk].position = pos
                    banners[pk].save(update_fields=["position"])
        if ids:
            audit(request.user, "home_banners_reordered", banners[ids[0]], changes={"ids": ids})
        return self._listing(section, department)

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
        return self._listing(*self._scope(request.data))

    @action(detail=False, methods=["post"], url_path="promo-menu")
    def save_promo_menu(self, request):
        """{"label", "visibility", "title", "emphasis", "intro", "description"}: link Promoções do menu e
        cabeçalho padrão da vitrine. Campo vazio volta ao padrão (menos destaque e frase, que podem ficar vazios)."""
        data = promo_menu()
        for key, limit in PROMO_MENU_LIMITS.items():
            if key in request.data:
                value = str(request.data.get(key) or "").strip()
                if len(value) > limit:
                    raise DomainError(f"Texto longo demais (máximo {limit} caracteres).")
                data[key] = value
        if "visibility" in request.data:
            if request.data["visibility"] not in PROMO_VISIBILITY:
                raise DomainError("Escolha quando o link aparece.")
            data["visibility"] = request.data["visibility"]
        for key in ("label", "title"):
            if not data[key]:
                data[key] = PROMO_MENU_DEFAULT[key]
        obj, _ = OperationalSetting.objects.update_or_create(
            key=PROMO_MENU_KEY, defaults={"value": data, "description": DEFAULT_SETTINGS[PROMO_MENU_KEY][1]})
        audit(request.user, "setting_changed", obj, changes=data)
        return self._listing(*self._scope(request.data))

    @action(detail=False, methods=["post"], url_path="home-hero")
    def save_home_hero(self, request):
        """{"label", "title", "emphasis", "text", "cta_label", "cta_url", "secondary_label", "secondary_url"}: topo
        da home quando não há banner no ar. Título e botão principal vazios voltam ao padrão."""
        data = home_hero()
        for key, limit in HOME_HERO_LIMITS.items():
            if key in request.data:
                value = str(request.data.get(key) or "").strip()
                if len(value) > limit:
                    raise DomainError(f"Texto longo demais (máximo {limit} caracteres).")
                data[key] = value
        for key in HOME_HERO_REQUIRED:
            if not data[key]:
                data[key] = HOME_HERO_DEFAULT[key]
        for key in ("cta_url", "secondary_url"):
            if data[key] and not _valid_link(data[key]):
                raise DomainError("Link precisa ser uma página do site (começando com /) ou um endereço https://.")
        if bool(data["secondary_label"]) != bool(data["secondary_url"]):
            raise DomainError("Para o segundo botão, preencha o texto e o link (ou deixe os dois vazios).")
        obj, _ = OperationalSetting.objects.update_or_create(
            key=HOME_HERO_KEY, defaults={"value": data, "description": DEFAULT_SETTINGS[HOME_HERO_KEY][1]})
        audit(request.user, "setting_changed", obj, changes=data)
        return self._listing(*self._scope(request.data))

    @action(detail=False, methods=["get"], url_path="products")
    def products(self, request):
        """Produtos ativos com foto, para escolher a imagem do banner."""
        qs = Product.objects.filter(is_active=True).prefetch_related("images").order_by("name")
        return Response([{"id": p.pk, "name": p.name, "picture": p.picture} for p in qs if p.picture])

    @action(detail=False, methods=["post", "delete"], url_path=r"icons/(?P<slug>[-a-zA-Z0-9_]+)",
            parser_classes=[parsers.MultiPartParser])
    def shortcut_icon(self, request, slug=None):
        from io import BytesIO
        from uuid import uuid4

        from django.core.files.base import ContentFile
        from django.shortcuts import get_object_or_404
        from PIL import Image, ImageOps

        from apps.catalog.serializers import StoreDepartmentSerializer

        icon = ""
        if request.method == "POST":
            upload = request.FILES.get("image")
            if not upload or upload.size > 2 * 1024 * 1024:
                raise DomainError("Envie um ícone de até 2 MB.")
            try:
                with Image.open(upload, formats=["JPEG", "PNG", "WEBP"]) as image:
                    if max(image.size) > 4096:
                        raise DomainError("Use uma imagem de até 4096 pixels por lado.")
                    image = ImageOps.exif_transpose(image).convert("RGBA")
                    image.thumbnail((512, 512), Image.Resampling.LANCZOS)
                    if not image.getbbox():
                        raise DomainError("A imagem está totalmente transparente.")
                    buf = BytesIO()
                    image.save(buf, "PNG")
                    icon = ContentFile(buf.getvalue(), name=f"{uuid4().hex}.png")
            except (OSError, ValueError, Image.DecompressionBombError):
                raise DomainError("Envie uma imagem PNG, WebP ou JPG válida.")

        with transaction.atomic():
            dept = get_object_or_404(Category.objects.select_for_update(), slug=slug, parent__isnull=True,
                                     show_in_store=True, is_archived=False)
            previous = dept.shortcut_icon.name
            dept.shortcut_icon = icon
            dept.save(update_fields=["shortcut_icon", "updated_at"])
            audit(request.user, "department_icon_changed", dept,
                  changes={"before": previous, "after": dept.shortcut_icon.name})
            if previous:
                transaction.on_commit(lambda: dept.shortcut_icon.storage.delete(previous), robust=True)
        return Response(StoreDepartmentSerializer(dept, context={"request": request}).data)
