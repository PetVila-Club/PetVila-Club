import { useState } from 'react';
import { BILLING_LABEL, dateTime } from '../../lib/format';
import { adminApi, useAdminApi } from '../api';
import type { PaymentDetail } from '../api';
import { Badge, Btn, Drawer, ErrorBox, Field, fmt, Loading, MoneyInput, useAction } from '../ui';

export function paymentTone(p: { is_paid: boolean; status: string; refunded_cents: number }): 'ok' | 'warn' | 'danger' | 'info' | '' {
  if (p.status.startsWith('REFUND') || p.status.startsWith('CHARGEBACK') || p.status === 'OVERDUE') return 'danger';
  if (p.refunded_cents > 0) return 'warn';
  if (p.is_paid) return 'ok';
  if (p.status === 'DELETED') return '';
  return 'warn';
}

function newKey() {
  return Math.random().toString(36).slice(2) + Date.now().toString(36);
}

export default function PaymentDrawer({ id, onClose, onChange }: { id: number; onClose: () => void; onChange?: () => void }) {
  const { data, error, loading, reload } = useAdminApi<PaymentDetail>(`/admin/payments/${id}/`);
  const { busy, run } = useAction();
  const [value, setValue] = useState<number | null>(null);
  const [reason, setReason] = useState('');
  // Uma chave por tela de estorno: clique duplo ou reenvio não duplicam a devolução.
  const [key, setKey] = useState(newKey);

  const refresh = async () => { await reload(); onChange?.(); };
  const refund = () => run(async () => {
    await adminApi.post(`/payments/${id}/refund/`, { value_cents: value, reason, key });
    setValue(null); setReason(''); setKey(newKey());
    await refresh();
  }, 'Estorno enviado ao Asaas');
  const reprocess = (eventId: number) => run(async () => {
    await adminApi.post(`/payment-events/${eventId}/reprocess/`);
    await refresh();
  }, 'Evento reprocessado');
  // Busca no Asaas a situação e os estornos feitos direto lá (sem esperar a conferência automática).
  const syncAsaas = () => run(async () => {
    await adminApi.post(`/payments/${id}/sync/`);
    await refresh();
  }, 'Cobrança conferida no Asaas');

  const valid = value !== null && value > 0 && !!data && value <= data.refundable_cents && reason.trim().length > 2;

  return (
    <Drawer open wide title={data ? `Cobrança ${data.external_id}` : 'Cobrança'} onClose={onClose}
      footer={<>
        {data?.can_reprocess && <Btn onClick={syncAsaas} busy={busy}>Conferir no Asaas</Btn>}
        <Btn onClick={refresh} busy={loading}>Atualizar</Btn>
      </>}>
      {error ? <ErrorBox error={error} retry={reload} /> : !data ? <Loading /> : (
        <div className="adm-grid">
          <section className="adm-grid adm-grid--2">
            <div>
              <h3>{fmt.money(data.value_cents)} <Badge tone={paymentTone(data)}>{data.status_label}</Badge></h3>
              <p>{data.reference} · {data.purpose_label}</p>
              <p className="adm-muted">{BILLING_LABEL[data.billing_type] || data.billing_type} · criada em {dateTime(data.created_at)}
                {data.confirmed_at && ` · paga em ${dateTime(data.confirmed_at)}`}</p>
              {data.net_value_cents !== null && <p className="adm-muted">Líquido recebido: {fmt.money(data.net_value_cents)}</p>}
              {data.refunded_cents > 0 && <p><strong>Estornado: {fmt.money(data.refunded_cents)}</strong></p>}
              {data.invoice_url && <p><a href={data.invoice_url} target="_blank" rel="noreferrer">Abrir fatura no Asaas ↗</a></p>}
            </div>
            <div>
              <h3>Cliente</h3>
              <strong>{data.customer.name}</strong><p>{data.customer.email}</p><p>{data.customer.phone}</p>
            </div>
          </section>

          {data.can_refund && (
            <section className="adm-grid">
              <h3>Estornar</h3>
              <p className="adm-muted">Pode devolver até {fmt.money(data.refundable_cents)}. O valor volta ao cliente pelo Asaas (Pix ou fatura do cartão).
                Acima da alçada do financeiro, só o gestor estorna.</p>
              <div className="adm-form">
                <Field label="Valor a devolver" hint={<button type="button" className="adm-link" onClick={() => setValue(data.refundable_cents)}>Devolver tudo</button>}>
                  <MoneyInput value={value} onChange={setValue} disabled={busy} />
                </Field>
                <Field label="Motivo (fica no histórico)">
                  <input value={reason} maxLength={500} disabled={busy} onChange={(e) => setReason(e.target.value)} placeholder="Ex.: produto avariado" />
                </Field>
              </div>
              <div><Btn variant="danger" busy={busy} disabled={!valid}
                onClick={() => window.confirm(`Confirma o estorno de ${fmt.money(value)} para ${data.customer.name}?`) && refund()}>
                Estornar {value ? fmt.money(value) : ''}</Btn></div>
            </section>
          )}

          <section>
            <h3>Estornos</h3>
            {data.refunds.length === 0 ? <p className="adm-muted">Nenhum estorno.</p> : (
              <div className="adm-table-wrap"><table className="adm-table">
                <thead><tr><th>Quando</th><th className="r">Valor</th><th>Motivo</th><th>Quem</th><th>Situação</th></tr></thead>
                <tbody>{data.refunds.map((r) => (
                  <tr key={r.id}><td>{dateTime(r.created_at)}</td><td className="r">{fmt.money(r.value_cents)}</td><td>{r.reason}</td>
                    <td>{r.requested_by}</td><td><Badge tone={r.status === 'done' ? 'ok' : r.status === 'failed' ? 'danger' : 'warn'}>{r.status_label}</Badge>
                      {r.error && <div className="adm-cell-sub">{r.error}</div>}</td></tr>
                ))}</tbody>
              </table></div>
            )}
          </section>

          <section>
            <h3>Eventos recebidos do Asaas</h3>
            {data.events.length === 0 ? <p className="adm-muted">Nenhum evento recebido para esta cobrança.</p> : (
              <div className="adm-table-wrap"><table className="adm-table">
                <thead><tr><th>Recebido</th><th>Evento</th><th>Resultado</th><th /></tr></thead>
                <tbody>{data.events.map((e) => (
                  <tr key={e.id}><td>{dateTime(e.received_at)}</td><td>{e.event_type}</td>
                    <td>{e.error ? <Badge tone="danger">Erro</Badge> : e.result}{e.error && <div className="adm-cell-sub">{e.error}</div>}</td>
                    <td className="r">{e.error && data.can_reprocess && <Btn size="sm" busy={busy} onClick={() => reprocess(e.id)}>Reprocessar</Btn>}</td></tr>
                ))}</tbody>
              </table></div>
            )}
          </section>
        </div>
      )}
    </Drawer>
  );
}
