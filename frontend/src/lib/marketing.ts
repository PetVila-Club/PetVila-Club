/**
 * Medição de anúncios (Meta Pixel + Conversions API). Guia: docs/meta-ads.md.
 *
 * Regras de ouro:
 * - Nada da Meta é carregado antes de a pessoa aceitar os cookies de marketing, nem com a integração desligada.
 * - O servidor monta os dados de cada evento e devolve o mesmo event_id para o Pixel: as duas cópias viram uma só.
 * - Compra, assinatura e cadastro nascem no servidor; aqui o navegador só repete o que o servidor confirmou.
 * - Qualquer erro é ignorado: a loja nunca espera nem depende disto.
 */
import { visitorId } from './attribution';
import { isAdminHost } from './hosts';
import { metricsOff } from './siteMetrics';

const BASE = (import.meta.env.VITE_API_URL as string | undefined)?.replace(/\/$/, '') || '';
const CONSENT = 'pv.mkt';
const TEST = 'pv.mkt.test';
const SEEN = 'pv.mkt.seen';
const TEST_PARAM = 'meta_teste';
const PIXEL_SRC = 'https://connect.facebook.net/en_US/fbevents.js';
/** Recarregar a página ou voltar nela dentro deste tempo não repete o evento. */
const REPEAT_MS = 30 * 60 * 1000;
export const CONVERSION_EVENT = 'pv:conversion';

export type Consent = 'granted' | 'denied' | '';
export interface MarketingState { active: boolean; consent: Consent }
interface Config { tracking: boolean; active: boolean; pixel_id: string; test: boolean; consent_version: string }
interface PixelEvent { name: string; event_id: string; data: Record<string, unknown> }
export type BrowserEvent =
  | { name: 'ViewContent' | 'AddToCart' | 'InitiateCheckout'; items: { sku_id: number; quantity: number }[] }
  | { name: 'ViewContent' | 'InitiateCheckout'; plan: string }
  | { name: 'Search'; search: string };

type Fbq = ((...args: unknown[]) => void) & {
  callMethod?: (...args: unknown[]) => void; queue: unknown[]; push: unknown; loaded: boolean; version: string; disablePushState: boolean;
};
declare global { interface Window { fbq?: Fbq; _fbq?: Fbq } }

/** Páginas com link secreto, dados da conta ou que não são da loja: o Pixel não carrega nem dispara nelas. */
const PRIVATE = [/^\/admin(\/|$)/, /^\/criar-senha/, /^\/confirmar-email/, /^\/redefinir-senha/, /^\/esqueci-senha/, /^\/minha-vila/, /^\/pagamento-simulado/];
export const isPrivatePath = (path: string) => PRIVATE.some((r) => r.test(path));
/** Onde o pagamento costuma ser confirmado com a página aberta (Pix). */
export const isConfirmationPath = (path: string) => /^\/(pedido\/|assinatura\/confirmada|pagamento\/concluido)/.test(path);

/** Chamadas da loja que podem gerar conversão no servidor. */
export const createsConversion = (path: string) =>
  /^\/(crm\/signup|marketing\/leads|auth\/checkout-account|auth\/email\/confirm|checkout\/(store|subscription|food))\/$/.test(path);

/* ------------------------------------------------------------------ estado */

let config: Config | null = null;
let consent: Consent = '';
let state: MarketingState = { active: false, consent: '' };
const listeners = new Set<() => void>();
export const subscribe = (fn: () => void) => { listeners.add(fn); return () => { listeners.delete(fn); }; };
export const marketingState = () => state;

function publish() {
  const next = { active: !!config?.active, consent };
  if (next.active === state.active && next.consent === state.consent) return;
  state = next;
  listeners.forEach((fn) => fn());
}

function read(key: string): string | null { try { return localStorage.getItem(key); } catch { return null; } }
function write(key: string, value: string) { try { localStorage.setItem(key, value); } catch { /* navegação privada */ } }

/** Escolha guardada. Texto novo de consentimento (outra versão) pergunta de novo. */
export function storedConsent(raw: string | null, version: string): Consent {
  try {
    const c = JSON.parse(raw || 'null') as { c?: string; v?: string } | null;
    return c?.v === version && (c.c === 'granted' || c.c === 'denied') ? c.c : '';
  } catch {
    return '';
  }
}

const canTrack = () => !!config?.active && consent === 'granted';
const newId = () => (typeof crypto !== 'undefined' && 'randomUUID' in crypto
  ? crypto.randomUUID() : `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 14)}`.padEnd(16, '0'));

