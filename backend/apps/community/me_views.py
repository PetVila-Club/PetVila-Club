"""Minha Vila: o assinante envia fotos do pet (e dele com o pet) e todos os clientes veem o Mural da Vila.

- Enviar: só assinante do Club com box ativo. Cada envio exige aceitar o termo de uso de imagem (versão gravada).
  Mural da Vila é o propósito do envio; loja e redes sociais são autorizações opcionais, que o assinante pode tirar
  depois. Tudo entra "para aprovar"; nada aparece sem a equipe aprovar.
- Apagar: o assinante apaga quando quiser; o arquivo some do servidor e da loja.
- Mural: só clientes logados veem. Mostra o que foi aprovado (do assinante e da equipe), com curtidas.
"""

from __future__ import annotations

from django.db import IntegrityError, transaction
from django.db.models import Count, Exists, OuterRef
from django.utils import timezone
from rest_framework import parsers, serializers, viewsets
from rest_framework.decorators import action, api_view
from rest_framework.response import Response

from apps.core.exceptions import DomainError
from apps.core.services import audit
from apps.orders.pricing import is_member
from apps.pets.models import Dog

from . import services
from .models import CommunityLike, CommunityMedia

CONSENT_VERSION = "assinante-v1"
CONSENT_TEXT = (
    "Autorizo a PetVila Club a exibir esta foto ou vídeo, com o nome do meu cão e o meu primeiro nome, no Mural da "
    "Vila (visto só por clientes logados) e, se eu marcar abaixo, no site da loja e nas redes sociais da PetVila. "
    "A autorização é gratuita e por tempo indeterminado, e posso retirá-la a qualquer momento apagando a foto ou "
    "desmarcando a opção na Minha Vila. Declaro que a foto é minha e que as pessoas que aparecem nela concordam com "
    "o uso. Não envie fotos de crianças sem o consentimento do responsável, documentos ou endereço."
)
MAX_PENDING = 10
MURAL_PAGE = 24


def _bool(value) -> bool:
    return str(value).lower() in ("1", "true", "on", "yes", "sim")


def default_credit(user, dog: Dog | None) -> str:
    first = user.get_short_name() if user else ""
    if dog and first:
        return f"{dog.name} e {first}"[:60]
    return (dog.name if dog else first)[:60]


class MyMediaSerializer(serializers.ModelSerializer):
    url = serializers.SerializerMethodField()
    poster_url = serializers.SerializerMethodField()
    dog_name = serializers.CharField(source="dog.name", read_only=True, default=None)
    status_label = serializers.SerializerMethodField()
    in_store = serializers.BooleanField(source="is_public", read_only=True)
    likes = serializers.IntegerField(source="likes_count", read_only=True, default=0)

    class Meta:
        model = CommunityMedia
        fields = ["id", "kind", "url", "poster_url", "caption", "credit", "dog", "dog_name", "status", "status_label",
                  "rejection_reason", "in_store", "consent_store", "consent_social", "consent_version",
                  "consent_accepted_at", "processing", "processing_error", "likes", "created_at"]
        read_only_fields = [f for f in fields if f not in ("consent_store", "consent_social")]

    def get_url(self, obj):
        return obj.file.url if obj.file else ""

    def get_poster_url(self, obj):
        return obj.poster.url if obj.poster else ""

    def get_status_label(self, obj):
        if obj.status == CommunityMedia.Status.PENDING:
            return "Em análise"
        if obj.status == CommunityMedia.Status.APPROVED:
            return "No Mural da Vila"
        if obj.status == CommunityMedia.Status.REJECTED:
            return "Não aprovada"
        return "Arquivada"


