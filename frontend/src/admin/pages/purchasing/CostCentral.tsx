import { useEffect, useState } from 'react';
import { adminApi, downloadAdminFile, useAdminApi } from '../../api';
import { Badge, Btn, Card, EmptyState, ErrorBox, fmt, Kpi, Loading, PageHeader, Tabs, useAdmin } from '../../ui';
import { PERIOD_OPTIONS, periodQuery } from './types';

type View = 'geral' | 'dimensao' | 'fornecedores' | 'boxes' | 'sku' | 'alertas';

interface Overview {
  kpis: {
    acquired_total_cents: number; acquired_period_cents: number; stock_capital_cents: number; stock_units: number; skus_in_stock: number;
    skus_total: number; cogs: { store_cents: number; food_cents: number; boxes_cents: number; total_cents: number };
    supplies_consumed_cents: number; supplies_acquired_cents: number; promo_consumed_cents: number; internal_consumed_cents: number;
    losses_cents: number; active_suppliers: number; pending_receipt_cents: number; pending_payment_cents: number; paid_period_cents: number;
  };
  series: { month: string; acquired_cents: number }[];
  concepts: Record<string, string>;
}
interface Breakdown {
  dimension: string; label: string; total_cents: number; dimensions: { value: string; label: string }[];
  rows: { key: string; label: string; value_cents: number; units: number; invoice_count: number; share: number | null; avg_unit_cents: number | null; items: number }[];
}
interface SupplierRep { total_cents: number; rows: { supplier_id: number | null; supplier: string; payment_terms: string; value_cents: number; units: number; invoices: number; skus: number; share: number | null; avg_ticket_cents: number | null; paid_cents: number; open_cents: number; stock_capital_cents: number }[] }
interface BoxesRep { plans: { plan_id: number; plan: string; budget_cents: number | null; planned_cents: number | null; planned_min_cents: number | null; planned_max_cents: number | null; realized_avg_cents: number | null; realized_min_cents: number | null; realized_max_cents: number | null; kits: number; difference_cents: number | null; lots: { month: string; kits: number; avg_cents: number }[]; price_cents: number | null; breakdown: { contribution_margin: number | null } | null; target_bp: number; alerts: { level: string; text: string }[] }[] }
interface Alert { kind: string; level: 'warn' | 'info' | 'danger'; text: string; sku_id?: number; invoice_id?: number }

const CONCEPT_LABEL: Record<string, string> = { aquisicao: 'Aquisição', desembolso: 'Desembolso', estoque: 'Capital em estoque', cmv: 'CMV', consumo: 'Consumo', perdas: 'Perdas' };

/** Compras › Custos e aquisições: a Central de Custos. */
export default function CostCentral() {
  const [view, setView] = useState<View>('geral');
  const [period, setPeriod] = useState('365');
  const q = periodQuery(period);
  return (
    <div className="adm-purchasing">
      <PageHeader title="Custos e aquisições"
        subtitle="Quanto foi comprado, quanto foi pago, quanto está parado em estoque e quanto virou custo do que foi vendido. Cada número tem uma origem só."
        actions={<select value={period} onChange={(e) => setPeriod(e.target.value)} aria-label="Período">{PERIOD_OPTIONS.map((p) => <option key={p.value} value={p.value}>{p.label}</option>)}</select>} />
      <Tabs<View> value={view} onChange={setView} items={[
        { value: 'geral', label: 'Visão geral' }, { value: 'dimensao', label: 'Por dimensão' }, { value: 'fornecedores', label: 'Fornecedores' },
        { value: 'boxes', label: 'Boxes: previsto x realizado' }, { value: 'sku', label: 'Histórico do produto' }, { value: 'alertas', label: 'Alertas' },
      ]} />
      <div className="adm-section">
        {view === 'geral' && <General q={q} />}
        {view === 'dimensao' && <ByDimension q={q} />}
        {view === 'fornecedores' && <SuppliersReport q={q} />}
        {view === 'boxes' && <BoxesReport q={q} />}
        {view === 'sku' && <SkuHistory />}
        {view === 'alertas' && <Alerts />}
      </div>
    </div>
  );
}

