import { useEffect, useState } from 'react';
import { adminApi, downloadAdminFile, useAdminApi } from '../../api';
import { Badge, Btn, Card, Drawer, EmptyState, ErrorBox, Field, fmt, Kpi, Loading, PageHeader, Tabs, useAction, useAdmin } from '../../ui';
import { PERIOD_OPTIONS, periodQuery } from './types';

type View = 'valor' | 'insumos' | 'baixas';

interface Valuation {
  buckets: { key: string; label: string; units: number; value_cents: number; skus: number }[];
  physical_value_cents: number; reconciles: boolean; method: string;
  rows: { sku_id: number; code: string; name: string; purpose: string; physical: number; reserved: number; damaged: number; expired: number; cost_cents: number; value_cents: number }[];
}
interface Supplies {
  rows: { sku_id: number; code: string; name: string; avg_cost_cents: number; last_cost_cents: number; acquired_units: number; consumed_units: number; consumed_period_units: number; consumed_period_cents: number; balance_units: number; balance_cents: number; per_operation_cents: number | null; rules: { per: string; quantity: number; plan: string }[] }[];
  packaging_per_box_cents: number; packaging_per_order_cents: number; consumption_enabled: boolean; can_edit: boolean;
}
interface Rules { rules: { id: number; per: string; per_label: string; plan: string; sku: string; name: string; quantity: number; cost_cents: number; is_active: boolean }[]; enabled: boolean; can_edit: boolean }
interface Moves { movements: { id: number; sku: string; name: string; units: number; unit_cost_cents: number | null; value_cents: number; category_label: string; operation: string; reason: string; created_at: string; actor: string }[]; categories: { value: string; label: string }[] }

const PURPOSE: Record<string, string> = { store: 'Loja', box: 'Só no box', store_box: 'Loja e boxes', members: 'Só membros', operational: 'Insumo', promo: 'Brinde', internal: 'Uso interno' };

/** Compras › Estoque valorizado: valor do estoque por situação, insumos operacionais e baixas (consumo, brinde, perda). */
export default function StockValuation() {
  const [view, setView] = useState<View>('valor');
  return (
    <div className="adm-purchasing">
      <PageHeader title="Estoque valorizado" subtitle="Quanto dinheiro está em mercadoria, onde ele está e quanto saiu como insumo, brinde, uso interno ou perda." />
      <Tabs<View> value={view} onChange={setView} items={[{ value: 'valor', label: 'Valor por situação' }, { value: 'insumos', label: 'Insumos e embalagem' }, { value: 'baixas', label: 'Baixas e perdas' }]} />
      <div className="adm-section">
        {view === 'valor' && <ValueView />}
        {view === 'insumos' && <SuppliesView />}
        {view === 'baixas' && <MovesView />}
      </div>
    </div>
  );
}

