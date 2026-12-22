"""Vantagem comercial do box (PDR Precificação estratégica, fase 2, 21/12/2026).

Quanto o assinante economiza recebendo o box, comparado com comprar os mesmos produtos na loja:

    economia = (valor na loja − preço do box) ÷ valor na loja

A base do percentual é sempre o valor na loja (não o preço do box). Só calcula e classifica: nenhum preço muda.

Bases de comparação, sempre separadas:
- ``public``: preço público regular (sem promoção). Só produtos que quem não é membro pode comprar.
- ``member``: preço de membro (ou público, sem preço de membro). Inclui "Exclusivo para membros".
- ``promo``: preço público com as promoções vigentes (o que um visitante pagaria hoje).
- ``avulso``: preço público + frete médio de um pedido avulso. O frete aparece em linha própria e nunca
  é a base da classificação, para não esconder uma composição desvantajosa.

Exclusivo do box não tem preço na loja: não recebe valor inventado, aparece como benefício exclusivo e deixa a
comparação **parcial** (sem "economia garantida"). Exclusivo para membros também deixa parcial a base pública.

Composição: cada vaga tem os produtos que podem entrar nela (os mesmos da base de custo do box). O valor e o custo
saem em menor, médio e maior possível, para uma média boa não esconder uma composição ruim. Kits já montados
(fechados) entram a preços de hoje. Uma composição simulada usa exatamente os SKUs e as quantidades informados,
no custo e no valor.

Classificação (decisão D3): pela composição média na base pública; alerta à parte se a pior composição possível
ou algum kit montado ficar com economia negativa.
"""

from __future__ import annotations

from apps.core.exceptions import DomainError
from apps.core.services import audit, get_setting

from . import fincalc

COMMITMENT_LABELS = {1: "Mensal", 3: "Trimestral", 6: "Semestral", 12: "Anual"}
BANDS_KEY = "box_advantage_bands"
DEFAULT_BANDS = {"adequate_bp": 1500, "excellent_bp": 2000}  # Crítico < 0% ≤ Atenção < 15% ≤ Adequado < 20% ≤ Excelente
LEVELS = {
    "critical": {"label": "Crítico", "tone": "danger", "text": "Economia negativa: o box sai mais caro que os produtos na loja."},
    "attention": {"label": "Atenção", "tone": "warn", "text": "Economia abaixo da meta."},
    "adequate": {"label": "Adequado", "tone": "ok", "text": "Economia dentro da meta."},
    "excellent": {"label": "Excelente", "tone": "ok", "text": "Economia acima da faixa excelente."},
    "unknown": {"label": "Sem dados", "tone": "", "text": "Sem produtos com preço na loja para comparar."},
}
BASES = ("public", "member", "promo", "avulso")


# ---------------------------------------------------------------- faixas


def _clean_bands(raw: dict | None) -> dict | None:
    if not raw:
        return None
    try:
        a, e = int(raw["adequate_bp"]), int(raw["excellent_bp"])
    except (KeyError, TypeError, ValueError):
        return None
    return {"adequate_bp": a, "excellent_bp": e}


def bands_config() -> dict:
    data = get_setting(BANDS_KEY, None) or {}
    default = _clean_bands(data.get("default")) or dict(DEFAULT_BANDS)
    plans = {str(k): b for k, v in (data.get("plans") or {}).items() if (b := _clean_bands(v))}
    return {"default": default, "plans": plans}


def bands_for(plan) -> dict:
    cfg = bands_config()
    own = cfg["plans"].get(str(plan.pk))
    return {**(own or cfg["default"]), "source": "plan" if own else "default"}


def modality_bands(plan, months: int | None) -> dict:
    """Meta de economia da modalidade (Felipe, 21/12/2026): o desconto dela na Regra de preço (Mensal 0%: pode
    empatar com o site). Excelente = meta + a faixa extra da regra."""
    from . import box_price_rule

    rule = box_price_rule.config()
    target = box_price_rule.discount_for(months or 1, rule)
    return {"adequate_bp": target, "excellent_bp": target + rule["excellent_extra_bp"], "source": "rule"}


