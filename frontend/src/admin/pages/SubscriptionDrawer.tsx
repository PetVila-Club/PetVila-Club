import { useState } from 'react';
import { BILLING_LABEL, dateTime } from '../../lib/format';
import { adminApi, useAdminApi } from '../api';
import type { SubscriptionDetail } from '../api';
import { Badge, Btn, Drawer, ErrorBox, Field, fmt, Loading, statusTone, useAction, useAdmin } from '../ui';
import PaymentDrawer, { paymentTone } from './PaymentDrawer';

const MODALITY: Record<number, string> = { 1: 'Mensal', 3: 'Trimestral', 6: 'Semestral', 12: 'Anual' };

type Verb = 'cancel' | 'release' | 'pause' | 'resume';
const ACTIONS: Record<Verb, { label: string; variant: 'default' | 'danger'; help: string; needsReason: boolean }> = {
  cancel: {
    label: 'Cancelar assinatura', variant: 'danger', needsReason: true,
    help: 'Segue as regras de fidelidade: dentro do período, o cancelamento fica agendado para o fim dele e as cobranças seguem até lá. Em até 7 dias da contratação vale o arrependimento. Antes do corte do ciclo não há nova cobrança; depois do corte o ciclo já processado é entregue.',
  },
  release: {
    label: 'Liberar da fidelidade e cancelar agora', variant: 'danger', needsReason: true,
    help: 'Exceção à fidelidade, só do gestor. Cancela já, sem esperar o fim do período. A justificativa fica registrada.',
  },
  pause: {
    label: 'Pausar', variant: 'default', needsReason: true,
    help: 'Suspende as cobranças no Asaas. Durante a fidelidade, os dias pausados são somados ao fim do período.',
  },
  resume: { label: 'Retomar', variant: 'default', needsReason: false, help: 'Reativa as cobranças a partir de amanhã ou da próxima data já prevista.' },
};

/** Dia de receber no /admin: o atendimento pode trocar para qualquer dia de 1 a 28, mesmo fora dos dias liberados. */
function DeliveryDayRow({ id, data, onDone }: { id: number; data: SubscriptionDetail; onDone: () => Promise<void> }) {
  const { busy, run } = useAction();
  const { toast } = useAdmin();
  const [editing, setEditing] = useState(false);
  const opts = data.delivery_day_options!;
  const [day, setDay] = useState<number>(data.delivery_day || opts.allowed[0] || 15);
  const save = () => run(async () => {
    const res = await adminApi.post<{ message: string }>(`/subscriptions/${id}/delivery_day/`, { day });
    toast(res.message);
    setEditing(false);
    await onDone();
  });
  return (
    <div>
      <p>
        Dia de receber: <strong>{data.delivery_day ? `todo dia ${data.delivery_day}` : 'não escolhido (cobra no dia da contratação)'}</strong>
        {opts.next_delivery_on && ` · próxima entrega até ${fmt.date(opts.next_delivery_on)}`}
        {data.delivery_transit_days != null && <span className="adm-muted"> · frete {data.delivery_transit_days} dias úteis</span>}
        {opts.can_change && !editing && <> <Btn size="sm" variant="ghost" onClick={() => setEditing(true)}>Trocar dia</Btn></>}
      </p>
      {editing && (
        <div className="adm-row">
          <select value={day} onChange={(e) => setDay(Number(e.target.value))} disabled={busy}>
            {Array.from({ length: opts.max_day }, (_, i) => i + 1).map((d) => (
              <option key={d} value={d}>Dia {d}{opts.allowed.includes(d) ? '' : ' (fora dos dias liberados)'}</option>
            ))}
          </select>
          <Btn size="sm" variant="primary" busy={busy} disabled={day === data.delivery_day} onClick={save}>Salvar e avisar o Asaas</Btn>
          <Btn size="sm" variant="ghost" onClick={() => setEditing(false)}>Voltar</Btn>
        </div>
      )}
    </div>
  );
}