function General({ q }: { q: string }) {
  const { data, error, reload } = useAdminApi<Overview>(`/admin/purchasing/central/?${q}`);
  if (error) return <ErrorBox error={error} retry={reload} />;
  if (!data) return <Loading />;
  const k = data.kpis;
  const max = Math.max(1, ...data.series.map((s) => s.acquired_cents));
  return (
    <div className="adm-grid">
      <div className="adm-grid adm-grid--kpi">
        <Kpi label="Adquirido no período" value={fmt.money(k.acquired_period_cents)} hint={`${fmt.money(k.acquired_total_cents)} desde o início`} />
        <Kpi label="Pago no período" value={fmt.money(k.paid_period_cents)} hint={`${fmt.money(k.pending_payment_cents)} a pagar hoje, de qualquer data`} />
        <Kpi label="Capital em estoque" value={fmt.money(k.stock_capital_cents)} hint={`${fmt.num(k.stock_units)} un. em ${k.skus_in_stock} SKUs`} />
        <Kpi label="Comprado e não recebido" value={fmt.money(k.pending_receipt_cents)} />
        <Kpi label="CMV no período" value={fmt.money(k.cogs.total_cents)} hint={`loja ${fmt.moneyShort(k.cogs.store_cents)} · ração ${fmt.moneyShort(k.cogs.food_cents)} · boxes ${fmt.moneyShort(k.cogs.boxes_cents)}`} />
        <Kpi label="Insumos consumidos" value={fmt.money(k.supplies_consumed_cents)} hint={`${fmt.money(k.supplies_acquired_cents)} comprados`} />
        <Kpi label="Brindes e uso interno" value={fmt.money(k.promo_consumed_cents + k.internal_consumed_cents)} />
        <Kpi label="Perdas" value={fmt.money(k.losses_cents)} tone={k.losses_cents ? 'warn' : undefined} />
        <Kpi label="Fornecedores ativos" value={String(k.active_suppliers)} hint="compraram nos últimos 12 meses" />
      </div>
      <Card title="Aquisições por mês" actions={<Btn size="sm" onClick={() => downloadAdminFile(`/purchasing/central/export/?report=items&${q}`, 'compras.csv')}>Exportar itens (CSV/Excel)</Btn>}>
        {!data.series.length ? <EmptyState title="Sem compras no período" /> : (
          <div className="adm-hbars">{data.series.map((s) => (
            <div key={s.month} className="adm-hbar"><span>{fmt.month(s.month)}</span>
              <span className="adm-hbar__track"><span style={{ width: `${(s.acquired_cents / max) * 100}%` }} /></span>
              <span className="adm-num">{fmt.money(s.acquired_cents)}</span></div>))}</div>)}
      </Card>
      <Card title="O que cada número significa">
        <dl className="adm-defs">{Object.entries(data.concepts).map(([key, text]) => <div key={key}><dt>{CONCEPT_LABEL[key] || key}</dt><dd>{text}</dd></div>)}</dl>
      </Card>
    </div>
  );
}

