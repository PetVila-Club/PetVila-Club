import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

/** Navegador de mentira: só o que a medição usa. O servidor responde pelo caminho chamado. */
const VERSION = '2026-12-26';
type Call = { path: string; body: Record<string, unknown> };

function store() {
  const data = new Map<string, string>();
  return { getItem: (k: string) => data.get(k) ?? null, setItem: (k: string, v: string) => void data.set(k, v), removeItem: (k: string) => void data.delete(k) };
}

let calls: Call[];
let pixel: unknown[][];
let answers: Record<string, unknown>;
let scripts: { src: string; onload?: () => void }[];

function visit(url: string) {
  const u = new URL(url, 'https://petvilaclub.com.br');
  const location = { href: u.href, hostname: u.hostname, pathname: u.pathname, search: u.search };
  const document = { referrer: '', cookie: '', createElement: () => ({}), head: { appendChild: (s: { src: string }) => scripts.push(s) } };
  const localStorage = store();
  const window = { location, localStorage, history: { state: null, replaceState: vi.fn() }, setTimeout: (fn: () => void) => fn(), fbq: undefined as unknown };
  for (const [k, v] of Object.entries({ window, document, localStorage, sessionStorage: store() })) vi.stubGlobal(k, v);
  return window;
}

const settle = () => new Promise((r) => { setTimeout(r, 5); });
const sent = (path: string) => calls.filter((c) => c.path === path).map((c) => c.body);

