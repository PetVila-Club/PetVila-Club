import { useState } from 'react';
import type { Order } from '../../api/types';
import { BILLING_LABEL, dateTime } from '../../lib/format';
import { adminApi, useAdminApi, type ShippingLabel } from '../api';
import { Badge, Btn, Drawer, ErrorBox, Field, fmt, Loading, statusTone, useAction } from '../ui';
import { DeleteTestDrawer } from './CleanupDrawer';
import { BoxPackageInfo, MelhorEnvioLabel, type LabelInfo } from './MelhorEnvio';
import { PackingConference, type ConferenceInfo } from './PackingConference';
import { FiscalEditor, IncidentsPanel, ReturnForm, type FiscalRow, type IncidentRow } from './ShipmentExtras';

type Customer = { name: string; email: string; phone: string };
type ShipmentDetail = {
  id: number; number: string; reference: string; kind: string; kind_label: string; status: string; status_label: string;
  customer: Customer; shipping_address: Record<string, string>; order_id: number | null; resend_of: number | null;
  carrier: string; service: string; tracking_code: string; tracking_url: string; checked_by: string | null;
  created_at: string; shipped_at: string | null; delivered_at: string | null;
  lines: { id: number; sku_code: string; product_name: string; quantity: number; dog: string | null; lot: string | null }[];
  divergences: { sku: string; expected: number; counted: number; kind: string }[];
  allowed_actions: string[]; label: LabelInfo; labels: ShippingLabel[]; conference: ConferenceInfo | null; blocked_reason: string;
  ship_on?: string | null; expected_delivery_on?: string | null; fiscal_ready: boolean; fiscal_reason: string;
  fiscal_documents: FiscalRow[];
  can_print: boolean;
  box_cancel: { allowed: boolean; reason: string; refunded_cents: number; remaining_cents: number; full: boolean } | null;
  history: { action: string; label: string; at: string; actor: string; reason: string }[];
  incidents: IncidentRow[]; can_incident: boolean; can_resend: boolean; can_return: boolean; can_fiscal: boolean; can_issue_fiscal: boolean;
};
type OrderDetail = Omit<Order, 'shipments' | 'payment'> & {
  payment: { status_label: string } | null; customer: Customer; shipments: ShipmentDetail[]; can_cancel: boolean;
  paid_cancel: { allowed: boolean; reason: string; refunded_cents: number; remaining_cents: number } | null; coupon_code: string; coupon_discount_cents: number;
  archived: boolean; can_archive: boolean; can_delete: boolean;
};

function Address({ address: a }: { address: Record<string, string> }) {
  return <address style={{ fontStyle: 'normal' }}><strong>{a.recipient}</strong><br />
    {a.street}, {a.number}{a.complement && ` · ${a.complement}`}<br />
    {a.district} · {a.city}/{a.state}<br />CEP {a.cep}</address>;
}