def save_bands(data: dict, user) -> dict:
    """Faixas globais e por box (gestor e financeiro). Fica na auditoria."""
    from apps.core.models import OperationalSetting
    from apps.core.services import Roles, require_role

    require_role(user, Roles.GESTOR, Roles.FINANCEIRO)

    def check(b, label):
        clean = _clean_bands(b)
        if clean is None:
            raise DomainError(f"{label}: informe as faixas Adequado e Excelente.")
        if not 0 <= clean["adequate_bp"] <= clean["excellent_bp"] < 10000:
            raise DomainError(f"{label}: as faixas precisam ficar entre 0% e 99,99%, com Adequado até Excelente.")
        return clean

    before = bands_config()
    after = {"default": before["default"], "plans": dict(before["plans"])}
    if "default" in data:
        after["default"] = check(data["default"], "Padrão")
    for pid, b in (data.get("plans") or {}).items():
        if b in (None, {}):
            after["plans"].pop(str(pid), None)  # volta para o padrão
        else:
            after["plans"][str(pid)] = check(b, f"Box {pid}")
    obj, _ = OperationalSetting.objects.update_or_create(
        key=BANDS_KEY, defaults={"value": after, "description": "Faixas da vantagem comercial dos boxes (bp)."})
    audit(user, "box_advantage_bands_changed", obj, reason=str(data.get("reason", ""))[:500],
          changes={"de": before, "para": after})
    return after


def classify(pct: float | None, bands: dict) -> dict:
    """Limites sem sobreposição: < 0 Crítico; [0, adequado) Atenção; [adequado, excelente) Adequado; ≥ excelente."""
    if pct is None:
        key = "unknown"
    elif pct < 0:
        key = "critical"
    elif pct * 10000 < bands["adequate_bp"]:
        key = "attention"
    elif pct * 10000 < bands["excellent_bp"]:
        key = "adequate"
    else:
        key = "excellent"
    return {"key": key, **LEVELS[key]}


# ---------------------------------------------------------------- preços de um produto


def product_prices(row: dict, *, promo_active: bool | None = None, member_on: bool | None = None) -> dict:
    """Preço de um produto em cada base. None = não comparável nessa base (exclusivo ou sem preço)."""
    if member_on is None:
        member_on = bool(get_setting("subscriber_price_enabled"))
    purpose, price = row.get("purpose"), row.get("price_cents")
    public = price if purpose in ("store", "store_box") and price else None
    member = None
    if purpose in ("store", "store_box", "members") and price:
        m = row.get("member_price_cents")
        member = min(m, price) if (m and member_on) else price
    promo = public
    if public and promo_active and row.get("promo_price_cents"):
        promo = min(public, row["promo_price_cents"])
    return {"public": public, "member": member, "promo": promo}


def _sku_rows(ids) -> dict[int, dict]:
    from apps.catalog.models import SKU

    out = {}
    for s in SKU.objects.filter(pk__in=set(ids)).select_related("product"):
        out[s.pk] = {"sku_id": s.pk, "name": s.display_name, "purpose": s.purpose, "price_cents": s.price_cents,
                     "member_price_cents": s.member_price_cents, "promo_price_cents": s.promo_price_cents,
                     "cost_cents": s.cost_cents, "promo_active": s.promo_active()}
    return out


# ---------------------------------------------------------------- composição


def _range(values: list[int]) -> dict | None:
    if not values:
        return None
    return {"min": min(values), "avg": fincalc.round_cents(sum(values) / len(values)), "max": max(values)}


