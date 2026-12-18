"""Visão geral do Financeiro e histórico unificado (Financeiro, etapa 6).

A visão geral junta o que as outras abas já calculam, sem conta nova: o realizado vem do DRE (month_result),
a projeção vem do simulador com as premissas reais de hoje, e os alertas vêm da precificação. Realizado e
projetado ficam sempre separados.
"""

from __future__ import annotations

from django.utils import timezone

from apps.core.models import AuditLog

from . import finance

PRICE_ACTIONS = {
    "sku_price_changed": "Preço de produto alterado",
    "price_proposal_created": "Proposta de preço criada",
    "price_proposal_review": "Proposta enviada para revisão",
    "price_proposal_approve": "Proposta aprovada",
    "price_proposal_reject": "Proposta recusada",
    "price_proposal_archive": "Proposta arquivada",
    "price_proposal_publish": "Proposta publicada",
    "offer_created": "Oferta de box criada",
    "offer_submitted_for_review": "Oferta enviada para revisão",
    "offer_approved": "Oferta aprovada",
    "offer_published": "Oferta publicada",
    "offer_archived": "Oferta arquivada",
    "plan_margin_target_changed": "Meta de margem dos boxes",
    "store_margin_targets_changed": "Metas de margem da loja",
}


def _lines(r: dict) -> dict:
    return {line["key"]: line["value_cents"] for line in r["lines"]}


def _realized(r: dict) -> dict:
    lines = _lines(r)
    gross = lines["gross"]
    return {
        "month": r["month"], "revenue_cents": gross, "contribution_cents": lines["contribution"],
        "result_cents": lines["result"], "contribution_margin": round(lines["contribution"] / gross, 4) if gross else None,
        "result_margin": round(lines["result"] / gross, 4) if gross else None,
        "centers": [{"key": c["key"], "label": c["label"], "revenue_cents": c["revenue_cents"],
                     "result_cents": c["result_after_allocation_cents"]} for c in r.get("centers") or []],
        "reconciles": (r.get("corporate") or {}).get("reconciles", True),
        "counts": r["counts"],
    }


BASE_NOTE = ("Simulador com as premissas reais de hoje (assinantes, churn, novos por mês, custos). "
             "Não é resultado realizado.")


def _base_inputs() -> dict:
    inputs = finance.projection_defaults()
    # Na base padrão a loja entra pela média real dos últimos 3 meses (store_revenue_cents), não pelas premissas
    # detalhadas do Simulador, que usam referências sem histórico.
    inputs.pop("store", None)
    return inputs


def _projected(last_month) -> dict:
    """Próximos 3 meses. Usa o cenário salvo marcado para a Visão geral; sem cenário marcado, a base padrão."""
    from apps.core.exceptions import DomainError

    from . import simulator
    from .models import ProjectionScenario

    scenario = ProjectionScenario.objects.filter(use_in_overview=True).order_by("-updated_at").first()
    source = {"kind": "base", "scenario_id": None, "scenario_name": None}
    note = BASE_NOTE
    proj = None
    if scenario:
        # O cenário vale como foi salvo no Simulador (inclusive as premissas da loja), só com horizonte de 3 meses.
        try:
            proj = simulator.run({**scenario.inputs, "horizon_months": 3})
            source = {"kind": "scenario", "scenario_id": scenario.id, "scenario_name": scenario.name}
            note = (f"Premissas do cenário salvo \"{scenario.name}\" (Simulador). Não é resultado realizado.")
        except (DomainError, KeyError, TypeError, ValueError):
            note = (f"O cenário \"{scenario.name}\" tem premissas que o Simulador não aceita mais; mostrando a base "
                    "padrão. Abra o cenário no Simulador e salve de novo. Não é resultado realizado.")
            source["invalid_scenario_name"] = scenario.name
    if proj is None:
        proj = simulator.run({**_base_inputs(), "horizon_months": 3})
    months = [{"month": finance.add_months(last_month, m["month"]).isoformat()[:7], "revenue_cents": m["revenue"],
               "result_cents": m["result"], "subscribers": round(m["totalSubscribers"])} for m in proj["months"]]
    return {"months": months, "note": note, "source": source}


