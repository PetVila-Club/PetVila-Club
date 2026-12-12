import { useMemo, useState } from 'react';
import { adminApi, type CostChange, type CostDefault, type CostItem, useAdminApi } from '../api';
import { Badge, Btn, Card, Drawer, EmptyState, ErrorBox, Field, fmt, Kpi, Loading, MoneyInput, PageHeader, Tabs, useAction, useAdmin } from '../ui';
import { ChangeTable } from './CostHistory';

type Draft = Partial<CostItem>;
type Filter = 'current' | 'future' | 'ended' | 'all';

const firstOfMonth = () => new Date().toISOString().slice(0, 10).replace(/-\d{2}$/, '-01');
const todayIso = () => new Date().toISOString().slice(0, 10);

const KIND_HELP: Record<string, string> = {
  fixed: 'Entra todo mês enquanto estiver vigente (sistemas, contador, aluguel).',
  one_off: 'Entra uma vez, no mês de início (ex.: compra de equipamento).',
  per_box: 'Multiplicado pelos boxes pagos no mês (embalagem, brinde).',
  per_order: 'Multiplicado pelos pedidos da loja pagos no mês.',
  per_item: 'Por unidade de produto vendida na loja: valor fixo e/ou % do valor do item (ex.: comissão).',
  per_shipment: 'Por envio de box. No resultado vale o custo real da etiqueta; sem etiqueta, este valor como estimativa.',
  per_charge: 'Por cobrança paga. Com meio de pagamento, é a tarifa do meio (só usada quando o Asaas não informa o líquido).',
  per_invoice: 'Por nota fiscal emitida pelo emissor. A franquia é a quantidade incluída por mês.',
  percent_revenue: 'Percentual sobre a receita bruta do mês da operação escolhida (ex.: imposto).',
};
const PERCENT_KINDS = ['percent_revenue', 'per_charge', 'per_item'];
const FRANCHISE_KINDS = ['per_invoice', 'per_charge', 'per_item'];
const PLAN_KINDS = ['per_box', 'per_shipment'];

function status(c: CostItem): Filter {
  const today = todayIso();
  if (!c.is_active || (c.ends_on && c.ends_on < today)) return 'ended';
  if (c.starts_on > today) return 'future';
  return 'current';
}

export function costValue(c: Pick<CostItem, 'value_format' | 'amount_cents' | 'rate_bp' | 'kind'>): string {
  if (c.value_format === 'percent' || c.kind === 'percent_revenue') return fmt.pct(c.rate_bp / 10000, 2);
  if (c.value_format === 'composite') return `${fmt.pct(c.rate_bp / 10000, 2)} + ${fmt.money(c.amount_cents)}`;
  return fmt.money(c.amount_cents);
}

