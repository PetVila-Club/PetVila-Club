"""Importa a base da landing (planilha) para o CRM central. Por padrão é só simulação (dry-run)."""

import json
import os

from django.core.management.base import BaseCommand, CommandError

from apps.marketing.legacy_import import CATEGORIES, fetch_sheet, import_rows


class Command(BaseCommand):
    help = ("Importa os leads da landing para o CRM. Sem --apply só simula e mostra o relatório. "
            "Fonte: --file (JSON exportado) ou a planilha (LEADS_SHEETS_URL e LEADS_SHEETS_TOKEN do ambiente).")

    def add_arguments(self, parser):
        parser.add_argument("--file", help="JSON com a lista de linhas (ou {leads: [...]}), para teste ou backup")
        parser.add_argument("--apply", action="store_true", help="Grava de verdade (sem isto é dry-run)")
        parser.add_argument("--skip-discarded", action="store_true",
                            help="Não importa as linhas marcadas como 'descartado' no CRM da landing (ex.: testes)")
        parser.add_argument("--json", action="store_true", help="Relatório em JSON")

    def handle(self, *args, **opts):
        if opts["file"]:
            with open(opts["file"], encoding="utf-8") as fh:
                data = json.load(fh)
            rows = data.get("leads", data) if isinstance(data, dict) else data
        else:
            url, token = os.environ.get("LEADS_SHEETS_URL", ""), os.environ.get("LEADS_SHEETS_TOKEN", "")
            if not url or not token:
                raise CommandError("Sem --file e sem LEADS_SHEETS_URL/LEADS_SHEETS_TOKEN no ambiente.")
            rows = fetch_sheet(url, token)
        if not isinstance(rows, list):
            raise CommandError("Formato inesperado: esperava uma lista de linhas.")
        report = import_rows(rows, dry_run=not opts["apply"],
                             skip_status=("descartado",) if opts["skip_discarded"] else ())
        if opts["json"]:
            self.stdout.write(json.dumps(report, ensure_ascii=False, indent=2))
            return
        mode = "SIMULAÇÃO (nada gravado)" if report["dry_run"] else "IMPORTAÇÃO GRAVADA"
        self.stdout.write(f"{mode}: {report['total']} linhas na origem")
        labels = {"created": "contatos novos", "updated": "já existiam (atualizados, sem perder nada)",
                  "already_imported": "já importadas antes", "invalid": "sem e-mail válido",
                  "skipped_test": "descartadas no CRM antigo (testes)"}
        for k in CATEGORIES:
            self.stdout.write(f"  {labels[k]}: {report[k]}")
        self.stdout.write(f"  conferência: {'OK, soma bate' if report['reconciled'] else 'NÃO BATE'}")
        for key, label in (("invalid_rows", "linhas inválidas"), ("skipped_rows", "linhas descartadas"),
                           ("phone_conflict_rows", "mesmo WhatsApp com outro e-mail (revisar)"),
                           ("date_unknown_rows", "sem data original legível")):
            if report[key]:
                self.stdout.write(f"  {label}: {', '.join(report[key][:50])}")
