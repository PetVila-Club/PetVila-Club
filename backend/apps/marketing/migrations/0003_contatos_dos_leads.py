"""Leva os leads das campanhas (QR) que já existem para o CRM central: um contato por e-mail, com o histórico."""

from django.db import migrations


def forwards(apps, schema_editor):
    Lead = apps.get_model("marketing", "Lead")
    Contact = apps.get_model("marketing", "Contact")
    ContactEvent = apps.get_model("marketing", "ContactEvent")
    for lead in Lead.objects.order_by("created_at", "pk"):
        email = (lead.email or "").strip().lower()
        if not email:
            continue
        contact = Contact.objects.filter(email=email).first()
        if contact is None:
            contact = Contact.objects.create(
                email=email, name=lead.name[:160], phone="".join(ch for ch in lead.phone or "" if ch.isdigit())[-11:],
                interests=["store"], first_seen_at=lead.created_at, first_source="campanha-qr",
                first_campaign_id=lead.campaign_id, last_seen_at=lead.created_at,
                email_opt_in=lead.email_opt_in, email_opt_in_at=lead.consented_at if lead.email_opt_in else None,
                whatsapp_opt_in=lead.whatsapp_opt_in,
                whatsapp_opt_in_at=lead.consented_at if lead.whatsapp_opt_in else None,
                privacy_version=lead.consent_version, privacy_text=lead.consent_text,
                privacy_accepted_at=lead.consented_at, user_id=lead.user_id,
            )
        else:
            contact.email_opt_in = contact.email_opt_in or lead.email_opt_in
            contact.whatsapp_opt_in = contact.whatsapp_opt_in or lead.whatsapp_opt_in
            contact.last_seen_at = max(filter(None, [contact.last_seen_at, lead.created_at]))
            contact.save()
        Lead.objects.filter(pk=lead.pk).update(contact=contact)
        ContactEvent.objects.get_or_create(
            dedupe_key=f"lead:{lead.pk}",
            defaults=dict(contact=contact, kind="campaign_lead", source="campanha-qr", campaign_id=lead.campaign_id,
                          created_at=lead.created_at, data={"lead_id": lead.pk}),
        )


class Migration(migrations.Migration):
    dependencies = [("marketing", "0002_crm_central")]
    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
