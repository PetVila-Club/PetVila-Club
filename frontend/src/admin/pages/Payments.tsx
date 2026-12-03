import { useState } from 'react';
import { BILLING_LABEL, dateTime } from '../../lib/format';
import { adminApi, useAdminApi } from '../api';
import type { PaymentEventRow, PaymentRow } from '../api';
import { Badge, Btn, Card, EmptyState, ErrorBox, fmt, Kpi, Loading, PageHeader, Tabs, useAction, useAdmin } from '../ui';
import PaymentDrawer, { paymentTone } from './PaymentDrawer';

function PaymentsTab() {
  const [status, setStatus] = useState('');
  const [purpose, setPurpose] = useState('');
  const [q, setQ] = useState('');
  const [open, setOpen] = useState<number | null>(null);
  const params = new URLSearchParams();
  if (status) params.set('status', status);
  if (purpose) params.set('purpose', purpose);
  if (q.trim()) params.set('q', q.trim());
  const { data, error, loading, reload } = useAdminApi<PaymentRow[]>(`/admin/payments/?${params}`);
  const rows = data || [];
  const paid = rows.filter((r) => r.is_paid);

  return (
    <>
      <div className="adm-grid adm-grid--kpi">
        <Kpi label="Cobranças na lista" value={fmt.num(rows.length)} />
        <Kpi label="Recebido (na lista)" value={fmt.money(paid.reduce((a, r) => a + r.value_cents, 0))} />
        <Kpi label="Estornado (na lista)" value={fmt.money(rows.reduce((a, r) => a + r.refunded_cents, 0))} />
      </div>
      <div className="adm-row adm-section">
        <input className="adm-search" type="search" placeholder="Buscar cliente, e-mail, PV-…, AS-… ou ID do Asaas" value={q} onChange={(e) => setQ(e.target.value)} />
        <select value={status} onChange={(e) => setStatus(e.target.value)} aria-label="Situação">
          <option value="">Todas as situações</option><option value="paid">Pagas</option><option value="open">Em aberto</option>
          <option value="refunded">Com estorno</option><option value="problem">Vencidas ou contestadas</option>
        </select>
        <select value={purpose} onChange={(e) => setPurpose(e.target.value)} aria-label="Origem">
          <option value="">Todas as origens</option><option value="order">Pedidos da loja</option>
          <option value="subscription">Assinaturas</option><option value="adjustment">Diferença de troca de box</option>
        </select>
      </div>
      <Card className="adm-section" flush>
        {error ? <ErrorBox error={error} retry={reload} /> : !data ? <Loading /> : rows.length === 0 ? <EmptyState title="Nenhuma cobrança neste filtro" /> : (
          <div className="adm-table-wrap" style={{ opacity: loading ? 0.6 : 1 }}>
            <table className="adm-table">
              <thead><tr><th>Criada</th><th>Referência</th><th>Cliente</th><th>Meio</th><th className="r">Valor</th><th className="r">Estornado</th><th>Situação</th></tr></thead>
              <tbody>
                {rows.map((p) => (
                  <tr key={p.id} className="is-click" onClick={() => setOpen(p.id)}>
                    <td>{fmt.date(p.created_at)}<div className="adm-cell-sub">{p.external_id}</div></td>
                    <td className="adm-cell-title">{p.reference}<div className="adm-cell-sub">{p.purpose_label}</div></td>
                    <td>{p.customer.name}<div className="adm-cell-sub">{p.customer.email}</div></td>
                    <td>{BILLING_LABEL[p.billing_type] || p.billing_type}</td>
                    <td className="r">{fmt.money(p.value_cents)}</td>
                    <td className="r">{p.refunded_cents ? fmt.money(p.refunded_cents) : '—'}</td>
                    <td><Badge tone={paymentTone(p)}>{p.status_label}</Badge>{p.confirmed_at && <div className="adm-cell-sub">paga {fmt.date(p.confirmed_at)}</div>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
      {open !== null && <PaymentDrawer id={open} onClose={() => setOpen(null)} onChange={reload} />}
    </>
  );
}

function EventsTab() {
  const [errorsOnly, setErrorsOnly] = useState(false);
  const [q, setQ] = useState('');
  const params = new URLSearchParams();
  if (errorsOnly) params.set('errors', '1');
  if (q.trim()) params.set('q', q.trim());
  const { data, error, loading, reload } = useAdminApi<{ errors: number; events: PaymentEventRow[] }>(`/admin/payment-events/?${params}`);
  const { busy, run } = useAction();

  return (
    <>
      <p className="adm-muted adm-section">Tudo o que o Asaas avisou à loja pelo webhook. Se um evento deu erro (por exemplo, a loja estava fora do ar ou o pedido ainda não existia), reprocesse depois de corrigir a causa.</p>
      {data && data.errors > 0 && <div className="adm-callout adm-callout--danger adm-section">{data.errors} evento(s) com erro aguardando reprocessamento.</div>}
      <div className="adm-row adm-section">
        <input className="adm-search" type="search" placeholder="Buscar ID da cobrança ou tipo de evento" value={q} onChange={(e) => setQ(e.target.value)} />
        <label className="adm-check"><input type="checkbox" checked={errorsOnly} onChange={(e) => setErrorsOnly(e.target.checked)} /> Só com erro</label>
      </div>
      <Card className="adm-section" flush>
        {error ? <ErrorBox error={error} retry={reload} /> : !data ? <Loading /> : data.events.length === 0 ? <EmptyState title="Nenhum evento" /> : (
          <div className="adm-table-wrap" style={{ opacity: loading ? 0.6 : 1 }}>
            <table className="adm-table">
              <thead><tr><th>Recebido</th><th>Evento</th><th>Cobrança</th><th>Resultado</th><th /></tr></thead>
              <tbody>
                {data.events.map((e) => (
                  <tr key={e.id}>
                    <td>{dateTime(e.received_at)}</td><td>{e.event_type}</td><td>{e.payment_external_id || '—'}</td>
                    <td>{e.error ? <><Badge tone="danger">Erro</Badge><div className="adm-cell-sub">{e.error}</div></> : e.result}</td>
                    <td className="r">{e.error && <Btn size="sm" busy={busy} onClick={() => run(async () => {
                      await adminApi.post(`/payment-events/${e.id}/reprocess/`); await reload();
                    }, 'Evento reprocessado')}>Reprocessar</Btn>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </>
  );
}

export default function Payments() {
  const { me } = useAdmin();
  const [tab, setTab] = useState<'payments' | 'events'>('payments');
  return (
    <div>
      <PageHeader title="Cobranças e estornos" subtitle="Todas as cobranças do Asaas (pedidos, assinaturas e trocas de box). Clique numa cobrança para ver detalhes e estornar." />
      {me.can.finance && <Tabs value={tab} onChange={setTab} items={[{ value: 'payments', label: 'Cobranças' }, { value: 'events', label: 'Eventos do Asaas' }]} />}
      {tab === 'payments' ? <PaymentsTab /> : <EventsTab />}
    </div>
  );
}
