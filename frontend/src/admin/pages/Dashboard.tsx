import { useState } from 'react';
import { Link } from 'react-router-dom';
import { useApi } from '../../lib/useApi';
import type { Dashboard as DashboardData } from '../api';
import { BarChart, boxColor, LineChart, ShareBar, SOURCE_COLOR } from '../charts';
import { Badge, Card, ErrorBox, fmt, Kpi, Loading, PageHeader, statusTone, useAdmin } from '../ui';

const C_SHORT: Record<number, string> = { 1: 'Mensal', 3: 'Trim.', 6: 'Sem.', 12: 'Anual' };

export default function Dashboard() {
  const { me } = useAdmin();
  const [months, setMonths] = useState(12);
  const { data, error, loading, reload } = useApi<DashboardData>(`/admin/dashboard/?months=${months}`);

  if (error) return <ErrorBox error={error} retry={reload} />;
  if (!data) return <Loading />;
  const k = data.kpis;
  const labels = data.series.map((s) => s.month);
  const monthDelta = k.revenue_prev_same_period_cents ? k.revenue_month_cents / k.revenue_prev_same_period_cents - 1 : null;
  const q = data.queues;
  const queues = [
    { label: 'Ciclos aguardando curadoria', value: q.cycles_awaiting_curation, to: '/admin/curadoria' },
    { label: 'Kits para revisar', value: q.kits_to_review, to: '/admin/curadoria' },
    { label: 'Kits para fechar', value: q.kits_to_close, to: '/admin/curadoria' },
    { label: 'Expedições abertas', value: q.shipments_open, to: '/admin/expedicao' },
    { label: 'Alertas abertos', value: q.open_alerts, to: '/painel/core/operationalalert/', external: true },
  ];

  return (
    <div style={{ opacity: loading ? 0.6 : 1, transition: 'opacity 150ms' }}>
      <PageHeader
        title={`Olá, ${me.name.split(' ')[0]}`}
        subtitle={`Como está a Vila hoje, ${fmt.date(data.today)}.`}
        actions={
          <select value={months} onChange={(e) => setMonths(Number(e.target.value))} aria-label="Período dos gráficos">
            <option value={6}>Últimos 6 meses</option>
            <option value={12}>Últimos 12 meses</option>
            <option value={24}>Últimos 24 meses</option>
          </select>
        }
      />

      <div className="adm-grid adm-grid--kpi">
        <Kpi label="Receita recorrente (MRR)" value={fmt.money(k.mrr_cents)} hint={`${fmt.num(k.active_subscriptions)} assinantes de box`} />
        <Kpi label="Faturamento do mês" value={fmt.money(k.revenue_month_cents)} delta={monthDelta} deltaLabel="vs. mesmo período do mês passado" />
        <Kpi label="Novas assinaturas no mês" value={fmt.num(k.new_subscriptions_month)}
          hint={k.ended_subscriptions_month ? `${k.ended_subscriptions_month} encerradas` : 'nenhuma encerrada'} />
        <Kpi label="Churn (30 dias)" value={fmt.pct(k.churn_rate_30d)} tone={k.churn_rate_30d && k.churn_rate_30d > 0.08 ? 'danger' : undefined}
          hint={`${k.paused_subscriptions} pausadas`} />
        <Kpi label="Inadimplência" value={fmt.pct(k.delinquency_rate)} tone={k.delinquency_rate && k.delinquency_rate > 0.05 ? 'warn' : undefined} />
        <Kpi label="Ticket médio da loja (30 dias)" value={fmt.money(k.average_ticket_cents)} hint={`${k.paid_orders_30d} pedidos pagos`} />
        {k.contribution_margin_month !== null && (
          <Kpi label="Margem de contribuição do mês" value={fmt.pct(k.contribution_margin_month)}
            hint={fmt.money(k.contribution_month_cents)} tone={(k.contribution_month_cents ?? 0) < 0 ? 'danger' : undefined} />
        )}
        {k.result_month_cents !== null && (
          <Kpi label="Resultado do mês" value={fmt.money(k.result_month_cents)} tone={(k.result_month_cents ?? 0) < 0 ? 'danger' : 'ok'}
            hint={<Link to="/admin/resultado">ver DRE</Link>} />
        )}
      </div>

      <h2 className="adm-section-title">Rotina do dia</h2>
      <div className="adm-queues">
        {queues.map((qq) => qq.external ? (
          <a key={qq.label} href={qq.to} className={`adm-queue ${qq.value ? 'is-hot' : ''}`}><span>{qq.label}</span><strong>{qq.value}</strong></a>
        ) : (
          <Link key={qq.label} to={qq.to} className={`adm-queue ${qq.value ? 'is-hot' : ''}`}><span>{qq.label}</span><strong>{qq.value}</strong></Link>
        ))}
      </div>

      <div className="adm-grid adm-grid--main adm-section">
        <Card title="Faturamento por mês" subtitle="Cobranças confirmadas, por origem">
          <BarChart labels={labels} xFormat={(m) => fmt.month(m)} format={fmt.moneyAxis} totalLabel="Total"
            series={[
              { key: 'club', name: 'Club (boxes)', color: SOURCE_COLOR.club, values: data.series.map((s) => s.revenue.club) },
              { key: 'store', name: 'Loja', color: SOURCE_COLOR.store, values: data.series.map((s) => s.revenue.store) },
              { key: 'food', name: 'Ração recorrente', color: SOURCE_COLOR.food, values: data.series.map((s) => s.revenue.food) },
            ]} />
        </Card>
        <Card title="Assinantes por box" subtitle="Hoje, por box e modalidade">
          <ShareBar items={data.mix.map((m, i) => ({ name: m.name, value: m.active, color: boxColor(m.code, i) }))} format={fmt.num} />
          <table className="adm-table" style={{ marginTop: '0.9rem' }}>
            <thead><tr><th>Box</th><th className="r">MRR</th><th>Modalidades</th></tr></thead>
            <tbody>
              {data.mix.map((m, i) => (
                <tr key={m.code}>
                  <td><span className="adm-box-dot" style={{ background: boxColor(m.code, i) }} />{m.name}</td>
                  <td className="r">{fmt.moneyShort(m.mrr_cents)}</td>
                  <td className="adm-cell-sub">{m.by_commitment.length ? m.by_commitment.map((c) => `${C_SHORT[c.commitment_months] || c.label} ${c.count}`).join(' · ') : '—'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
      </div>

      <div className="adm-grid adm-grid--2 adm-section">
        <Card title="Assinantes ativos" subtitle="Fim de cada mês, por box">
          <LineChart labels={labels} xFormat={(m) => fmt.month(m)} format={(v) => fmt.num(Math.round(v))} totalLabel="Total"
            series={data.mix.map((m, i) => ({ key: m.code, name: m.name, color: boxColor(m.code, i),
              values: data.series.map((s) => s.active_by_plan[m.code] || 0) }))} />
        </Card>
        <Card title="Receita recorrente (MRR)" subtitle="Boxes e ração, valor mensal no fim de cada mês">
          <LineChart labels={labels} xFormat={(m) => fmt.month(m)} format={fmt.moneyAxis} area
            series={[{ key: 'mrr', name: 'MRR', color: 'var(--s1)', values: data.series.map((s) => s.mrr_cents) }]} />
        </Card>
        <Card title="Entradas e saídas de assinantes" subtitle="Novas assinaturas e encerramentos por mês">
          <BarChart labels={labels} xFormat={(m) => fmt.month(m)} format={(v) => fmt.num(Math.round(v))}
            series={[
              { key: 'new', name: 'Novas', color: 'var(--s3)', values: data.series.map((s) => s.new_subscriptions) },
              { key: 'ended', name: 'Encerradas', color: 'var(--s2)', values: data.series.map((s) => s.ended_subscriptions) },
            ]} />
        </Card>
        <Card title="Faturamento diário" subtitle="Últimos 30 dias">
          <BarChart labels={data.daily_revenue.map((d) => d.date)} xFormat={fmt.day} format={fmt.moneyAxis}
            series={[{ key: 'day', name: 'Faturamento', color: 'var(--s1)', values: data.daily_revenue.map((d) => d.value_cents) }]} />
        </Card>
      </div>

      <div className="adm-grid adm-grid--3 adm-section">
        <Card title="Últimos pedidos da loja" actions={<Link to="/admin/pedidos" className="adm-btn adm-btn--sm">Ver board</Link>}>
          {data.recent_orders.length === 0 ? <p className="adm-note">Nenhum pedido ainda.</p> : (
            <div className="adm-list">
              {data.recent_orders.map((o) => (
                <div key={o.id} className="adm-list__item">
                  <div><div className="adm-cell-title">{o.number} · {o.customer}</div>
                    <div className="adm-cell-sub">{fmt.date(o.created_at)}{o.coupon_code ? ` · cupom ${o.coupon_code}` : ''}</div></div>
                  <div style={{ textAlign: 'right' }}><div className="adm-num">{fmt.money(o.total_cents)}</div>
                    <Badge tone={statusTone(o.status)}>{o.status_label}</Badge></div>
                </div>
              ))}
            </div>
          )}
        </Card>
        <Card title="Mais vendidos (30 dias)">
          {data.top_products.length === 0 ? <p className="adm-note">Sem vendas no período.</p> : (
            <div className="adm-list">
              {data.top_products.map((p) => (
                <div key={p.sku_id} className="adm-list__item">
                  <div><div className="adm-cell-title">{p.name}</div><div className="adm-cell-sub">{p.sku_code}</div></div>
                  <strong className="adm-num">{p.quantity} un.</strong>
                </div>
              ))}
            </div>
          )}
        </Card>
        <Card title="Estoque baixo" actions={<Link to="/admin/produtos" className="adm-btn adm-btn--sm">Produtos</Link>}>
          {data.low_stock.length === 0 ? <p className="adm-note">Nenhum SKU ativo abaixo do mínimo.</p> : (
            <div className="adm-list">
              {data.low_stock.map((s) => (
                <div key={s.sku_id} className="adm-list__item">
                  <div><div className="adm-cell-title">{s.name}</div><div className="adm-cell-sub">{s.sku_code}</div></div>
                  <Badge tone={s.available <= 0 ? 'danger' : 'warn'}>{s.available} disp.</Badge>
                </div>
              ))}
            </div>
          )}
        </Card>
      </div>
    </div>
  );
}
