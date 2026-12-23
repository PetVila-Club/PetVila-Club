import { afterEach, describe, expect, it, vi } from 'vitest';
import { countsAsPage, nextVisit, purchaseFromUrl, track } from './siteMetrics';

const at = (pathname: string, search = '') => ({ pathname, search });
const MIN = 60_000;
let n = 0;
const id = () => `visita-${++n}`;

afterEach(() => vi.unstubAllGlobals());

describe('visita', () => {
  it('continua na mesma visita até 30 minutos parada e guarda a primeira origem', () => {
    const first = nextVisit(null, 0, at('/', '?utm_source=instagram'), 'https://l.instagram.com/', id);
    const same = nextVisit(first, 29 * MIN, at('/loja'), 'https://petvilaclub.com.br/', id);
    expect(same.id).toBe(first.id);
    expect(same.source).toMatchObject({ utm_source: 'instagram', landing: '/' });
    expect(nextVisit(same, 60 * MIN, at('/loja'), '', id).id).not.toBe(first.id);
  });

  it('um link novo de campanha começa outra visita; recarregar o mesmo link não', () => {
    const first = nextVisit(null, 0, at('/', '?utm_source=instagram'), '', id);
    expect(nextVisit(first, MIN, at('/', '?utm_source=instagram'), '', id).id).toBe(first.id);
    expect(nextVisit(first, MIN, at('/club', '?utm_source=evento&utm_medium=qr&utm_campaign=ativacao'), '', id).id).not.toBe(first.id);
  });
});

describe('páginas e compras', () => {
  it('não conta o painel nem endereços que só redirecionam', () => {
    expect(['/admin', '/admin/funil', '/q/ativacao', '/planos', '/store'].map(countsAsPage)).toEqual([false, false, false, false, false]);
    expect(['/', '/loja/bolinha', '/club', '/checkout'].map(countsAsPage)).toEqual([true, true, true, true]);
  });

  it('reconhece a compra só na chegada do checkout', () => {
    expect(purchaseFromUrl('/pedido/12', '?pagar=1')).toEqual({ orders: [12], subscriptions: [] });
    expect(purchaseFromUrl('/pedido/12', '')).toBeNull();
    expect(purchaseFromUrl('/assinatura/confirmada', '?ids=3,4&pagar=1&pedido=9')).toEqual({ orders: [9], subscriptions: [3, 4] });
    expect(purchaseFromUrl('/loja', '?pagar=1')).toBeNull();
  });
});

describe('nunca atrapalha a loja', () => {
  it('sem armazenamento, sem rede ou sem window, não lança erro', () => {
    expect(() => track({ type: 'page', path: '/' }, true)).not.toThrow();
    const boom = () => { throw new Error('bloqueado'); };
    vi.stubGlobal('localStorage', { getItem: boom, setItem: boom, removeItem: boom });
    expect(() => track({ type: 'page', path: '/' }, true)).not.toThrow();
    const store = new Map<string, string>();
    const storage = { getItem: (k: string) => store.get(k) ?? null, setItem: (k: string, v: string) => void store.set(k, v), removeItem: (k: string) => void store.delete(k) };
    vi.stubGlobal('localStorage', storage);
    vi.stubGlobal('window', { location: at('/'), localStorage: storage, setTimeout, clearTimeout });
    vi.stubGlobal('document', { referrer: '' });
    const send = vi.fn(boom);
    vi.stubGlobal('fetch', send);
    expect(() => track({ type: 'page', path: '/' }, true)).not.toThrow();
    expect(send).toHaveBeenCalledOnce();
  });
});
