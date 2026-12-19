"""Registra as vagas dos boxes que já existem quando o controle de vagas é criado.

Box ativo, inadimplente ou pausado: vaga confirmada (marcada como anterior ao controle; o /admin decide se conta).
Box aguardando o 1º pagamento: reserva válida por 48 h, para não perder a vaga de quem está pagando agora.
O modo começa em "Sem controle": a loja continua vendendo como antes até o gestor mudar no /admin.
"""

from datetime import timedelta

from django.db import migrations
from django.utils import timezone


def forwards(apps, schema_editor):
    Subscription = apps.get_model("subscriptions", "Subscription")
    AdmissionSlot = apps.get_model("subscriptions", "AdmissionSlot")
    ClubAdmission = apps.get_model("subscriptions", "ClubAdmission")
    ClubAdmission.objects.get_or_create(pk=1)
    now = timezone.now()
    kits = Subscription.objects.filter(kind="kit", admission_slot__isnull=True)
    for sub in kits.filter(status__in=["active", "past_due", "paused"]):
        AdmissionSlot.objects.create(subscription=sub, status="confirmed", confirmed_at=sub.started_at or now,
                                     preexisting=True)
    for sub in kits.filter(status="pending"):
        AdmissionSlot.objects.create(subscription=sub, status="reserved", expires_at=now + timedelta(hours=48),
                                     preexisting=True)


class Migration(migrations.Migration):
    dependencies = [("subscriptions", "0008_vagas_do_club")]
    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