function ByDimension({ q }: { q: string }) {
  const [dim, setDim] = useState('supplier');
  const { data, error, loading, reload } = useAdminApi<Breakdown>(`/admin/purchasing/central/breakdown/?dim=${dim}&${q}`);
  return (
    <Card flush title={data ? `Aquisições por ${data.label.toLowerCase()}` : 'Aquisições'}
      actions={<><select value={dim} onChange={(e) => setDim(e.target.value)} aria-label="Dimensão">
        {(data?.dimensions || [{ value: 'supplier', label: 'Fornecedor' }]).map((d) => <option key={d.value} value={d.value}>{d.label}</option>)}</select>
        <Btn size="sm" onClick={() => downloadAdminFile(`/purchasing/central/export/?report=breakdown&dim=${dim}&${q}`, 'compras.csv')}>Exportar</Btn></>}>
      {error ? <ErrorBox error={error} retry={reload} /> : !data ? <Loading /> : !data.rows.length ? <EmptyState title="Sem compras no período" /> : (
        <div className="adm-table-wrap" style={{ opacity: loading ? 0.6 : 1 }}><table className="adm-table">
          <thead><tr><th>{data.label}</th><th className="r">Valor</th><th>Participação</th><th className="r">Unidades</th><th className="r">Custo médio un.</th><th className="r">Notas</th></tr></thead>
          <tbody>{data.rows.map((r) => <tr key={String(r.key)}><td>{r.label}</td><td className="r adm-num">{fmt.money(r.value_cents)}</td>
            <td><span className="adm-hbar__track" style={{ display: 'inline-block', width: 90, verticalAlign: 'middle' }}><span style={{ width: `${(r.share || 0) * 100}%` }} /></span> {fmt.pct(r.share)}</td>
            <td className="r">{fmt.num(r.units)}</td><td className="r adm-num">{fmt.money(r.avg_unit_cents)}</td><td className="r">{r.invoice_count}</td></tr>)}</tbody>
          <tfoot><tr><th>Total</th><th className="r">{fmt.money(data.total_cents)}</th><th colSpan={4} /></tr></tfoot>
        </table></div>)}
    </Card>
  );
}

function SuppliersReport({ q }: { q: string }) {
  const { data, error, reload } = useAdminApi<SupplierRep>(`/admin/purchasing/central/suppliers/?${q}`);
  if (error) return <ErrorBox error={error} retry={reload} />;
  if (!data) return <Loading />;
  return (
    <Card flush title="Fornecedores no período">
      {!data.rows.length ? <EmptyState title="Sem compras no período" /> : <div className="adm-table-wrap"><table className="adm-table">
        <thead><tr><th>Fornecedor</th><th className="r">Comprado</th><th className="r">Part.</th><th className="r">Notas</th><th className="r">Ticket médio</th><th className="r">SKUs</th><th className="r">Pago</th><th className="r">A pagar</th><th className="r">Parado em estoque</th><th>Prazo</th></tr></thead>
        <tbody>{data.rows.map((r) => <tr key={r.supplier_id ?? 0}><td>{r.supplier}</td><td className="r adm-num">{fmt.money(r.value_cents)}</td><td className="r">{fmt.pct(r.share, 0)}</td>
          <td className="r">{r.invoices}</td><td className="r adm-num">{fmt.money(r.avg_ticket_cents)}</td><td className="r">{r.skus}</td><td className="r adm-num">{fmt.money(r.paid_cents)}</td>
          <td className="r adm-num">{fmt.money(r.open_cents)}</td><td className="r adm-num">{fmt.money(r.stock_capital_cents)}</td><td>{r.payment_terms || '—'}</td></tr>)}</tbody>
      </table></div>}
    </Card>
  );
}

