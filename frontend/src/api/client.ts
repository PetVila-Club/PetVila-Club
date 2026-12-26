/**
 * Cliente HTTP da API Django. Tokens JWT ficam no localStorage (sessão do navegador);
 * o access token é renovado automaticamente com o refresh token quando expira.
 */

import { refHeader } from '../lib/attribution';
import { CONVERSION_EVENT, createsConversion, visitorHeader } from '../lib/marketing';

const BASE = (import.meta.env.VITE_API_URL as string | undefined)?.replace(/\/$/, '') || '';
const ACCESS = 'pv.access';
const REFRESH = 'pv.refresh';

export class ApiError extends Error {
  status: number;
  code?: string;
  data: Record<string, unknown>;
  constructor(status: number, message: string, data: Record<string, unknown> = {}) {
    super(message);
    this.status = status;
    this.code = typeof data.code === 'string' ? data.code : undefined;
    this.data = data;
  }
}

function read(key: string): string | null {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
}

export interface Tokens {
  readonly access: string | null;
  readonly refresh: string | null;
  set(access: string, refresh?: string): void;
  clear(): void;
}

function makeTokens(accessKey: string, refreshKey: string): Tokens {
  return {
    get access() { return read(accessKey); },
    get refresh() { return read(refreshKey); },
    set(access: string, refresh?: string) {
      try {
        localStorage.setItem(accessKey, access);
        if (refresh) localStorage.setItem(refreshKey, refresh);
      } catch { /* navegação privada */ }
    },
    clear() {
      try {
        localStorage.removeItem(accessKey);
        localStorage.removeItem(refreshKey);
      } catch { /* ignore */ }
    },
  };
}

function messageFrom(data: Record<string, unknown>, status: number): string {
  if (typeof data.detail === 'string') return data.detail;
  const parts: string[] = [];
  for (const [field, value] of Object.entries(data)) {
    const text = Array.isArray(value) ? value.join(' ') : typeof value === 'string' ? value : '';
    if (text) parts.push(field === 'non_field_errors' ? text : `${labelFor(field)}: ${text}`);
  }
  if (parts.length) return parts.join(' ');
  if (status >= 500) return 'Algo deu errado do nosso lado. Tente novamente em instantes.';
  return 'Não foi possível concluir. Confira os dados e tente novamente.';
}

const LABELS: Record<string, string> = {
  email: 'E-mail', password: 'Senha', full_name: 'Nome', cpf: 'CPF', cep: 'CEP', accept_terms: 'Termos',
  name: 'Nome', weight_kg: 'Peso', estimated_age_years: 'Idade', state: 'UF', number: 'Número',
};
const labelFor = (field: string) => LABELS[field] || field;

/** Segundos até o access token expirar (negativo = já expirou). Null se não der para ler. */
function secondsLeft(token: string): number | null {
  try {
    const payload = JSON.parse(atob(token.split('.')[1].replace(/-/g, '+').replace(/_/g, '/')));
    return typeof payload.exp === 'number' ? payload.exp - Date.now() / 1000 : null;
  } catch {
    return null;
  }
}

export interface RequestOptions {
  method?: string;
  body?: unknown;
  headers?: Record<string, string>;
  auth?: boolean;
}

export type ApiFn = <T>(path: string, opts?: RequestOptions) => Promise<T>;

/**
 * Cada sessão (loja e painel de gestão) tem os próprios tokens e a própria rota de renovação.
 * Assim o login de cliente na loja não tem relação com o login do painel.
 */
export function createSession(accessKey: string, refreshKey: string, refreshPath: string): { tokens: Tokens; api: ApiFn } {
  const tokens = makeTokens(accessKey, refreshKey);
  let refreshing: Promise<boolean> | null = null;

  async function refreshAccess(): Promise<boolean> {
    const refresh = tokens.refresh;
    if (!refresh) return false;
    refreshing ??= fetch(`${BASE}/api/v1${refreshPath}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ refresh }),
    })
      .then(async (res) => {
        if (!res.ok) {
          tokens.clear();
          return false;
        }
        const data = await res.json();
        tokens.set(data.access, data.refresh);
        return true;
      })
      .catch(() => false)
      .finally(() => { refreshing = null; });
    return refreshing;
  }

  async function api<T>(path: string, opts: RequestOptions = {}, retry = true): Promise<T> {
    const headers: Record<string, string> = { Accept: 'application/json', ...(opts.headers || {}) };
    // FormData (envio de fotos) segue como multipart: o navegador define o Content-Type com o boundary.
    const isForm = typeof FormData !== 'undefined' && opts.body instanceof FormData;
    if (opts.body !== undefined && !isForm) headers['Content-Type'] = 'application/json';
    // Catálogo e cotação aceitam token vencido sem 401 (tratam como visitante), então o 401 abaixo nunca
    // dispararia a renovação e um assinante logado veria preço de não membro e a oferta do Club.
    // Renova antes de enviar quando o access token está vencido ou quase.
    if (opts.auth !== false && retry && tokens.access && tokens.refresh) {
      const left = secondsLeft(tokens.access);
      if (left !== null && left < 30) await refreshAccess();
    }
    if (opts.auth !== false && tokens.access) headers.Authorization = `Bearer ${tokens.access}`;
    // Loja: campanha de origem (QR Code / UTM) para atribuir cadastro, pedido e assinatura. O painel não manda.
    if (accessKey === ACCESS) {
      const ref = refHeader();
      if (ref) headers['X-PV-Ref'] = ref;
      const visitor = createsConversion(path) || path === '/auth/register/' ? visitorHeader() : null;
      if (visitor) headers['X-PV-Visitor'] = visitor;
    }
    let res: Response;
    try {
      res = await fetch(`${BASE}/api/v1${path}`, {
        method: opts.method || (opts.body !== undefined ? 'POST' : 'GET'),
        headers,
        body: isForm ? (opts.body as FormData) : opts.body !== undefined ? JSON.stringify(opts.body) : undefined,
      });
    } catch {
      throw new ApiError(0, 'Sem conexão com o servidor. Verifique sua internet e tente de novo.');
    }
    if (res.status === 401 && retry && opts.auth !== false && tokens.refresh) {
      if (await refreshAccess()) return api<T>(path, opts, false);
    }
    if (res.status === 204) return undefined as T;
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new ApiError(res.status, messageFrom(data, res.status), data);
    if (accessKey === ACCESS && createsConversion(path)) window.dispatchEvent(new Event(CONVERSION_EVENT));
    return data as T;
  }

  return { tokens, api: <T,>(path: string, opts?: RequestOptions) => api<T>(path, opts) };
}

const store = createSession(ACCESS, REFRESH, '/auth/refresh/');
/** Sessão da loja (cliente). */
export const tokens = store.tokens;
export const api: ApiFn = store.api;

export async function health(): Promise<{ status: string; payments_fake_mode: boolean; billing?: { store: string[]; recurring: string[] } }> {
  const res = await fetch(`${BASE}/api/health/`);
  return res.json();
}

export function newIdempotencyKey(): string {
  if (typeof crypto !== 'undefined' && 'randomUUID' in crypto) return crypto.randomUUID();
  return `${Date.now()}-${Math.random().toString(36).slice(2)}`;
}
