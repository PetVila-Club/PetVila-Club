import { describe, expect, it } from 'vitest';
import { openingSku } from './openingSku';

const skus = [{ id: 1, sellable: false }, { id: 2, sellable: true }, { id: 3, sellable: false }];

describe('variante que abre na página do produto', () => {
  it('abre a do anúncio, mesmo esgotada', () => expect(openingSku(skus, 3)?.id).toBe(3));
  it('sem link de variante, abre a primeira à venda', () => expect(openingSku(skus, null)?.id).toBe(2));
  it('variante que não existe mais cai na primeira à venda', () => expect(openingSku(skus, 99)?.id).toBe(2));
  it('nada à venda: a primeira; sem variante: nada', () => {
    expect(openingSku([skus[0]], null)?.id).toBe(1);
    expect(openingSku([], 1)).toBeUndefined();
  });
});
