import { useEffect, useState } from 'react';
import { api } from '../api/client';

/**
 * Preço de membro na loja, ligado ou desligado em /admin › Configurações (`subscriber_price_enabled`).
 * Desligado, a loja cobra o preço normal de todos e não pode anunciar preço de membro em lugar nenhum.
 * O último valor fica no navegador só para o texto não piscar enquanto a resposta chega. Sem valor conhecido,
 * a loja não anuncia preço de membro. Quem define preço é sempre o servidor.
 */
const KEY = 'petvila:member-pricing';
const FRESH_MS = 60_000;

let current = readSaved();
let loadedAt = 0;
let pending: Promise<void> | null = null;
const listeners = new Set<(v: boolean) => void>();

function readSaved(): boolean {
  try { return localStorage.getItem(KEY) === 'on'; } catch { return false; }
}

function refresh(): void {
  if (pending || Date.now() - loadedAt < FRESH_MS) return;
  pending = api<{ member_price_enabled?: boolean }>('/club/advantage/')
    .then((res) => {
      loadedAt = Date.now();
      current = res.member_price_enabled !== false;
      try { localStorage.setItem(KEY, current ? 'on' : 'off'); } catch { /* navegação privada */ }
      listeners.forEach((notify) => notify(current));
    })
    .catch(() => undefined) // sem resposta: fica o último valor conhecido
    .finally(() => { pending = null; });
}

/** true quando assinantes em dia pagam preço de membro na loja. */
export function useMemberPricing(): boolean {
  const [on, setOn] = useState(current);
  useEffect(() => {
    listeners.add(setOn);
    setOn(current);
    refresh();
    return () => { listeners.delete(setOn); };
  }, []);
  return on;
}
