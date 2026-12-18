"""Cria (em rascunho, sob demanda) o catálogo inicial de rações. Idempotente; não publica nada."""

from django.core.management.base import BaseCommand

from apps.catalog.food_catalog import import_initial_catalog


class Command(BaseCommand):
    help = "Importa o catálogo inicial de rações (31 fórmulas, 38 pesos) como rascunho e sob demanda."

    def handle(self, *args, **options):
        result = import_initial_catalog()
        self.stdout.write(self.style.SUCCESS(
            f"Fórmulas criadas: {result['products_created']} de {result['products_total']}; "
            f"pesos criados: {result['skus_created']} de {result['skus_total']}."))
