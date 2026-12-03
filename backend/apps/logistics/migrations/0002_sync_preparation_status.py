from django.db import migrations


def sync_preparation(apps, schema_editor):
    Shipment = apps.get_model("logistics", "Shipment")
    Order = apps.get_model("orders", "Order")
    Cycle = apps.get_model("subscriptions", "Cycle")
    alias = schema_editor.connection.alias
    shipments = Shipment.objects.using(alias).filter(resend_of__isnull=True, status__in=["picking", "divergent", "checked"])
    Order.objects.using(alias).filter(pk__in=shipments.values("order_id"), status="paid").update(status="fulfilling")
    Cycle.objects.using(alias).filter(pk__in=shipments.values("cycle_id"), status__in=["reserved", "approved"]).update(status="picking")


class Migration(migrations.Migration):
    dependencies = [("logistics", "0001_initial"), ("orders", "0004_cupom_no_pedido"), ("subscriptions", "0003_troca_de_box")]
    operations = [migrations.RunPython(sync_preparation, migrations.RunPython.noop)]
