import { Fragment, useMemo, useState } from 'react';
import { useAdminApi } from '../api';
import { Link } from 'react-router-dom';
import type { MonthResult, PlanEconomics, ResultPoint } from '../api';
import { BarChart, boxColor, LineChart, SOURCE_COLOR } from '../charts';
import { Card, ErrorBox, fmt, Kpi, Loading, MarginBar, PageHeader } from '../ui';

function currentMonth(): string {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`;
}

const DETAIL_LABEL: Record<string, string> = { club: 'Boxes do Club', food: 'Ração recorrente', store: 'Loja', estimated: 'dos quais estimado (kit ainda não fechado)' };

export default function Finance() {
  const [month, setMonth] = useState(currentMonth());
  const [open, setOpen] = useState<Record<string, boolean>>({});
  const result = useAdminApi<MonthResult>(`/admin/finance/result/?month=${month}`);
  const series = useAdminApi<ResultPoint[]>('/admin/finance/series/?months=12');
  const econ = useAdminApi<PlanEconomics[]>('/admin/finance/plans/');

  const monthOptions = useMemo(() => {
    const out: string[] = [];
    const d = new Date();
    for (let i = 0; i < 18; i++) {
      const x = new Date(d.getFullYear(), d.getMonth() - i, 1);
      out.push(`${x.getFullYear()}-${String(x.getMonth() + 1).padStart(2, '0')}`);
    }
    return out;
  }, []);

  const r = result.data;
  const line = (key: string) => r?.lines.find((l) => l.key === key);

  return (
    <div>
      <PageHeader title="Resultado e margem"
        subtitle="Faturamento, custos e margem do mês (regime de caixa: cobranças confirmadas no mês). Custos fixos, impostos e custos por box vêm da Estrutura de custos. Taxa de pagamento: o valor efetivo do Asaas quando ele informa o líquido; senão, a tarifa cadastrada do meio de pagamento."
        actions={<>
          <select value={month} onChange={(e) => setMonth(e.target.value)} aria-label="Mês">
            {monthOptions.map((m) => <option key={m} value={m}>{fmt.month(m, true)}</option>)}
          </select>
          <Link to="/admin/financeiro/custos" className="adm-btn">Cadastrar custos</Link>
        </>} />

      {result.error && <ErrorBox error={result.error} retry={result.reload} />}
      {!r ? <Loading /> : (
        <div style={{ opacity: result.loading ? 0.6 : 1 }}>
          <div className="adm-grid adm-grid--kpi">
            <Kpi label="Receita bruta" value={fmt.money(r.revenue.total)} hint={`${r.counts.boxes} boxes · ${r.counts.orders} pedidos`} />
            <Kpi label="Lucro bruto" value={fmt.money(line('gross_profit')?.value_cents)} hint={fmt.pct(line('gross_profit')?.pct)} />
            <Kpi label="Margem de contribuição" value={fmt.pct(line('contribution')?.pct)} hint={fmt.money(line('contribution')?.value_cents)}
              tone={(line('contribution')?.value_cents ?? 0) < 0 ? 'danger' : undefined} />
            <Kpi label="Resultado do mês" value={fmt.money(line('result')?.value_cents)}
              tone={(line('result')?.value_cents ?? 0) < 0 ? 'danger' : 'ok'} hint={fmt.pct(line('result')?.pct)} />
          </div>

          <div className="adm-grid adm-grid--main adm-section">
            <Card title={`DRE gerencial · ${fmt.month(r.month, true)}`} flush
              subtitle={dreNotes(r) || undefined}>
              <div className="adm-table-wrap">
                <table className="adm-table adm-dre">
                  <thead><tr><th>Linha</th><th className="r">Valor</th><th className="r">% receita</th></tr></thead>
                  <tbody>
                    {r.lines.map((l) => {
                      const subs = l.items?.length ? l.items.map((it) => ({ label: it.name, value: -it.value_cents }))
                        : l.detail ? Object.entries(l.detail).filter(([, v]) => v).map(([k, v]) => ({ label: DETAIL_LABEL[k] || k, value: -v })) : [];
                      return (
                        <Fragment key={l.key}>
                          <tr className={`lvl-${l.level} ${l.key === 'result' ? 'is-result' : ''} ${subs.length ? 'is-click' : ''}`}
                            onClick={() => subs.length && setOpen((o) => ({ ...o, [l.key]: !o[l.key] }))}>
                            <td>{l.label}{subs.length > 0 && <span className="adm-muted"> {open[l.key] ? '▾' : '▸'}</span>}</td>
                            <td className={`r ${l.value_cents < 0 && l.level === 0 ? 'adm-neg' : ''}`}>{fmt.money(l.value_cents)}</td>
                            <td className="r adm-muted">{fmt.pct(l.pct)}</td>
                          </tr>
                          {open[l.key] && subs.map((s) => (
                            <tr key={s.label} className="sub"><td>{s.label}</td><td className="r">{fmt.money(s.value)}</td><td /></tr>
                          ))}
                        </Fragment>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </Card>
            <Card title="Receita por origem">
              <div className="adm-list">
                {([['club', 'Club (boxes)'], ['store', 'Loja'], ['food', 'Ração recorrente'], ['adjustment', 'Diferença de troca de box']] as const).map(([k, label]) => (
                  <div key={k} className="adm-list__item">
                    <span>{k !== 'adjustment' && <span className="adm-box-dot" style={{ background: SOURCE_COLOR[k] }} />}{label}</span>
                    <strong className="adm-num">{fmt.money(r.revenue[k])}</strong>
                  </div>
                ))}
              </div>
            </Card>
          </div>

          <Card title="Margem real por box no mês" className="adm-section" flush
            subtitle="Receita dos ciclos pagos menos custo dos produtos, taxa de pagamento, impostos e custos por box.">
            {r.boxes.length === 0 ? <p className="adm-note" style={{ padding: '0 1.1rem 1rem' }}>Nenhum ciclo de box pago neste mês.</p> : (
              <div className="adm-table-wrap">
                <table className="adm-table">
                  <thead><tr><th>Box</th><th className="r">Boxes</th><th className="r">Receita</th><th className="r">Ticket médio</th>
                    <th className="r">Custo médio</th><th className="r">Taxas + impostos</th><th className="r">Custos por box</th>
                    <th className="r">Contribuição</th><th>Margem</th></tr></thead>
                  <tbody>
                    {r.boxes.map((b) => (
                      <tr key={b.plan}>
                        <td className="adm-cell-title">{b.plan}{b.estimated_cogs_cents > 0 && <div className="adm-cell-sub">custo em parte estimado</div>}</td>
                        <td className="r">{b.boxes}</td><td className="r">{fmt.money(b.revenue_cents)}</td>
                        <td className="r">{fmt.money(b.avg_ticket_cents)}</td><td className="r">{fmt.money(b.avg_cost_cents)}</td>
                        <td className="r">{fmt.money(b.fees_cents + b.taxes_cents)}</td><td className="r">{fmt.money(b.per_box_costs_cents)}</td>
                        <td className="r">{fmt.money(b.contribution_cents)}</td><td><MarginBar value={b.margin} /></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Card>
        </div>
      )}

      <Card title="Margem teórica por box e modalidade" className="adm-section" flush
        subtitle="Preço vigente menos custo de referência (média real dos kits fechados ou, sem histórico, o teto de custo do box), custos por box, taxa de pagamento e impostos.">
        {econ.error ? <ErrorBox error={econ.error} /> : !econ.data ? <Loading /> : (
          <div className="adm-table-wrap">
            <table className="adm-table">
              <thead><tr><th>Box</th><th className="r">Custo de referência</th><th>Mensal</th><th>Trimestral</th><th>Semestral</th><th>Anual</th></tr></thead>
              <tbody>
                {econ.data.map((e, i) => (
                  <tr key={e.code}>
                    <td><div className="adm-cell-title"><span className="adm-box-dot" style={{ background: boxColor(e.code, i) }} />{e.name}</div>
                      <div className="adm-cell-sub">teto {fmt.money(e.max_cost_cents)} · taxa {fmt.pct(e.fee_rate)} · impostos {fmt.pct(e.tax_rate)}</div></td>
                    <td className="r">{fmt.money(e.reference_cost_cents)}<div className="adm-cell-sub">{e.reference_cost_basis === 'real' ? 'média real' : e.reference_cost_basis === 'stock' ? 'produtos em estoque' : 'teto (sem histórico)'}</div>
                      {e.per_box_costs_cents > 0 && <div className="adm-cell-sub">+ {fmt.money(e.per_box_costs_cents)} por box</div>}</td>
                    {[1, 3, 6, 12].map((m) => {
                      const p = e.prices.find((x) => x.commitment_months === m);
                      return (
                        <td key={m}>{p ? <><div className="adm-num">{fmt.money(p.price_cents)}</div><MarginBar value={p.margin} target={(e.target_margin_bp ?? 3000) / 10000} />
                          <div className="adm-cell-sub">{fmt.money(p.contribution_cents)} por box</div></> : <span className="adm-muted">—</span>}</td>
                      );
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      {series.data && (
        <div className="adm-grid adm-grid--2 adm-section">
          <Card title="Receita por mês" subtitle="Últimos 12 meses">
            <BarChart labels={series.data.map((s) => s.month)} xFormat={(m) => fmt.month(m)} format={fmt.moneyAxis} totalLabel="Total"
              series={[
                { key: 'club', name: 'Club (boxes)', color: SOURCE_COLOR.club, values: series.data.map((s) => s.revenue.club) },
                { key: 'store', name: 'Loja', color: SOURCE_COLOR.store, values: series.data.map((s) => s.revenue.store) },
                { key: 'food', name: 'Ração recorrente', color: SOURCE_COLOR.food, values: series.data.map((s) => s.revenue.food) },
              ]} />
          </Card>
          <Card title="Resultado por mês" subtitle="Depois de custos fixos e campanhas">
            <BarChart labels={series.data.map((s) => s.month)} xFormat={(m) => fmt.month(m)} format={fmt.moneyAxis} highlightNegative
              series={[{ key: 'result', name: 'Resultado', color: 'var(--s3)', values: series.data.map((s) => s.result) }]} />
          </Card>
          <Card title="Margem de contribuição por mês" className="adm-grid--span">
            <LineChart labels={series.data.map((s) => s.month)} xFormat={(m) => fmt.month(m)} format={fmt.moneyAxis}
              series={[
                { key: 'gp', name: 'Lucro bruto', color: 'var(--s1)', values: series.data.map((s) => s.gross_profit) },
                { key: 'contrib', name: 'Contribuição', color: 'var(--s3)', values: series.data.map((s) => s.contribution) },
              ]} />
          </Card>
        </div>
      )}
    </div>
  );
}

function dreNotes(r: { estimated_cogs_cents: number; store_freight?: { estimated_cents: number; absorbed_cents: number; free_orders: number; manual_per_order?: boolean } }): string {
  const notes: string[] = [];
  if (r.estimated_cogs_cents > 0) notes.push(`Inclui ${fmt.money(r.estimated_cogs_cents)} de custo estimado de kits ainda não fechados.`);
  const f = r.store_freight;
  if (f && f.absorbed_cents > 0) notes.push(`Frete grátis absorvido pela PetVila: ${fmt.money(f.absorbed_cents)} em ${f.free_orders} pedido(s) da loja.`);
  if (f?.manual_per_order) notes.push('O frete da loja entra pelo "frete médio por pedido" cadastrado em Custos. Encerre esse custo para o DRE usar o frete real de cada pedido.');
  else if (f && f.estimated_cents > 0) notes.push(`${fmt.money(f.estimated_cents)} do frete da loja é cotação (etiqueta ainda não comprada).`);
  return notes.join(' ');
}
