from django.core.management.base import BaseCommand

from apps.core.exceptions import DomainError
from apps.marketing.models import Contact
from apps.whatsapp import services


class Command(BaseCommand):
    help = "Responde uma conversa do WhatsApp ou manda as boas-vindas a um contato (aberto pelo próprio sistema)."

    def add_arguments(self, parser):
        parser.add_argument("--reply", type=int, metavar="CONVERSA")
        parser.add_argument("--welcome", type=int, metavar="CONTATO")

    def handle(self, *args, **options):
        if options["reply"]:
            services.reply(options["reply"])
        if options["welcome"]:
            contact = Contact.objects.filter(pk=options["welcome"]).first()
            if contact:
                try:
                    services.send_welcome(contact)
                except DomainError as exc:  # já recebeu, sem aceite ou envio desligado
                    self.stdout.write(exc.message)