def overview() -> dict:
    from apps.plans.models import OfferVersion

    from . import costs, plan_pricing, product_pricing
    from .models import PriceProposal

    today = timezone.localdate()
    months = finance.last_months(6, today)
    series = finance.results_series(months)
    current = _realized(finance.month_result(months[-1]))
    previous = _realized(finance.month_result(months[-2]))

    projected = _projected(months[-1])
    plans = plan_pricing.overview()
    target = plan_pricing.target_margin_bp()
    products = product_pricing.list_rows({})["summary"]
    missing_defaults = [d for d in costs.defaults_preview() if d.get("suggested")]
    alerts = []
    if not current["reconciles"]:
        alerts.append({"level": "danger", "text": "Os centros de resultado não fecham com o consolidado deste mês.",
                       "to": "/admin/financeiro/centros"})
    low_plans = [p for p in plans if p["contribution_margin"] is not None and p["contribution_margin"] * 10000 < target]
    if low_plans:
        alerts.append({"level": "warn", "text": f"{len(low_plans)} box(es) abaixo da meta de margem: "
                                                f"{', '.join(p['name'] for p in low_plans)}.",
                       "to": "/admin/financeiro/assinaturas"})
    if products["danger"]:
        alerts.append({"level": "danger", "text": f"{products['danger']} produto(s) em situação crítica de preço.",
                       "to": "/admin/financeiro/produtos"})
    if products["warn"]:
        alerts.append({"level": "warn", "text": f"{products['warn']} produto(s) com preço abaixo da meta.",
                       "to": "/admin/financeiro/produtos"})
    if products["without_cost"]:
        alerts.append({"level": "info", "text": f"{products['without_cost']} produto(s) sem custo cadastrado.",
                       "to": "/admin/produtos"})
    if missing_defaults:
        alerts.append({"level": "info", "text": f"{len(missing_defaults)} custo(s) sugeridos do PDR ainda não cadastrados.",
                       "to": "/admin/financeiro/custos"})
    pending = {
        "price_proposals": PriceProposal.objects.filter(status__in=["draft", "in_review", "approved"]).count(),
        "offers_in_review": OfferVersion.objects.filter(status__in=["draft", "in_review"]).count(),
    }
    if pending["price_proposals"]:
        alerts.append({"level": "info", "text": f"{pending['price_proposals']} proposta(s) de preço aguardando decisão.",
                       "to": "/admin/financeiro/produtos"})
    if pending["offers_in_review"]:
        alerts.append({"level": "info", "text": f"{pending['offers_in_review']} oferta(s) de box aguardando aprovação.",
                       "to": "/admin/planos"})
    return {
        "today": today.isoformat(), "realized": {"current": current, "previous": previous, "series": series},
        "projected": projected,
        "pricing": {"plans": plans, "target_margin_bp": target, "products": products},
        "pending": pending, "alerts": alerts,
    }


def price_history(params) -> list[dict]:
    """Histórico de preços, ofertas, propostas e metas (auditoria), para a aba Histórico."""
    qs = AuditLog.objects.filter(action__in=PRICE_ACTIONS).select_related("actor")
    if params.get("action"):
        qs = qs.filter(action=params["action"])
    if params.get("q"):
        qs = qs.filter(object_repr__icontains=params["q"])
    out = []
    for a in qs.order_by("-created_at")[:300]:
        out.append({"id": a.pk, "at": a.created_at, "action": a.action, "action_label": PRICE_ACTIONS[a.action],
                    "object": a.object_repr, "object_type": a.object_type, "changes": a.changes, "reason": a.reason,
                    "actor": (a.actor.get_full_name() or a.actor.email) if a.actor else None})
    return out
