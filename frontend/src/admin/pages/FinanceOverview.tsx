import { Link } from 'react-router-dom';
import { adminApi, type FinanceOverview as Data, type Scenario, useAdminApi } from '../api';
import { BarChart } from '../charts';
import { Badge, Card, ErrorBox, fmt, Kpi, Loading, PageHeader, useAction } from '../ui';

// Visão geral do Financeiro (PDR, etapa 6). Realizado (DRE) e projetado (Simulador) ficam sempre separados.

function delta(cur: number, prev: number): number | null {
  return prev ? (cur - prev) / Math.abs(prev) : null;
}

export default function FinanceOverview() {
  const { data, error, reload } = useAdminApi<Data>('/admin/finance/overview/');
  const scenarios = useAdminApi<Scenario[]>('/admin/scenarios/');
  const { busy, run } = useAction();
  if (error) return <ErrorBox error={error} retry={reload} />;
  if (!data) return <Loading />;
  const cur = data.realized.current;
  const prev = data.realized.previous;
  const series = data.realized.series;
  const source = data.projected.source;
  // Troca o cenário que alimenta o "Projetado": marcar um desmarca os outros; vazio volta à base padrão.
  const chooseScenario = (id: string) => run(async () => {
    if (id) await adminApi.patch(`/scenarios/${id}/`, { use_in_overview: true });
    else if (source.scenario_id) await adminApi.patch(`/scenarios/${source.scenario_id}/`, { use_in_overview: false });
    scenarios.reload();
    reload();
  }, id ? 'A projeção passa a usar o cenário escolhido' : 'A projeção voltou para a base padrão');
  return (
    <div>
      <PageHeader title="Visão geral do financeiro"
        subtitle="O que já aconteceu (realizado, do DRE) e o que deve acontecer (projetado, do Simulador) ficam separados. Os alertas levam direto para a aba que resolve." />

      {data.alerts.length > 0 && (
        <Card className="adm-section" flush title="O que pede atenção">
          <ul style={{ listStyle: 'none', margin: 0, padding: '0.4rem 1rem 0.8rem', display: 'grid', gap: '0.4rem' }}>
            {data.alerts.map((a) => (
              <li key={a.text} className="adm-row" style={{ gap: '0.6rem' }}>
                <Badge tone={a.level === 'info' ? 'info' : a.level}>{a.level === 'danger' ? 'Crítico' : a.level === 'warn' ? 'Atenção' : 'Aviso'}</Badge>
                <span>{a.text}</span> <Link to={a.to}>abrir</Link>
              </li>
            ))}
          </ul>
        </Card>
      )}

      <h2 className="adm-section-title">Realizado · {fmt.month(cur.month, true)} (até hoje)</h2>
      <div className="adm-grid adm-grid--kpi">
        <Kpi label="Receita bruta" value={fmt.money(cur.revenue_cents)} delta={delta(cur.revenue_cents, prev.revenue_cents)} deltaLabel="vs. mês anterior" />
        <Kpi label="Margem após custos variáveis" value={fmt.money(cur.contribution_cents)} hint={fmt.pct(cur.contribution_margin)} />
        <Kpi label="Resultado do mês" value={fmt.money(cur.result_cents)} hint={fmt.pct(cur.result_margin)} tone={cur.result_cents < 0 ? 'danger' : 'ok'} />
        <Kpi label="Assinaturas ativas" value={fmt.num(cur.counts.active_subscriptions)} hint={`${fmt.num(cur.counts.boxes)} boxes · ${fmt.num(cur.counts.orders)} pedidos da loja`} />
      </div>
      <div className="adm-grid adm-grid--2 adm-section">
        <Card title="Resultado por centro" subtitle="Após o rateio das despesas compartilhadas." flush>
          <table className="adm-table">
            <thead><tr><th>Centro</th><th className="r">Receita</th><th className="r">Resultado</th></tr></thead>
            <tbody>
              {cur.centers.map((c) => (
                <tr key={c.key}><td>{c.label}</td><td className="r">{fmt.money(c.revenue_cents)}</td>
                  <td className={`r ${c.result_cents < 0 ? 'adm-neg' : ''}`}>{fmt.money(c.result_cents)}</td></tr>
              ))}
            </tbody>
          </table>
          <p className="adm-note" style={{ padding: '0.6rem 1rem' }}><Link to="/admin/financeiro/centros">Ver centros de resultado</Link> · <Link to="/admin/financeiro/resultado">Ver DRE completo</Link></p>
        </Card>
        <Card title="Últimos 6 meses (realizado)">
          <BarChart labels={series.map((s) => fmt.month(s.month))} format={fmt.moneyAxis} highlightNegative
            series={[
              { key: 'rev', name: 'Receita', color: 'var(--s1)', values: series.map((s) => s.revenue.total) },
              { key: 'res', name: 'Resultado', color: 'var(--s3)', values: series.map((s) => s.result) },
            ]} />
        </Card>
      </div>

      <div className="adm-row" style={{ justifyContent: 'space-between', alignItems: 'baseline', flexWrap: 'wrap', gap: '0.6rem' }}>
        <h2 className="adm-section-title">Projetado · próximos 3 meses</h2>
        <label className="adm-row" style={{ gap: '0.4rem' }}>
          <span className="adm-cell-sub">Premissas</span>
          <select value={source.scenario_id ?? ''} disabled={busy} onChange={(e) => chooseScenario(e.target.value)} aria-label="Premissas da projeção">
            <option value="">Base padrão (dados reais de hoje)</option>
            {scenarios.data?.map((s) => <option key={s.id} value={s.id}>Cenário: {s.name}</option>)}
          </select>
        </label>
      </div>
      <Card flush subtitle={data.projected.note}>
        <table className="adm-table">
          <thead><tr><th>Mês</th><th className="r">Assinantes</th><th className="r">Receita projetada</th><th className="r">Resultado projetado</th></tr></thead>
          <tbody>
            {data.projected.months.map((m) => (
              <tr key={m.month}><td>{fmt.month(m.month, true)} <Badge>projeção</Badge></td><td className="r">{fmt.num(m.subscribers)}</td>
                <td className="r">{fmt.money(m.revenue_cents)}</td><td className={`r ${m.result_cents < 0 ? 'adm-neg' : ''}`}>{fmt.money(m.result_cents)}</td></tr>
            ))}
          </tbody>
        </table>
        <p className="adm-note" style={{ padding: '0.6rem 1rem' }}><Link to="/admin/financeiro/projecao">{source.kind === 'scenario' ? 'Abrir o Simulador para editar o cenário' : 'Abrir o Simulador para mudar as premissas'}</Link></p>
      </Card>

      <h2 className="adm-section-title">Preços e margens</h2>
      <div className="adm-grid adm-grid--2">
        <Card title="Boxes" subtitle={`Margem após custos variáveis no Mensal · meta ${fmt.pct(data.pricing.target_margin_bp / 10000, 0)}`} flush>
          <table className="adm-table">
            <tbody>
              {data.pricing.plans.map((p) => {
                const low = p.contribution_margin !== null && p.contribution_margin * 10000 < data.pricing.target_margin_bp;
                return (
                  <tr key={p.id}><td>{p.name}</td><td className="r">{fmt.money(p.price_cents)}</td>
                    <td className="r">{low ? <Badge tone="warn">{fmt.pct(p.contribution_margin)}</Badge> : fmt.pct(p.contribution_margin)}</td></tr>
                );
              })}
            </tbody>
          </table>
          <p className="adm-note" style={{ padding: '0.6rem 1rem' }}><Link to="/admin/financeiro/assinaturas">Precificação de assinaturas</Link></p>
        </Card>
        <Card title="Produtos da loja" flush>
          <table className="adm-table">
            <tbody>
              <tr><td>Produtos na meta</td><td className="r">{fmt.num(data.pricing.products.skus - data.pricing.products.warn - data.pricing.products.danger)}</td></tr>
              <tr><td>Abaixo da meta</td><td className="r">{data.pricing.products.warn ? <Badge tone="warn">{data.pricing.products.warn}</Badge> : 0}</td></tr>
              <tr><td>Críticos</td><td className="r">{data.pricing.products.danger ? <Badge tone="danger">{data.pricing.products.danger}</Badge> : 0}</td></tr>
              <tr><td>Em promoção agora</td><td className="r">{fmt.num(data.pricing.products.promo)}</td></tr>
              <tr><td>Propostas de preço abertas</td><td className="r">{fmt.num(data.pending.price_proposals)}</td></tr>
            </tbody>
          </table>
          <p className="adm-note" style={{ padding: '0.6rem 1rem' }}><Link to="/admin/financeiro/produtos">Precificação de produtos</Link></p>
        </Card>
      </div>
    </div>
  );
}
