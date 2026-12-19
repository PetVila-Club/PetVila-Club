"""Vagas por box (pedido do Felipe, 19/12/2026): cada box tem o seu limite; o limite geral sai."""

import django.db.models.deletion
from django.db import migrations, models


def copiar_limite(apps, schema_editor):
    """Cada box começa com o limite geral que existia (50 de homologação); o Felipe ajusta box a box no /admin."""
    ClubAdmission = apps.get_model("subscriptions", "ClubAdmission")
    PlanAdmission = apps.get_model("subscriptions", "PlanAdmission")
    Plan = apps.get_model("plans", "Plan")
    cfg = ClubAdmission.objects.filter(pk=1).first()
    limit = cfg.limit if cfg is not None else 50
    for plan in Plan.objects.all():
        PlanAdmission.objects.get_or_create(plan=plan, defaults={"limit": limit})


class Migration(migrations.Migration):

    dependencies = [
        ("plans", "0006_modalidades_fora_da_loja"),
        ("subscriptions", "0009_vagas_existentes"),
    ]

    operations = [
        migrations.CreateModel(
            name="PlanAdmission",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                (
                    "limit",
                    models.PositiveIntegerField(
                        default=50, verbose_name="limite de vagas"
                    ),
                ),
                (
                    "sold_out_at",
                    models.DateTimeField(
                        blank=True,
                        help_text="Registro de quando as confirmadas chegaram ao limite.",
                        null=True,
                        verbose_name="esgotou em",
                    ),
                ),
                (
                    "updated_at",
                    models.DateTimeField(auto_now=True, verbose_name="alterado em"),
                ),
                (
                    "plan",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="admission",
                        to="plans.plan",
                        verbose_name="box",
                    ),
                ),
            ],
            options={
                "verbose_name": "vagas do box",
                "verbose_name_plural": "vagas dos boxes",
            },
        ),
        migrations.RunPython(copiar_limite, migrations.RunPython.noop),
        migrations.RemoveField(
            model_name="clubadmission",
            name="limit",
        ),
        migrations.RemoveField(
            model_name="clubadmission",
            name="sold_out_at",
        ),
    ]
