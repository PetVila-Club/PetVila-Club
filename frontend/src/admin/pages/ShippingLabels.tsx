import { useState } from 'react';
import { dateTime } from '../../lib/format';
import { adminApi, useAdminApi, type ShippingLabel } from '../api';
import { Badge, Btn, BulkBar, Card, Drawer, EmptyState, ErrorBox, Field, fmt, Kpi, Loading, MoneyInput, PageHeader, SelectAllBox, SelectBox, Tabs, useAction, useBulk, useSelection } from '../ui';

type Payload = { rows: ShippingLabel[]; totals: { refund_pending: number; refund_pending_cents: number; waiting_cancel: number }; can_refund: boolean };
const refundTone = { none: '', pending: 'warn', confirmed: 'ok', denied: 'danger' } as const;

/** Uma linha do histórico, usada também dentro da expedição. */
export function LabelLine({ label: l }: { label: ShippingLabel }) {
  return <div className="adm-list__item adm-ship"><span><strong>{l.carrier} {l.service}</strong> <Badge tone={!l.active ? 'danger' : l.cancel_requested_at ? 'warn' : 'info'}>{l.status_label}</Badge>
    {l.refund_status !== 'none' && <> <Badge tone={refundTone[l.refund_status]}>{l.refund_label}</Badge></>}
    <span className="adm-cell-sub">Volume {l.volume} · {l.tracking_code || 'sem rastreio'} · {dateTime(l.created_at)}{l.created_by && ` por ${l.created_by}`}</span>
    {!l.active && <span className="adm-cell-sub">Cancelada em {dateTime(l.canceled_at!)}{l.canceled_by && ` por ${l.canceled_by}`}{l.cancel_reason && `: ${l.cancel_reason}`}</span>}
    {l.adjustment_cents !== 0 && <span className="adm-cell-sub">Ajuste {fmt.money(l.adjustment_cents)}: {l.adjustment_note}</span>}</span>
    <span className="adm-num">{fmt.money(l.total_cents)}</span></div>;
}

/** Todas as etiquetas compradas, canceladas incluídas, e a conferência dos reembolsos do Melhor Envio. */
export default function ShippingLabels() {
  const [status, setStatus] = useState('');
  const [q, setQ] = useState('');
  const { data, error, reload } = useAdminApi<Payload>(`/admin/shipping-labels/?status=${status}&q=${encodeURIComponent(q)}`);
  const [open, setOpen] = useState<ShippingLabel | null>(null);
  const pending = (data?.rows ?? []).filter((l) => l.refund_status === 'pending');
  const sel = useSelection(data?.can_refund ? pending.map((l) => l.id) : []);
  const bulk = useBulk();
  const resolve = async (verb: string, done: string) => { await bulk.run(sel.selected, (id) => adminApi.post(`/shipping-labels/${id}/${verb}/`, {}), done); sel.clear(); reload(); };
  return <div className="adm-ship">
    <PageHeader title="Etiquetas" subtitle="Cada etiqueta comprada fica aqui, mesmo depois de cancelada. O reembolso cai na carteira do Melhor Envio: confira no extrato deles e marque." />
    {data && <div className="adm-grid adm-grid--kpi"><Kpi label="Reembolso pendente" value={fmt.money(data.totals.refund_pending_cents)} hint={`${data.totals.refund_pending} etiqueta(s)`} tone={data.totals.refund_pending ? 'warn' : undefined} />
      <Kpi label="Cancelamento sem confirmação" value={data.totals.waiting_cancel} hint="aguardando o Melhor Envio" /></div>}
    <div className="adm-row"><Tabs value={status} onChange={(v) => { setStatus(v); sel.clear(); }} items={[{ value: '', label: 'Todas' }, { value: 'active', label: 'Ativas' }, { value: 'canceled', label: 'Canceladas' }, { value: 'refund_pending', label: 'Reembolso pendente' }]} />
      <span className="adm-spacer" /><input type="search" placeholder="Pedido ou rastreio" aria-label="Buscar etiqueta" value={q} onChange={(e) => setQ(e.target.value)} /></div>
    <BulkBar sel={sel}><Btn size="sm" busy={bulk.busy} onClick={() => resolve('refund-confirm', 'Reembolsos confirmados')}>Reembolso recebido</Btn>
      <Btn size="sm" variant="danger" busy={bulk.busy} onClick={() => window.confirm('Marcar como não reembolsadas? O valor entra como custo no resultado do mês.') && resolve('refund-deny', 'Marcadas como não reembolsadas')}>Não reembolsadas</Btn></BulkBar>
    <Card flush>{error ? <ErrorBox error={error} retry={reload} /> : !data ? <Loading /> : !data.rows.length ? <EmptyState title="Nenhuma etiqueta aqui" /> :
      <div className="adm-table-wrap"><table className="adm-table"><thead><tr>{data.can_refund && <th><SelectAllBox sel={sel} disabled={!pending.length} /></th>}
        <th>Pedido</th><th>Transportadora</th><th>Rastreio</th><th>Situação</th><th className="r">Custo</th><th>Reembolso</th><th /></tr></thead>
        <tbody>{data.rows.map((l) => <tr key={l.id}>{data.can_refund && <td>{l.refund_status === 'pending' && <SelectBox sel={sel} id={l.id} label={l.order_number} />}</td>}
          <td><strong>{l.order_number}</strong><span className="adm-cell-sub">{l.shipment_number} · volume {l.volume} · {dateTime(l.created_at)}</span></td>
          <td>{l.carrier} {l.service}</td><td>{l.tracking_url ? <a href={l.tracking_url} target="_blank" rel="noreferrer">{l.tracking_code}</a> : l.tracking_code || '—'}</td>
          <td><Badge tone={!l.active ? 'danger' : l.cancel_requested_at ? 'warn' : 'info'}>{l.status_label}</Badge>{l.cancel_reason && <span className="adm-cell-sub">{l.cancel_reason}</span>}</td>
          <td className="r">{fmt.money(l.total_cents)}</td>
          <td>{l.refund_status === 'none' ? '—' : <><Badge tone={refundTone[l.refund_status]}>{l.refund_label}</Badge> {fmt.money(l.refund_cents)}</>}</td>
          <td><Btn size="sm" onClick={() => setOpen(l)}>Ver</Btn></td></tr>)}</tbody></table></div>}</Card>
    {open && <LabelDrawer label={open} canRefund={!!data?.can_refund} onClose={() => setOpen(null)} onSaved={() => { setOpen(null); reload(); }} />}
  </div>;
}