function BoxesReport({ q }: { q: string }) {
  const { data, error, reload } = useAdminApi<BoxesRep>(`/admin/purchasing/central/boxes/?${q}`);
  if (error) return <ErrorBox error={error} retry={reload} />;
  if (!data) return <Loading />;
  return (
    <div className="adm-grid">
      <p className="adm-note">Previsto: custo da composição atual pelo estoque (mesma conta de Boxes e preços › Montar com o estoque). Realizado: custo congelado de cada box fechado na Curadoria.</p>
      {data.plans.map((p) => (
        <Card key={p.plan_id} title={p.plan} subtitle={`Teto ${fmt.money(p.budget_cents)} · preço mensal ${fmt.money(p.price_cents)} · ${p.kits} box(es) fechados`}>
          <div className="adm-grid adm-grid--kpi">
            <Kpi label="Previsto" value={fmt.money(p.planned_cents)} hint={p.planned_min_cents != null ? `${fmt.money(p.planned_min_cents)} a ${fmt.money(p.planned_max_cents)}` : undefined} />
            <Kpi label="Realizado (média)" value={fmt.money(p.realized_avg_cents)} hint={p.realized_min_cents != null ? `${fmt.money(p.realized_min_cents)} a ${fmt.money(p.realized_max_cents)}` : 'nenhum box fechado'} />
            <Kpi label="Diferença" value={fmt.money(p.difference_cents)} tone={p.difference_cents && p.difference_cents > 0 ? 'warn' : undefined} />
            <Kpi label="Margem de contribuição" value={fmt.pct(p.breakdown?.contribution_margin)} hint={`meta ${fmt.pct(p.target_bp / 10000, 0)}`}
              tone={p.breakdown?.contribution_margin != null && p.breakdown.contribution_margin * 10000 < p.target_bp ? 'warn' : undefined} />
          </div>
          {p.alerts.map((a) => <div key={a.text} className={`adm-callout ${a.level === 'danger' ? 'adm-callout--danger' : 'adm-callout--warn'}`} style={{ marginTop: '0.5rem' }}>{a.text}</div>)}
          {p.lots.length > 0 && <div className="adm-muted" style={{ marginTop: '0.5rem' }}>Por lote mensal: {p.lots.map((l) => `${fmt.month(l.month)} ${l.kits} box · ${fmt.money(l.avg_cents)}`).join(' · ')}</div>}
        </Card>))}
    </div>
  );
}

interface SkuHist {
  sku: { id: number; code: string; name: string; purpose: string; category: string; brand: string };
  first_cost_cents: number | null; last_cost_cents: number; avg_cost_cents: number; min_cost_cents: number | null; max_cost_cents: number | null;
  change_since_first: number | null; purchased_units: number; available_units: number; physical_units: number; sold_units: number;
  box_units: number; consumed_units: number; stock_value_cents: number;
  by_supplier: { supplier: string; units: number; value_cents: number; last_cost_cents: number | null; purchases: number }[];
  timeline: { at: string; source_label: string; unit_cost_cents: number; avg_before_cents: number; avg_after_cents: number; quantity: number; supplier: string; invoice: string }[];
  impact: { price_cents: number; gross_margin_now: number | null; contribution_margin_now: number | null; gross_margin_at_first_cost: number | null } | null;
}

