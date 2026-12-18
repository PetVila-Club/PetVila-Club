/**
 * Vantagem de ser membro do Club: a mesma conta na calculadora da loja e na prévia do /admin.
 * Os números (desconto de membro por departamento, frete de membro, valor do box na loja) vêm de
 * /club/advantage/, calculados no servidor a partir da precificação real.
 */

export interface AdvantageDepartment {
  slug: string; name: string; discount_pct: number; best_pct: number; skus: number; skus_with_member_price: number;
  default_spend_cents: number;
}
export interface AdvantagePlan {
  code: string; name: string; tagline: string; highlight: boolean;
  prices: { months: number; price_cents: number }[]; store_value_cents: number | null;
}
export interface AdvantageHighlight {
  sku_id: number; product_slug: string; name: string; image: string | null;
  list_price_cents: number; member_price_cents: number; saving_cents: number;
}
export interface ClubAdvantageData {
  enabled: boolean; title: string; subtitle: string;
  departments: AdvantageDepartment[];
  shipping: { per_order_cents: number; members_rule: boolean; conditions: string[] };
  plans: AdvantagePlan[]; include_box_value: boolean; recurring_discount_rate: number; member_price_enabled: boolean;
  orders_per_month_default: number; spend_max_cents: number; show_in_cart: boolean; show_in_product: boolean;
  highlights: AdvantageHighlight[];
}

export interface AdvantageInput {
  spend: Record<string, number>; // centavos por mês, por departamento
  orders: number; // pedidos da loja por mês
  plan: string; months: number; dogs: number;
}

export interface AdvantageResult {
  storeSpend: number; storeSavings: number; byDept: { slug: string; name: string; spend: number; saving: number; pct: number }[];
  shippingSavings: number; boxPrice: number | null; boxValue: number | null; boxExtra: number;
  monthly: number; yearly: number; withoutClub: number; withClub: number;
}

export function defaultInput(data: ClubAdvantageData): AdvantageInput {
  const plan = data.plans.find((p) => p.highlight) ?? data.plans[0];
  const cheapest = plan ? [...plan.prices].sort((a, b) => a.price_cents - b.price_cents)[0] : undefined;
  return {
    spend: Object.fromEntries(data.departments.map((d) => [d.slug, d.default_spend_cents])),
    orders: Math.max(1, data.orders_per_month_default || 1),
    plan: plan?.code ?? '', months: cheapest?.months ?? 1, dogs: 1,
  };
}

export function computeAdvantage(data: ClubAdvantageData, input: AdvantageInput): AdvantageResult {
  const byDept = data.departments.map((d) => {
    const spend = Math.max(0, input.spend[d.slug] || 0);
    return { slug: d.slug, name: d.name, spend, pct: d.discount_pct, saving: Math.round(spend * d.discount_pct) };
  });
  const storeSpend = byDept.reduce((s, d) => s + d.spend, 0);
  const storeSavings = byDept.reduce((s, d) => s + d.saving, 0);
  // sem compra na loja não há pedido, então não há frete para economizar
  const shippingSavings = storeSpend > 0 ? Math.max(0, input.orders) * data.shipping.per_order_cents : 0;
  const plan = data.plans.find((p) => p.code === input.plan);
  const price = plan?.prices.find((p) => p.months === input.months)?.price_cents ?? null;
  const dogs = Math.max(1, input.dogs);
  const boxPrice = price !== null ? price * dogs : null;
  const boxValue = plan?.store_value_cents != null && data.include_box_value ? plan.store_value_cents * dogs : null;
  const boxExtra = boxPrice !== null && boxValue !== null ? Math.max(0, boxValue - boxPrice) : 0;
  const monthly = storeSavings + shippingSavings + boxExtra;
  const withoutClub = storeSpend + (storeSpend > 0 ? input.orders * data.shipping.per_order_cents : 0);
  return {
    storeSpend, storeSavings, byDept, shippingSavings, boxPrice, boxValue, boxExtra, monthly, yearly: monthly * 12,
    withoutClub, withClub: withoutClub - storeSavings - shippingSavings,
  };
}