function LabelDrawer({ label, canRefund, onClose, onSaved }: { label: ShippingLabel; canRefund: boolean; onClose: () => void; onSaved: () => void }) {
  const { busy, run } = useAction();
  const [refund, setRefund] = useState<number | null>(label.refund_cents || label.total_cents);
  const [adjust, setAdjust] = useState<number | null>(label.adjustment_cents);
  const [note, setNote] = useState(label.adjustment_note);
  const act = (verb: string, body: unknown, done: string) => run(async () => { await adminApi.post(`/shipping-labels/${label.id}/${verb}/`, body); onSaved(); }, done);
  return <Drawer open title={`${label.order_number} · etiqueta`} onClose={onClose}><div className="adm-grid">
    <div className="adm-list"><LabelLine label={label} /></div>
    <p className="adm-muted">Código no Melhor Envio: {label.external_id}{label.refund_at && ` · reembolso conferido em ${dateTime(label.refund_at)}${label.refund_by ? ` por ${label.refund_by}` : ''}`}</p>
    {canRefund && label.refund_status !== 'none' && <section className="adm-sub-card"><h4>Reembolso</h4>
      <Field label="Valor devolvido na carteira" hint={`Pago pela etiqueta: ${fmt.money(label.total_cents)}. A diferença entra como custo.`}><MoneyInput value={refund} onChange={setRefund} /></Field>
      <div className="adm-row"><Btn variant="primary" busy={busy} disabled={refund === null} onClick={() => act('refund-confirm', { cents: refund }, 'Reembolso confirmado')}>Confirmar reembolso</Btn>
        <Btn variant="danger" busy={busy} onClick={() => act('refund-deny', {}, 'Marcada como não reembolsada')}>Não foi reembolsada</Btn></div></section>}
    {canRefund && <section className="adm-sub-card"><h4>Ajuste da transportadora</h4>
      <p className="adm-muted">Cobrança ou crédito depois da postagem, por exemplo por peso diferente. Use sinal de menos para crédito.</p>
      <div className="adm-form"><Field label="Valor do ajuste"><MoneyInput value={adjust} onChange={setAdjust} /></Field>
        <Field label="Motivo"><input value={note} maxLength={255} onChange={(e) => setNote(e.target.value)} /></Field></div>
      <Btn busy={busy} disabled={adjust === null || !note.trim()} onClick={() => act('adjust', { cents: adjust, note }, 'Ajuste salvo')}>Salvar ajuste</Btn></section>}
  </div></Drawer>;
}
