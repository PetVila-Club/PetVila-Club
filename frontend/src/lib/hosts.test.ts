import { describe, expect, it } from 'vitest';
import { adminUrl, isAdminHost, storeUrl } from './hosts';

describe('endereços da loja e do painel', () => {
  it('reconhece o subdomínio do painel', () => {
    expect(isAdminHost('gestao.petvilaclub.com.br')).toBe(true);
    expect(isAdminHost('store.petvilaclub.com.br')).toBe(false);
    expect(isAdminHost('localhost')).toBe(false);
  });
  it('leva da loja para o painel', () => {
    expect(adminUrl('store.petvilaclub.com.br')).toBe('https://gestao.petvilaclub.com.br');
    expect(adminUrl('petvilaclub.com.br')).toBe('https://gestao.petvilaclub.com.br');
    expect(adminUrl('localhost')).toBe('');
  });
  it('leva do painel para a loja', () => {
    expect(storeUrl('gestao.petvilaclub.com.br')).toBe('https://store.petvilaclub.com.br/');
    expect(storeUrl('store.petvilaclub.com.br')).toBe('/');
    expect(storeUrl('localhost')).toBe('/');
  });
});
