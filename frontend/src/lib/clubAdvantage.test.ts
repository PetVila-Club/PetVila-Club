import { describe, expect, it } from 'vitest';
import { type ClubAdvantageData, computeAdvantage, defaultInput } from './clubAdvantage';

const data: ClubAdvantageData = {
  enabled: true, title: 't', subtitle: 's',
  departments: [
    { slug: 'alimentos', name: 'Alimentos', discount_pct: 0.1, best_pct: 0.2, skus: 10, skus_with_member_price: 5, default_spend_cents: 20000 },
    { slug: 'brinquedos', name: 'Brinquedos', discount_pct: 0.2, best_pct: 0.3, skus: 4, skus_with_member_price: 4, default_spend_cents: 0 },
  ],
  shipping: { per_order_cents: 1500, members_rule: true, conditions: [] },
  plans: [
    { code: 'happy', name: 'Vila Happy', tagline: '', highlight: false, prices: [{ months: 1, price_cents: 16990 }], store_value_cents: null },
    { code: 'care', name: 'Vila Care', tagline: '', highlight: true,
      prices: [{ months: 1, price_cents: 22990 }, { months: 12, price_cents: 19990 }], store_value_cents: 30000 },
  ],
  include_box_value: true, recurring_discount_rate: 0.1, member_price_enabled: true, orders_per_month_default: 2,
  spend_max_cents: 60000, show_in_cart: true, show_in_product: true, highlights: [],
};

describe('computeAdvantage', () => {
  it('começa no box em destaque, na modalidade mais barata', () => {
    const input = defaultInput(data);
    expect(input).toMatchObject({ plan: 'care', months: 12, orders: 2, dogs: 1 });
    expect(input.spend).toEqual({ alimentos: 20000, brinquedos: 0 });
  });

  it('soma preço de membro, frete e produtos a mais no box', () => {
    const r = computeAdvantage(data, { ...defaultInput(data), spend: { alimentos: 20000, brinquedos: 10000 } });
    expect(r.storeSavings).toBe(2000 + 2000);
    expect(r.shippingSavings).toBe(3000);
    expect(r.boxExtra).toBe(30000 - 19990);
    expect(r.monthly).toBe(4000 + 3000 + 10010);
    expect(r.yearly).toBe(r.monthly * 12);
    expect(r.withoutClub).toBe(30000 + 3000);
    expect(r.withClub).toBe(30000 + 3000 - 4000 - 3000);
  });

  it('multiplica o box pelos cães e não conta frete sem compra na loja', () => {
    const r = computeAdvantage(data, { spend: {}, orders: 3, plan: 'care', months: 1, dogs: 2 });
    expect(r.shippingSavings).toBe(0);
    expect(r.boxPrice).toBe(45980);
    expect(r.boxExtra).toBe(60000 - 45980);
  });

  it('box sem valor na loja ou abaixo do preço não entra', () => {
    expect(computeAdvantage(data, { spend: {}, orders: 1, plan: 'happy', months: 1, dogs: 1 }).boxExtra).toBe(0);
    const off = { ...data, include_box_value: false };
    expect(computeAdvantage(off, { spend: {}, orders: 1, plan: 'care', months: 12, dogs: 1 }).boxExtra).toBe(0);
  });
});
