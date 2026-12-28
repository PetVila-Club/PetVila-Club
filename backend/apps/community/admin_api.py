"""/admin: fotos e vídeos da comunidade (envio pela equipe, carrossel da loja e aprovação simples)."""

from __future__ import annotations

from django.db import transaction
from django.db.models import Count
from django.utils import timezone
from rest_framework import parsers, serializers, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.core.exceptions import DomainError
from apps.core.services import Roles, audit, require_role

from . import services
from .models import CommunityMedia

EDIT_ROLES = (Roles.GESTOR,)
VIEW_ROLES = (Roles.GESTOR, Roles.FINANCEIRO, Roles.ATENDIMENTO, Roles.OPERACAO, Roles.CURADOR)
TEAM_CONSENT_VERSION = "equipe-v1"


def _bool(value) -> bool:
    return str(value).lower() in ("1", "true", "on", "yes", "sim")


class AdminMediaSerializer(serializers.ModelSerializer):
    url = serializers.SerializerMethodField()
    poster_url = serializers.SerializerMethodField()
    customer_name = serializers.SerializerMethodField()
    customer_email = serializers.CharField(source="customer.email", read_only=True, default=None)
    dog_name = serializers.CharField(source="dog.name", read_only=True, default=None)
    reviewed_by_name = serializers.SerializerMethodField()
    status_label = serializers.CharField(source="get_status_display", read_only=True)
    source_label = serializers.CharField(source="get_source_display", read_only=True)
    in_store = serializers.BooleanField(source="is_public", read_only=True)
    likes = serializers.IntegerField(source="likes_count", read_only=True, default=0)

    class Meta:
        model = CommunityMedia
        fields = ["id", "kind", "url", "poster_url", "caption", "credit", "source", "source_label", "status",
                  "status_label", "rejection_reason", "show_in_store", "in_store", "position", "customer",
                  "customer_name", "customer_email", "dog", "dog_name", "reviewed_by_name", "reviewed_at",
                  "consent_accepted_at", "consent_version", "consent_store", "consent_social", "consent_note",
                  "processing", "processing_error", "width", "height", "fit", "focus_x", "focus_y",
                  "duration_seconds", "size_bytes", "likes", "created_at", "updated_at"]
        read_only_fields = ["kind", "source", "status", "rejection_reason", "position", "customer", "dog",
                            "reviewed_at", "consent_accepted_at", "consent_version", "processing", "processing_error",
                            "width", "height", "duration_seconds", "size_bytes"]

    def get_url(self, obj):
        return obj.file.url if obj.file else ""

    def get_poster_url(self, obj):
        return obj.poster.url if obj.poster else ""

    def get_customer_name(self, obj):
        return getattr(obj.customer, "full_name", None) if obj.customer_id else None

    def get_reviewed_by_name(self, obj):
        return getattr(obj.reviewed_by, "full_name", None) if obj.reviewed_by_id else None

    def validate(self, attrs):
        for key in ("caption", "credit", "consent_note"):
            if isinstance(attrs.get(key), str):
                attrs[key] = attrs[key].strip()
        inst = self.instance
        store = attrs.get("show_in_store", inst.show_in_store if inst else False)
        consent = attrs.get("consent_store", inst.consent_store if inst else False)
        if store and not consent:
            raise serializers.ValidationError("Só vai para a loja com autorização de uso de imagem na loja.")
        if inst and inst.source == CommunityMedia.Source.SUBSCRIBER:
            # A autorização do assinante é dele: a equipe pode só retirar, nunca dar no lugar dele.
            for key in ("consent_store", "consent_social"):
                if attrs.get(key) and not getattr(inst, key):
                    raise serializers.ValidationError("A autorização de uso de imagem do assinante só pode ser dada por ele.")
        return attrs