function ValueView() {
  const { data, error, reload } = useAdminApi<Valuation>('/admin/purchasing/central/valuation/');
  if (error) return <ErrorBox error={error} retry={reload} />;
  if (!data) return <Loading />;
  return (
    <div className="adm-grid">
      <div className="adm-grid adm-grid--kpi">
        {data.buckets.map((b) => <Kpi key={b.key} label={b.label} value={fmt.money(b.value_cents)} hint={`${fmt.num(b.units)} un. · ${b.skus} SKU(s)`}
          tone={b.key === 'expired_damaged' && b.value_cents ? 'danger' : b.key === 'blocked' && b.value_cents ? 'warn' : undefined} />)}
      </div>
      <p className="adm-note">Estoque físico total: <strong>{fmt.money(data.physical_value_cents)}</strong>. Cada unidade cai numa faixa só, sem dupla contagem
        {data.reconciles ? ' (conferido).' : '. Atenção: as faixas não fecharam com o total físico.'} Em trânsito fica fora do físico. Método: {data.method}.</p>
      <Card flush title="Por produto" actions={<Btn size="sm" onClick={() => downloadAdminFile('/purchasing/central/export/?report=valuation', 'estoque.csv')}>Exportar</Btn>}>
        {!data.rows.length ? <EmptyState title="Estoque vazio" /> : <div className="adm-table-wrap"><table className="adm-table adm-table--dense">
          <thead><tr><th>SKU</th><th>Produto</th><th>Destinação</th><th className="r">Físico</th><th className="r">Reservado</th><th className="r">Avariado</th><th className="r">Vencido</th><th className="r">Custo médio</th><th className="r">Valor</th></tr></thead>
          <tbody>{data.rows.map((r) => <tr key={r.sku_id}><td>{r.code}</td><td>{r.name}</td><td>{PURPOSE[r.purpose] || r.purpose}</td><td className="r">{r.physical}</td><td className="r">{r.reserved || '—'}</td>
            <td className="r">{r.damaged || '—'}</td><td className="r">{r.expired || '—'}</td><td className="r adm-num">{fmt.money(r.cost_cents)}</td><td className="r adm-num">{fmt.money(r.value_cents)}</td></tr>)}</tbody>
        </table></div>}
      </Card>
    </div>
  );
}

