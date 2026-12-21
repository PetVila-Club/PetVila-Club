"""Relatório SÓ LEITURA: produtos com preço abaixo do custo e produtos sem custo (PDR Precificação, fase 1).

Mostra o que a validação nova passa a bloquear na próxima edição de preço. Não altera nada.

    python manage.py precos_abaixo_do_custo [--json]
"""

import json

from django.core.management.base import BaseCommand

from apps.backoffice.product_pricing import PRICE_KEYS, below_cost
from apps.catalog.models import SKU


class Command(BaseCommand):
    help = "Lista (sem alterar) preços abaixo do custo e produtos sem custo."

    def add_arguments(self, parser):
        parser.add_argument("--json", action="store_true", help="saída em JSON")

    def handle(self, *args, **opts):
        below, no_cost = [], []
        qs = (SKU.objects.select_related("product").filter(is_active=True, price_cents__gt=0)
              .order_by("product__name", "code"))
        for sku in qs:
            row = {"sku_id": sku.pk, "code": sku.code, "name": sku.display_name, "cost_cents": sku.cost_cents,
                   "price_cents": sku.price_cents, "member_price_cents": sku.member_price_cents,
                   "promo_price_cents": sku.promo_price_cents, "product_active": sku.product.is_active}
            if not sku.cost_cents:
                no_cost.append(row)
                continue
            hits = below_cost({k: getattr(sku, k) for k in PRICE_KEYS}, sku.cost_cents,
                              recurring=sku.product.is_recurring_food)
            if hits:
                below.append({**row, "below": [{"key": h["key"], "price_cents": h["price_cents"]} for h in hits]})
        if opts["json"]:
            self.stdout.write(json.dumps({"below_cost": below, "without_cost": no_cost}, ensure_ascii=False))
            return
        money = lambda c: "—" if c is None else f"{c / 100:.2f}".replace(".", ",")  # noqa: E731
        self.stdout.write(f"Abaixo do custo: {len(below)} produto(s)")
        for r in below:
            hits = ", ".join(f"{h['key']} {money(h['price_cents'])}" for h in r["below"])
            self.stdout.write(f"  {r['code']} {r['name']}: custo {money(r['cost_cents'])} | {hits}")
        self.stdout.write(f"Sem custo cadastrado: {len(no_cost)} produto(s)")
        for r in no_cost:
            self.stdout.write(f"  {r['code']} {r['name']}: preço {money(r['price_cents'])}")
