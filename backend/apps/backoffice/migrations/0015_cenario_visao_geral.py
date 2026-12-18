from django.db import migrations, models


def mark_latest(apps, schema_editor):
    # Quem já salvou cenário passa a ver o mais recente na Visão geral (dá para trocar ou voltar à base padrão).
    Scenario = apps.get_model("backoffice", "ProjectionScenario")
    latest = Scenario.objects.order_by("-updated_at").first()
    if latest:
        Scenario.objects.filter(pk=latest.pk).update(use_in_overview=True)


class Migration(migrations.Migration):

    dependencies = [
        ("backoffice", "0014_banner_secao_promocoes"),
    ]

    operations = [
        migrations.AddField(
            model_name="projectionscenario",
            name="use_in_overview",
            field=models.BooleanField(default=False, verbose_name="usar na visão geral"),
        ),
        migrations.RunPython(mark_latest, migrations.RunPython.noop),
    ]
