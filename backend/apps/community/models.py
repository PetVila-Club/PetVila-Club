"""Fotos e vídeos de pets da comunidade PetVila.

Um modelo só para tudo que for mostrado: o que a equipe envia pelo /admin e o que o assinante envia pela Minha Vila
(este entra pendente e passa por moderação). A loja só mostra o que está aprovado, marcado para a store e com
autorização de uso de imagem na loja.
"""

from django.conf import settings
from django.core.validators import MaxValueValidator
from django.db import models

from apps.core.models import TimeStampedModel


class CommunityMedia(TimeStampedModel):
    class Kind(models.TextChoices):
        PHOTO = "photo", "Foto"
        VIDEO = "video", "Vídeo"

    class Source(models.TextChoices):
        SUBSCRIBER = "subscriber", "Assinante"
        TEAM = "team", "Equipe PetVila"

    class Status(models.TextChoices):
        PENDING = "pending", "Para aprovar"
        APPROVED = "approved", "Aprovada"
        REJECTED = "rejected", "Recusada"
        ARCHIVED = "archived", "Arquivada"

    class Processing(models.TextChoices):
        READY = "ready", "Pronto"
        PROCESSING = "processing", "Comprimindo"
        FAILED = "failed", "Falhou"

    class Fit(models.TextChoices):
        AUTO = "auto", "Automático"
        COVER = "cover", "Preenche a moldura"
        CONTAIN = "contain", "Foto inteira"

    customer = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.CASCADE,
                                 related_name="community_media", verbose_name="cliente")
    dog = models.ForeignKey("pets.Dog", null=True, blank=True, on_delete=models.SET_NULL, related_name="community_media",
                            verbose_name="cão")
    kind = models.CharField("tipo", max_length=10, choices=Kind.choices, default=Kind.PHOTO)
    file = models.FileField("arquivo", upload_to="community/", max_length=255)
    poster = models.ImageField("capa do vídeo", upload_to="community/", blank=True, max_length=255)
    caption = models.CharField("legenda", max_length=120, blank=True)
    credit = models.CharField("assinatura", max_length=60, blank=True, help_text="Ex.: Thor e Ana. Aparece na moldura.")
    source = models.CharField("origem", max_length=12, choices=Source.choices, default=Source.TEAM)
    status = models.CharField("situação", max_length=10, choices=Status.choices, default=Status.PENDING)
    rejection_reason = models.CharField("motivo da recusa", max_length=240, blank=True)
    show_in_store = models.BooleanField("exibir no carrossel da loja", default=False)
    position = models.PositiveIntegerField("ordem", default=0)
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                    related_name="+", verbose_name="revisado por")
    reviewed_at = models.DateTimeField("revisado em", null=True, blank=True)
    # Autorização de uso de imagem (LGPD): quem enviou aceitou o termo nesta versão, nesta data.
    consent_accepted_at = models.DateTimeField("autorização aceita em", null=True, blank=True)
    consent_version = models.CharField("versão do termo", max_length=20, blank=True)
    consent_store = models.BooleanField("autoriza uso na loja", default=False)
    consent_social = models.BooleanField("autoriza uso nas redes sociais", default=False)
    consent_note = models.CharField("como a autorização foi dada", max_length=200, blank=True,
                                    help_text="Para envios da equipe. Ex.: autorizou por WhatsApp em 12/12.")
    # Processamento (vídeo é comprimido depois do envio; foto é reduzida na hora).
    processing = models.CharField("processamento", max_length=12, choices=Processing.choices, default=Processing.READY)
    processing_error = models.CharField("erro do processamento", max_length=240, blank=True)
    width = models.PositiveIntegerField("largura", null=True, blank=True)
    height = models.PositiveIntegerField("altura", null=True, blank=True)
    # Enquadramento na moldura do carrossel. O arquivo nunca é cortado: a loja só muda a parte que mostra.
    fit = models.CharField("encaixe na moldura", max_length=10, choices=Fit.choices, default=Fit.AUTO,
                           help_text="Automático: preenche a moldura, menos foto muito alta, que aparece inteira.")
    focus_x = models.PositiveSmallIntegerField("foco horizontal (%)", default=50, validators=[MaxValueValidator(100)])
    focus_y = models.PositiveSmallIntegerField("foco vertical (%)", default=50, validators=[MaxValueValidator(100)])
    duration_seconds = models.DecimalField("duração (s)", max_digits=6, decimal_places=2, null=True, blank=True)
    size_bytes = models.PositiveBigIntegerField("tamanho (bytes)", null=True, blank=True)

    class Meta:
        verbose_name = "foto ou vídeo da comunidade"
        verbose_name_plural = "fotos e vídeos da comunidade"
        ordering = ["position", "-created_at"]
        indexes = [models.Index(fields=["status", "show_in_store", "position"])]

    def __str__(self):
        return f"{self.get_kind_display()} #{self.pk} ({self.credit or self.get_source_display()})"

    @property
    def is_public(self) -> bool:
        """Regra única de exibição na loja."""
        return (self.status == self.Status.APPROVED and self.show_in_store and self.consent_store
                and self.processing == self.Processing.READY and bool(self.file))


class CommunityLike(models.Model):
    """Curtida de um cliente numa foto do Mural da Vila (uma por pessoa)."""

    media = models.ForeignKey(CommunityMedia, on_delete=models.CASCADE, related_name="likes", verbose_name="foto")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="community_likes",
                             verbose_name="cliente")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "curtida"
        verbose_name_plural = "curtidas"
        constraints = [models.UniqueConstraint(fields=["media", "user"], name="community_like_unique")]