def composition_values(plan, *, stock=None, overrides: dict | None = None) -> dict:
    """Valor (por base) e custo da composição publicada: menor, médio e maior possível, vaga a vaga."""
    from apps.plans.box_stock import composition_stock

    overrides = overrides or {}
    comp = plan.current_composition()
    data = stock if stock is not None else (composition_stock(comp) if comp else None)
    ids = [r["sku_id"] for ls in (data or {}).get("lines", []) for r in ls["products"]]
    live = _sku_rows(ids)
    member_on = bool(get_setting("subscriber_price_enabled"))
    lines, exclusive, partial = [], [], {b: [] for b in ("public", "member", "promo")}
    totals = {b: {"min": 0, "avg": 0, "max": 0} for b in ("public", "member", "promo", "cost")}
    missing = {b: [] for b in ("public", "member", "promo", "cost")}
    if data and data.get("fill"):
        return _fill_values(data, live, overrides, member_on)
    for ls in (data or {}).get("lines", []):
        qty = ls["quantity"]
        if not qty:
            continue
        basis = set(ls.get("basis_sku_ids") or [])
        pool = [r for r in ls["products"] if r["sku_id"] in basis]
        row = {"label": ls["label"], "quantity": qty, "products": len(pool), "cost_basis": ls["cost_basis"]}
        costs = [r["cost_cents"] for r in pool if r["cost_cents"]]
        row["cost"] = _range(costs)
        per_base: dict[str, list[int]] = {b: [] for b in ("public", "member", "promo")}
        for r in pool:
            info = {**live.get(r["sku_id"], r), **overrides.get(r["sku_id"], {})}
            prices = product_prices(info, promo_active=info.get("promo_active"), member_on=member_on)
            for b in per_base:
                if prices[b]:
                    per_base[b].append(prices[b])
            if info.get("purpose") == "box":
                exclusive.append(info.get("name") or r["name"])
        for b, vals in per_base.items():
            row[b] = _range(vals)
            if len(vals) < len(pool):
                partial[b].append(ls["label"])
            if row[b]:
                for k in ("min", "avg", "max"):
                    totals[b][k] += row[b][k] * qty
            else:
                missing[b].append(ls["label"])
        if row["cost"]:
            for k in ("min", "avg", "max"):
                totals["cost"][k] += row["cost"][k] * qty
        else:
            missing["cost"].append(ls["label"])
        lines.append(row)
    out = {"lines": lines, "exclusive_box_products": sorted(set(exclusive)),
           "partial": {b: sorted(set(v + missing[b])) for b, v in partial.items()},
           "missing": missing, "has_composition": bool(lines)}
    for b, t in totals.items():
        out[b] = t if any(t.values()) else None  # vaga sem preço nesta base já marca a comparação como parcial
    return out


def _fill_values(data: dict, live: dict[int, dict], overrides: dict, member_on: bool) -> dict:
    """O mesmo retorno de `composition_values` para o box montado pelo valor: cada caixa que o estoque monta entra com
    os itens dela. As linhas trazem o total da vaga por caixa (`quantity` 1)."""
    from apps.plans.box_stock import fill_ranges

    fill = data["fill"]
    info = {pk: {**row, **overrides.get(pk, {})} for pk, row in live.items()}
    prices = {pk: product_prices(row, promo_active=row.get("promo_active"), member_on=member_on)
              for pk, row in info.items()}
    units = {b: (lambda k, b=b: prices[k][b]) for b in ("public", "member", "promo")}
    units["cost"] = lambda k: info[k]["cost_cents"] or None
    out: dict = {}
    rows = {ls["line_id"]: {"label": ls["label"], "quantity": 1, "products": len(ls["basis_sku_ids"]),
                            "cost_basis": ls["cost_basis"]} for ls in data["lines"] if ls["quantity"]}
    absent = {b: [] for b in units}
    for b, unit in units.items():
        out[b], per_line, missing = fill_ranges(fill, unit)
        for pk, row in rows.items():
            row[b] = per_line.get(pk)
            if pk in missing:
                absent[b].append(row["label"])
        absent[b] += fill["empty_slots"]
    used = {k for picks in fill["picks"] for _, k in picks}
    return {**out, "lines": list(rows.values()), "has_composition": bool(rows),
            "exclusive_box_products": sorted({info[k]["name"] for k in used if info[k]["purpose"] == "box"}),
            "partial": {b: sorted(set(absent[b])) for b in ("public", "member", "promo")},
            "missing": {b: list(fill["empty_slots"]) for b in units}}


def simulated_values(items: list[dict]) -> dict:
    """Composição simulada: exatamente estes SKUs e quantidades, no custo e no valor."""
    ids = [int(i["sku_id"]) for i in items if i.get("sku_id")]
    live = _sku_rows(ids)
    if len(live) != len(set(ids)):
        raise DomainError("A composição simulada tem produto que não existe.")
    totals = {b: 0 for b in ("public", "member", "promo", "cost")}
    partial = {b: [] for b in ("public", "member", "promo")}
    exclusive = []
    for i in items:
        if not i.get("sku_id"):
            continue
        info, qty = live[int(i["sku_id"])], max(0, int(i.get("quantity") or 0))
        prices = product_prices(info, promo_active=info["promo_active"])
        for b in partial:
            if prices[b]:
                totals[b] += prices[b] * qty
            elif qty:
                partial[b].append(info["name"])
        totals["cost"] += (info["cost_cents"] or 0) * qty
        if info["purpose"] == "box":
            exclusive.append(info["name"])
    out = {b: {"min": v, "avg": v, "max": v} for b, v in totals.items()}
    out.update({"lines": [], "exclusive_box_products": exclusive, "partial": partial,
                "missing": {b: [] for b in totals}, "has_composition": bool(ids), "simulated": True})
    return out