function ShipmentPanel({ shipment: s, onChange }: { shipment: ShipmentDetail; onChange: () => Promise<void> }) {
  const { busy, run } = useAction();
  const [counts, setCounts] = useState<Record<string, string>>({});
  const [carrier, setCarrier] = useState('');
  const [tracking, setTracking] = useState('');
  const [trackingUrl, setTrackingUrl] = useState('');
  const expected = s.lines.reduce<Record<string, number>>((all, line) => {
    all[line.sku_code] = (all[line.sku_code] || 0) + line.quantity;
    return all;
  }, {});
  const can = (action: string) => s.allowed_actions.includes(action);
  const act = (verb: string, body: unknown, message: string) => run(async () => {
    await adminApi.post(`/shipments/${s.id}/${verb}/`, body);
    await onChange();
  }, message);
  const countsReady = Object.keys(expected).length > 0 && Object.keys(expected).every((code) =>
    counts[code]?.trim() !== '' && counts[code] !== undefined && Number.isInteger(Number(counts[code])) && Number(counts[code]) >= 0);

  return <section className="adm-grid">
    <div><h3>{s.number} · {s.kind_label}</h3><Badge tone={statusTone(s.status)}>{s.status_label}</Badge>
      <p className="adm-muted">{s.reference}{s.resend_of ? ' · Reenvio independente da entrega original' : ''}</p></div>
    <p>Separação → conferência → etiqueta → envio → entrega. O andamento é compartilhado com a Minha Vila.</p>
    <div className="adm-table-wrap"><table className="adm-table"><thead><tr><th>Produto / SKU</th><th>Quantidade</th></tr></thead>
      <tbody>{s.lines.map((l) => <tr key={l.id}><td><strong>{l.product_name}</strong><br />{l.sku_code}
        {l.dog && <div>Para {l.dog}</div>}{l.lot && <div>Lote: {l.lot}</div>}</td><td>{l.quantity}</td></tr>)}</tbody></table></div>
    {s.blocked_reason && <div className="adm-callout adm-callout--warn">{s.blocked_reason}</div>}
    {s.ship_on && !['shipped', 'delivered', 'canceled'].includes(s.status) && (
      <div className="adm-callout">Dia de receber do assinante: postar até {fmt.date(s.ship_on)} para chegar até {fmt.date(s.expected_delivery_on)}. Pode sair antes, se estiver pronto.</div>
    )}
    {can('start') && <Btn variant="primary" busy={busy} onClick={() => act('start', {}, 'Separação iniciada e Minha Vila atualizada')}>Iniciar separação</Btn>}
    {s.divergences.length > 0 && <div className="adm-callout adm-callout--warn">Corrija as divergências antes do envio:
      <ul>{s.divergences.map((d) => <li key={d.sku}>{d.sku}: esperado {d.expected}, contado {d.counted} ({d.kind})</li>)}</ul></div>}
    {can('check') && <section className="adm-grid"><h4>Conferência dos itens separados</h4>
      <p>Informe a quantidade que você contou de cada SKU. Diferenças bloqueiam o envio.</p>
      <div className="adm-form">{Object.entries(expected).map(([code, qty]) => <Field key={code} label={`${code} · esperado: ${qty}`}>
        <input type="number" min="0" step="1" value={counts[code] ?? ''} disabled={busy}
          onChange={(e) => setCounts((current) => ({ ...current, [code]: e.target.value }))} />
      </Field>)}</div>
      <Btn variant="primary" busy={busy} disabled={!countsReady} onClick={() => act('check', {
        counted: Object.fromEntries(Object.keys(expected).map((code) => [code, Number(counts[code])])),
      }, 'Conferência registrada')}>Registrar conferência</Btn></section>}
    {s.checked_by && <p className="adm-muted">Última conferência: {s.checked_by}</p>}
    <section><h4>Documento fiscal</h4>
      {!s.fiscal_ready && <div className="adm-callout adm-callout--warn">{s.fiscal_reason} A separação pode continuar; o envio aguarda a liberação fiscal.</div>}
      {s.fiscal_documents.map((d) => <FiscalEditor key={d.id} doc={d} isBox={s.kind === 'kit'} canEdit={s.can_fiscal} canIssue={s.can_issue_fiscal} canPrint={s.can_print} onChange={onChange} />)}
      {!s.fiscal_ready && !s.can_fiscal && !s.can_issue_fiscal && <p className="adm-muted">O financeiro registra a autorização da nota antes da expedição.</p>}
    </section>
    {s.label.package && <BoxPackageInfo pkg={s.label.package} />}
    {s.conference && s.status !== 'canceled' && <PackingConference shipmentId={s.id} info={s.conference} onChange={onChange} />}
    <MelhorEnvioLabel shipmentId={s.id} label={s.label} labels={s.labels} actions={s.allowed_actions} onChange={onChange} />
    {can('label') && !s.label.pending_purchase && <section className="adm-grid"><h4>{can('buy_label') ? 'Ou registre uma etiqueta feita fora do Melhor Envio' : 'Etiqueta e rastreio'}</h4><div className="adm-form">
      <Field label="Transportadora"><input value={carrier} maxLength={80} onChange={(e) => setCarrier(e.target.value)} /></Field>
      <Field label="Código de rastreio ou registro de entrega"><input value={tracking} maxLength={80} onChange={(e) => setTracking(e.target.value)} /></Field>
      <Field label="Link de rastreio (opcional)" wide><input type="url" placeholder="https://" value={trackingUrl} onChange={(e) => setTrackingUrl(e.target.value)} /></Field>
      </div><Btn busy={busy} disabled={!carrier.trim() || !tracking.trim()} onClick={() => act('label', {
        carrier, tracking_code: tracking, tracking_url: trackingUrl,
      }, 'Etiqueta registrada')}>Registrar etiqueta</Btn></section>}
    {s.tracking_code && s.label.count < 2 && <p><strong>{s.carrier}</strong> · {s.tracking_code}
      {s.tracking_url && <> · <a href={s.tracking_url} target="_blank" rel="noreferrer">Acompanhar entrega ↗</a></>}</p>}
    {can('ship') && <Btn variant="primary" busy={busy} onClick={() => window.confirm('Confirma a saída deste envio para a transportadora?') && act('ship', {}, 'Envio confirmado e Minha Vila atualizada')}>Confirmar envio</Btn>}
    {can('deliver') && <Btn variant="primary" busy={busy} onClick={() => window.confirm('Confirma que o cliente recebeu esta entrega?') && act('deliver', {}, 'Entrega confirmada e Minha Vila atualizada')}>Confirmar entrega</Btn>}
    {s.box_cancel && <section className="adm-callout">
      <h4>Cancelar expedição</h4>
      <p>Para box que ainda não saiu: tira o envio da fila e devolve os itens ao estoque. Não estorna o pagamento nem cancela a assinatura.
        {s.box_cancel.refunded_cents > 0 && <> Já estornado: {fmt.money(s.box_cancel.refunded_cents)}.</>}
        {s.box_cancel.remaining_cents > 0 && <> Ainda pago pelo cliente: {fmt.money(s.box_cancel.remaining_cents)}.</>}</p>
      {s.box_cancel.allowed ? <Btn variant="danger" busy={busy} onClick={() => {
        const reason = window.prompt('Motivo do cancelamento (fica no histórico)');
        if (!reason?.trim()) return;
        const paid = s.box_cancel!.remaining_cents;
        if (!window.confirm(`Confirma o cancelamento da expedição ${s.number}?${paid > 0 ? ` O cliente ainda tem ${fmt.money(paid)} pagos neste box, que não serão devolvidos por aqui.` : ''} Este ciclo não gera outro box.`)) return;
        act('cancel', { reason }, 'Expedição cancelada e itens de volta ao estoque');
      }}>Cancelar expedição</Btn> : <p className="adm-muted">{s.box_cancel.reason}</p>}
    </section>}
    <IncidentsPanel shipment={s} onChange={onChange} />
    {s.can_return && <ReturnForm shipmentId={s.id} codes={[...new Set(s.lines.map((l) => l.sku_code))]} onChange={onChange} />}
    <section><h4>Histórico</h4><ul><li>{dateTime(s.created_at)} · Expedição criada</li>
      {s.history.map((event, i) => <li key={i}>{dateTime(event.at)} · {event.label} · {event.actor}{event.reason && ` · ${event.reason}`}</li>)}
    </ul></section>
  </section>;
}

