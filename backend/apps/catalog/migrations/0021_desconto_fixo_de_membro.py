from django.db import migrations, models


def keep_typed_prices(apps, schema_editor):
    """Preço de membro que já existe foi digitado: fica fora da regra até o gestor escolher trocar no /admin."""
    apps.get_model("catalog", "SKU").objects.filter(member_price_cents__isnull=False).update(member_price_auto=False)


class Migration(migrations.Migration):
    dependencies = [("catalog", "0020_sem_departamento_so_loja")]

    operations = [
        migrations.AddField(
            model_name="sku",
            name="member_price_auto",
            field=models.BooleanField(default=True, verbose_name="preço de assinante pela regra"),
        ),
        migrations.AlterField(
            model_name="category",
            name="member_discount_bp",
            field=models.PositiveIntegerField(blank=True, null=True, verbose_name="desconto de membro (bp)"),
        ),
        migrations.RunPython(keep_typed_prices, migrations.RunPython.noop, elidable=True),
    ]
