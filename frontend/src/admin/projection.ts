/** Motor da calculadora de projeção (puro, testável). Valores em centavos, taxas em fração (0,05 = 5%). */
import type { ProjectionInputs } from './api';

export const COMMITMENTS = [1, 3, 6, 12] as const;

export interface ProjectionMonth {
  month: number;
  subscribers: Record<string, number>;
  totalSubscribers: number;
  newSubscribers: number;
  churned: number;
  clubRevenue: number;
  storeRevenue: number;
  revenue: number;
  productCost: number;
  perBoxCost: number;
  storeCost: number;
  fees: number;
  taxes: number;
  contribution: number;
  fixed: number;
  marketing: number;
  acquisition: number;
  result: number;
  cumulative: number;
}

export interface ProjectionSummary {
  months: ProjectionMonth[];
  endSubscribers: number;
  endMrr: number;
  totalRevenue: number;
  totalResult: number;
  breakEvenMonth: number | null;
  cashNeed: number;
  contributionPerBox: number;
  avgTicket: number;
  ltv: number | null;
  ltvCac: number | null;
  paybackMonths: number | null;
  blendedChurn: number;
}

export function churnFor(inputs: ProjectionInputs, c: number): number {
  const custom = inputs.churn_by_commitment?.[String(c)];
  if (custom !== undefined && custom !== null) return custom;
  const base = inputs.monthly_churn;
  // Quem tem fidelidade só pode sair na renovação: churn mensal efetivo menor.
  return c === 1 ? base : c === 3 ? base * 0.6 : c === 6 ? base * 0.45 : base * 0.3;
}

export function defaultChurnByCommitment(inputs: ProjectionInputs): Record<string, number> {
  return Object.fromEntries(COMMITMENTS.map((c) => [String(c), Number(churnFor({ ...inputs, churn_by_commitment: undefined }, c).toFixed(4))]));
}

function priceOf(plan: ProjectionInputs['plans'][number], c: number): number {
  return plan.prices[String(c)] ?? plan.prices['1'] ?? 0;
}

export function runProjection(inputs: ProjectionInputs): ProjectionSummary {
  const mixTotal = COMMITMENTS.reduce((a, c) => a + (inputs.commitment_mix[String(c)] || 0), 0) || 1;
  const mix = Object.fromEntries(COMMITMENTS.map((c) => [c, (inputs.commitment_mix[String(c)] || 0) / mixTotal]));
  // estado: assinantes (fracionários) por box e modalidade
  const state: Record<string, Record<number, number>> = {};
  for (const p of inputs.plans) {
    state[p.code] = Object.fromEntries(COMMITMENTS.map((c) => [c, p.current_subscribers * mix[c]]));
  }
  const months: ProjectionMonth[] = [];
  let cumulative = inputs.initial_cash_cents;
  for (let t = 1; t <= inputs.horizon_months; t++) {
    const growth = (1 + inputs.growth_rate) ** (t - 1);
    let clubRevenue = 0, productCost = 0, newSubs = 0, churned = 0, totalSubs = 0;
    const subscribers: Record<string, number> = {};
    for (const p of inputs.plans) {
      const cur = state[p.code];
      const adds = p.new_per_month * growth;
      newSubs += adds;
      let planTotal = 0;
      for (const c of COMMITMENTS) {
        const leaving = cur[c] * churnFor(inputs, c);
        churned += leaving;
        cur[c] = cur[c] - leaving + adds * mix[c];
        planTotal += cur[c];
        clubRevenue += cur[c] * priceOf(p, c);
      }
      productCost += planTotal * p.product_cost_cents;
      subscribers[p.code] = planTotal;
      totalSubs += planTotal;
    }
    const storeRevenue = inputs.store_revenue_cents * growth;
    const revenue = clubRevenue + storeRevenue;
    const perBoxCost = totalSubs * inputs.per_box_cost_cents;
    const storeCost = storeRevenue * (1 - inputs.store_margin);
    const fees = revenue * inputs.fee_rate;
    const taxes = revenue * inputs.tax_rate;
    const contribution = revenue - productCost - perBoxCost - storeCost - fees - taxes;
    const acquisition = newSubs * inputs.cac_cents;
    const result = contribution - inputs.fixed_costs_cents - inputs.marketing_cents - acquisition;
    cumulative += result;
    months.push({
      month: t, subscribers, totalSubscribers: totalSubs, newSubscribers: newSubs, churned, clubRevenue, storeRevenue, revenue,
      productCost, perBoxCost, storeCost, fees, taxes, contribution, fixed: inputs.fixed_costs_cents,
      marketing: inputs.marketing_cents, acquisition, result, cumulative,
    });
  }
  const last = months[months.length - 1];
  // contribuição média por box (sem loja), ponderada pelo mix e pelos assinantes do último mês
  const boxes = last?.totalSubscribers || 0;
  const avgTicket = boxes ? last.clubRevenue / boxes : 0;
  const avgCost = boxes ? (last.productCost + last.perBoxCost) / boxes : 0;
  const contributionPerBox = avgTicket * (1 - inputs.fee_rate - inputs.tax_rate) - avgCost;
  const blendedChurn = COMMITMENTS.reduce((a, c) => a + mix[c] * churnFor(inputs, c), 0);
  const ltv = blendedChurn > 0 ? contributionPerBox / blendedChurn : null;
  let breakEven: number | null = null;
  for (let i = 0; i < months.length; i++) {
    if (months.slice(i).every((m) => m.result >= 0)) { breakEven = months[i].month; break; }
  }
  return {
    months,
    endSubscribers: boxes,
    endMrr: last?.clubRevenue || 0,
    totalRevenue: months.reduce((a, m) => a + m.revenue, 0),
    totalResult: months.reduce((a, m) => a + m.result, 0),
    breakEvenMonth: breakEven,
    cashNeed: Math.min(0, ...months.map((m) => m.cumulative)),
    contributionPerBox,
    avgTicket,
    ltv,
    ltvCac: ltv !== null && inputs.cac_cents > 0 ? ltv / inputs.cac_cents : null,
    paybackMonths: inputs.cac_cents > 0 && contributionPerBox > 0 ? inputs.cac_cents / contributionPerBox : null,
    blendedChurn,
  };
}