export default function FulfillmentDrawer({ kind, id, onClose, onChange }: {
  kind: 'orders' | 'shipping'; id: number; onClose: () => void; onChange: () => Promise<void>;
}) {
  const { data, loading, error, reload } = useAdminApi<OrderDetail | ShipmentDetail>(`/admin/${kind === 'orders' ? 'orders' : 'shipments'}/${id}/`);
  const { busy, run } = useAction();
  const [deleting, setDeleting] = useState(false);
  const refresh = async () => { await reload(); await onChange(); };
  const order = kind === 'orders' ? data as OrderDetail | null : null;
  const archiveBase = order ? `/orders/${order.id}` : data ? `/shipments/${data.id}` : '';
  const archived = (data as { archived?: boolean } | null)?.archived;
  const canArchive = (data as { can_archive?: boolean } | null)?.can_archive;
  const shipments = order ? order.shipments : data ? [data as ShipmentDetail] : [];
  return <Drawer open wide title={data?.number || 'Detalhes'} onClose={onClose}
    footer={<>
      <Btn onClick={refresh} busy={loading}>Atualizar detalhes</Btn>
      <span className="adm-spacer" />
      {archived && <Btn variant="ghost" busy={busy} onClick={() => run(async () => { await adminApi.post(`${archiveBase}/unarchive/`); await refresh(); }, 'De volta ao board')}>Voltar ao board</Btn>}
      {canArchive && <Btn variant="ghost" busy={busy} onClick={() => run(async () => { await adminApi.post(`${archiveBase}/archive/`); await refresh(); }, 'Tirado do board (fica em Arquivados)')}>Tirar do board</Btn>}
      {order?.can_delete && <Btn variant="danger" onClick={() => setDeleting(true)}>Excluir pedido de teste…</Btn>}
    </>}>
    {deleting && order && <DeleteTestDrawer kind="orders" id={order.id} onClose={() => setDeleting(false)}
      onDone={() => { setDeleting(false); onChange(); onClose(); }} />}
    {error ? <ErrorBox error={error} retry={reload} /> : !data ? <Loading /> : <div className="adm-grid">
      <section className="adm-grid adm-grid--2"><div><h3>Cliente</h3><strong>{data.customer.name}</strong><p>{data.customer.email}</p><p>{data.customer.phone}</p></div>
        <div><h3>Endereço de entrega</h3><Address address={data.shipping_address} /></div></section>
      {order && <><section><h3>Pedido <Badge tone={statusTone(order.status)}>{order.status_label}</Badge></h3>
        <p>Criado em {dateTime(order.created_at)}{order.paid_at && ` · Pago em ${dateTime(order.paid_at)}`}</p>
        <p>{BILLING_LABEL[order.billing_type] || order.billing_type} · {order.payment?.status_label || (order.paid_at ? 'Pago com crédito' : 'Aguardando pagamento')}</p>
        <div className="adm-table-wrap"><table className="adm-table"><thead><tr><th>Item</th><th>Qtd.</th><th>Unitário</th><th>Total</th></tr></thead>
          <tbody>{order.lines.map((l) => <tr key={l.id}><td>{l.product_name} {l.variant_name}<br />{l.sku_code}</td><td>{l.quantity}</td><td>{fmt.money(l.unit_price_cents)}</td><td>{fmt.money(l.total_cents)}</td></tr>)}</tbody></table></div>
        <p>Frete: {fmt.money(order.shipping_cents)} · Desconto de membro: {fmt.money(order.discount_cents)}
          {order.coupon_code && <> · Cupom {order.coupon_code}: {fmt.money(order.coupon_discount_cents)}</>}
          {order.credit_cents > 0 && <> · Crédito utilizado: {fmt.money(order.credit_cents)}</>}</p>
        <strong>Total do pedido: {fmt.money(order.total_cents)}</strong>
      </section>
      {order.can_cancel && <Btn variant="danger" busy={busy} onClick={() => {
        const reason = window.prompt('Motivo do cancelamento');
        if (reason?.trim()) run(async () => { await adminApi.post(`/orders/${order.id}/cancel/`, { reason }); await refresh(); }, 'Pedido cancelado');
      }}>Cancelar pedido não pago</Btn>}
      {order.paid_cancel && <section className="adm-callout">
        <h3>Cancelar pedido pago</h3>
        <p>Para pedido que ainda não saiu: cancela a expedição, devolve os itens ao estoque e avisa o cliente por e-mail.
          {order.paid_cancel.refunded_cents > 0 && <> Já estornado: {fmt.money(order.paid_cancel.refunded_cents)}.</>}
          {order.paid_cancel.remaining_cents > 0 && <> Ainda pago pelo cliente: {fmt.money(order.paid_cancel.remaining_cents)}.</>}</p>
        {order.paid_cancel.allowed ? <Btn variant="danger" busy={busy} onClick={() => {
          const pc = order.paid_cancel!;
          const reason = window.prompt('Motivo do cancelamento (vai no e-mail ao cliente e no histórico)');
          if (!reason?.trim()) return;
          const refund = pc.remaining_cents > 0 && window.confirm(`Devolver também ao cliente os ${fmt.money(pc.remaining_cents)} que ainda não foram estornados? (OK = devolver pelo Asaas, Cancelar = não devolver)`);
          if (!window.confirm(`Confirma o cancelamento do pedido ${order.number}${refund ? ` com devolução de ${fmt.money(pc.remaining_cents)}` : ''}?`)) return;
          run(async () => {
            await adminApi.post(`/orders/${order.id}/cancel-paid/`, { reason, refund_remaining: refund, key: `${Date.now()}` });
            await refresh();
          }, 'Pedido cancelado');
        }}>Cancelar pedido pago</Btn> : <p className="adm-muted">{order.paid_cancel.reason}</p>}
      </section>}
      {!order.shipments.length && <p className="adm-callout">{order.status === 'pending_payment' ? 'A expedição será criada automaticamente quando o pagamento for confirmado.' : 'Nenhuma expedição vinculada. Verifique a liberação do pedido com a equipe.'}</p>}</>}
      {shipments.map((s) => <ShipmentPanel key={s.id} shipment={s} onChange={refresh} />)}
    </div>}
  </Drawer>;
}
