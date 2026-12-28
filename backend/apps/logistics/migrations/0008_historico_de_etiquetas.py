from django.db import migrations


def forwards(apps, schema_editor):
    """Etiquetas já compradas ganham a linha no histórico. Os campos da expedição não mudam."""
    Shipment = apps.get_model("logistics", "Shipment")
    Label = apps.get_model("logistics", "ShipmentLabel")
    for s in Shipment.objects.filter(label_provider="melhorenvio").exclude(label_external_id=""):
        if s.label_external_status in ("canceled", "cancelled"):
            continue
        Label.objects.get_or_create(external_id=s.label_external_id, defaults={
            "shipment": s, "external_status": s.label_external_status, "service_id": s.label_service_id,
            "carrier": s.carrier, "service": s.service, "cost_cents": s.label_cost_cents or 0,
            "commercial": s.label_commercial, "tracking_code": s.tracking_code, "tracking_url": s.tracking_url,
            "print_url": s.label_print_url, "issued_at": s.label_registered_at, "paid_at": s.label_registered_at})


class Migration(migrations.Migration):
    dependencies = [("logistics", "0007_embalagens_volumes_etiquetas")]
    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
