"""Limpa o que sobrou dos testes e ainda aparece na Visão geral do /admin.

    python manage.py limpar_teste                       # só mostra o que faria
    python manage.py limpar_teste --conta email@x.com   # inclui as compras de teste dessa conta (equipe ou cliente)
    python manage.py limpar_teste --alertas 7,8,9       # inclui alertas escolhidos (ex.: cobrança desconhecida)
    ... --confirmar                                     # aplica

Sempre fecha os alertas abertos cujo registro de origem já foi excluído. Nada de dinheiro real sai: com o Asaas em
produção, cobrança paga que não seja simulada bloqueia a limpeza da conta.
"""

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from apps.core.exceptions import DomainError
from apps.core.models import OperationalAlert

from apps.backoffice import test_cleanup
from apps.backoffice.purge import CONFIRM_WORD


class Command(BaseCommand):
    help = "Limpa compras de teste de uma conta e fecha alertas de dados de teste já excluídos."

    def add_arguments(self, parser):
        parser.add_argument("--conta", help="e-mail ou id da conta com compras de teste")
        parser.add_argument("--alertas", help="ids de alertas a marcar como resolvidos, separados por vírgula")
        parser.add_argument("--confirmar", action="store_true", help="aplica (sem isso, só mostra)")

    def handle(self, *args, conta=None, alertas=None, confirmar=False, **opts):
        apply = confirmar
        self.stdout.write("== APLICANDO ==" if apply else "== PRÉVIA (nada muda; rode de novo com --confirmar) ==")

        user = None
        if conta:
            User = get_user_model()
            user = (User.objects.filter(pk=int(conta)).first() if conta.isdigit()
                    else User.objects.filter(email__iexact=conta).first())
            if user is None:
                raise CommandError(f"Conta {conta} não encontrada.")
            info = test_cleanup.account_purchases_preview(user)
            self.stdout.write(f"Compras da conta {user.pk} ({user.email}): {info['groups'] or 'nenhuma'}")
            for b in info["blockers"]:
                self.stdout.write(self.style.ERROR(f"BLOQUEADO: {b}"))
            if apply and not info["blockers"]:
                try:
                    res = test_cleanup.purge_account_purchases(user, None, CONFIRM_WORD)
                except DomainError as exc:
                    raise CommandError(str(exc)) from exc
                self.stdout.write(self.style.SUCCESS(f"Excluído: {res['removed']} (cópia nº {res.get('snapshot_id')})"))

        chosen = []
        if alertas:
            ids = [int(x) for x in alertas.replace(" ", "").split(",") if x]
            chosen = list(OperationalAlert.objects.filter(pk__in=ids).exclude(status="resolved"))
            for a in chosen:
                self.stdout.write(f"Alerta escolhido {a.pk}: {a.title}")
        orphans = test_cleanup.orphan_alerts()
        for a in orphans:
            self.stdout.write(f"Alerta sem origem {a.pk}: {a.title}")
        if apply:
            done = test_cleanup.resolve_alerts(chosen, None, "Resolvido na limpeza dos dados de teste.")
            done += test_cleanup.close_orphan_alerts()
            self.stdout.write(self.style.SUCCESS(f"Alertas resolvidos: {sorted(set(done))}"))
        left = OperationalAlert.objects.exclude(status="resolved").count()
        self.stdout.write(f"Alertas abertos {'agora' if apply else 'hoje'}: {left}")