/** Cabeçalho que liga pedido, assinatura e cadastro à origem. Só com a medição ligada no painel; quem recusou os cookies fica de fora. */
export function visitorHeader(): string | null {
  if (!config || consent === 'denied' || isAdminHost() || (metricsOff() && consent !== 'granted')) return null;
  return visitorId();
}

async function post<T>(path: string, body: unknown): Promise<T | null> {
  try {
    const headers: Record<string, string> = { 'Content-Type': 'application/json' };
    const access = read('pv.access');
    if (access) headers.Authorization = `Bearer ${access}`;
    const res = await fetch(`${BASE}/api/v1/tracking/${path}/`, { method: 'POST', headers, keepalive: true, body: JSON.stringify(body) });
    return res.ok ? (await res.json()) as T : null;
  } catch {
    return null;
  }
}

/* ------------------------------------------------------------------ origem */

export interface Arrival { touch: Record<string, string>; clicks: Record<string, string> }
export function arrivalFrom(url: { pathname: string; search: string }, referrer: string): Arrival {
  const params = new URLSearchParams(url.search);
  const pick = (keys: string[], size: number) => Object.fromEntries(keys.map((k) => [k, (params.get(k) || '').slice(0, size)]).filter(([, v]) => v));
  return {
    touch: { ...pick(['utm_source', 'utm_medium', 'utm_campaign', 'utm_content', 'utm_term'], 120), referrer: referrer.slice(0, 500), landing: url.pathname.slice(0, 200) },
    clicks: pick(['fbclid', 'gclid'], 500),
  };
}
// Só na memória até a pessoa responder: fbclid e gclid não são guardados sem o aceite.
let arrival: Arrival | null = null;

function cookie(name: string): string {
  return document.cookie.split('; ').find((c) => c.startsWith(`${name}=`))?.slice(name.length + 1) || '';
}

let touched: Promise<unknown> = Promise.resolve();
function sendTouch(withArrival: boolean) {
  const granted = consent === 'granted';
  if (metricsOff() && !consent) return;
  const body = {
    visitor: visitorId(), consent, test_key: read(TEST) || '',
    touch: withArrival && consent !== 'denied' && !metricsOff() ? arrival?.touch : undefined,
    clicks: granted ? { ...arrival?.clicks, fbp: cookie('_fbp'), fbc: cookie('_fbc') } : undefined,
  };
  touched = touched.then(() => post('touch', body));
}

/* ------------------------------------------------------------------ Pixel */

function loadPixel() {
  if (!config?.pixel_id || !canTrack() || isPrivatePath(window.location.pathname)) return;
  if (window.fbq) { window.fbq('consent', 'grant'); return; }
  const fbq = function (...args: unknown[]) {
    if (fbq.callMethod) fbq.callMethod(...args); else fbq.queue.push(args);
  } as Fbq;
  fbq.queue = [];
  fbq.push = fbq;
  fbq.loaded = true;
  fbq.version = '2.0';
  fbq.disablePushState = true; // as páginas da loja são contadas aqui, uma vez cada
  window.fbq = fbq;
  window._fbq ??= fbq;
  fbq('set', 'autoConfig', false, config.pixel_id); // sem leitura automática de botões e formulários
  fbq('init', config.pixel_id);
  const script = document.createElement('script');
  script.async = true;
  script.src = PIXEL_SRC;
  script.onload = () => {
    // Agora existe o _fbp: guarda na origem para o servidor mandar o mesmo valor.
    window.setTimeout(() => { if (canTrack()) sendTouch(false); void syncConversions(); }, 800);
  };
  document.head.appendChild(script);
}

/** O script da Meta carregou de verdade (bloqueador de anúncios impede). */
const pixelReady = () => typeof window.fbq?.callMethod === 'function';

function fire(event: PixelEvent) {
  if (canTrack() && !isPrivatePath(window.location.pathname)) window.fbq?.('track', event.name, event.data, { eventID: event.event_id });
}

function pageView() {
  if (!canTrack() || !config?.pixel_id || isPrivatePath(window.location.pathname)) return;
  loadPixel();
  window.fbq?.('track', 'PageView', {}, { eventID: newId() });
}

/* ------------------------------------------------------------------ eventos */

let page = { path: '', viewed: false };
let waiting: { event: BrowserEvent; onceKey?: string }[] = [];

