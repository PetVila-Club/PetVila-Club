"""Simula (padrão) ou aplica a categoria única. A aplicação normal é automática na subida (setup_boxes v3)."""

import json

from django.core.management.base import BaseCommand

from apps.catalog.unify import unify_categories


class Command(BaseCommand):
    help = "Mostra para onde vai cada produto na categoria única. Use --aplicar para gravar."

    def add_arguments(self, parser):
        parser.add_argument("--aplicar", action="store_true", help="Grava (sem isso, só simula e desfaz).")
        parser.add_argument("--forcar", action="store_true",
                            help="Aplica de novo mesmo já aplicada (regrava a partir do menu antigo; cuidado).")

    def handle(self, *args, **options):
        result = unify_categories(dry_run=not options["aplicar"], force=options["forcar"] or not options["aplicar"])
        self.stdout.write(json.dumps(result, ensure_ascii=False, indent=2))
        self.stdout.write("Aplicado." if options["aplicar"] else "Simulação: nada foi gravado.")
