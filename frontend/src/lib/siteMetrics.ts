/**
 * Medição própria do site (visitas e funil, tela /admin/funil). Sem cookie de terceiros: usa o id aleatório que as
 * campanhas já usam. Regra de ouro: nada aqui pode atrapalhar a navegação nem a compra. Tudo roda depois da página,
 * sem esperar resposta, e qualquer erro é ignorado.
 */
import { visitorId } from './attribution';

const SESSION = 'pv.visit';
const OFF = 'pv.metrics.off';
const IDLE_MS = 30 * 60 * 1000;
const SEND_AFTER_MS = 1500;
const BASE = (import.meta.env.VITE_API_URL as string | undefined)?.replace(/\/$/, '') || '';

export interface MetricsItem { sku_id: number; quantity: number; recurring: boolean }
export type MetricsEvent =
  | { type: 'page'; path: string }
  | { type: 'cart'; items: MetricsItem[] }
  | { type: 'identify' }
  | { type: 'purchase'; orders: number[]; subscriptions: number[] };

interface VisitSource { utm_source: string; utm_medium: string; utm_campaign: string; referrer: string; landing: string }
interface StoredVisit { id: string; at: number; source: VisitSource }

/** Endereços que só redirecionam (a página de destino é que conta) ou que não são da loja. */
const SKIP = [/^\/admin(\/|$)/, /^\/q\//, /^\/planos\/?$/, /^\/store\/?$/, /^\/assinar-racao\//];
export const countsAsPage = (path: string) => !SKIP.some((r) => r.test(path));

/** Compra recém-fechada: o checkout sempre termina em /pedido/:id ou /assinatura/confirmada com ?pagar=1 (ou pedido=). */
export function purchaseFromUrl(pathname: string, search: string): { orders: number[]; subscriptions: number[] } | null {
  const params = new URLSearchParams(search);
  const ids = (raw: string | null) => (raw || '').split(',').filter((v) => /^\d+$/.test(v)).map(Number);
  const order = pathname.match(/^\/pedido\/(\d+)\/?$/);
  if (order && params.get('pagar') === '1') return { orders: [Number(order[1])], subscriptions: [] };
  if (/^\/assinatura\/confirmada\/?$/.test(pathname) && params.get('ids')) {
    return { orders: ids(params.get('pedido')), subscriptions: ids(params.get('ids')) };
  }
  return null;
}

/** Continua a visita atual ou começa outra: depois de 30 minutos parado ou ao chegar por um link novo com UTM. */
export function nextVisit(prev: StoredVisit | null, now: number, url: { pathname: string; search: string }, referrer: string,
  newId: () => string): StoredVisit {
  const params = new URLSearchParams(url.search);
  const utm = (k: string) => (params.get(k) || '').slice(0, 80);
  const source = { utm_source: utm('utm_source'), utm_medium: utm('utm_medium'), utm_campaign: utm('utm_campaign'),
    referrer: referrer.slice(0, 500), landing: url.pathname.slice(0, 200) };
  const fresh = prev && now - prev.at < IDLE_MS && now >= prev.at;
  const otherLink = Boolean(source.utm_source) && (source.utm_source !== prev?.source.utm_source || source.utm_campaign !== prev?.source.utm_campaign);
  return fresh && !otherLink ? { ...prev, at: now } : { id: newId(), at: now, source };
}

function readVisit(): StoredVisit | null {
  try {
    const v = JSON.parse(localStorage.getItem(SESSION) || 'null') as StoredVisit | null;
    return v && typeof v.id === 'string' && typeof v.at === 'number' && v.source ? v : null;
  } catch {
    return null;
  }
}

export function metricsOff(): boolean {
  try { return localStorage.getItem(OFF) === '1'; } catch { return true; }
}
export function setMetricsOff(off: boolean) {
  try {
    if (off) { localStorage.setItem(OFF, '1'); localStorage.removeItem(SESSION); } else localStorage.removeItem(OFF);
  } catch { /* navegação privada */ }
}

const newId = () => (typeof crypto !== 'undefined' && 'randomUUID' in crypto
  ? crypto.randomUUID() : `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 12)}`);

let visit: StoredVisit | null = null;
let queue: MetricsEvent[] = [];
let timer: number | undefined;

function flush() {
  window.clearTimeout(timer);
  timer = undefined;
  if (!queue.length || !visit) return;
  const events = queue.splice(0, 20);
  try {
    const headers: Record<string, string> = { 'Content-Type': 'application/json' };
    const access = localStorage.getItem('pv.access');
    if (access) headers.Authorization = `Bearer ${access}`;
    fetch(`${BASE}/api/v1/site/visita/`, {
      method: 'POST', headers, keepalive: true,
      body: JSON.stringify({ visitor: visitorId(), session: visit.id, source: visit.source, events }),
    }).catch(() => undefined);
  } catch { /* a loja segue sem a medição */ }
  if (queue.length) timer = window.setTimeout(flush, SEND_AFTER_MS);
}

/** Registra um passo. `now` envia na hora (compra fechada: a pessoa pode ir para o pagamento em seguida). */
export function track(event: MetricsEvent, now = false) {
  try {
    if (metricsOff()) { queue = []; return; }
    const previous = visit?.id;
    const next = nextVisit(readVisit() ?? visit, Date.now(), window.location, document.referrer, newId);
    if (previous && previous !== next.id) flush(); // o que estava na fila é da visita anterior
    visit = next;
    localStorage.setItem(SESSION, JSON.stringify(next));
    // Do carrinho só interessa o estado mais recente.
    if (event.type === 'cart') queue = queue.filter((e) => e.type !== 'cart');
    queue.push(event);
    if (now) flush();
    else timer ??= window.setTimeout(flush, SEND_AFTER_MS);
  } catch { /* a loja segue sem a medição */ }
}

/** Fechar a aba ou trocar de aplicativo envia o que estiver na fila. */
export function flushOnLeave(): () => void {
  const onHide = () => { if (document.visibilityState === 'hidden') flush(); };
  document.addEventListener('visibilitychange', onHide);
  window.addEventListener('pagehide', flush);
  return () => {
    document.removeEventListener('visibilitychange', onHide);
    window.removeEventListener('pagehide', flush);
  };
}