def kits_values(plan) -> list[dict]:
    """Kits fechados deste box: custo e valor na loja do fechamento (preços congelados desde 21/12/2026; kits
    fechados antes usam o preço de hoje e ficam marcados com `current_prices`)."""
    from apps.curation.models import KitLine

    rows = list(KitLine.objects.filter(kit__status="closed", status="active", kit__cycle__plan_id=plan.pk)
                .values("kit_id", "sku_id", "quantity", "unit_cost_cents", "unit_public_cents", "unit_member_cents",
                        "prices_frozen_at"))
    live = _sku_rows(r["sku_id"] for r in rows if not r["prices_frozen_at"])
    kits: dict[int, dict] = {}
    for r in rows:
        k = kits.setdefault(r["kit_id"], {"kit_id": r["kit_id"], "public": 0, "member": 0, "promo": 0, "cost": 0,
                                          "partial": False, "current_prices": False})
        if r["prices_frozen_at"]:
            prices = {"public": r["unit_public_cents"], "member": r["unit_member_cents"], "promo": r["unit_public_cents"]}
        else:
            k["current_prices"] = True
            info = live.get(r["sku_id"])
            prices = product_prices(info, promo_active=info["promo_active"]) if info else {}
        for b in ("public", "member", "promo"):
            if prices.get(b):
                k[b] += prices[b] * r["quantity"]
            else:
                k["partial"] = True
        k["cost"] += r["unit_cost_cents"] * r["quantity"]
    return list(kits.values())


# ---------------------------------------------------------------- análise


def economy(value: int | None, price: int | None) -> dict:
    if not value or price is None:
        return {"value_cents": value, "saving_cents": None, "pct": None}
    return {"value_cents": value, "saving_cents": value - price, "pct": round((value - price) / value, 4)}


def modality_prices(plan, *, price_cents: int | None = None, commitment_months: int | None = None) -> list[dict]:
    """Modalidades ligadas para venda; `price_cents` + `commitment_months` simula o preço de uma delas."""
    offer = plan.current_offer()
    rows = plan.store_price_table(offer) if offer else []
    out = [{"commitment_months": r["commitment_months"], "price_cents": r["price_cents"]} for r in rows if r["price_cents"]]
    if price_cents and commitment_months:
        hit = next((r for r in out if r["commitment_months"] == commitment_months), None)
        if hit:
            hit["price_cents"], hit["simulated"] = int(price_cents), True
        else:
            out.append({"commitment_months": commitment_months, "price_cents": int(price_cents), "simulated": True,
                        "hidden": True})
    for r in out:
        r["label"] = COMMITMENT_LABELS.get(r["commitment_months"], f"{r['commitment_months']} meses")
    return sorted(out, key=lambda r: r["commitment_months"])


