import { useState } from 'react';
import { dateTime } from '../../lib/format';
import { adminApi, useAdminApi } from '../api';
import type { PaymentEventRow } from '../api';
import { Badge, Btn, Card, EmptyState, ErrorBox, Loading, PageHeader, Tabs, useAction, useAdmin } from '../ui';
import Sales from './Sales';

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
      <PageHeader title="Vendas e cobranças" subtitle="Tudo o que foi vendido: pedidos da loja, boxes e ração. Veja pagamento e envio de cada venda, abra o pedido para operar ou a cobrança para estornar." />
      {me.can.finance && <Tabs value={tab} onChange={setTab} items={[{ value: 'payments', label: 'Vendas' }, { value: 'events', label: 'Eventos do Asaas' }]} />}
      {tab === 'payments' ? <Sales /> : <EventsTab />}
    </div>
  );
}