function SkuHistory() {
  const [q, setQ] = useState('');
  const [found, setFound] = useState<{ id: number; code: string; name: string }[]>([]);
  const [skuId, setSkuId] = useState<number | null>(null);
  const { data, error } = useAdminApi<SkuHist>(skuId ? `/admin/purchasing/central/sku/${skuId}/` : null);
  useEffect(() => {
    if (q.trim().length < 2) { setFound([]); return; }
    const t = setTimeout(() => adminApi.get<{ results: typeof found }>(`/purchasing/sku-search/?q=${encodeURIComponent(q)}`).then((r) => setFound(r.results)).catch(() => setFound([])), 250);
    return () => clearTimeout(t);
  }, [q]);
  return (
    <div className="adm-grid">
      <div className="adm-row" style={{ flexWrap: 'wrap' }}>
        <input className="adm-search" type="search" placeholder="Buscar produto por nome, SKU ou EAN" value={q} onChange={(e) => setQ(e.target.value)} />
        {found.map((s) => <Btn key={s.id} size="sm" onClick={() => { setSkuId(s.id); setQ(''); }}>{s.code} · {s.name}</Btn>)}
      </div>
      {error && <ErrorBox error={error} />}
      {skuId && !data && !error && <Loading />}
      {data && <>
        <h3 style={{ margin: 0 }}>{data.sku.code} · {data.sku.name} <span className="adm-muted">({data.sku.category}{data.sku.brand ? ` · ${data.sku.brand}` : ''})</span></h3>
        <div className="adm-grid adm-grid--kpi">
          <Kpi label="Custo médio" value={fmt.money(data.avg_cost_cents)} hint={`último ${fmt.money(data.last_cost_cents)}`} />
          <Kpi label="Primeiro custo" value={fmt.money(data.first_cost_cents)} hint={data.change_since_first != null ? `variação ${fmt.pct(data.change_since_first)}` : undefined} />
          <Kpi label="Mínimo / máximo" value={`${fmt.money(data.min_cost_cents)} / ${fmt.money(data.max_cost_cents)}`} />
          <Kpi label="Estoque" value={`${data.physical_units} un.`} hint={`${data.available_units} disponíveis · ${fmt.money(data.stock_value_cents)}`} />
          <Kpi label="Saídas" value={`${data.sold_units + data.box_units + data.consumed_units} un.`} hint={`${data.sold_units} vendidas · ${data.box_units} em boxes · ${data.consumed_units} consumidas`} />
          {data.impact && <Kpi label="Margem bruta hoje" value={fmt.pct(data.impact.gross_margin_now)} hint={`com o 1º custo seria ${fmt.pct(data.impact.gross_margin_at_first_cost)}`} />}
        </div>
        {data.by_supplier.length > 0 && <Card flush title="Por fornecedor"><div className="adm-table-wrap"><table className="adm-table">
          <thead><tr><th>Fornecedor</th><th className="r">Compras</th><th className="r">Unidades</th><th className="r">Custo médio</th><th className="r">Último</th></tr></thead>
          <tbody>{data.by_supplier.map((s) => <tr key={s.supplier}><td>{s.supplier}</td><td className="r">{s.purchases}</td><td className="r">{s.units}</td>
            <td className="r adm-num">{fmt.money(s.units ? Math.round(s.value_cents / s.units) : null)}</td><td className="r adm-num">{fmt.money(s.last_cost_cents)}</td></tr>)}</tbody>
        </table></div></Card>}
        <Card flush title="Linha do tempo do custo"><div className="adm-table-wrap"><table className="adm-table">
          <thead><tr><th>Quando</th><th>Origem</th><th className="r">Qtd</th><th className="r">Custo da entrada</th><th className="r">Médio antes → depois</th><th>Fornecedor / NF-e</th></tr></thead>
          <tbody>{data.timeline.map((t, i) => <tr key={i}><td>{fmt.date(t.at)}</td><td>{t.source_label}</td><td className="r">{t.quantity}</td><td className="r adm-num">{fmt.money(t.unit_cost_cents)}</td>
            <td className="r adm-num">{fmt.money(t.avg_before_cents)} → {fmt.money(t.avg_after_cents)}</td><td>{t.supplier}{t.invoice ? ` · ${t.invoice}` : ''}</td></tr>)}</tbody>
        </table></div></Card>
      </>}
    </div>
  );
}

function Alerts() {
  const { me } = useAdmin();
  const { data, error, reload } = useAdminApi<{ alerts: Alert[] }>('/admin/purchasing/central/alerts/');
  if (error) return <ErrorBox error={error} retry={reload} />;
  if (!data) return <Loading />;
  if (!data.alerts.length) return <EmptyState title="Nenhum alerta">Custos, margens, boxes e estoque dentro dos limites configurados.</EmptyState>;
  return (
    <div className="adm-grid">
      {data.alerts.map((a, i) => <div key={i} className={`adm-callout ${a.level === 'info' ? '' : a.level === 'danger' ? 'adm-callout--danger' : 'adm-callout--warn'}`}>
        <Badge tone={a.level === 'info' ? 'info' : a.level}>{a.level === 'info' ? 'atenção' : 'alerta'}</Badge> {a.text}</div>)}
      {me.can.finance && <p className="adm-note">Os limites (alta de custo, queda de margem, giro, capital e concentração) ficam em Configurações › Operação e integrações, nas chaves purchase_alert_*.</p>}
    </div>
  );
}