class CommunityMediaViewSet(viewsets.ModelViewSet):
    serializer_class = AdminMediaSerializer
    http_method_names = ["get", "post", "patch", "delete", "head", "options"]
    parser_classes = [parsers.JSONParser, parsers.MultiPartParser, parsers.FormParser]

    def get_queryset(self):
        qs = (CommunityMedia.objects.select_related("customer", "dog", "reviewed_by")
              .annotate(likes_count=Count("likes")))
        status = self.request.query_params.get("status")
        if status:
            qs = qs.filter(status=status)
        return qs

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        require_role(request.user, *(VIEW_ROLES if request.method in ("GET", "HEAD", "OPTIONS") else EDIT_ROLES))

    def list(self, request, *args, **kwargs):
        qs = self.get_queryset()
        counts = {s: CommunityMedia.objects.filter(status=s).count() for s, _ in CommunityMedia.Status.choices}
        return Response({"counts": counts, "ffmpeg": services.ffmpeg_available(),
                         "limits": {"video_seconds": services.VIDEO_MAX_SECONDS,
                                    "video_mb": (services.VIDEO_MAX_BYTES if services.ffmpeg_available()
                                                 else services.VIDEO_MAX_BYTES_NO_FFMPEG) // (1024 * 1024),
                                    "photo_mb": services.PHOTO_MAX_BYTES // (1024 * 1024),
                                    "store_limit": services.STORE_LIMIT},
                         "items": self.get_serializer(qs, many=True).data})

    def create(self, request, *args, **kwargs):
        """Envio da equipe: multipart com `file`, legenda, assinatura e a autorização do tutor."""
        f = request.FILES.get("file")
        if not f:
            raise DomainError("Escolha uma foto ou um vídeo.")
        consent_store = _bool(request.data.get("consent_store"))
        if not consent_store:
            raise DomainError("Confirme que o tutor autorizou o uso da imagem na loja.")
        show = _bool(request.data.get("show_in_store", "1"))
        media = CommunityMedia(
            source=CommunityMedia.Source.TEAM, status=CommunityMedia.Status.APPROVED,
            caption=(request.data.get("caption") or "").strip()[:120],
            credit=(request.data.get("credit") or "").strip()[:60],
            show_in_store=show, position=services.next_position(),
            reviewed_by=request.user, reviewed_at=timezone.now(),
            consent_accepted_at=timezone.now(), consent_version=TEAM_CONSENT_VERSION, consent_store=True,
            consent_social=_bool(request.data.get("consent_social")),
            consent_note=(request.data.get("consent_note") or "").strip()[:200],
            **services.framing_from(request.data),
        )
        with transaction.atomic():
            services.save_upload(media, f)
            audit(request.user, "community_media_created", media, changes={"kind": media.kind, "show_in_store": show})
        return Response(self.get_serializer(media).data, status=201)

    def perform_update(self, serializer):
        media = serializer.save()
        audit(self.request.user, "community_media_changed", media, changes=dict(self.request.data))

    def perform_destroy(self, instance):
        audit(self.request.user, "community_media_deleted", instance)
        services.delete_files(instance)
        instance.delete()

    def _review(self, request, status: str, **extra):
        media = self.get_object()
        media.status = status
        media.reviewed_by = request.user
        media.reviewed_at = timezone.now()
        for k, v in extra.items():
            setattr(media, k, v)
        media.save()
        audit(request.user, f"community_media_{status}", media, changes=extra or None)
        from apps.notifications.services import community_reviewed

        community_reviewed(media)  # avisa o assinante (só envios dele, só aprovada/recusada)
        return Response(self.get_serializer(media).data)

    @action(detail=True, methods=["post"])
    def approve(self, request, pk=None):
        """Aprova. {"show_in_store": true} já coloca no carrossel (se houver autorização para a loja)."""
        media = self.get_object()
        show = _bool(request.data.get("show_in_store")) and media.consent_store
        return self._review(request, CommunityMedia.Status.APPROVED, rejection_reason="",
                            show_in_store=show, position=services.next_position() if show else media.position)

    @action(detail=True, methods=["post"])
    def reject(self, request, pk=None):
        reason = (request.data.get("reason") or "").strip()[:240]
        return self._review(request, CommunityMedia.Status.REJECTED, rejection_reason=reason, show_in_store=False)

    @action(detail=True, methods=["post"])
    def archive(self, request, pk=None):
        return self._review(request, CommunityMedia.Status.ARCHIVED, show_in_store=False)

    @action(detail=True, methods=["post"], url_path="retry")
    def retry(self, request, pk=None):
        media = self.get_object()
        if media.processing != CommunityMedia.Processing.FAILED or media.kind != CommunityMedia.Kind.VIDEO:
            raise DomainError("Só dá para tentar de novo um vídeo que falhou.")
        media.processing = CommunityMedia.Processing.PROCESSING
        media.processing_error = ""
        media.save(update_fields=["processing", "processing_error", "updated_at"])
        transaction.on_commit(lambda: services.start_processing(media.pk))
        return Response(self.get_serializer(media).data)

    @action(detail=False, methods=["post"], url_path="order")
    def order(self, request):
        """Nova ordem do carrossel: {"ids": [...]} com as mídias marcadas para a loja, a primeira aparece primeiro."""
        try:
            ids = [int(x) for x in request.data.get("ids") or []]
        except (TypeError, ValueError):
            raise DomainError("Ordem inválida.")
        items = {m.pk: m for m in CommunityMedia.objects.filter(pk__in=ids)}
        if len(items) != len(ids):
            raise DomainError("A ordem tem itens que não existem mais. Recarregue a página.")
        with transaction.atomic():
            for pos, pk in enumerate(ids):
                if items[pk].position != pos:
                    items[pk].position = pos
                    items[pk].save(update_fields=["position"])
        if ids:
            audit(request.user, "community_media_reordered", items[ids[0]], changes={"ids": ids})
        return self.list(request)
