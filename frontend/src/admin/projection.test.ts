import { describe, expect, it } from 'vitest';
import type { ProjectionInputs } from './api';
import { runProjection } from './projection';

const base: ProjectionInputs = {
  horizon_months: 12,
  plans: [{ code: 'vila-care', name: 'Vila Care', current_subscribers: 100, new_per_month: 0,
    prices: { '1': 20000, '3': 20000, '6': 20000, '12': 20000 }, product_cost_cents: 7000, max_cost_cents: 7000 }],
  commitment_mix: { '1': 1, '3': 0, '6': 0, '12': 0 },
  monthly_churn: 0, growth_rate: 0, fee_rate: 0, tax_rate: 0, per_box_cost_cents: 0, fixed_costs_cents: 0,
  marketing_cents: 0, cac_cents: 0, store_revenue_cents: 0, store_margin: 0.5, initial_cash_cents: 0,
};

describe('runProjection', () => {
  it('sem churn e sem custos fixos, receita e contribuição são estáveis', () => {
    const r = runProjection(base);
    expect(r.months[0].revenue).toBe(2_000_000);
    expect(r.months[11].contribution).toBe(100 * (20000 - 7000));
    expect(r.breakEvenMonth).toBe(1);
  });

  it('churn reduz a base mês a mês', () => {
    const r = runProjection({ ...base, monthly_churn: 0.1 });
    expect(r.months[0].totalSubscribers).toBeCloseTo(90);
    expect(r.months[1].totalSubscribers).toBeCloseTo(81);
  });

  it('custo fixo alto adia o ponto de equilíbrio e mostra a necessidade de caixa', () => {
    const r = runProjection({ ...base, current_subscribers: 0, plans: [{ ...base.plans[0], current_subscribers: 0, new_per_month: 10 }],
      fixed_costs_cents: 500_000 } as ProjectionInputs);
    expect(r.breakEvenMonth).toBe(4); // 40 assinantes × R$ 130 = R$ 5.200 > R$ 5.000
    expect(r.cashNeed).toBeLessThan(0);
  });

  it('LTV/CAC usa churn mensal e contribuição por box', () => {
    const r = runProjection({ ...base, monthly_churn: 0.05, cac_cents: 5000 });
    expect(r.ltv).toBeCloseTo(13000 / 0.05);
    expect(r.paybackMonths).toBeCloseTo(5000 / 13000);
  });
});
