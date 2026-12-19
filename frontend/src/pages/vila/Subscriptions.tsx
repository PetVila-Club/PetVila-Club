import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { api, health } from '../../api/client';
import type { BoxOption, Subscription } from '../../api/types';
import { Alert, Empty, Spinner, StatusBadge } from '../../components/common';
import { rememberReturn } from '../../components/PayFlow';
import { PaymentBox } from '../../components/PaymentBox';
import { BILLING_LABEL, commitmentLabel, date, money } from '../../lib/format';
import { shortDay } from '../../components/DeliveryDay';
import { errorMessage, useApi } from '../../lib/useApi';

interface DayOption { day: number; next_delivery_on: string; next_billing_on: string; current: boolean }

/** Dia de receber: o assinante escolhe (ou troca) o dia do mês, entre os dias liberados pela PetVila. */
function DeliveryDayPanel({ sub, onChange }: { sub: Subscription; onChange: () => void }) {
  const [opts, setOpts] = useState<{ can_change: boolean; days: DayOption[]; pix_auto_warning: boolean; reason: string } | null>(null);
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  const load = async () => {
    setError('');
    try {
      setOpts(await api(`/me/subscriptions/${sub.id}/delivery-day/`));
    } catch (err) {
      setError(errorMessage(err));
    }
  };
  const choose = async (day: number) => {
    setBusy(true);
    setError('');
    try {
      const res = await api<{ message: string }>(`/me/subscriptions/${sub.id}/delivery-day/`, { body: { day } });
      setMessage(res.message);
      setOpts(null);
      onChange();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="stack">
      {opts === null ? (
        <div>
          <button type="button" className="btn btn--sm btn--ghost" onClick={load}>
            {sub.delivery_day ? 'Trocar o dia de receber' : 'Escolher o dia de receber'}
          </button>
        </div>
      ) : !opts.can_change ? (
        <Alert tone="info">{opts.reason}</Alert>
      ) : (
        <fieldset className="stack">
          <legend>Em que dia do mês você quer receber?</legend>
          <div className="choice-grid">
            {opts.days.map((o) => (
              <button type="button" key={o.day} className="choice" disabled={busy || o.current} onClick={() => choose(o.day)}
                style={{ textAlign: 'left', cursor: o.current ? 'default' : 'pointer' }}>
                <strong>Todo dia {o.day}{o.current ? ' (atual)' : ''}</strong>
                {!o.current && <span className="small">Próxima entrega até {shortDay(o.next_delivery_on)}</span>}
                {!o.current && <span className="small muted">Cobrança em {date(o.next_billing_on)}</span>}
              </button>
            ))}
          </div>
          <p className="small muted">
            A próxima entrega já sai no dia novo. Para não cobrar duas vezes em poucos dias, a primeira cobrança no dia novo
            fica a pelo menos 20 dias da última.
            {opts.pix_auto_warning ? ' Como a data de cobrança muda, o seu banco pode pedir para autorizar o Pix Automático de novo no próximo pagamento.' : ''}
          </p>
          <button type="button" className="btn--link small" onClick={() => setOpts(null)}>Voltar</button>
        </fieldset>
      )}
      {message && <Alert tone="ok">{message}</Alert>}
      {error && <Alert tone="error">{error}</Alert>}
    </div>
  );
}

/** Troca de box a cada trimestre, sem recomeçar o contrato. */
function BoxChangePanel({ sub, onChange }: { sub: Subscription; onChange: () => void }) {
  const [options, setOptions] = useState<BoxOption[] | null>(null);
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const change = sub.box_change;

  const run = async (fn: () => Promise<{ message?: string }>) => {
    setBusy(true);
    setError('');
    try {
      const res = await fn();
      setMessage(res.message || '');
      setOptions(null);
      onChange();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  };
  const loadOptions = async () => {
    setError('');
    try {
      const res = await api<{ options: BoxOption[] }>(`/me/subscriptions/${sub.id}/box-options/`);
      setOptions(res.options);
    } catch (err) {
      setError(errorMessage(err));
    }
  };

  const pendingCredit = change?.adjustment === 'credit_offer';
  const pendingCharge = change?.adjustment === 'charge' && !change.adjustment_paid_at && change.adjustment_payment_url;
  const openChange = change && (change.status === 'scheduled' || change.status === 'provider_pending');

  return (
    <div className="box-change stack">
      {openChange && change && (
        <Alert tone="info">
          Troca agendada: do {change.from_plan_name} para o {change.to_plan_name} a partir de {date(change.effective_on)}, por{' '}
          {money(change.to_price_cents)}/mês.{' '}
          {change.status === 'scheduled' && (
            <button type="button" className="btn--link" disabled={busy}
              onClick={() => run(() => api(`/me/subscriptions/${sub.id}/box-change/`, { method: 'DELETE' }))}>Desistir da troca</button>
          )}
        </Alert>
      )}
      {change?.status === 'applied' && (
        <p className="small muted">Troca aplicada: agora você recebe o {change.to_plan_name}.{change.adjustment_label ? ` ${change.adjustment_label}.` : ''}</p>
      )}
      {pendingCharge && change && (
        <Alert tone="warn">
          A troca gerou uma cobrança complementar de {money(change.adjustment_cents)} referente ao mês em andamento.{' '}
          <a href={change.adjustment_payment_url!} target="_blank" rel="noreferrer">Pagar a diferença</a>
        </Alert>
      )}
      {pendingCredit && change && (
        <div className="alert alert--info stack">
          <p>
            Como o novo box é mais barato, sobram {money(change.adjustment_cents)} do mês que você já pagou. Como prefere receber?
          </p>
          <div className="btn-row">
            <button type="button" className="btn btn--sm" disabled={busy}
              onClick={() => run(() => api(`/me/subscriptions/${sub.id}/box-change/settle/`, { body: { choice: 'credit' } }))}>Crédito na loja</button>
            <button type="button" className="btn btn--sm btn--ghost" disabled={busy}
              onClick={() => run(() => api(`/me/subscriptions/${sub.id}/box-change/settle/`, { body: { choice: 'refund' } }))}>Reembolso no cartão</button>
          </div>
        </div>
      )}
      {!openChange && sub.status === 'active' && !sub.cancel_requested_at && (
        options === null ? (
          <div>
            <button type="button" className="btn btn--sm btn--ghost" onClick={loadOptions}>Trocar de box</button>
            {sub.next_box_change_on && <p className="small muted" style={{ marginTop: '0.4rem' }}>Próxima troca possível a partir de {date(sub.next_box_change_on)}.</p>}
          </div>
        ) : (
          <fieldset className="stack">
            <legend>Trocar para</legend>
            {options.length === 0 && <p className="small muted">Nenhum outro box disponível para troca agora.</p>}
            {options.map((o) => (
              <div className="list__item" key={o.plan}>
                <div>
                  <strong>{o.name}</strong> <span className="small muted">{o.tagline}</span>
                  <p className="small">{money(o.price_cents)}/mês na sua modalidade{o.effective_on ? `, a partir de ${date(o.effective_on)}` : ''}</p>
                </div>
                <button type="button" className="btn btn--sm" disabled={busy}
                  onClick={() => run(() => api(`/me/subscriptions/${sub.id}/box-change/`, { body: { plan: o.plan } }))}>Escolher</button>
              </div>
            ))}
            <p className="small muted">A troca vale no próximo trimestre e não recomeça sua fidelidade.</p>
            <button type="button" className="btn--link small" onClick={() => setOptions(null)}>Voltar</button>
          </fieldset>
        )
      )}
      {message && <Alert tone="ok">{message}</Alert>}
      {error && <Alert tone="error">{error}</Alert>}
    </div>
  );
}

/**
 * Forma de pagamento da assinatura: pagar ou trocar o cartão na página segura do Asaas, ou mudar para Pix.
 * O cartão nunca passa pela PetVila (decisão de 19/12/2026): só o final, que o Asaas informa, aparece aqui.
 */
function BillingPanel({ sub, recurring, onChange }: { sub: Subscription; recurring: string[]; onChange: () => void }) {
  const [mode, setMode] = useState<'' | 'card' | 'pix'>('');
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const isCard = sub.billing_type === 'CREDIT_CARD';
  const firstPayment = sub.status === 'pending';
  // 1º pagamento no cartão com a página do Asaas ainda aberta: o botão de pagar já está logo acima.
  const canCard = recurring.includes('CREDIT_CARD') && !(firstPayment && isCard && sub.pending_payment);
  const canPix = recurring.includes('PIX') && isCard;

  const close = () => { setMode(''); setError(''); };
  const send = async (body: Record<string, unknown>) => {
    setBusy(true);
    setError('');
    setMessage('');
    try {
      const res = await api<{ message: string; checkout_url?: string }>(`/me/subscriptions/${sub.id}/billing/`, { body });
      if (res.checkout_url) {
        rememberReturn(window.location.pathname);
        setMessage(res.message);
        window.location.assign(res.checkout_url);
        return;
      }
      setMessage(res.message);
      close();
      onChange();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  if (!canCard && !canPix) return null;
  const cardLabel = isCard && !firstPayment ? 'Trocar cartão' : 'Pagar com cartão';
  return (
    <div className="stack">
      {sub.card_refused_at && isCard && (
        <Alert tone="warn">
          O banco recusou o cartão na última tentativa de cobrança. Vamos tentar de novo nos próximos dias. Para não perder o envio,
          cadastre outro cartão{canPix ? ' ou mude para Pix' : ''}.
        </Alert>
      )}
      {mode === '' && (
        <div className="btn-row">
          {canCard && (
            <button type="button" className="btn btn--sm btn--ghost" onClick={() => { setMessage(''); setMode('card'); }}>{cardLabel}</button>
          )}
          {canPix && <button type="button" className="btn btn--sm btn--ghost" onClick={() => { setMessage(''); setMode('pix'); }}>Mudar para Pix</button>}
        </div>
      )}
      {mode === 'pix' && (
        <div className="alert alert--info stack">
          <p>
            {firstPayment
              ? 'O 1º pagamento passa a ser por Pix: o QR Code aparece aqui mesmo. Ao pagar, o app do banco pode oferecer o Pix Automático para as próximas mensalidades saírem sozinhas.'
              : 'A assinatura passa a ser paga por Pix, inclusive a mensalidade que estiver em aberto. Você recebe o Pix de cada mês por e-mail e, ao pagar, o app do banco pode oferecer o Pix Automático para as próximas saírem sozinhas.'}
          </p>
          <div className="btn-row">
            <button type="button" className="btn btn--sm" disabled={busy} onClick={() => send({ billing_type: 'PIX' })}>Confirmar mudança para Pix</button>
            <button type="button" className="btn btn--sm btn--ghost" onClick={close}>Voltar</button>
          </div>
        </div>
      )}
      {mode === 'card' && (
        <div className="alert alert--info stack">
          <p>
            Você vai para a página segura do Asaas, nosso processador de pagamentos, e digita o cartão lá. A PetVila não vê nem guarda os dados do cartão.
            {firstPayment
              ? ' A 1ª mensalidade é cobrada lá e as próximas saem sozinhas no mesmo cartão.'
              : sub.card_refused_at || sub.status === 'past_due'
                ? ' A mensalidade em aberto é cobrada no cartão novo, e as próximas também.'
                : ' Nada é cobrado agora: o cartão novo passa a valer a partir da próxima mensalidade.'}
            {!isCard && !firstPayment ? ' A assinatura deixa de ser paga por Pix.' : ''}
          </p>
          <div className="btn-row">
            <button type="button" className="btn btn--sm" disabled={busy} onClick={() => send({ billing_type: 'CREDIT_CARD' })}>
              {busy ? 'Abrindo o Asaas…' : 'Ir para a página do Asaas'}
            </button>
            <button type="button" className="btn btn--sm btn--ghost" onClick={close}>Voltar</button>
          </div>
        </div>
      )}
      {message && <Alert tone="ok">{message}</Alert>}
      {error && <Alert tone="error">{error}</Alert>}
    </div>
  );
}

function SubscriptionCard({ sub, recurring, onChange }: { sub: Subscription; recurring: string[]; onChange: () => void }) {
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [confirming, setConfirming] = useState(false);

  const act = async (action: 'cancel' | 'pause' | 'resume') => {
    setBusy(true);
    setError('');
    try {
      const res = await api<{ message: string }>(`/me/subscriptions/${sub.id}/${action}/`, { body: {} });
      setMessage(res.message);
      setConfirming(false);
      onChange();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  const open = !['canceled', 'ended'].includes(sub.status);
  return (
    <article className="card stack">
      <div className="list__item">
        <div>
          <h3>{sub.plan_name || sub.sku_name}{sub.dog_name ? ` · ${sub.dog_name}` : ''}</h3>
          <p className="small muted">{sub.kind_label} · {sub.number}</p>
        </div>
        <StatusBadge status={sub.status} label={sub.status_label} />
      </div>
      <div className="summary small">
        <div className="summary__row"><span>Valor por ciclo</span><strong>{money(sub.total_per_cycle_cents)}</strong></div>
        {sub.kind === 'food' && <div className="summary__row"><span>Entrega</span><span>{sub.quantity} un. a cada {sub.frequency_days} dias</span></div>}
        {sub.commitment_months && <div className="summary__row"><span>Modalidade</span><span>{commitmentLabel(sub.commitment_months)}</span></div>}
        {sub.in_commitment && sub.commitment_ends_on && <div className="summary__row"><span>Fidelidade até</span><span>{date(sub.commitment_ends_on)}</span></div>}
        <div className="summary__row">
          <span>Pagamento</span>
          <span>{BILLING_LABEL[sub.billing_type]}{sub.billing_type === 'CREDIT_CARD' && sub.card_last4 ? ` final ${sub.card_last4}` : ''}</span>
        </div>
        {sub.billing_type === 'PIX' && open && (
          <div className="summary__row">
            <span>Débito automático</span>
            <span>{sub.pix_auto_status === 'active' ? 'Ativo: a mensalidade sai sozinha no vencimento'
              : sub.pix_auto_status === 'created' ? 'Autorize no app do banco ao pagar a próxima mensalidade'
              : 'Você recebe o Pix de cada mês por e-mail'}</span>
          </div>
        )}
        {sub.delivery_day && <div className="summary__row"><span>Dia de receber</span><strong>todo dia {sub.delivery_day}</strong></div>}
        {sub.delivery_day && sub.next_delivery_on && open && <div className="summary__row"><span>Próxima entrega prevista</span><span>até {shortDay(sub.next_delivery_on)}</span></div>}
        <div className="summary__row"><span>Próxima cobrança</span><span>{date(sub.next_billing_date)}</span></div>
        {sub.next_cutoff_date && open && <div className="summary__row"><span>Data de corte para mudanças</span><span>{date(sub.next_cutoff_date)}</span></div>}
        {sub.cancel_effective_date && <div className="summary__row"><span>Cancelamento efetivo em</span><strong>{date(sub.cancel_effective_date)}</strong></div>}
      </div>
      {sub.pending_payment && <PaymentBox payment={sub.pending_payment} onChange={onChange} />}
      {open && !sub.cancel_effective_date && ['CREDIT_CARD', 'PIX'].includes(sub.billing_type) && (
        <BillingPanel sub={sub} recurring={recurring} onChange={onChange} />
      )}
      {sub.delivery_day_available && ['active', 'paused'].includes(sub.status) && !sub.cancel_requested_at && <DeliveryDayPanel sub={sub} onChange={onChange} />}
      {sub.kind === 'kit' && open && <BoxChangePanel sub={sub} onChange={onChange} />}
      {sub.cycles.length > 0 && (
        <details>
          <summary className="small" style={{ cursor: 'pointer', fontWeight: 600 }}>Histórico de ciclos ({sub.cycles.length})</summary>
          <ul className="list small" style={{ marginTop: '0.75rem' }}>
            {sub.cycles.map((c) => (
              <li className="list__item" key={c.id}>
                <span>{c.code} · cobrança {date(c.billing_date)}{c.expected_delivery_on ? ` · entrega até ${date(c.expected_delivery_on)}` : ''}</span>
                <StatusBadge status={c.status} label={c.status_label} />
              </li>
            ))}
          </ul>
        </details>
      )}
      {message && <Alert tone="ok">{message}</Alert>}
      {error && <Alert tone="error">{error}</Alert>}
      {open && !sub.cancel_effective_date && (
        <div className="btn-row">
          {sub.status === 'active' && !sub.in_commitment && <button type="button" className="btn btn--sm btn--ghost" disabled={busy} onClick={() => act('pause')}>Pausar</button>}
          {sub.status === 'paused' && <button type="button" className="btn btn--sm" disabled={busy} onClick={() => act('resume')}>Retomar</button>}
          {!confirming ? (
            <button type="button" className="btn--link small" onClick={() => setConfirming(true)}>Cancelar assinatura</button>
          ) : (
            <div className="alert alert--warn stack" style={{ width: '100%' }}>
              {sub.in_commitment ? (
                <p>
                  Sua modalidade {commitmentLabel(sub.commitment_months).toLowerCase()} tem fidelidade até {date(sub.commitment_ends_on)}. Se confirmar, o
                  cancelamento fica registrado e vale ao fim desse período: as mensalidades e as entregas seguem até lá. Se a contratação tem
                  menos de 7 dias, o cancelamento é imediato e a cobrança é devolvida.
                </p>
              ) : (
                <p>Confirma o cancelamento? Antes da data de corte ({date(sub.next_cutoff_date)}) nenhuma nova cobrança é feita. Depois dela, o ciclo já processado é entregue e o cancelamento vale em seguida. Ciclos pagos são sempre entregues.</p>
              )}
              <div className="btn-row">
                <button type="button" className="btn btn--sm" disabled={busy} onClick={() => act('cancel')}>Confirmar cancelamento</button>
                <button type="button" className="btn btn--sm btn--ghost" onClick={() => setConfirming(false)}>Manter assinatura</button>
              </div>
            </div>
          )}
        </div>
      )}
    </article>
  );
}

export default function Subscriptions() {
  const { data, loading, reload } = useApi<Subscription[]>('/me/subscriptions/');
  const [recurring, setRecurring] = useState<string[]>(['CREDIT_CARD', 'PIX']);
  useEffect(() => {
    health().then((h) => h.billing?.recurring && setRecurring(h.billing.recurring)).catch(() => undefined);
  }, []);
  if (loading) return <Spinner />;
  return (
    <>
      <h2 style={{ fontSize: 'var(--step-1)' }}>Assinaturas</h2>
      {!data?.length && <Empty title="Nenhuma assinatura"><Link to="/planos" className="btn">Ver os boxes</Link></Empty>}
      {data?.map((s) => <SubscriptionCard key={s.id} sub={s} recurring={recurring} onChange={reload} />)}
    </>
  );
}
