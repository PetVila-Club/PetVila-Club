"""Ração recorrente deixa de ser item do menu e vira opção do pedido.

Toda ração (seca, úmida e refeição natural) passa a poder virar pedido recorrente mensal no carrinho.
Recorrências já contratadas não mudam: continuam com o SKU, a quantidade e o valor aceitos.
"""

from django.db import migrations, models

FOOD_SECTIONS = ["racao-seca", "racao-umida", "refeicao-natural"]


def mark_food(apps, schema_editor):
    Product = apps.get_model("catalog", "Product")
    Product.objects.filter(store_category__slug__in=FOOD_SECTIONS).update(is_recurring_food=True)


class Migration(migrations.Migration):

    dependencies = [
        ("catalog", "0005_fotos_do_produto"),
    ]

    operations = [
        migrations.AlterField(
            model_name="product",
            name="is_recurring_food",
            field=models.BooleanField(
                default=False,
                help_text="Ração: ao pôr no carrinho, o cliente escolhe receber todo mês com o desconto de recorrência.",
                verbose_name="pode virar pedido recorrente",
            ),
        ),
        migrations.RunPython(mark_food, migrations.RunPython.noop),
    ]