class MyMediaViewSet(viewsets.ModelViewSet):
    """/me/community/photos/: as fotos que eu enviei."""

    serializer_class = MyMediaSerializer
    http_method_names = ["get", "post", "patch", "delete", "head", "options"]
    parser_classes = [parsers.JSONParser, parsers.MultiPartParser, parsers.FormParser]

    def get_queryset(self):
        return (CommunityMedia.objects.filter(customer=self.request.user, source=CommunityMedia.Source.SUBSCRIBER)
                .select_related("dog").annotate(likes_count=Count("likes")).order_by("-created_at"))

    def list(self, request, *args, **kwargs):
        dogs = Dog.objects.filter(tutor=request.user, is_active=True).values("id", "name")
        return Response({"can_send": is_member(request.user), "consent_version": CONSENT_VERSION,
                         "consent_text": CONSENT_TEXT, "dogs": list(dogs),
                         "items": self.get_serializer(self.get_queryset(), many=True).data})

    def create(self, request, *args, **kwargs):
        user = request.user
        if not is_member(user):
            raise DomainError("O envio de fotos é para assinantes do Club com box ativo.")
        if not _bool(request.data.get("accept_terms")):
            raise DomainError("Para enviar, aceite a autorização de uso de imagem.")
        f = request.FILES.get("file")
        if not f:
            raise DomainError("Escolha uma foto ou um vídeo.")
        pending = CommunityMedia.objects.filter(customer=user, status=CommunityMedia.Status.PENDING).count()
        if pending >= MAX_PENDING:
            raise DomainError(f"Você já tem {pending} fotos em análise. Espere a equipe aprovar para enviar mais.")
        dog = None
        if request.data.get("dog"):
            dog = Dog.objects.filter(tutor=user, is_active=True, pk=request.data.get("dog")).first()
            if dog is None:
                raise DomainError("Escolha um dos seus cães.")
        media = CommunityMedia(
            customer=user, dog=dog, source=CommunityMedia.Source.SUBSCRIBER, status=CommunityMedia.Status.PENDING,
            caption=(request.data.get("caption") or "").strip()[:120], credit=default_credit(user, dog),
            consent_accepted_at=timezone.now(), consent_version=CONSENT_VERSION,
            consent_store=_bool(request.data.get("consent_store")),
            consent_social=_bool(request.data.get("consent_social")),
            **services.framing_from(request.data),
        )
        with transaction.atomic():
            services.save_upload(media, f)
            audit(user, "community_media_sent", media, changes={"kind": media.kind, "consent_store": media.consent_store,
                                                                  "consent_social": media.consent_social})
        media.likes_count = 0
        return Response(self.get_serializer(media).data, status=201)

    def perform_update(self, serializer):
        """O assinante muda as autorizações (loja e redes). Tirar a da loja tira a foto do carrossel na hora."""
        media = serializer.save()
        if not media.consent_store and media.show_in_store:
            media.show_in_store = False
            media.save(update_fields=["show_in_store", "updated_at"])
        audit(self.request.user, "community_consent_changed", media,
              changes={"consent_store": media.consent_store, "consent_social": media.consent_social})

    def perform_destroy(self, instance):
        audit(self.request.user, "community_media_deleted_by_customer", instance)
        services.delete_files(instance)
        instance.delete()


class MuralSerializer(serializers.ModelSerializer):
    url = serializers.SerializerMethodField()
    poster_url = serializers.SerializerMethodField()
    dog_name = serializers.CharField(source="dog.name", read_only=True, default=None)
    likes = serializers.IntegerField(source="likes_count", read_only=True)
    liked = serializers.BooleanField(read_only=True)
    mine = serializers.SerializerMethodField()
    from_team = serializers.SerializerMethodField()

    class Meta:
        model = CommunityMedia
        fields = ["id", "kind", "url", "poster_url", "caption", "credit", "dog_name", "likes", "liked", "mine",
                  "from_team", "width", "height", "created_at"]

    def get_url(self, obj):
        return obj.file.url if obj.file else ""

    def get_poster_url(self, obj):
        return obj.poster.url if obj.poster else ""

    def get_mine(self, obj):
        return obj.customer_id == self.context["request"].user.pk

    def get_from_team(self, obj):
        return obj.source == CommunityMedia.Source.TEAM


def mural_queryset(user):
    return (CommunityMedia.objects.filter(status=CommunityMedia.Status.APPROVED,
                                          processing=CommunityMedia.Processing.READY)
            .exclude(file="").select_related("dog")
            .annotate(likes_count=Count("likes"),
                      liked=Exists(CommunityLike.objects.filter(media=OuterRef("pk"), user=user)))
            .order_by("-reviewed_at", "-created_at"))


@api_view(["GET"])
def mural(request):
    """Mural da Vila, mais recentes primeiro. ?offset=24 traz a página seguinte."""
    try:
        offset = max(0, int(request.query_params.get("offset") or 0))
    except ValueError:
        offset = 0
    items = list(mural_queryset(request.user)[offset:offset + MURAL_PAGE + 1])
    page = items[:MURAL_PAGE]
    return Response({"items": MuralSerializer(page, many=True, context={"request": request}).data,
                     "has_more": len(items) > MURAL_PAGE})


class MuralLikeView(viewsets.ViewSet):
    @action(detail=True, methods=["post", "delete"])
    def like(self, request, pk=None):
        media = mural_queryset(request.user).filter(pk=pk).first()
        if media is None:
            raise DomainError("Essa foto não está mais no mural.")
        if request.method == "DELETE":
            CommunityLike.objects.filter(media=media, user=request.user).delete()
        else:
            try:
                with transaction.atomic():
                    CommunityLike.objects.create(media=media, user=request.user)
            except IntegrityError:
                pass
        count = CommunityLike.objects.filter(media=media).count()
        return Response({"id": media.pk, "likes": count, "liked": request.method != "DELETE"})