def analyze(plan, *, price_cents: int | None = None, commitment_months: int | None = None,
            simulated_items: list[dict] | None = None, shipping: dict | None = None, values: dict | None = None,
            breakdown_kw: dict | None = None) -> dict:
    """Vantagem comercial do box em todas as modalidades à venda."""
    from .box_value import avulso_shipping
    from .plan_pricing import plan_breakdown

    vals = values or (simulated_values(simulated_items) if simulated_items else composition_values(plan))
    ship = shipping if shipping is not None else avulso_shipping()
    bands = bands_for(plan)
    kits = [] if simulated_items else kits_values(plan)
    cost_avg = (vals.get("cost") or {}).get("avg")
    out_mods = []
    for m in modality_prices(plan, price_cents=price_cents, commitment_months=commitment_months):
        price = m["price_cents"]
        bases = {}
        for b in ("public", "member", "promo"):
            rng = vals.get(b)
            bases[b] = {**economy(rng["avg"] if rng else None, price),
                        "worst": economy(rng["min"] if rng else None, price),
                        "best": economy(rng["max"] if rng else None, price),
                        "partial": bool(vals["partial"].get(b))}
        pub = vals.get("public")
        bases["avulso"] = {**economy((pub["avg"] + ship["cents"]) if pub else None, price),
                           "shipping_cents": ship["cents"], "shipping_source": ship["source"],
                           "partial": bases["public"]["partial"]}
        mb = modality_bands(plan, m["commitment_months"])
        level = classify(bases["public"]["pct"], mb)
        alerts = []
        if bases["public"]["partial"]:
            alerts.append({"level": "info", "text": "Comparação parcial: há produto exclusivo ou sem preço na loja "
                                                    "nesta composição. Não comunique como economia garantida."})
        worst = bases["public"]["worst"]["pct"]
        if worst is not None and worst < 0 <= (bases["public"]["pct"] or 0):
            alerts.append({"level": "danger", "text": "A pior composição possível sai mais cara que os produtos na loja."})
        kit_pcts = [economy(k["public"], price)["pct"] for k in kits if k["public"]]
        if any(p is not None and p < 0 for p in kit_pcts):
            alerts.append({"level": "danger", "text": "Algum kit já montado saiu mais caro que os produtos na loja."})
        required = fincalc.round_cents(price * 10000 / (10000 - mb["adequate_bp"])) if mb["adequate_bp"] < 10000 else None
        financial = None
        if cost_avg is not None:
            b = plan_breakdown(plan, price_cents=price, product_cost_cents=cost_avg, **(breakdown_kw or {}))
            financial = {"product_cost_cents": cost_avg, "gross_margin_cents": price - cost_avg,
                         "gross_margin": round((price - cost_avg) / price, 4) if price else None,
                         "variable_costs_cents": sum(b["variable_costs"].values()),
                         "after_variable_cents": b["contribution_cents"], "after_variable_margin": b["contribution_margin"],
                         "after_allocation_cents": b["after_allocation_cents"],
                         "after_allocation_margin": b["after_allocation_margin"],
                         "operating_cost_cents": cost_avg + sum(b["variable_costs"].values()) + b["allocated_fixed_cents"]}
        out_mods.append({
            **m, "bases": bases, "level": level, "alerts": alerts, "bands": mb,
            "required_store_value_cents": required,
            "gap_to_target_cents": (required - pub["avg"]) if (required and pub) else None,
            "kits": {"count": len(kit_pcts), "pct": _range([round(p * 10000) for p in kit_pcts if p is not None])},
            "financial": financial,
        })
    return {
        "plan": {"id": plan.pk, "code": plan.code, "name": plan.name},
        "bands": bands, "values": vals, "shipping": ship, "modalities": out_mods,
        "kits": len(kits), "simulated": bool(simulated_items),
    }


def headline(analysis: dict) -> dict | None:
    """A modalidade de referência do resumo: a mais barata à venda (a que dá mais economia ao cliente vem depois)."""
    mods = [m for m in analysis["modalities"] if not m.get("hidden")]
    if not mods:
        return None
    m = mods[0]  # menor compromisso (Mensal, quando à venda): o que paga quem assina sem fidelidade
    return {"commitment_months": m["commitment_months"], "label": m["label"], "price_cents": m["price_cents"],
            "pct": m["bases"]["public"]["pct"], "saving_cents": m["bases"]["public"]["saving_cents"],
            "level": m["level"], "partial": m["bases"]["public"]["partial"],
            "worst_pct": min((x["bases"]["public"]["worst"]["pct"] for x in mods
                              if x["bases"]["public"]["worst"]["pct"] is not None), default=None),
            "below_target": [x["label"] for x in mods if x["level"]["key"] in ("critical", "attention")]}


# ---------------------------------------------------------------- histórico


def record_snapshots() -> int:
    """Retrato diário da vantagem de cada box (rotina diária). Um por box por dia; repetir no mesmo dia atualiza."""
    from django.utils import timezone

    from apps.plans.models import Plan

    from .models import BoxAdvantageSnapshot

    today = timezone.localdate()
    n = 0
    for plan in Plan.objects.filter(is_active=True):
        try:
            a = analyze(plan)
        except Exception:  # noqa: BLE001 — um box sem dados não impede os outros
            continue
        data = {"modalities": [{"commitment_months": m["commitment_months"], "price_cents": m["price_cents"],
                                **{b: m["bases"][b]["pct"] for b in BASES},
                                "public_value_cents": m["bases"]["public"]["value_cents"],
                                "worst_pct": m["bases"]["public"]["worst"]["pct"], "level": m["level"]["key"]}
                               for m in a["modalities"]],
                "cost_avg_cents": (a["values"].get("cost") or {}).get("avg"), "bands": a["bands"]}
        BoxAdvantageSnapshot.objects.update_or_create(plan=plan, day=today, defaults={"data": data})
        n += 1
    return n


def history(plan, limit: int = 60) -> list[dict]:
    from .models import BoxAdvantageSnapshot

    return [{"day": s.day.isoformat(), **s.data}
            for s in BoxAdvantageSnapshot.objects.filter(plan=plan).order_by("-day")[:limit]]
