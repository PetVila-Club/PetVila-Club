"""Fórmulas financeiras da PetVila num só lugar (camada de domínio).

Tudo que calcula custo, taxa, margem ou preço passa por aqui: o resultado do mês (DRE), a precificação e o simulador.
As telas só exibem o que esta camada devolve, para não existir conta diferente no navegador, no backend e no checkout.

Regras:
- dinheiro em centavos (int) na entrada e na saída; contas internas em Decimal;
- arredondamento único: meio para cima, no centavo (ROUND_HALF_UP), aplicado só no fim de cada valor;
- percentuais em pontos-base (bp): 100 bp = 1%, 249 bp = 2,49%.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal

CENT = Decimal("1")
BP = Decimal("10000")


def round_cents(value: Decimal | int | float) -> int:
    """Arredonda para centavos inteiros (meio para cima)."""
    return int(Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP))


def percent_of(base_cents: int, rate_bp: int) -> Decimal:
    """Percentual (em bp) de um valor em centavos, sem arredondar."""
    return Decimal(base_cents) * Decimal(rate_bp) / BP


def apply_rate(base_cents: int, rate_bp: int) -> int:
    return round_cents(percent_of(base_cents, rate_bp))


def ratio(part: int | Decimal, whole: int | Decimal) -> float | None:
    """Fração part/whole com 4 casas, ou None quando não há base (evita divisão por zero)."""
    if not whole:
        return None
    return float((Decimal(part) / Decimal(whole)).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP))


# ---------------------------------------------------------------- custos


@dataclass
class CostRule:
    """Custo pronto para cálculo, independente do banco (o CostItem vira um destes).

    amount_cents: parte fixa por unidade de incidência (ou por mês, nos fixos).
    rate_bp: parte percentual sobre a base da incidência (receita, valor da cobrança, valor do item).
    included_quantity: franquia mensal (ex.: 100 notas incluídas no plano do emissor) — só o excedente é cobrado.
    """

    amount_cents: int = 0
    rate_bp: int = 0
    included_quantity: int | None = None

    def charge(self, units: int = 1, base_cents: int = 0) -> Decimal:
        """Valor (sem arredondar) para `units` ocorrências que somam `base_cents` de base percentual.

        Com franquia, as primeiras `included_quantity` unidades não pagam a parte fixa, e a parte percentual
        é proporcional às unidades excedentes.
        """
        units = max(0, int(units))
        billable = units
        if self.included_quantity:
            billable = max(0, units - self.included_quantity)
        fixed = Decimal(self.amount_cents) * billable
        pct = percent_of(base_cents, self.rate_bp)
        if self.included_quantity and units:
            pct = pct * Decimal(billable) / Decimal(units)
        return fixed + pct

    def charge_cents(self, units: int = 1, base_cents: int = 0) -> int:
        return round_cents(self.charge(units, base_cents))


def payment_fee(price_cents: int, rule: CostRule) -> int:
    """Taxa de uma cobrança (ex.: cartão 2,49% + R$ 0,49)."""
    return rule.charge_cents(1, price_cents)


def anticipation_cost(value_cents: int, monthly_rate_bp: int, days: int) -> int:
    """Custo estimado de antecipar um recebível: taxa mensal proporcional ao prazo (dias / 30)."""
    if days <= 0 or not monthly_rate_bp:
        return 0
    return round_cents(percent_of(value_cents, monthly_rate_bp) * Decimal(days) / Decimal(30))


# ---------------------------------------------------------------- margem e preço


@dataclass
class PriceBreakdown:
    """Decomposição de um preço em custos e margens (valores em centavos)."""

    price_cents: int
    product_cost_cents: int = 0
    variable_costs: dict[str, int] = field(default_factory=dict)
    allocated_fixed_cents: int = 0

    @property
    def gross_margin_cents(self) -> int:
        return self.price_cents - self.product_cost_cents

    @property
    def variable_total_cents(self) -> int:
        return sum(self.variable_costs.values())

    @property
    def contribution_cents(self) -> int:
        """Margem após custos variáveis."""
        return self.gross_margin_cents - self.variable_total_cents

    @property
    def after_allocation_cents(self) -> int:
        """Resultado após rateio das despesas fixas."""
        return self.contribution_cents - self.allocated_fixed_cents

    def as_dict(self) -> dict:
        return {
            "price_cents": self.price_cents,
            "product_cost_cents": self.product_cost_cents,
            "variable_costs": dict(self.variable_costs),
            "variable_total_cents": self.variable_total_cents,
            "allocated_fixed_cents": self.allocated_fixed_cents,
            "gross_margin_cents": self.gross_margin_cents,
            "gross_margin": ratio(self.gross_margin_cents, self.price_cents),
            "contribution_cents": self.contribution_cents,
            "contribution_margin": ratio(self.contribution_cents, self.price_cents),
            "after_allocation_cents": self.after_allocation_cents,
            "after_allocation_margin": ratio(self.after_allocation_cents, self.price_cents),
        }


def price_for_margin(*, fixed_costs_cents: int, rate_bp: int, target_margin_bp: int) -> int | None:
    """Preço que deixa `target_margin_bp` de margem, dados custos fixos por unidade e custos % sobre o preço.

    preço = custos fixos / (1 − % sobre o preço − margem alvo). None quando a soma dos percentuais chega a 100%.
    """
    denominator = BP - Decimal(rate_bp) - Decimal(target_margin_bp)
    if denominator <= 0:
        return None
    return round_cents(Decimal(fixed_costs_cents) * BP / denominator)


# ---------------------------------------------------------------- rateio


def split_proportional(total_cents: int, weights: dict[str, int | float | Decimal]) -> dict[str, int] | None:
    """Divide um valor pelos pesos sem perder centavo (maior resto). None quando todos os pesos são zero.

    A soma das partes é sempre exatamente `total_cents`: nada some nem é contado duas vezes.
    """
    clean = {k: Decimal(str(w)) for k, w in weights.items() if w and Decimal(str(w)) > 0}
    whole = sum(clean.values())
    if not whole:
        return None
    raw = {k: Decimal(total_cents) * w / whole for k, w in clean.items()}
    parts = {k: int(v.to_integral_value(rounding="ROUND_FLOOR")) for k, v in raw.items()}
    rest = total_cents - sum(parts.values())
    for k in sorted(raw, key=lambda k: (raw[k] - parts[k], k), reverse=True)[:max(0, rest)]:
        parts[k] += 1
    return {k: parts.get(k, 0) for k in weights}
