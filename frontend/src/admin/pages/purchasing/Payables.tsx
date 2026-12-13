import { useState } from 'react';
import type { Option } from '../../api';
import { adminApi, useAdminApi } from '../../api';
import { Badge, BulkBar, Btn, Card, Drawer, EmptyState, ErrorBox, Field, fmt, Kpi, Loading, MoneyInput, PageHeader, SelectAllBox, SelectBox, Tabs, useAction, useBulk, useSelection } from '../../ui';
import type { Payable } from './types';

interface PayablesData {
  payables: Payable[]; kinds: Option[]; suppliers: { id: number; name: string }[];
  summary: { open_cents: number; overdue_cents: number; next_30_cents: number; paid_month_cents: number };
}
type Filter = 'open' | 'paid' | 'canceled';
const OPERATIONS = [{ value: 'all', label: 'Compartilhado' }, { value: 'store', label: 'Loja' }, { value: 'subscriptions', label: 'Assinaturas' }, { value: 'corporate', label: 'Corporativo' }];

/** Financeiro › Contas a pagar: duplicatas das notas de compra e lançamentos manuais. Nada é pago automaticamente. */
export default function Payables() {
  const [filter, setFilter] = useState<Filter>('open');
  const [supplier, setSupplier] = useState('');
  const [acting, setActing] = useState<{ p: Payable; verb: 'pay' | 'cancel' | 'reopen' } | null>(null);
  const [creating, setCreating] = useState(false);
  const { data, error, loading, reload } = useAdminApi<PayablesData>(`/admin/purchasing/payables/?status=${filter}&supplier=${supplier}`);
  const sel = useSelection((data?.payables ?? []).filter((p) => p.status === 'open').map((p) => p.id));
  const bulk = useBulk();
  const [paidOn, setPaidOn] = useState(new Date().toISOString().slice(0, 10));
  const payAll = async () => {
    const amount = (id: number) => data?.payables.find((p) => p.id === id)?.amount_cents ?? null;
    await bulk.run(sel.selected, (id) => adminApi.post(`/purchasing/payables/${id}/pay/`, { paid_on: paidOn, paid_cents: amount(id), note: 'Baixa em lote' }), 'Contas marcadas como pagas');
    sel.clear();
    reload();
  };
  return (
    <div className="adm-purchasing">
      <PageHeader title="Contas a pagar" subtitle="Duplicatas das notas de compra aprovadas e lançamentos manuais. Marcar como paga não lança despesa de novo: a mercadoria entra no Resultado pelo custo do produto vendido."
        actions={<Btn variant="primary" onClick={() => setCreating(true)}>Nova conta</Btn>} />
      {data && <div className="adm-grid adm-grid--kpi adm-section">
        <Kpi label="Em aberto" value={fmt.money(data.summary.open_cents)} />
        <Kpi label="Vencidas" value={fmt.money(data.summary.overdue_cents)} tone={data.summary.overdue_cents ? 'danger' : undefined} />
        <Kpi label="Próximos 30 dias" value={fmt.money(data.summary.next_30_cents)} />
        <Kpi label="Pago no mês" value={fmt.money(data.summary.paid_month_cents)} />
      </div>}
      <div className="adm-row adm-section" style={{ flexWrap: 'wrap' }}>
        <Tabs<Filter> value={filter} onChange={setFilter} items={[{ value: 'open', label: 'Em aberto' }, { value: 'paid', label: 'Pagas' }, { value: 'canceled', label: 'Canceladas' }]} />
        <select value={supplier} onChange={(e) => setSupplier(e.target.value)} aria-label="Fornecedor"><option value="">Todos os fornecedores</option>
          {data?.suppliers.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}</select>
      </div>
      <BulkBar sel={sel}>
        <span className="adm-muted">Pagas em</span>
        <input type="date" value={paidOn} onChange={(e) => setPaidOn(e.target.value)} aria-label="Pagas em" />
        <Btn size="sm" variant="primary" busy={bulk.busy} onClick={payAll}
          title="Cada conta fica paga pelo valor dela. Para valor diferente, use Marcar paga na linha.">Marcar pagas pelo valor</Btn>
      </BulkBar>
      <Card className="adm-section" flush>
        {error ? <ErrorBox error={error} retry={reload} /> : !data ? <Loading /> : !data.payables.length ? <EmptyState title="Nada por aqui" /> : (
          <div className="adm-table-wrap" style={{ opacity: loading ? 0.6 : 1 }}><table className="adm-table">
            <thead><tr>{filter === 'open' && <th className="adm-check"><SelectAllBox sel={sel} /></th>}<th>Vencimento</th><th>Fornecedor</th><th>Documento</th><th>Tipo</th><th className="r">Valor</th><th>Situação</th><th /></tr></thead>
            <tbody>{data.payables.map((p) => (
              <tr key={p.id}>
                {filter === 'open' && <td className="adm-check">{p.status === 'open' && <SelectBox sel={sel} id={p.id} label={p.document || p.description} />}</td>}
                <td className="adm-nowrap">{fmt.date(p.due_date)}{p.days_to_due !== null && p.days_to_due >= 0 && p.days_to_due <= 7 && <span className="adm-cell-sub">em {p.days_to_due} dia(s)</span>}</td>
                <td>{p.supplier || '—'}</td>
                <td><span className="adm-cell-title">{p.document || '—'}</span><span className="adm-cell-sub">{p.invoice_number ? `NF-e ${p.invoice_number}` : p.description}</span></td>
                <td>{p.kind_label}</td>
                <td className="r adm-num">{fmt.money(p.amount_cents)}{p.paid_cents != null && p.paid_cents !== p.amount_cents && <span className="adm-cell-sub">pago {fmt.money(p.paid_cents)}</span>}</td>
                <td><Badge tone={p.status === 'paid' ? 'ok' : p.overdue ? 'danger' : p.status === 'canceled' ? '' : 'warn'}>{p.overdue ? 'Vencida' : p.status_label}</Badge>
                  {p.paid_on && <span className="adm-cell-sub">em {fmt.date(p.paid_on)}</span>}</td>
                <td className="r adm-nowrap">{p.status === 'open' ? <>
                  <Btn size="sm" onClick={() => setActing({ p, verb: 'pay' })}>Marcar paga</Btn>
                  <Btn size="sm" variant="ghost" onClick={() => setActing({ p, verb: 'cancel' })}>Cancelar</Btn></>
                  : <Btn size="sm" variant="ghost" onClick={() => setActing({ p, verb: 'reopen' })}>Reabrir</Btn>}</td>
              </tr>))}</tbody>
          </table></div>)}
      </Card>
      {acting && <ActDrawer {...acting} onClose={() => { setActing(null); reload(); }} />}
      {creating && data && <NewPayable data={data} onClose={() => { setCreating(false); reload(); }} />}
    </div>
  );
}

