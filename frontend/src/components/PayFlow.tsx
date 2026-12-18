import { useEffect, useState } from 'react';
import { api } from '../api/client';
import type { Order, Payment } from '../api/types';
import { BILLING_LABEL, money } from '../lib/format';
import { usePaymentMethods } from '../lib/paymentMethods';
import { errorMessage } from '../lib/useApi';
import { Alert } from './common';

/**
 * Pagamento sem cliques a mais (11/12/2026):
 * - cartão: ao concluir o checkout, o cliente vai sozinho para a página segura do Asaas;
 * - com mais de uma cobrança no cartão (ex.: box + itens avulsos), o Asaas devolve o cliente à loja depois de
 *   pagar (/pagamento/concluido) e seguimos para a próxima;
 * - Pix: fica na loja, com o QR Code.
 */
const VISITED = 'pv.pay.visited';
const RETURN = 'pv.pay.return';

function visited(): string[] {
  try {
    return JSON.parse(sessionStorage.getItem(VISITED) || '[]');
  } catch {
    return [];
  }
}

function markVisited(id: string) {
  try {
    sessionStorage.setItem(VISITED, JSON.stringify([...visited(), id].slice(-20)));
  } catch { /* navegação privada */ }
}

export function rememberReturn(path: string) {
  try {
    sessionStorage.setItem(RETURN, path);
  } catch { /* navegação privada */ }
}

export function takeReturn(): string | null {
  try {
    const path = sessionStorage.getItem(RETURN);
    return path && path.startsWith('/') && !path.startsWith('//') ? path : null;
  } catch {
    return null;
  }
}

export function openCard(payment: Payment) {
  if (!payment.invoice_url) return;
  markVisited(payment.external_id);
  rememberReturn(window.location.pathname + window.location.search);
  window.location.assign(payment.invoice_url);
}

const payable = (p: Payment | null | undefined): p is Payment =>
  Boolean(p && !p.is_paid && ['PENDING', 'OVERDUE'].includes(p.status) && p.invoice_url);

/**
 * Com `?pagar=1` (vindo do checkout ou da volta do Asaas), leva o cliente sozinho para a próxima cobrança no
 * cartão ainda não paga. Cada cobrança só abre sozinha uma vez por aba; depois disso fica o botão.
 */
export function AutoCardRedirect({ payments, enabled }: { payments: (Payment | null | undefined)[]; enabled: boolean }) {
  const cards = payments.filter(payable).filter((p) => p.billing_type === 'CREDIT_CARD');
  const seen = visited();
  const next = cards.find((p) => !seen.includes(p.external_id)) || null;
  const [stopped, setStopped] = useState(false);
  const position = next ? cards.indexOf(next) + 1 : 0;

  useEffect(() => {
    if (!enabled || stopped || !next) return;
    const timer = window.setTimeout(() => openCard(next), 1400);
    return () => window.clearTimeout(timer);
  }, [enabled, stopped, next]);

  if (!enabled || stopped || !next) return null;
  return (
    <div className="card card--strong stack autopay" role="status" aria-live="polite">
      <div className="autopay__row">
        <span className="autopay__spinner" aria-hidden="true" />
        <div>
          <strong>Levando você para o pagamento seguro do Asaas…</strong>
          <p className="small muted">
            {cards.length > 1 ? `Pagamento ${position} de ${cards.length}: ` : ''}{money(next.value_cents)} no cartão de crédito.
            {cards.length > 1 ? ' Depois de pagar, você volta para cá e seguimos para o próximo.' : ' Depois de pagar, você volta para cá.'}
          </p>
        </div>
      </div>
      <div className="btn-row">
        <button type="button" className="btn btn--brand btn--sm" onClick={() => openCard(next)}>Ir agora</button>
        <button type="button" className="btn btn--ghost btn--sm" onClick={() => setStopped(true)}>Ficar nesta página</button>
      </div>
    </div>
  );
}

const SHORT: Record<string, string> = { PIX: 'Pix', CREDIT_CARD: 'cartão de crédito' };

/** Troca cartão ↔ Pix de um pedido da loja que ainda não foi pago. A cobrança antiga é cancelada no Asaas. */
export function BillingSwitch({ order, onChanged }: { order: Order; onChanged: (o: Order) => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const methods = usePaymentMethods();
  const payment = order.payment;
  if (order.status !== 'pending_payment' || (payment && payment.is_paid)) return null;
  const current = payment && payment.status !== 'DELETED' ? payment.billing_type : '';
  const options = ['PIX', 'CREDIT_CARD'].filter((b) => b !== current && methods.store.includes(b));

  const change = async (billing: string) => {
    setBusy(true);
    setError('');
    try {
      const updated = await api<Order>(`/me/orders/${order.id}/billing/`, { body: { billing_type: billing } });
      onChanged(updated);
      if (billing === 'CREDIT_CARD' && payable(updated.payment)) openCard(updated.payment);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="billing-switch stack" style={{ ['--stack' as string]: '0.5rem' }}>
      <p className="small">
        {current ? <>Pagando com <strong>{BILLING_LABEL[current] || current}</strong>. </> : <>Este pedido está sem cobrança. </>}
        {options.map((b, i) => (
          <span key={b}>
            {i > 0 && ' ou '}
            <button type="button" className="btn--link" disabled={busy} onClick={() => change(b)}>
              {busy ? 'Trocando…' : `${current ? 'Prefiro pagar com' : 'Pagar com'} ${SHORT[b]}`}
            </button>
          </span>
        ))}
      </p>
      {error && <Alert tone="error">{error}</Alert>}
    </div>
  );
}
