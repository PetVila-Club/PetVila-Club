import { describe, expect, it } from 'vitest';
import { isAdminHost, storeUrl } from './hosts';

describe('endereços da loja e do painel', () => {
  it('reconhece o subdomínio do painel', () => {
    expect(isAdminHost('gestao.petvilaclub.com.br')).toBe(true);
    expect(isAdminHost('store.petvilaclub.com.br')).toBe(false);
    expect(isAdminHost('localhost')).toBe(false);
  });
  it('leva do painel para a loja', () => {
    expect(storeUrl('gestao.petvilaclub.com.br')).toBe('https://store.petvilaclub.com.br/');
    expect(storeUrl('store.petvilaclub.com.br')).toBe('/');
    expect(storeUrl('localhost')).toBe('/');
  });
});