export default function SubscriptionDrawer({ id, onClose, onChange }: { id: number; onClose: () => void; onChange: () => void }) {
  const { me } = useAdmin();
  const { data, error, loading, reload } = useAdminApi<SubscriptionDetail>(`/admin/subscriptions/${id}/`);
  const { busy, run } = useAction();
  const { toast } = useAdmin();
  const [verb, setVerb] = useState<Verb | null>(null);
  const [reason, setReason] = useState('');
  const [payment, setPayment] = useState<number | null>(null);

  const refresh = async () => { await reload(); onChange(); };
  const confirm = () => verb && run(async () => {
    const res = await adminApi.post<{ message: string }>(`/subscriptions/${id}/${verb}/`, { reason });
    toast(res.message);
    setVerb(null); setReason('');
    await refresh();
  });
  const generate = (cycleId: number) => run(async () => {
    await adminApi.post(`/cycles/${cycleId}/generate-kit/`);
    await refresh();
  }, 'Sugestão de kit gerada na Curadoria');

  const a = data?.shipping_address;
  return (
    <Drawer open wide title={data ? `${data.number} · ${data.plan}` : 'Assinatura'} onClose={onClose}
      footer={<Btn onClick={refresh} busy={loading}>Atualizar</Btn>}>
      {error ? <ErrorBox error={error} retry={reload} /> : !data ? <Loading /> : (
        <div className="adm-grid">
          <section className="adm-grid adm-grid--2">
            <div>
              <h3>{data.kind_label} <Badge tone={statusTone(data.status)}>{data.status_label}</Badge></h3>
              <p><strong>{data.plan}</strong>{data.dog && ` · ${data.dog}`}{data.kind === 'food' && ` · ${data.quantity} un. a cada ${data.frequency_days} dias`}</p>
              <p>{fmt.money(data.price_cents)} por ciclo{data.shipping_cents > 0 && ` + frete ${fmt.money(data.shipping_cents)}`} · {BILLING_LABEL[data.billing_type] || data.billing_type}{data.billing_type === 'CREDIT_CARD' && data.card_last4 ? ` final ${data.card_last4}` : ''}</p>
              {data.billing_type === 'CREDIT_CARD' && data.card_refused_at && (
                <p className="adm-muted">Cartão recusado em {dateTime(data.card_refused_at)}. O Asaas tenta de novo e o cliente foi avisado para trocar o cartão ou mudar para Pix.</p>
              )}
              {data.billing_type === 'PIX' && (
                <p className="adm-muted">Pix Automático: {data.pix_auto_label || 'não oferecido pelo Asaas (conta ainda não liberada ou periodicidade sem débito automático)'}{data.pix_auto_updated_at && ` · conferido em ${dateTime(data.pix_auto_updated_at)}`}</p>
              )}
              {data.commitment_months && <p>Modalidade {MODALITY[data.commitment_months] || `${data.commitment_months} meses`}
                {data.commitment_ends_on && ` · fidelidade até ${fmt.date(data.commitment_ends_on)}`}
                {data.in_regret_window && <> · <Badge tone="info">no prazo de arrependimento</Badge></>}</p>}
              <p className="adm-muted">Desde {fmt.date(data.started_at || data.created_at)} · próxima cobrança {fmt.date(data.next_billing_date)}</p>
              {data.delivery_day_options && <DeliveryDayRow id={id} data={data} onDone={refresh} />}
              {data.paused_at && <p className="adm-muted">Pausada em {dateTime(data.paused_at)}</p>}
              {data.cancel_effective_date && <div className="adm-callout adm-callout--warn">Cancelamento {data.status === 'canceled' ? 'efetivado' : 'agendado'} para {fmt.date(data.cancel_effective_date)}.</div>}
            </div>
            <div>
              <h3>Tutor</h3>
              <strong>{data.customer.name}</strong><p>{data.customer.email}</p><p>{data.customer.phone}</p>
              {a && <address style={{ fontStyle: 'normal' }} className="adm-muted">{a.street}, {a.number}{a.complement && ` · ${a.complement}`}<br />{a.district} · {a.city}/{a.state} · CEP {a.cep}</address>}
            </div>
          </section>

          {data.allowed_actions.length > 0 && (
            <section className="adm-grid">
              <h3>Ações</h3>
              <div className="adm-row">
                {(data.allowed_actions as Verb[]).map((v) => (
                  <Btn key={v} variant={verb === v ? 'primary' : ACTIONS[v].variant} onClick={() => { setVerb(v); setReason(''); }}>{ACTIONS[v].label}</Btn>
                ))}
              </div>
              {verb && (
                <div className="adm-grid">
                  <p className="adm-callout">{ACTIONS[verb].help}</p>
                  {ACTIONS[verb].needsReason && <Field label="Motivo (fica no histórico)">
                    <input value={reason} maxLength={500} autoFocus disabled={busy} onChange={(e) => setReason(e.target.value)} />
                  </Field>}
                  <div className="adm-row">
                    <Btn variant={ACTIONS[verb].variant === 'danger' ? 'danger' : 'primary'} busy={busy}
                      disabled={ACTIONS[verb].needsReason && reason.trim().length < 3} onClick={confirm}>Confirmar: {ACTIONS[verb].label.toLowerCase()}</Btn>
                    <Btn variant="ghost" onClick={() => setVerb(null)}>Voltar</Btn>
                  </div>
                </div>
              )}
            </section>
          )}

          <section>
            <h3>Ciclos</h3>
            {data.cycles.length === 0 ? <p className="adm-muted">Nenhum ciclo ainda.</p> : (
              <div className="adm-table-wrap"><table className="adm-table">
                <thead><tr><th>Ciclo</th><th>Box</th><th>Cobrança</th><th>Corte</th><th className="r">Valor</th><th>Situação</th><th>Kit</th></tr></thead>
                <tbody>{data.cycles.map((c) => (
                  <tr key={c.id}>
                    <td className="adm-cell-title">{c.code}</td><td>{c.plan || '—'}</td><td>{fmt.date(c.billing_date)}{c.expected_delivery_on && <div className="adm-cell-sub">postar até {fmt.date(c.ship_on)} · entrega até {fmt.date(c.expected_delivery_on)}</div>}</td><td>{fmt.date(c.cutoff_date)}</td>
                    <td className="r">{fmt.money(c.price_cents)}</td>
                    <td><Badge tone={statusTone(c.status)}>{c.status_label}</Badge>{c.paid_at && <div className="adm-cell-sub">pago {fmt.date(c.paid_at)}</div>}</td>
                    <td>{c.kit ? c.kit.status_label : c.can_generate_kit ? <Btn size="sm" busy={busy} onClick={() => generate(c.id)}>Gerar sugestão</Btn> : '—'}</td>
                  </tr>
                ))}</tbody>
              </table></div>
            )}
          </section>

          {data.box_changes.length > 0 && (
            <section>
              <h3>Trocas de box</h3>
              <ul>{data.box_changes.map((b) => (
                <li key={b.id}>{b.from_plan} → {b.to_plan} a partir do ciclo {b.effective_cycle_number} ({fmt.date(b.effective_on)}) ·
                  {' '}{fmt.money(b.from_price_cents)} → {fmt.money(b.to_price_cents)} · {b.status_label}
                  {b.adjustment_cents > 0 && ` · ${b.adjustment_label}: ${fmt.money(b.adjustment_cents)}`}</li>
              ))}</ul>
            </section>
          )}

          {data.payments && (
            <section>
              <h3>Cobranças</h3>
              {data.payments.length === 0 ? <p className="adm-muted">Nenhuma cobrança registrada.</p> : (
                <div className="adm-table-wrap"><table className="adm-table">
                  <thead><tr><th>Criada</th><th>Referência</th><th className="r">Valor</th><th>Situação</th></tr></thead>
                  <tbody>{data.payments.map((p) => (
                    <tr key={p.id} className="is-click" onClick={() => setPayment(p.id)}>
                      <td>{fmt.date(p.created_at)}</td><td>{p.reference}</td><td className="r">{fmt.money(p.value_cents)}
                        {p.refunded_cents > 0 && <div className="adm-cell-sub">estornado {fmt.money(p.refunded_cents)}</div>}</td>
                      <td><Badge tone={paymentTone(p)}>{p.status_label}</Badge></td>
                    </tr>
                  ))}</tbody>
                </table></div>
              )}
              {me.can.finance && <p className="adm-muted">Clique numa cobrança para estornar.</p>}
            </section>
          )}

          <section>
            <h3>Histórico</h3>
            {data.events.length === 0 ? <p className="adm-muted">Sem eventos.</p> : (
              <ul>{data.events.map((e, i) => {
                const why = typeof e.detail?.reason === 'string' && e.detail.reason ? ` · ${e.detail.reason}` : '';
                return <li key={i}>{dateTime(e.at)} · {e.label} · {e.actor}{why}</li>;
              })}</ul>
            )}
          </section>
        </div>
      )}
      {payment !== null && <PaymentDrawer id={payment} onClose={() => setPayment(null)} onChange={refresh} />}
    </Drawer>
  );
}