function CostRows({ rows, onOpen }: { rows: CostItem[]; onOpen: (c: CostItem) => void }) {
  return (
    <div className="adm-table-wrap">
      <table className="adm-table">
        <thead><tr><th>Custo</th><th>Categoria</th><th>Incidência</th><th>Operação</th><th className="r">Valor</th><th>Vigência</th></tr></thead>
        <tbody>
          {rows.map((c) => (
            <tr key={c.id} className="is-click" onClick={() => onOpen(c)}>
              <td>
                <div className="adm-cell-title">{c.name} {c.is_optional && <Badge tone="info">opcional</Badge>}</div>
                {(c.description || c.plan_name) && <div className="adm-cell-sub">{c.plan_name ? `só ${c.plan_name}` : c.description}</div>}
              </td>
              <td>{c.category_label}</td>
              <td>{c.kind_label}{c.payment_method && <div className="adm-cell-sub">{c.payment_method_label}</div>}</td>
              <td>{c.operation_label}</td>
              <td className="r">{costValue(c)}{c.included_quantity ? <div className="adm-cell-sub">{c.included_quantity} incluídas/mês</div> : null}</td>
              <td className="adm-cell-sub">{fmt.date(c.starts_on)} {c.ends_on ? `a ${fmt.date(c.ends_on)}` : 'em diante'}
                {!c.is_active && <> · <Badge tone="danger">inativo</Badge></>}
                {status(c) === 'future' && <> · <Badge tone="info">futuro</Badge></>}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export default function Costs() {
  const { lookups } = useAdmin();
  const { data, error, reload } = useAdminApi<CostItem[]>('/admin/costs/');
  const [draft, setDraft] = useState<Draft | null>(null);
  const [filter, setFilter] = useState<Filter>('current');
  const [operation, setOperation] = useState('');
  const [seedOpen, setSeedOpen] = useState(false);
  const { busy, run } = useAction();

  const current = useMemo(() => (data || []).filter((c) => status(c) === 'current'), [data]);
  const summary = useMemo(() => ({
    fixed: current.filter((c) => c.kind === 'fixed').reduce((a, c) => a + c.amount_cents, 0),
    perBox: current.filter((c) => PLAN_KINDS.includes(c.kind) && !c.plan).reduce((a, c) => a + c.amount_cents, 0),
    pct: current.filter((c) => c.kind === 'percent_revenue' && c.operation === 'all').reduce((a, c) => a + c.rate_bp, 0) / 10000,
    fees: current.filter((c) => c.kind === 'per_charge' && c.payment_method && !c.is_optional),
  }), [current]);

  const visible = useMemo(() => (data || []).filter((c) => (filter === 'all' || status(c) === filter)
    && (!operation || c.operation === operation)), [data, filter, operation]);
  const fixedRows = visible.filter((c) => c.nature === 'fixed');
  const variableRows = visible.filter((c) => c.nature !== 'fixed');

  const save = () => run(async () => {
    const body = { ...draft };
    if (draft?.id) await adminApi.patch(`/costs/${draft.id}/`, body);
    else await adminApi.post('/costs/', body);
    setDraft(null);
    reload();
  }, 'Custo salvo');

  const newCost = () => setDraft({
    kind: 'fixed', category: 'other', operation: 'all', value_format: 'money', amount_cents: 0, rate_bp: 0,
    payment_method: '', starts_on: firstOfMonth(), is_active: true, is_optional: false, allocation_method: 'corporate',
    allocation_subscriptions_bp: 0,
  });

  return (
    <div>
      <PageHeader title="Estrutura de custos"
        subtitle="Fonte única dos custos usados no resultado do mês, na precificação e no simulador. Custo novo ou alterado recalcula margens estimadas, mas nunca muda preço publicado."
        actions={<>
          <Btn onClick={() => setSeedOpen(true)}>Custos iniciais sugeridos</Btn>
          <Btn variant="primary" onClick={newCost}>Novo custo</Btn>
        </>} />

      <div className="adm-grid adm-grid--kpi">
        <Kpi label="Custos fixos por mês" value={fmt.money(summary.fixed)} hint="vigentes hoje" />
        <Kpi label="Custo por box (todos)" value={fmt.money(summary.perBox)} hint="embalagem, frete e outros por box" />
        <Kpi label="Tarifas de pagamento" value={summary.fees.length ? `${summary.fees.length} ${summary.fees.length === 1 ? 'meio' : 'meios'}` : '—'}
          hint={summary.fees.length ? summary.fees.map((c) => `${c.payment_method_label} ${costValue(c)}`).join(' · ') : 'referência gerencial por cobrança'} />
        <Kpi label="% sobre toda a receita" value={fmt.pct(summary.pct, 2)} hint="impostos e outros %" />
      </div>

      <div className="adm-row adm-section">
        <Tabs value={filter} onChange={setFilter} items={[
          { value: 'current', label: 'Vigentes' }, { value: 'future', label: 'Futuros' },
          { value: 'ended', label: 'Encerrados e inativos' }, { value: 'all', label: 'Todos' }]} />
        <select value={operation} onChange={(e) => setOperation(e.target.value)} aria-label="Operação">
          <option value="">Todas as operações</option>
          {lookups?.cost_operations?.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
        </select>
      </div>

      {error ? <ErrorBox error={error} retry={reload} /> : !data ? <Loading /> : data.length === 0 ? (
        <Card className="adm-section">
          <EmptyState title="Nenhum custo cadastrado">Use "Custos iniciais sugeridos" para cadastrar os custos do PDR (Focus, infraestrutura, imposto, tarifas do Asaas, embalagem e frete do box).</EmptyState>
        </Card>
      ) : (
        <>
          <Card className="adm-section" flush title="Custos fixos" subtitle="Entram no mês enquanto vigentes, sem depender de vendas.">
            {fixedRows.length ? <CostRows rows={fixedRows} onOpen={setDraft} /> : <EmptyState title="Nenhum custo fixo neste filtro" />}
          </Card>
          <Card className="adm-section" flush title="Custos variáveis" subtitle="Acompanham boxes, pedidos, cobranças, notas, envios ou a receita.">
            {variableRows.length ? <CostRows rows={variableRows} onOpen={setDraft} /> : <EmptyState title="Nenhum custo variável neste filtro" />}
          </Card>
        </>
      )}

      <CostDrawer draft={draft} setDraft={setDraft} busy={busy} onSave={save} reload={reload} />
      <DefaultsDrawer open={seedOpen} onClose={() => setSeedOpen(false)} onDone={() => { setSeedOpen(false); reload(); }} />
    </div>
  );
}

function CostDrawer({ draft, setDraft, busy, onSave, reload }: {
  draft: Draft | null; setDraft: (d: Draft | null) => void; busy: boolean; onSave: () => void; reload: () => void;
}) {
  const { lookups } = useAdmin();
  const { busy: acting, run } = useAction();
  const [nv, setNv] = useState<{ starts_on: string; amount_cents: number; rate_bp: number; reason: string } | null>(null);
  const history = useAdminApi<CostChange[]>(draft?.id ? `/admin/costs/${draft.id}/history/` : null);
  const set = (patch: Draft) => setDraft({ ...draft, ...patch });
  if (!draft) return <Drawer open={false} title="" onClose={() => setDraft(null)}>{null}</Drawer>;

  const kind = draft.kind || 'fixed';
  const allowPct = PERCENT_KINDS.includes(kind);
  const fmtValue = kind === 'percent_revenue' ? 'percent' : allowPct ? (draft.value_format || 'money') : 'money';
  const moneyLabel = { fixed: 'Valor mensal', one_off: 'Valor', per_box: 'Valor por box', per_order: 'Valor por pedido',
    per_item: 'Valor por unidade', per_shipment: 'Valor estimado por envio', per_charge: 'Valor por cobrança',
    per_invoice: 'Valor por nota' }[kind] || 'Valor';

  const remove = () => {
    if (!draft.id) return;
    if (!window.confirm(`Excluir o custo "${draft.name}"? O histórico guarda o registro. Para manter o custo nos meses passados, prefira definir a data final ou desativar.`)) return;
    run(async () => {
      await adminApi.del(`/costs/${draft.id}/?reason=${encodeURIComponent(draft.change_reason || '')}`);
      setDraft(null);
      reload();
    }, 'Custo excluído');
  };

  const applyNewValue = () => nv && run(async () => {
    await adminApi.post(`/costs/${draft.id}/new-value/`, nv);
    setNv(null);
    setDraft(null);
    reload();
  }, 'Novo valor cadastrado; o anterior vale até a véspera');

  return (
    <Drawer open title={draft.id ? 'Editar custo' : 'Novo custo'} onClose={() => { setNv(null); setDraft(null); }} wide
      footer={<>
        {draft.id && <Btn variant="danger" onClick={remove} busy={acting}>Excluir</Btn>}
        <span style={{ flex: 1 }} />
        <Btn onClick={() => setDraft(null)}>Cancelar</Btn>
        <Btn variant="primary" busy={busy} onClick={onSave}>Salvar</Btn>
      </>}>
      <div className="adm-form">
        <Field label="Nome" wide><input value={draft.name || ''} onChange={(e) => set({ name: e.target.value })} placeholder="Ex.: Contabilidade" /></Field>
        <Field label="Descrição" wide><input value={draft.description || ''} onChange={(e) => set({ description: e.target.value })} /></Field>
        <Field label="Categoria">
          <select value={draft.category} onChange={(e) => set({ category: e.target.value })}>
            {lookups?.cost_categories.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
          </select>
        </Field>
        <Field label="Operação" hint="Corporativo = despesa compartilhada (tecnologia, contabilidade).">
          <select value={draft.operation || 'all'} onChange={(e) => set({ operation: e.target.value,
            allocation_method: ['corporate', 'all'].includes(e.target.value) ? draft.allocation_method : 'corporate' })}>
            {lookups?.cost_operations?.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
          </select>
        </Field>
        <Field label="Incidência" hint={KIND_HELP[kind]} wide>
          <select value={kind} onChange={(e) => {
            const k = e.target.value;
            set({ kind: k, value_format: k === 'percent_revenue' ? 'percent' : PERCENT_KINDS.includes(k) ? draft.value_format : 'money',
              payment_method: k === 'per_charge' ? draft.payment_method : '', plan: PLAN_KINDS.includes(k) ? draft.plan : null,
              operation: k === 'per_shipment' ? 'subscriptions' : draft.operation,
              allocation_method: ['fixed', 'one_off'].includes(k) ? draft.allocation_method : 'corporate' });
          }}>
            {lookups?.cost_kinds.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
          </select>
        </Field>
        {allowPct && kind !== 'percent_revenue' && (
          <Field label="Formato">
            <select value={fmtValue} onChange={(e) => set({ value_format: e.target.value as CostItem['value_format'] })}>
              {lookups?.cost_formats?.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
            </select>
          </Field>
        )}
        {fmtValue !== 'money' && (
          <Field label={kind === 'percent_revenue' ? 'Percentual da receita' : 'Percentual'}>
            <span className="adm-input-affix adm-input-affix--end">
              <input type="number" step="0.01" value={(draft.rate_bp || 0) / 100} onChange={(e) => set({ rate_bp: Math.round(Number(e.target.value) * 100) })} />
              <span>%</span>
            </span>
          </Field>
        )}
        {fmtValue !== 'percent' && (
          <Field label={fmtValue === 'composite' ? `${moneyLabel} (parte fixa)` : moneyLabel}>
            <MoneyInput value={draft.amount_cents} onChange={(v) => set({ amount_cents: v ?? 0 })} />
          </Field>
        )}
        {kind === 'per_charge' && (
          <Field label="Meio de pagamento" hint="Vazio = toda cobrança (ex.: notificação).">
            <select value={draft.payment_method || ''} onChange={(e) => set({ payment_method: e.target.value })}>
              {lookups?.cost_payment_methods?.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
            </select>
          </Field>
        )}
        {FRANCHISE_KINDS.includes(kind) && (
          <Field label="Franquia mensal" hint="Quantidade incluída por mês que não paga. Vazio = sem franquia.">
            <input type="number" min={0} value={draft.included_quantity ?? ''} onChange={(e) => set({ included_quantity: e.target.value ? Number(e.target.value) : null })} />
          </Field>
        )}
        {PLAN_KINDS.includes(kind) && (
          <Field label="Só para o box" hint="Vazio = vale para todos os boxes.">
            <select value={draft.plan ?? ''} onChange={(e) => set({ plan: e.target.value ? Number(e.target.value) : null })}>
              <option value="">Todos os boxes</option>
              {lookups?.plans.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
            </select>
          </Field>
        )}
        {['fixed', 'one_off'].includes(kind) && ['corporate', 'all'].includes(draft.operation || 'all') && (
          <>
            <Field label="Rateio gerencial" hint="Como esta despesa compartilhada se divide entre Assinaturas e Loja nos Centros de resultado.">
              <select value={draft.allocation_method || 'corporate'} onChange={(e) => set({ allocation_method: e.target.value })}>
                {lookups?.cost_allocations?.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
              </select>
            </Field>
            {draft.allocation_method === 'manual' && (
              <Field label="Parte das Assinaturas" hint={`A Loja fica com ${fmt.pct(1 - (draft.allocation_subscriptions_bp || 0) / 10000, 2)}.`}>
                <span className="adm-input-affix adm-input-affix--end">
                  <input type="number" min={0} max={100} step="0.01" value={(draft.allocation_subscriptions_bp || 0) / 100}
                    onChange={(e) => set({ allocation_subscriptions_bp: Math.round(Number(e.target.value) * 100) })} />
                  <span>%</span>
                </span>
              </Field>
            )}
          </>
        )}
        <Field label="Vigente a partir de" hint="Data futura = custo previsto, ainda não entra no resultado."><input type="date" value={draft.starts_on || ''} onChange={(e) => set({ starts_on: e.target.value })} /></Field>
        <Field label="Vigente até" hint="Vazio = sem data para acabar."><input type="date" value={draft.ends_on || ''} onChange={(e) => set({ ends_on: e.target.value || null })} /></Field>
        <Field label="Observações" wide><textarea value={draft.notes || ''} onChange={(e) => set({ notes: e.target.value })} /></Field>
        <label className="adm-check"><input type="checkbox" checked={draft.is_active ?? true} onChange={(e) => set({ is_active: e.target.checked })} /> Ativo</label>
        <label className="adm-check"><input type="checkbox" checked={draft.is_optional ?? false} onChange={(e) => set({ is_optional: e.target.checked })} /> Opcional (só entra quando ligado na precificação ou no simulador)</label>
        <Field label="Justificativa da alteração" hint="Fica no histórico junto com o valor anterior e o novo." wide>
          <input value={draft.change_reason || ''} onChange={(e) => set({ change_reason: e.target.value })} placeholder="Ex.: reajuste do fornecedor" />
        </Field>
      </div>

      {draft.id && (
        <div className="adm-section">
          <h3 style={{ margin: '0 0 0.4rem' }}>Mudar o valor a partir de uma data</h3>
          <p className="adm-cell-sub">Os meses anteriores continuam com o valor atual. Use isto em vez de editar o valor quando for um reajuste.</p>
          {!nv ? (
            <Btn onClick={() => setNv({ starts_on: firstOfMonth() > (draft.starts_on || '') ? firstOfMonth() : todayIso(), amount_cents: draft.amount_cents || 0, rate_bp: draft.rate_bp || 0, reason: '' })}>Novo valor a partir de…</Btn>
          ) : (
            <div className="adm-form">
              <Field label="Vale a partir de"><input type="date" value={nv.starts_on} onChange={(e) => setNv({ ...nv, starts_on: e.target.value })} /></Field>
              {fmtValue !== 'percent' && <Field label="Novo valor"><MoneyInput value={nv.amount_cents} onChange={(v) => setNv({ ...nv, amount_cents: v ?? 0 })} /></Field>}
              {fmtValue !== 'money' && (
                <Field label="Novo percentual">
                  <span className="adm-input-affix adm-input-affix--end">
                    <input type="number" step="0.01" value={nv.rate_bp / 100} onChange={(e) => setNv({ ...nv, rate_bp: Math.round(Number(e.target.value) * 100) })} />
                    <span>%</span>
                  </span>
                </Field>
              )}
              <Field label="Justificativa" wide><input value={nv.reason} onChange={(e) => setNv({ ...nv, reason: e.target.value })} /></Field>
              <div style={{ display: 'flex', gap: '0.5rem' }}>
                <Btn onClick={() => setNv(null)}>Cancelar</Btn>
                <Btn variant="primary" busy={acting} onClick={applyNewValue}>Aplicar novo valor</Btn>
              </div>
            </div>
          )}
        </div>
      )}

      {draft.id && (
        <div className="adm-section">
          <h3 style={{ margin: '0 0 0.4rem' }}>Histórico deste custo</h3>
          {history.error ? <ErrorBox error={history.error} retry={history.reload} /> : !history.data ? <Loading /> :
            history.data.length ? <ChangeTable rows={history.data} showName={false} /> : <p className="adm-cell-sub">Sem alterações registradas.</p>}
        </div>
      )}
    </Drawer>
  );
}

function DefaultsDrawer({ open, onClose, onDone }: { open: boolean; onClose: () => void; onDone: () => void }) {
  const { lookups } = useAdmin();
  const { data, error, reload } = useAdminApi<{ items: CostDefault[] }>(open ? '/admin/costs/defaults/' : null);
  const [picked, setPicked] = useState<Record<string, boolean> | null>(null);
  const [startsOn, setStartsOn] = useState(firstOfMonth());
  const { busy, run } = useAction();
  const items = data?.items || [];
  const sel = picked ?? Object.fromEntries(items.map((i) => [i.key, i.suggested]));
  const label = (list: { value: string; label: string }[] | undefined, v?: string) => list?.find((o) => o.value === (v ?? ''))?.label ?? v;

  const create = () => run(async () => {
    await adminApi.post('/costs/defaults/', { keys: Object.keys(sel).filter((k) => sel[k]), starts_on: startsOn });
    setPicked(null);
    onDone();
  }, 'Custos cadastrados');

  return (
    <Drawer open={open} title="Custos iniciais sugeridos" onClose={() => { setPicked(null); onClose(); }} wide
      footer={<><Btn onClick={onClose}>Cancelar</Btn><Btn variant="primary" busy={busy} onClick={create}
        disabled={!Object.values(sel).some(Boolean)}>Cadastrar selecionados</Btn></>}>
      <p className="adm-cell-sub">Valores do PDR do Financeiro. Os que parecem já cadastrados vêm desmarcados para não contar duas vezes. Tudo continua editável depois.</p>
      <Field label="Vigentes a partir de"><input type="date" value={startsOn} onChange={(e) => setStartsOn(e.target.value)} /></Field>
      {error ? <ErrorBox error={error} retry={reload} /> : !data ? <Loading /> : (
        <div className="adm-table-wrap adm-section">
          <table className="adm-table">
            <thead><tr><th /><th>Custo</th><th>Incidência</th><th>Operação</th><th className="r">Valor</th></tr></thead>
            <tbody>
              {items.map((i) => (
                <tr key={i.key}>
                  <td><input type="checkbox" checked={!!sel[i.key]} aria-label={i.name}
                    onChange={(e) => setPicked({ ...sel, [i.key]: e.target.checked })} /></td>
                  <td>
                    <div className="adm-cell-title">{i.name} {i.is_optional && <Badge tone="info">opcional</Badge>}</div>
                    <div className="adm-cell-sub">{i.description}</div>
                    {i.similar && <div className="adm-cell-sub"><Badge tone="warn">parecido já cadastrado</Badge> {i.similar.name}</div>}
                  </td>
                  <td>{label(lookups?.cost_kinds, i.kind)}{i.payment_method && <div className="adm-cell-sub">{label(lookups?.cost_payment_methods, i.payment_method)}</div>}</td>
                  <td>{label(lookups?.cost_operations, i.operation)}</td>
                  <td className="r">{costValue({ value_format: i.value_format as CostItem['value_format'], amount_cents: i.amount_cents ?? 0, rate_bp: i.rate_bp ?? 0, kind: i.kind })}
                    {i.included_quantity ? <div className="adm-cell-sub">{i.included_quantity} incluídas/mês</div> : null}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Drawer>
  );
}
