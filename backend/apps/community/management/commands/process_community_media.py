"""Comprime um vídeo da comunidade (chamado logo após o envio) ou os que ficaram parados."""

from django.core.management.base import BaseCommand

from apps.community.services import process_video, retry_stuck


class Command(BaseCommand):
    help = "Comprime vídeos enviados para a comunidade (ffmpeg)."

    def add_arguments(self, parser):
        parser.add_argument("--id", type=int, help="Só este vídeo")

    def handle(self, *args, **options):
        if options.get("id"):
            media = process_video(options["id"])
            self.stdout.write(f"vídeo {options['id']}: {media.processing if media else 'não encontrado'}")
        else:
            self.stdout.write(f"vídeos reprocessados={retry_stuck()}")
