import { useEffect, useState } from 'react';
import { api } from '../api/client';

/** Estado público do Club (vagas): o servidor decide; aqui só mostramos o CTA certo. Sem números de vagas. */
export type ClubState = 'pre_launch' | 'open' | 'waitlist';
export interface ClubStatus {
  state: ClubState; accepting: boolean; cta: string; message: string;
  /** Estado de cada box pelo código: cada box esgota sozinho e abre a lista de espera dele. */
  plans?: Record<string, Omit<ClubStatus, 'plans'>>;
}

const FALLBACK: ClubStatus = { state: 'open', accepting: true, cta: 'Escolher meu plano', message: '' };
let cached: Promise<ClubStatus> | null = null;

export function fetchClubStatus(force = false): Promise<ClubStatus> {
  if (!cached || force) {
    cached = api<ClubStatus>('/club/status/', { auth: false }).catch(() => {
      cached = null;
      return FALLBACK; // sem resposta: a página mostra o fluxo normal; o servidor ainda barra no checkout
    });
  }
  return cached;
}

export function useClubStatus(): ClubStatus | null {
  const [status, setStatus] = useState<ClubStatus | null>(null);
  useEffect(() => {
    let alive = true;
    fetchClubStatus().then((s) => { if (alive) setStatus(s); });
    return () => { alive = false; };
  }, []);
  return status;
}

/** Códigos de erro do checkout quando o Club fechou no meio do caminho. */
export const CLUB_CLOSED_CODES = ['club_full', 'club_prelaunch'];

/** Estado de um box (cai no estado do Club se o servidor não mandou o do box). */
export function statusFor(status: ClubStatus | null, code: string | null | undefined): ClubStatus | null {
  if (!status) return null;
  const own = code ? status.plans?.[code] : undefined;
  return own ? { ...own, plans: status.plans } : status;
}

/** Para onde vai o CTA de um plano, conforme o estado do box. */
export function planCta(clubStatus: ClubStatus | null, plan: { code: string; name: string }) {
  const status = statusFor(clubStatus, plan.code);
  if (!status || status.accepting) return { to: `/assinar/${plan.code}`, label: `Assinar o ${plan.name}` };
  const anchor = status.state === 'pre_launch' ? 'faca-parte' : 'lista-de-espera';
  return { to: `/club?plano=${plan.code}#${anchor}`, label: status.cta };
}
