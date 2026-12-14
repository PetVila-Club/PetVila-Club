/**
 * De qual campanha (QR Code / link com UTM) o visitante veio.
 *
 * Guardamos só um id aleatório do navegador e o utm_campaign, por 30 dias (último toque). Nada de cookie de
 * terceiros nem pixel: o id vai no cabeçalho X-PV-Ref das chamadas da loja, para o servidor ligar cadastro,
 * pedido e assinatura à campanha. O convite para deixar o contato também usa isso.
 */

const VISITOR = 'pv.vid';
const REF = 'pv.ref';
const SEEN = 'pv.ref.seen';
const OFFER = 'pv.ref.offer';
const DAYS = 30;

export interface LeadOffer {
  enabled: boolean; title: string; text: string; has_coupon: boolean; gift: string; subscription_promo: string;
  subscription_discount_bp: number; subscription_discount_months: number;
}
export interface CampaignArrival { campaign: string; name: string; offer: LeadOffer | null }

function get(storage: Storage | undefined, key: string): string | null {
  try { return storage?.getItem(key) ?? null; } catch { return null; }
}
function put(storage: Storage | undefined, key: string, value: string) {
  try { storage?.setItem(key, value); } catch { /* navegação privada */ }
}
const local = () => (typeof window !== 'undefined' ? window.localStorage : undefined);
const session = () => (typeof window !== 'undefined' ? window.sessionStorage : undefined);

export function visitorId(): string {
  let id = get(local(), VISITOR);
  if (!id || !/^[A-Za-z0-9-]{8,40}$/.test(id)) {
    id = typeof crypto !== 'undefined' && 'randomUUID' in crypto
      ? crypto.randomUUID()
      : `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 12)}`;
    put(local(), VISITOR, id);
  }
  return id;
}

/** utm_campaign válido de agora (até 30 dias), ou null. */
export function currentCampaign(): string | null {
  const raw = get(local(), REF);
  if (!raw) return null;
  try {
    const { c, at } = JSON.parse(raw) as { c: string; at: number };
    if (!c || Date.now() - at > DAYS * 86400000) return null;
    return c;
  } catch {
    return null;
  }
}

/** Valor do cabeçalho X-PV-Ref (visitante.campanha), só quando há campanha. */
export function refHeader(): string | null {
  const c = currentCampaign();
  return c ? `${visitorId()}.${c}` : null;
}

export function rememberCampaign(code: string) {
  const c = code.trim().toLowerCase().slice(0, 80);
  if (/^[a-z0-9_-]+$/.test(c)) put(local(), REF, JSON.stringify({ c, at: Date.now() }));
}

/** utm_campaign na URL atual (chegada por link de campanha). */
export function campaignFromUrl(search: string): string | null {
  const c = new URLSearchParams(search).get('utm_campaign');
  return c && /^[A-Za-z0-9_-]{1,80}$/.test(c) ? c.toLowerCase() : null;
}

/** Visita já registrada nesta sessão do navegador para a campanha (evita contar cada página). */
export function seenThisSession(code: string): boolean {
  return get(session(), SEEN) === code;
}
export function markSeen(code: string) {
  put(session(), SEEN, code);
}

export function saveArrival(a: CampaignArrival) {
  put(local(), OFFER, JSON.stringify({ ...a, at: Date.now() }));
}
export function savedArrival(): CampaignArrival | null {
  const c = currentCampaign();
  const raw = get(local(), OFFER);
  if (!c || !raw) return null;
  try {
    const a = JSON.parse(raw) as CampaignArrival;
    return a.campaign === c ? a : null;
  } catch {
    return null;
  }
}

const LEAD_STATE = 'pv.lead';
/** "done" (deixou o contato) ou "later" (fechou o convite) por campanha. */
export function leadState(code: string): string | null {
  return get(local(), `${LEAD_STATE}.${code}`);
}
export function setLeadState(code: string, state: 'done' | 'later') {
  put(local(), `${LEAD_STATE}.${code}`, state);
}