function ActDrawer({ p, verb, onClose }: { p: Payable; verb: 'pay' | 'cancel' | 'reopen'; onClose: () => void }) {
  const { busy, run } = useAction();
  const [paidOn, setPaidOn] = useState(new Date().toISOString().slice(0, 10));
  const [paid, setPaid] = useState<number | null>(p.amount_cents);
  const [note, setNote] = useState('');
  const title = { pay: 'Marcar como paga', cancel: 'Cancelar conta', reopen: 'Reabrir conta' }[verb];
  const go = () => run(async () => { await adminApi.post(`/purchasing/payables/${p.id}/${verb}/`, { paid_on: paidOn, paid_cents: paid, note }); onClose(); }, 'Conta atualizada');
  return (
    <Drawer open title={`${title}: ${p.document || p.description}`} onClose={onClose}
      footer={<><span className="adm-spacer" /><Btn variant={verb === 'cancel' ? 'danger' : 'primary'} busy={busy} disabled={verb !== 'pay' && note.trim().length < 3} onClick={go}>{title}</Btn></>}>
      <div className="adm-form">
        {verb === 'pay' && <>
          <Field label="Pago em"><input type="date" value={paidOn} onChange={(e) => setPaidOn(e.target.value)} /></Field>
          <Field label="Valor pago"><MoneyInput value={paid} onChange={setPaid} /></Field></>}
        <Field label={verb === 'pay' ? 'Observação (opcional)' : 'Motivo'} wide><input value={note} onChange={(e) => setNote(e.target.value)} /></Field>
      </div>
      <p className="adm-note">Registro manual: nada é pago pelo sistema. Fica na auditoria com seu nome.</p>
    </Drawer>
  );
}

function NewPayable({ data, onClose }: { data: PayablesData; onClose: () => void }) {
  const { busy, run } = useAction();
  const [f, setF] = useState({ supplier: '', document: '', description: '', kind: 'expense', operation: 'all', due_date: '', amount_cents: null as number | null });
  return (
    <Drawer open title="Nova conta a pagar" onClose={onClose}
      footer={<><span className="adm-spacer" /><Btn variant="primary" busy={busy} disabled={!f.description.trim() || !f.due_date || !f.amount_cents}
        onClick={() => run(async () => { await adminApi.post('/purchasing/payables/', f); onClose(); }, 'Conta criada')}>Criar</Btn></>}>
      <div className="adm-form">
        <Field label="Fornecedor"><select value={f.supplier} onChange={(e) => setF({ ...f, supplier: e.target.value })}><option value="">Nenhum</option>
          {data.suppliers.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}</select></Field>
        <Field label="Documento"><input value={f.document} onChange={(e) => setF({ ...f, document: e.target.value })} placeholder="boleto, NF, CT-e…" /></Field>
        <Field label="Descrição" wide><input value={f.description} onChange={(e) => setF({ ...f, description: e.target.value })} /></Field>
        <Field label="Tipo"><select value={f.kind} onChange={(e) => setF({ ...f, kind: e.target.value })}>{data.kinds.map((k) => <option key={k.value} value={k.value}>{k.label}</option>)}</select></Field>
        <Field label="Centro de resultado"><select value={f.operation} onChange={(e) => setF({ ...f, operation: e.target.value })}>{OPERATIONS.map((k) => <option key={k.value} value={k.value}>{k.label}</option>)}</select></Field>
        <Field label="Vencimento"><input type="date" value={f.due_date} onChange={(e) => setF({ ...f, due_date: e.target.value })} /></Field>
        <Field label="Valor"><MoneyInput value={f.amount_cents} onChange={(v) => setF({ ...f, amount_cents: v })} /></Field>
      </div>
      <p className="adm-note">Se depois chegar a nota deste mesmo fornecedor com o mesmo documento e valor, ela é ligada a esta conta e não cria outra.</p>
    </Drawer>
  );
}