/** Já disparado há pouco? Marca e responde. Vale para F5, voltar e renderizações repetidas. */
export function firstTime(key: string, now = Date.now()): boolean {
  try {
    const seen = JSON.parse(sessionStorage.getItem(SEEN) || '{}') as Record<string, number>;
    const recent = Object.fromEntries(Object.entries(seen).filter(([, at]) => now - at < REPEAT_MS));
    if (recent[key]) return false;
    sessionStorage.setItem(SEEN, JSON.stringify({ ...recent, [key]: now }));
  } catch { /* sem armazenamento: melhor contar do que perder */ }
  return true;
}

/** Registra um passo da loja. `onceKey` impede repetir o mesmo passo ao recarregar a página. */
export function trackMarketing(event: BrowserEvent, onceKey?: string) {
  try {
    if (!canTrack()) {
      // Sem resposta ainda: espera nesta página. Se a pessoa aceitar, vai; se recusar ou sair, some.
      if (consent === '') waiting.push({ event, onceKey });
      return;
    }
    if (isPrivatePath(window.location.pathname) || (onceKey && !firstTime(onceKey))) return;
    loadPixel();
    const body = { visitor: visitorId(), event_id: newId(), page: window.location.pathname, pixel: !!config?.pixel_id, ...event };
    void touched.then(() => post<{ event: PixelEvent | null }>('events', body)).then((res) => { if (res?.event) fire(res.event); });
  } catch { /* a loja segue sem a medição */ }
}

let syncing = false;
/** Compra, assinatura, contato e cadastro confirmados no servidor: o Pixel repete com o mesmo event_id, uma vez. */
export async function syncConversions() {
  if (syncing || !canTrack() || !pixelReady() || isPrivatePath(window.location.pathname)) return;
  syncing = true;
  try {
    const visitor = visitorId();
    const list = (await post<{ events: PixelEvent[] }>('conversions', { visitor }))?.events ?? [];
    if (!list.length) return;
    const claimed = (await post<{ claimed: string[] }>('conversions', { visitor, ids: list.map((e) => e.event_id) }))?.claimed ?? [];
    list.filter((e) => claimed.includes(e.event_id)).forEach(fire);
  } finally {
    syncing = false;
  }
}

/** Troca de página. Chamado uma vez por caminho. */
export function enterPage(path: string) {
  if (page.path === path) return;
  page = { path, viewed: false };
  waiting = [];
  showPage();
}

function showPage() {
  if (page.viewed || !page.path || !canTrack()) return;
  page.viewed = true;
  pageView();
  void syncConversions();
}

/* ------------------------------------------------------------------ consentimento */

function deleteMetaCookies() {
  const parts = window.location.hostname.split('.');
  const domains = ['', ...parts.map((_, i) => `; domain=.${parts.slice(i).join('.')}`)];
  for (const name of ['_fbp', '_fbc']) for (const d of domains) document.cookie = `${name}=; expires=Thu, 01 Jan 1970 00:00:00 GMT; path=/${d}`;
}

export function setConsent(choice: 'granted' | 'denied') {
  if (!config) return;
  consent = choice;
  write(CONSENT, JSON.stringify({ c: choice, v: config.consent_version, at: new Date().toISOString() }));
  if (choice === 'denied') {
    waiting = [];
    window.fbq?.('consent', 'revoke');
    deleteMetaCookies();
  }
  sendTouch(true);
  publish();
  if (choice === 'granted') {
    showPage();
    const queued = waiting;
    waiting = [];
    queued.forEach((w) => trackMarketing(w.event, w.onceKey));
  }
}

/* ------------------------------------------------------------------ início */

let started = false;
/** Roda uma vez, fora do painel. */
export async function startMarketing() {
  if (started || isAdminHost() || window.location.pathname.startsWith('/admin')) return;
  started = true;
  const url = new URL(window.location.href);
  const key = url.searchParams.get(TEST_PARAM);
  if (key !== null) {
    // Link de teste do painel: guarda a chave neste navegador e tira do endereço. ?meta_teste=sair desliga.
    if (key === 'sair') { try { localStorage.removeItem(TEST); } catch { /* ignore */ } } else write(TEST, key.slice(0, 60));
    url.searchParams.delete(TEST_PARAM);
    window.history.replaceState(window.history.state, '', url.pathname + url.search + url.hash);
  }
  arrival = arrivalFrom(url, document.referrer);
  const answer = await post<Config>('config', { test_key: read(TEST) || '' });
  // Medição desligada no painel: nada é guardado, enviado nem perguntado.
  if (!answer?.tracking || typeof answer.consent_version !== 'string') return;
  config = answer;
  consent = storedConsent(read(CONSENT), answer.consent_version);
  sendTouch(true);
  publish();
  showPage();
  const queued = waiting;
  waiting = [];
  queued.forEach((w) => trackMarketing(w.event, w.onceKey));
}
