import re
from getpass import getpass

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from apps.whatsapp import client


class Command(BaseCommand):
    help = "Ativa o número na API do WhatsApp e liga os avisos da conta ao app. Rodar uma vez, na configuração."

    def handle(self, *args, **options):
        missing = client.missing_config()
        if not settings.WHATSAPP_BUSINESS_ACCOUNT_ID:
            missing.append("WHATSAPP_BUSINESS_ACCOUNT_ID")
        if missing:
            raise CommandError("Falta preencher no .env: " + ", ".join(missing))
        pin = getpass("PIN de 6 dígitos para o número: ").strip()
        if not re.fullmatch(r"\d{6}", pin):
            raise CommandError("O PIN precisa ter 6 dígitos.")
        try:
            client.register_number(pin)
            self.stdout.write("Número ativado na API.")
            client.subscribe_app()
        except client.WhatsAppError as exc:
            raise CommandError(str(exc)) from None
        self.stdout.write("Avisos ligados ao app. Pronto.")
