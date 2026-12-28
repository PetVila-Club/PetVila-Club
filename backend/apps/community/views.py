"""Leitura pública: o carrossel "É sobre viver junto" da home da loja."""

from rest_framework import permissions, serializers
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.response import Response

from .models import CommunityMedia
from .services import public_media


class PublicMediaSerializer(serializers.ModelSerializer):
    url = serializers.SerializerMethodField()
    poster = serializers.SerializerMethodField()

    class Meta:
        model = CommunityMedia
        fields = ["id", "kind", "url", "poster", "caption", "credit", "width", "height",
                  "fit", "focus_x", "focus_y"]

    def get_url(self, obj):
        return obj.file.url if obj.file else ""

    def get_poster(self, obj):
        return obj.poster.url if obj.poster else ""


@api_view(["GET"])
@authentication_classes([])
@permission_classes([permissions.AllowAny])
def store_media(request):
    """Fotos e vídeos aprovados, marcados para a loja e com autorização de uso de imagem. ?placement=home"""
    placement = request.query_params.get("placement") or "home"
    return Response({"placement": placement, "items": PublicMediaSerializer(public_media(placement), many=True).data})