function SuppliesView() {
  const { lookups } = useAdmin();
  const [period, setPeriod] = useState('90');
  const { data, error, reload } = useAdminApi<Supplies>(`/admin/purchasing/central/supplies/?${periodQuery(period)}`);
  const rules = useAdminApi<Rules>('/admin/purchasing/consumption-rules/');
  const { busy, run } = useAction();
  const [rule, setRule] = useState({ sku: '', per: 'box', quantity: '1', plan: '' });
  if (error) return <ErrorBox error={error} retry={reload} />;
  if (!data) return <Loading />;
  const reloadAll = () => { reload(); rules.reload(); };
  return (
    <div className="adm-grid">
      <div className="adm-grid adm-grid--kpi">
        <Kpi label="Embalagem por box" value={fmt.money(data.packaging_per_box_cents)} hint="pela receita, ao custo médio" />
        <Kpi label="Embalagem por pedido da loja" value={fmt.money(data.packaging_per_order_cents)} />
        <Kpi label="Baixa automática no envio" value={data.consumption_enabled ? 'Ligada' : 'Desligada'} tone={data.consumption_enabled ? 'ok' : undefined}
          hint={data.consumption_enabled ? 'os custos de embalagem cadastrados saem do Resultado' : 'ligue em Configurações › packaging_consumption_enabled'} />
      </div>
      {!data.consumption_enabled && <div className="adm-callout adm-callout--warn">Enquanto a baixa automática estiver desligada, o Resultado continua usando os custos de embalagem cadastrados em Financeiro › Custos. Ao ligar, a embalagem passa a sair do estoque a cada envio e aqueles custos deixam de entrar, para não contar duas vezes.</div>}
      <Card flush title="Insumos operacionais" actions={<select value={period} onChange={(e) => setPeriod(e.target.value)}>{PERIOD_OPTIONS.map((p) => <option key={p.value} value={p.value}>{p.label}</option>)}</select>}>
        {!data.rows.length ? <EmptyState title="Nenhum insumo cadastrado">Itens de nota com destinação Insumo operacional aparecem aqui depois da aprovação.</EmptyState> : (
          <div className="adm-table-wrap"><table className="adm-table adm-table--dense">
            <thead><tr><th>Insumo</th><th className="r">Custo médio</th><th className="r">Comprado</th><th className="r">Consumido no período</th><th className="r">Saldo</th><th>Receita</th></tr></thead>
            <tbody>{data.rows.map((r) => <tr key={r.sku_id}><td><span className="adm-cell-title">{r.code}</span><span className="adm-cell-sub">{r.name}</span></td>
              <td className="r adm-num">{fmt.money(r.avg_cost_cents)}</td><td className="r">{r.acquired_units}</td>
              <td className="r">{r.consumed_period_units} <span className="adm-cell-sub">{fmt.money(r.consumed_period_cents)}</span></td>
              <td className="r">{r.balance_units} <span className="adm-cell-sub">{fmt.money(r.balance_cents)}</span></td>
              <td>{r.rules.length ? r.rules.map((x, i) => <div key={i}>{x.quantity} {x.per.toLowerCase()} ({x.plan})</div>) : <span className="adm-muted">—</span>}</td></tr>)}</tbody>
          </table></div>)}
      </Card>
      <Card title="Receita de embalagem" subtitle="Quantas unidades de cada insumo saem em cada box ou pedido da loja.">
        {rules.data?.rules.length ? <div className="adm-table-wrap"><table className="adm-table adm-table--dense">
          <thead><tr><th>Insumo</th><th>Por</th><th>Box</th><th className="r">Qtd</th><th className="r">Custo</th><th /></tr></thead>
          <tbody>{rules.data.rules.map((r) => <tr key={r.id}><td>{r.sku} · {r.name}</td><td>{r.per_label}</td><td>{r.plan || 'todos'}</td><td className="r">{r.quantity}</td><td className="r">{fmt.money(r.cost_cents)}</td>
            <td>{rules.data!.can_edit && <Btn size="sm" variant="ghost" busy={busy} onClick={() => run(async () => { await adminApi.del(`/purchasing/consumption-rules/${r.id}/`); reloadAll(); }, 'Regra removida')}>Remover</Btn>}</td></tr>)}</tbody>
        </table></div> : <p className="adm-muted">Nenhuma regra ainda.</p>}
        {rules.data?.can_edit && data.rows.length > 0 && <div className="adm-row" style={{ flexWrap: 'wrap', marginTop: '0.75rem' }}>
          <select value={rule.sku} onChange={(e) => setRule({ ...rule, sku: e.target.value })}><option value="">Insumo…</option>{data.rows.map((r) => <option key={r.sku_id} value={r.sku_id}>{r.code} · {r.name}</option>)}</select>
          <select value={rule.per} onChange={(e) => setRule({ ...rule, per: e.target.value })}><option value="box">por box</option><option value="order">por pedido da loja</option></select>
          {rule.per === 'box' && <select value={rule.plan} onChange={(e) => setRule({ ...rule, plan: e.target.value })}><option value="">todos os boxes</option>{lookups?.plans.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</select>}
          <input type="number" min="1" value={rule.quantity} onChange={(e) => setRule({ ...rule, quantity: e.target.value })} style={{ width: '5rem' }} />
          <Btn variant="primary" size="sm" busy={busy} disabled={!rule.sku} onClick={() => run(async () => {
            await adminApi.post('/purchasing/consumption-rules/', { sku: Number(rule.sku), per: rule.per, quantity: Number(rule.quantity), plan: rule.plan ? Number(rule.plan) : null });
            setRule({ sku: '', per: 'box', quantity: '1', plan: '' }); reloadAll();
          }, 'Regra adicionada')}>Adicionar</Btn>
        </div>}
      </Card>
    </div>
  );
}

function MovesView() {
  const { data, error, reload } = useAdminApi<Moves>('/admin/purchasing/consumption/');
  const [open, setOpen] = useState(false);
  const { me } = useAdmin();
  const canWrite = me.is_superuser || me.roles.includes('gestor') || me.roles.includes('operacao');
  if (error) return <ErrorBox error={error} retry={reload} />;
  if (!data) return <Loading />;
  return (
    <div className="adm-grid">
      <div className="adm-row"><p className="adm-note" style={{ margin: 0 }}>Brinde, uso interno, consumo de insumo e perda saem do estoque pelo custo médio do momento e entram no Resultado como despesa, nunca como custo do produto vendido.</p>
        <span className="adm-spacer" />{canWrite && <Btn variant="primary" onClick={() => setOpen(true)}>Registrar baixa</Btn>}</div>
      <Card flush>
        {!data.movements.length ? <EmptyState title="Nenhuma baixa registrada" /> : <div className="adm-table-wrap"><table className="adm-table adm-table--dense">
          <thead><tr><th>Quando</th><th>Produto</th><th>Classificação</th><th className="r">Qtd</th><th className="r">Valor</th><th>Motivo</th><th>Quem</th></tr></thead>
          <tbody>{data.movements.map((m) => <tr key={m.id}><td>{fmt.date(m.created_at)}</td><td>{m.sku} · {m.name}</td><td><Badge tone={m.category_label.startsWith('Perda') ? 'danger' : ''}>{m.category_label}</Badge></td>
            <td className="r">{m.units}</td><td className="r adm-num">{fmt.money(m.value_cents)}</td><td>{m.reason}</td><td>{m.actor}</td></tr>)}</tbody>
        </table></div>}
      </Card>
      {open && <ConsumeDrawer categories={data.categories} onClose={() => { setOpen(false); reload(); }} />}
    </div>
  );
}

function ConsumeDrawer({ categories, onClose }: { categories: { value: string; label: string }[]; onClose: () => void }) {
  const { busy, run } = useAction();
  const [q, setQ] = useState('');
  const [found, setFound] = useState<{ id: number; code: string; name: string; purpose: string }[]>([]);
  const [f, setF] = useState({ sku: 0, label: '', units: '1', category: 'loss', operation: 'all', reason: '' });
  const [key] = useState(() => `ui-consume-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`);
  useEffect(() => {
    if (q.trim().length < 2) { setFound([]); return; }
    const t = setTimeout(() => adminApi.get<{ results: typeof found }>(`/purchasing/sku-search/?q=${encodeURIComponent(q)}`).then((r) => setFound(r.results)).catch(() => setFound([])), 250);
    return () => clearTimeout(t);
  }, [q]);
  return (
    <Drawer open title="Registrar baixa de estoque" onClose={onClose}
      footer={<><span className="adm-spacer" /><Btn variant="primary" busy={busy} disabled={!f.sku || f.reason.trim().length < 3 || Number(f.units) < 1}
        onClick={() => run(async () => { await adminApi.post('/purchasing/consumption/', { sku: f.sku, units: Number(f.units), category: f.category, operation: f.operation, reason: f.reason, key }); onClose(); }, 'Baixa registrada')}>Registrar</Btn></>}>
      <div className="adm-form">
        <Field label="Produto" wide hint={f.label || 'Busque por nome, SKU ou EAN'}>
          <input type="search" value={q} onChange={(e) => setQ(e.target.value)} />
          <div className="adm-row" style={{ flexWrap: 'wrap', gap: '0.3rem', marginTop: '0.3rem' }}>{found.map((s) => <Btn key={s.id} size="sm" onClick={() => { setF({ ...f, sku: s.id, label: `${s.code} · ${s.name}` }); setQ(''); }}>{s.code} · {s.name}</Btn>)}</div>
        </Field>
        <Field label="Classificação"><select value={f.category} onChange={(e) => setF({ ...f, category: e.target.value })}>{categories.map((c) => <option key={c.value} value={c.value}>{c.label}</option>)}</select></Field>
        <Field label="Quantidade"><input type="number" min="1" value={f.units} onChange={(e) => setF({ ...f, units: e.target.value })} /></Field>
        <Field label="Centro de resultado"><select value={f.operation} onChange={(e) => setF({ ...f, operation: e.target.value })}>
          <option value="all">Compartilhado</option><option value="store">Loja</option><option value="subscriptions">Assinaturas</option><option value="corporate">Corporativo</option></select></Field>
        <Field label="Motivo" wide><input value={f.reason} onChange={(e) => setF({ ...f, reason: e.target.value })} placeholder="ex.: 3 unidades avariadas no transporte" /></Field>
      </div>
    </Drawer>
  );
}
