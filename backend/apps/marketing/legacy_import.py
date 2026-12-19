"""Importação da base da landing (planilha "Primeiros da Vila") para o CRM central. PDR RF-11.

- Idempotente: cada linha da planilha vira um evento com chave "legacy-sheet:<id>"; reexecutar não duplica.
- Dry-run: faz tudo numa transação e desfaz no fim; o relatório é o mesmo da execução real.
- Categorias do relatório não se sobrepõem e somam o total da origem:
  created (contato novo) + updated (e-mail já existia no CRM ou repetido na planilha) + already_imported
  (linha importada antes) + invalid (sem e-mail válido) + skipped_test (só com --skip-discarded: linhas marcadas
  como 'descartado' no CRM antigo, como cadastros de teste).
- Não inventa nada: data original só quando a planilha tem uma data legível; sem opt-in de e-mail (a landing não
  pediu); opt-in de WhatsApp só onde foi marcado; o perfil do cão fica no evento, não vira cadastro de cão.
- Relatório sem dados pessoais: só contagens e ids de linha da planilha.
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from urllib import request as urlrequest

from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from . import crm
from .models import Contact, ContactEvent

SOURCE = "landing-primeiros-da-vila"
CATEGORIES = ("created", "updated", "already_imported", "invalid", "skipped_test")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class _DryRun(Exception):
    pass


def fetch_sheet(url: str, token: str, timeout: int = 30) -> list[dict]:
    """Lista as linhas pelo mesmo Apps Script que a landing usa (POST com token no corpo)."""
    body = json.dumps({"action": "list", "token": token}).encode()
    req = urlrequest.Request(url, data=body, headers={"content-type": "text/plain;charset=utf-8"}, method="POST")
    with urlrequest.urlopen(req, timeout=timeout) as res:  # noqa: S310 - URL do .env, não do usuário
        out = json.loads(res.read().decode("utf-8"))
    if not out.get("ok"):
        raise RuntimeError(f"planilha respondeu erro: {out.get('error') or 'desconhecido'}")
    return list(out.get("leads") or [])


def parse_when(value) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    dt = parse_datetime(text.replace("Z", "+00:00")) if "T" in text else None
    if dt is None:
        for fmt in ("%d/%m/%Y %H:%M:%S", "%d/%m/%Y %H:%M", "%d/%m/%Y"):
            try:
                dt = datetime.strptime(text, fmt)
                break
            except ValueError:
                continue
    if dt is None:
        return None
    if timezone.is_naive(dt):
        dt = timezone.make_aware(dt)
    return dt


def _plan(value) -> str:
    v = str(value or "").strip().lower()
    labels = {"vila happy": "happy", "vila essential": "essential", "vila care": "care", "ainda não sei": "undecided"}
    v = labels.get(v, v)
    return v if v in crm.PLANS else ""


def _heard_from(value) -> str:
    """Planilha guarda o texto ("Meu condomínio") ou o código ("condominio")."""
    v = str(value or "").strip()
    by_label = {label.lower(): code for code, label in crm.HEARD_FROM.items()}
    v = by_label.get(v.lower(), v.lower())
    return v if v in crm.HEARD_FROM else ""


def _yes(value) -> bool:
    return value is True or str(value or "").strip().lower() in ("sim", "true", "1", "yes")


def import_rows(rows: list[dict], *, dry_run: bool = True, skip_status: tuple[str, ...] = ()) -> dict:
    report = {k: 0 for k in CATEGORIES}
    report.update({"total": len(rows), "dry_run": dry_run, "invalid_rows": [], "skipped_rows": [],
                   "phone_conflict_rows": [], "date_unknown_rows": []})
    try:
        with transaction.atomic():
            for i, row in enumerate(rows, start=1):
                _import_row(row, i, report, skip_status)
            if dry_run:
                raise _DryRun
    except _DryRun:
        pass
    report["reconciled"] = sum(report[k] for k in CATEGORIES) == report["total"]
    return report


def _import_row(row: dict, index: int, report: dict, skip_status) -> None:
    ref = str(row.get("id") or "").strip() or f"linha-{index + 1}"
    key = f"legacy-sheet:{ref}"
    if ContactEvent.objects.filter(dedupe_key=key).exists():
        report["already_imported"] += 1
        return
    email = crm.normalize_email(row.get("email"))
    if not EMAIL_RE.match(email):
        report["invalid"] += 1
        report["invalid_rows"].append(ref)
        return
    if str(row.get("status") or "").strip().lower() in skip_status:
        report["skipped_test"] += 1
        report["skipped_rows"].append(ref)
        return
    when = parse_when(row.get("criado_em"))
    if when is None:
        report["date_unknown_rows"].append(ref)
    phone = crm.normalize_phone(row.get("whatsapp_e164") or row.get("whatsapp"))
    if phone and Contact.objects.filter(phone=phone).exclude(email=email).exists():
        report["phone_conflict_rows"].append(ref)  # não junta pessoas: fica para revisão no /admin
    utm = {k: str(row.get(k) or "") for k in crm.UTM_KEYS if row.get(k)}
    wa_opt = _yes(row.get("whatsapp_opt_in"))
    consent = (str(row.get("consentimento_versao") or ""), str(row.get("consentimento_texto") or "")) \
        if _yes(row.get("consentimento")) else None
    contact, created = crm.upsert_contact(
        email=email, name=str(row.get("nome") or ""), phone=phone, interests=[Contact.Interest.CLUB],
        plan=_plan(row.get("preferredPlan")), source=SOURCE, page=str(row.get("landing_page") or "")[:200],
        utm=utm, email_opt_in=False, whatsapp_opt_in=wa_opt, privacy=consent, seen_at=when,
        heard_from=_heard_from(row.get("origem")), heard_from_detail=str(row.get("origem_detalhe") or ""),
    )
    if wa_opt:
        opt_at = parse_when(row.get("whatsapp_opt_in_at"))
        if opt_at and contact.whatsapp_opt_in_at and opt_at < contact.whatsapp_opt_in_at:
            Contact.objects.filter(pk=contact.pk).update(whatsapp_opt_in_at=opt_at)
    if when is None and created:
        # Data original desconhecida: não fingimos que o cadastro é de hoje.
        Contact.objects.filter(pk=contact.pk).update(first_seen_at=None)
    dog = {k: row.get(k) for k in ("nome_cao", "porte", "idade_faixa", "nascimento", "cidade", "uf", "interesses")
           if row.get(k)}
    ContactEvent.objects.create(
        contact=contact, kind=ContactEvent.Kind.IMPORTED, source=SOURCE, page=str(row.get("landing_page") or "")[:200],
        dedupe_key=key, created_at=when or timezone.now(),
        data={"sheet_id": ref, "original_date_known": when is not None, "crm_status": row.get("status") or "",
              "crm_note": row.get("nota") or "", "cta": row.get("cta_origem") or "", "referrer": row.get("referrer") or "",
              "dog_profile": dog, "plan": _plan(row.get("preferredPlan"))},
    )
    report["created" if created else "updated"] += 1