beforeEach(() => {
  vi.resetModules();
  calls = []; pixel = []; scripts = [];
  answers = { config: { tracking: true, active: true, pixel_id: '111', test: false, consent_version: VERSION }, touch: { ok: true }, conversions: { events: [], claimed: [] } };
  vi.stubGlobal('fetch', vi.fn(async (url: string, init: { body: string }) => {
    const path = url.match(/tracking\/(\w+)\//)?.[1] ?? '';
    const body = JSON.parse(init.body);
    calls.push({ path, body });
    const answer = path === 'events' ? { event: { name: body.name, event_id: `pv.web.${body.event_id}`, data: { value: 1 } } } : answers[path];
    return { ok: true, json: async () => (typeof answer === 'function' ? answer(body) : answer) };
  }));
});
afterEach(() => vi.unstubAllGlobals());

/** O script da Meta "carrega": daí em diante os disparos chegam em `pixel`. */
function pixelLoads(win: { fbq?: unknown }) {
  const fbq = win.fbq as { callMethod?: (...a: unknown[]) => void; queue: unknown[][] };
  pixel.push(...fbq.queue);
  fbq.callMethod = (...a) => pixel.push(a);
  scripts[0].onload?.();
}
const tracked = () => pixel.filter((p) => p[0] === 'track').map((p) => p[1]);

describe('consentimento', () => {
  it('medição desligada no painel (padrão): não guarda origem nem identifica o pedido', async () => {
    visit('/?utm_source=facebook&fbclid=IwAR0abcDEF');
    answers.config = { tracking: false, active: false, pixel_id: '', test: false, consent_version: VERSION };
    const m = await import('./marketing');
    await m.startMarketing(); m.enterPage('/'); m.setConsent('granted'); await settle();
    expect(calls.map((c) => c.path)).toEqual(['config']);
    expect(m.visitorHeader()).toBeNull();
    expect(scripts).toHaveLength(0);
  });

  it('quem recusa manda só a recusa: sem origem, sem clique e sem ligar o pedido ao navegador', async () => {
    visit('/?utm_source=facebook&fbclid=IwAR0abcDEF');
    const m = await import('./marketing');
    await m.startMarketing(); m.setConsent('denied'); await settle();
    const last = sent('touch').at(-1)!;
    expect(last).toMatchObject({ consent: 'denied' });
    expect(last.touch).toBeUndefined();
    expect(last.clicks).toBeUndefined();
    expect(m.visitorHeader()).toBeNull();
  });

  it('integração desligada: não carrega nada nem mostra aviso', async () => {
    visit('/');
    answers.config = { tracking: true, active: false, pixel_id: '', test: false, consent_version: VERSION };
    const m = await import('./marketing');
    await m.startMarketing(); m.enterPage('/'); m.trackMarketing({ name: 'Search', search: 'ração' }); await settle();
    expect(m.marketingState().active).toBe(false);
    expect(scripts).toHaveLength(0);
    expect(sent('events')).toHaveLength(0);
  });

  it('antes da resposta nada sai; o aceite libera a página atual, inclusive o clique do anúncio', async () => {
    const win = visit('/loja/bola?utm_source=instagram&utm_campaign=verao&fbclid=IwAR0abc');
    const m = await import('./marketing');
    await m.startMarketing(); m.enterPage('/loja/bola');
    m.trackMarketing({ name: 'ViewContent', items: [{ sku_id: 7, quantity: 1 }] }, 'view:7'); await settle();
    expect(scripts).toHaveLength(0);
    expect(sent('events')).toHaveLength(0);
    expect(sent('touch')[0]).toMatchObject({ consent: '', touch: { utm_campaign: 'verao' } });
    expect(JSON.stringify(sent('touch'))).not.toContain('IwAR0abc');

    m.setConsent('granted'); await settle();
    expect(scripts[0].src).toContain('connect.facebook.net');
    pixelLoads(win); await settle();
    expect(sent('touch')[1]).toMatchObject({ consent: 'granted', clicks: { fbclid: 'IwAR0abc' } });
    expect(tracked().sort()).toEqual(['PageView', 'ViewContent']);
    const view = pixel.find((p) => p[1] === 'ViewContent')!;
    expect(view[3]).toEqual({ eventID: `pv.web.${sent('events')[0].event_id}` });
  });

  it('recusar não carrega o Pixel; voltar atrás revoga', async () => {
    const win = visit('/');
    const m = await import('./marketing');
    await m.startMarketing(); m.enterPage('/'); m.setConsent('denied');
    m.trackMarketing({ name: 'Search', search: 'ração' }); await settle();
    expect(scripts).toHaveLength(0);
    expect(sent('events')).toHaveLength(0);
    m.setConsent('granted'); await settle(); pixelLoads(win); m.setConsent('denied'); await settle();
    expect(pixel.at(-1)).toEqual(['consent', 'revoke']);
    expect(sent('touch').at(-1)).toMatchObject({ consent: 'denied' });
  });

  it('pergunta de novo quando o texto muda de versão', async () => {
    visit('/');
    const { storedConsent } = await import('./marketing');
    expect(storedConsent(JSON.stringify({ c: 'granted', v: VERSION }), VERSION)).toBe('granted');
    expect(storedConsent(JSON.stringify({ c: 'granted', v: 'antiga' }), VERSION)).toBe('');
    expect(storedConsent('lixo', VERSION)).toBe('');
  });
});

describe('sem repetição', () => {
  async function accepted(url: string) {
    const win = visit(url);
    win.localStorage.setItem('pv.mkt', JSON.stringify({ c: 'granted', v: VERSION }));
    const m = await import('./marketing');
    await m.startMarketing(); m.enterPage(new URL(url, 'https://x').pathname); await settle(); pixelLoads(win); await settle();
    return m;
  }

  it('renderizar de novo ou recarregar não repete página nem checkout', async () => {
    const m = await accepted('/checkout');
    m.enterPage('/checkout');
    const items = [{ sku_id: 7, quantity: 1 }];
    m.trackMarketing({ name: 'InitiateCheckout', items }, 'checkout:7x1');
    m.trackMarketing({ name: 'InitiateCheckout', items }, 'checkout:7x1'); await settle();
    expect(tracked()).toEqual(['PageView', 'InitiateCheckout']);
    expect(m.firstTime('checkout:7x1', Date.now() + 31 * 60_000)).toBe(true);
  });

  it('a compra confirmada no servidor dispara uma vez, com o mesmo código, só se esta aba reservou', async () => {
    const purchase = { name: 'Purchase', event_id: 'pv.purchase.order.9', data: { value: 54.8, currency: 'BRL' } };
    const m = await accepted('/pedido/9');
    let free = true;
    answers.conversions = (body: { ids?: string[] }) => {
      if (!body.ids) return { events: [purchase], claimed: [] };
      const claimed = free ? body.ids : [];
      free = false;
      return { events: [], claimed };
    };
    await m.syncConversions(); await m.syncConversions();
    expect(pixel.filter((p) => p[1] === 'Purchase')).toEqual([['track', 'Purchase', purchase.data, { eventID: purchase.event_id }]]);
  });

  it('com bloqueador de anúncios não reserva a compra: o servidor já a enviou', async () => {
    const win = visit('/pedido/9');
    win.localStorage.setItem('pv.mkt', JSON.stringify({ c: 'granted', v: VERSION }));
    const m = await import('./marketing');
    await m.startMarketing(); m.enterPage('/pedido/9'); await m.syncConversions();
    expect(sent('conversions')).toHaveLength(0);
  });
});

describe('limites', () => {
  it('não carrega em páginas com link secreto nem da conta', async () => {
    const win = visit('/redefinir-senha?token=segredo');
    win.localStorage.setItem('pv.mkt', JSON.stringify({ c: 'granted', v: VERSION }));
    const m = await import('./marketing');
    await m.startMarketing(); m.enterPage('/redefinir-senha'); await settle();
    expect(scripts).toHaveLength(0);
    expect(['/admin/x', '/minha-vila/pedidos', '/confirmar-email', '/criar-senha'].every(m.isPrivatePath)).toBe(true);
    expect(['/', '/loja/x', '/pedido/3', '/checkout'].some(m.isPrivatePath)).toBe(false);
  });

  it('o cabeçalho só vai depois de o servidor responder, e as cotações não geram conversão', async () => {
    visit('/');
    const m = await import('./marketing');
    expect(m.visitorHeader()).toBeNull();
    await m.startMarketing();
    expect(m.visitorHeader()).toMatch(/^[A-Za-z0-9-]{8,40}$/);
    expect(['/checkout/store/', '/checkout/food/', '/crm/signup/'].every(m.createsConversion)).toBe(true);
    expect(['/checkout/quote/', '/checkout/food/quote/', '/checkout/subscription/coupon/'].some(m.createsConversion)).toBe(false);
  });

  it('link de teste guarda a chave e some do endereço', async () => {
    const win = visit('/?meta_teste=chave&utm_source=x');
    const m = await import('./marketing');
    await m.startMarketing();
    expect(sent('config')[0]).toEqual({ test_key: 'chave' });
    expect(win.history.replaceState).toHaveBeenCalledWith(null, '', '/?utm_source=x');
  });
});
