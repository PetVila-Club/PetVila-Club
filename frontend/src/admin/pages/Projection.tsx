import { useEffect, useMemo, useState } from 'react';
import { adminApi, type ProjectionInputs, type Scenario, useAdminApi } from '../api';
import { BarChart, boxColor, LineChart } from '../charts';
import { COMMITMENTS, defaultChurnByCommitment, type SimulationResponse } from '../projection';
import { Btn, Card, ErrorBox, Field, fmt, Kpi, Loading, MoneyInput, PageHeader, PercentInput, useAction } from '../ui';

const C_LABEL: Record<number, string> = { 1: 'Mensal', 3: 'Trimestral', 6: 'Semestral', 12: 'Anual' };

export default function Projection() {
  const defaults = useAdminApi<ProjectionInputs>('/admin/projection/defaults/');
  const scenarios = useAdminApi<Scenario[]>('/admin/scenarios/');
  const [inputs, setInputs] = useState<ProjectionInputs | null>(null);
  const [scenarioId, setScenarioId] = useState<number | null>(null);
  const [showTable, setShowTable] = useState(false);
  const { busy, run } = useAction();

  useEffect(() => {
    if (defaults.data && !inputs) {
      setInputs({ ...defaults.data, churn_by_commitment: defaultChurnByCommitment(defaults.data) });
    }
  }, [defaults.data, inputs]);

  // A conta roda no servidor (simulator.py); a tela pede de novo 300 ms depois da última mudança.
  const [sim, setSim] = useState<SimulationResponse | null>(null);
  const [simError, setSimError] = useState<unknown>(null);
  const [compareIds, setCompareIds] = useState<number[]>([]);
  const compare = useMemo(() => (scenarios.data ?? []).filter((s) => compareIds.includes(s.id)).map((s) => ({ name: s.name, inputs: s.inputs })),
    [scenarios.data, compareIds]);
  useEffect(() => {
    if (!inputs) return;
    let alive = true;
    const t = setTimeout(() => {
      adminApi.post<SimulationResponse>('/projection/run/', { inputs, sensitivity: true, compare })
        .then((r) => { if (alive) { setSim(r); setSimError(null); } })
        .catch((e) => { if (alive) setSimError(e); });
    }, 300);
    return () => { alive = false; clearTimeout(t); };
  }, [inputs, compare]);
  const result = sim?.result ?? null;

  if (defaults.error) return <ErrorBox error={defaults.error} retry={defaults.reload} />;
  if (simError && !result) return <ErrorBox error={simError} retry={() => setInputs((c) => (c ? { ...c } : c))} />;
  if (!inputs || !result) return <Loading />;

  const set = (patch: Partial<ProjectionInputs>) => setInputs((cur) => (cur ? { ...cur, ...patch } : cur));
  const setPlan = (code: string, patch: Partial<ProjectionInputs['plans'][number]>) =>
    set({ plans: inputs.plans.map((p) => (p.code === code ? { ...p, ...patch } : p)) });

  const saveAs = () => {
    const name = window.prompt('Nome do cenário', scenarioId ? scenarios.data?.find((s) => s.id === scenarioId)?.name : 'Cenário base');
    if (!name) return;
    run(async () => {
      if (scenarioId && scenarios.data?.find((s) => s.id === scenarioId)?.name === name) {
        await adminApi.patch(`/scenarios/${scenarioId}/`, { name, inputs });
      } else {
        const created = await adminApi.post<Scenario>('/scenarios/', { name, inputs });
        setScenarioId(created.id);
      }
      scenarios.reload();
    }, 'Cenário salvo');
  };

  const load = (id: string) => {
    if (!id) {
      setScenarioId(null);
      if (defaults.data) setInputs({ ...defaults.data, churn_by_commitment: defaultChurnByCommitment(defaults.data) });
      return;
    }
    const sc = scenarios.data?.find((s) => s.id === Number(id));
    if (sc) { setScenarioId(sc.id); setInputs({ ...sc.inputs }); }
  };

  const labels = result.months.map((m) => `M${m.month}`);
  const be = result.breakEvenMonth;

  return (
    <div>
      <PageHeader title="Calculadora de projeção"
        subtitle="Simule crescimento, churn, preços e custos. As premissas começam com os números reais de hoje; tudo é editável e a conta é refeita no servidor a cada mudança. Simular não muda preço, custo nem assinatura."
        actions={<>
          <select value={scenarioId ?? ''} onChange={(e) => load(e.target.value)} aria-label="Cenário">
            <option value="">Dados atuais (sem salvar)</option>
            {scenarios.data?.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
          </select>
          <Btn onClick={saveAs} busy={busy}>Salvar cenário</Btn>
          <select value={inputs.horizon_months} onChange={(e) => set({ horizon_months: Number(e.target.value) })} aria-label="Horizonte">
            {[6, 12, 18, 24, 36].map((h) => <option key={h} value={h}>{h} meses</option>)}
          </select>
        </>} />

      <div className="adm-grid adm-grid--kpi">
        <Kpi label={`Assinantes no mês ${inputs.horizon_months}`} value={fmt.num(Math.round(result.endSubscribers))} />
        <Kpi label="MRR final (boxes)" value={fmt.money(result.endMrr)} />
        <Kpi label="Ponto de equilíbrio" value={be ? `Mês ${be}` : 'Não atinge'} tone={be ? 'ok' : 'danger'}
          hint={be ? 'a partir dele o resultado fica positivo' : 'no horizonte simulado'} />
        <Kpi label="Necessidade de caixa" value={fmt.money(result.cashNeed)} tone={result.cashNeed < 0 ? 'warn' : undefined}
          hint="pior saldo acumulado" />
        <Kpi label="Contribuição por box" value={fmt.money(result.contributionPerBox)} hint={`ticket médio ${fmt.money(result.avgTicket)}`} />
        <Kpi label="LTV / CAC" value={result.ltvCac !== null ? `${result.ltvCac.toFixed(1).replace('.', ',')}×` : '—'}
          hint={`LTV ${fmt.money(result.ltv)} · churn médio ${fmt.pct(result.blendedChurn)}`}
          tone={result.ltvCac !== null ? (result.ltvCac >= 3 ? 'ok' : result.ltvCac < 1 ? 'danger' : 'warn') : undefined} />
        <Kpi label={`Faturamento em ${inputs.horizon_months} meses`} value={fmt.moneyShort(result.totalRevenue)} />
        <Kpi label={`Resultado acumulado`} value={fmt.moneyShort(result.totalResult)} tone={result.totalResult < 0 ? 'danger' : 'ok'} />
      </div>

      <div className="adm-grid adm-grid--2 adm-section">
        <Card title="Assinantes por box">
          <LineChart labels={labels} format={(v) => fmt.num(Math.round(v))} totalLabel="Total"
            series={inputs.plans.map((p, i) => ({ key: p.code, name: p.name, color: boxColor(p.code, i),
              values: result.months.map((m) => m.subscribers[p.code]) }))} />
        </Card>
        <Card title="Receita x custos totais">
          <LineChart labels={labels} format={fmt.moneyAxis}
            series={[
              { key: 'rev', name: 'Receita', color: 'var(--s1)', values: result.months.map((m) => m.revenue) },
              { key: 'cost', name: 'Custos totais', color: 'var(--s2)', values: result.months.map((m) => m.revenue - m.result) },
            ]} />
        </Card>
        <Card title="Resultado do mês">
          <BarChart labels={labels} format={fmt.moneyAxis} highlightNegative
            series={[{ key: 'r', name: 'Resultado', color: 'var(--s3)', values: result.months.map((m) => m.result) }]} />
        </Card>
        <Card title="Caixa acumulado" subtitle={inputs.initial_cash_cents ? `Começando com ${fmt.money(inputs.initial_cash_cents)}` : undefined}>
          <LineChart labels={labels} format={fmt.moneyAxis} area
            series={[{ key: 'c', name: 'Caixa acumulado', color: 'var(--s1)', values: result.months.map((m) => m.cumulative) }]} />
        </Card>
      </div>

      {simError ? <div className="adm-callout adm-callout--danger adm-section">Não foi possível recalcular: confira as premissas. Os números abaixo são do último cálculo válido.</div> : null}

      <div className="adm-grid adm-grid--2 adm-section">
        <Card title="O que mais mexe no resultado" subtitle={`Resultado acumulado em ${inputs.horizon_months} meses se cada premissa variar 10%, uma de cada vez.`} flush>
          <table className="adm-table">
            <thead><tr><th>Premissa</th><th className="r">−10%</th><th className="r">+10%</th></tr></thead>
            <tbody>
              {(sim?.sensitivity ?? []).map((r) => (
                <tr key={r.key}>
                  <td>{r.label}</td>
                  <td className={`r ${r.down_cents < 0 ? 'adm-neg' : ''}`}>{r.down_cents > 0 ? '+' : ''}{fmt.moneyShort(r.down_cents)}</td>
                  <td className={`r ${r.up_cents < 0 ? 'adm-neg' : ''}`}>{r.up_cents > 0 ? '+' : ''}{fmt.moneyShort(r.up_cents)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
        <Card title="Comparar cenários" subtitle="Marque cenários salvos para ver lado a lado com as premissas atuais." flush>
          <div className="adm-row" style={{ padding: '0.6rem 1rem', gap: '0.8rem', flexWrap: 'wrap' }}>
            {!scenarios.data?.length && <span className="adm-cell-sub">Nenhum cenário salvo ainda.</span>}
            {scenarios.data?.map((s) => (
              <label key={s.id}><input type="checkbox" checked={compareIds.includes(s.id)} disabled={!compareIds.includes(s.id) && compareIds.length >= 3}
                onChange={(e) => setCompareIds((ids) => (e.target.checked ? [...ids, s.id] : ids.filter((x) => x !== s.id)))} /> {s.name}</label>
            ))}
          </div>
          <div className="adm-table-wrap">
            <table className="adm-table">
              <thead><tr><th>Indicador</th><th className="r">Atual</th>{sim?.compare?.map((c) => <th key={c.name} className="r">{c.name}</th>)}</tr></thead>
              <tbody>
                {([
                  ['Assinantes no fim', (x: SimulationResponse['result']) => fmt.num(Math.round(x.endSubscribers))],
                  ['MRR final', (x: SimulationResponse['result']) => fmt.money(x.endMrr)],
                  ['Faturamento', (x: SimulationResponse['result']) => fmt.moneyShort(x.totalRevenue)],
                  ['Resultado acumulado', (x: SimulationResponse['result']) => fmt.moneyShort(x.totalResult)],
                  ['Ponto de equilíbrio', (x: SimulationResponse['result']) => (x.breakEvenMonth ? `Mês ${x.breakEvenMonth}` : 'Não atinge')],
                  ['Necessidade de caixa', (x: SimulationResponse['result']) => fmt.money(x.cashNeed)],
                ] as [string, (x: SimulationResponse['result']) => string][]).map(([label, f]) => (
                  <tr key={label}><td>{label}</td><td className="r">{f(result)}</td>
                    {sim?.compare?.map((c) => <td key={c.name} className="r">{f(c.summary as SimulationResponse['result'])}</td>)}</tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
      </div>

      <h2 className="adm-section-title">Premissas por box</h2>
      <div className="adm-grid adm-grid--3">
        {inputs.plans.map((p, i) => (
          <Card key={p.code} title={<><span className="adm-box-dot" style={{ background: boxColor(p.code, i) }} />{p.name}</>}>
            <div className="adm-form">
              <Field label="Assinantes hoje"><input type="number" min={0} value={p.current_subscribers}
                onChange={(e) => setPlan(p.code, { current_subscribers: Number(e.target.value) || 0 })} /></Field>
              <Field label="Novos por mês"><input type="number" min={0} value={p.new_per_month}
                onChange={(e) => setPlan(p.code, { new_per_month: Number(e.target.value) || 0 })} /></Field>
              <Field label="Custo dos produtos por box" hint={p.max_cost_cents ? `teto ${fmt.money(p.max_cost_cents)}` : undefined} wide>
                <MoneyInput value={p.product_cost_cents} onChange={(v) => setPlan(p.code, { product_cost_cents: v ?? 0 })} />
              </Field>
              {COMMITMENTS.map((c) => (
                <Field key={c} label={`Preço ${C_LABEL[c]}`}>
                  <MoneyInput value={p.prices[String(c)] ?? null} onChange={(v) => setPlan(p.code, { prices: { ...p.prices, [String(c)]: v } })} />
                </Field>
              ))}
            </div>
          </Card>
        ))}
      </div>

      <h2 className="adm-section-title">Premissas gerais</h2>
      <div className="adm-grid adm-grid--3">
        <Card title="Crescimento e churn">
          <div className="adm-form">
            <Field label="Crescimento dos novos ao mês" wide hint="Aumento mensal de novos assinantes e da loja."><PercentInput value={inputs.growth_rate} onChange={(v) => set({ growth_rate: v })} /></Field>
            {COMMITMENTS.map((c) => (
              <Field key={c} label={`Churn mensal · ${C_LABEL[c]}`}>
                <PercentInput value={inputs.churn_by_commitment?.[String(c)] ?? 0}
                  onChange={(v) => set({ churn_by_commitment: { ...(inputs.churn_by_commitment || {}), [String(c)]: v } })} />
              </Field>
            ))}
            <p className="adm-note" style={{ gridColumn: '1 / -1' }}>Churn real dos últimos 3 meses: {fmt.pct(defaults.data?.monthly_churn)}. Quem tem fidelidade só sai na renovação, por isso o churn efetivo é menor.</p>
          </div>
        </Card>
        <Card title="Mix de modalidades" subtitle="Como os novos assinantes escolhem a modalidade">
          <div className="adm-form">
            {COMMITMENTS.map((c) => (
              <Field key={c} label={C_LABEL[c]}>
                <PercentInput value={inputs.commitment_mix[String(c)] || 0} step={1}
                  onChange={(v) => set({ commitment_mix: { ...inputs.commitment_mix, [String(c)]: v } })} />
              </Field>
            ))}
            <p className="adm-note" style={{ gridColumn: '1 / -1' }}>
              Soma: {fmt.pct(COMMITMENTS.reduce((a, c) => a + (inputs.commitment_mix[String(c)] || 0), 0), 0)} (é normalizada para 100%).
            </p>
          </div>
        </Card>
        <Card title="Custos e taxas">
          <div className="adm-form">
            <Field label="Taxa de pagamento"><PercentInput value={inputs.fee_rate} onChange={(v) => set({ fee_rate: v })} /></Field>
            <Field label="Impostos sobre a receita"><PercentInput value={inputs.tax_rate} onChange={(v) => set({ tax_rate: v })} /></Field>
            <Field label="Custo extra por box" hint="Embalagem, brinde, frete médio"><MoneyInput value={inputs.per_box_cost_cents} onChange={(v) => set({ per_box_cost_cents: v ?? 0 })} /></Field>
            <Field label="Custos fixos por mês"><MoneyInput value={inputs.fixed_costs_cents} onChange={(v) => set({ fixed_costs_cents: v ?? 0 })} /></Field>
            <Field label="Marketing por mês"><MoneyInput value={inputs.marketing_cents} onChange={(v) => set({ marketing_cents: v ?? 0 })} /></Field>
            <Field label="CAC por novo assinante" hint="Custo de aquisição além do marketing fixo"><MoneyInput value={inputs.cac_cents} onChange={(v) => set({ cac_cents: v ?? 0 })} /></Field>
          </div>
        </Card>
        <Card title="Loja e caixa">
          <div className="adm-form">
            <Field label="Venda da loja por mês"><MoneyInput value={inputs.store_revenue_cents} onChange={(v) => set({ store_revenue_cents: v ?? 0 })} /></Field>
            <Field label="Margem bruta da loja"><PercentInput value={inputs.store_margin} onChange={(v) => set({ store_margin: v })} /></Field>
            <Field label="Caixa inicial" wide><MoneyInput value={inputs.initial_cash_cents} onChange={(v) => set({ initial_cash_cents: v ?? 0 })} /></Field>
          </div>
        </Card>
      </div>

      <Card title="Mês a mês" className="adm-section" flush
        actions={<Btn size="sm" onClick={() => setShowTable((v) => !v)}>{showTable ? 'Esconder tabela' : 'Mostrar tabela'}</Btn>}>
        {showTable && (
          <div className="adm-table-wrap">
            <table className="adm-table">
              <thead><tr><th>Mês</th><th className="r">Assinantes</th><th className="r">Novos</th><th className="r">Saídas</th>
                <th className="r">Receita</th><th className="r">Produtos</th><th className="r">Taxas + impostos</th>
                <th className="r">Contribuição</th><th className="r">Fixos + marketing</th><th className="r">Resultado</th><th className="r">Caixa</th></tr></thead>
              <tbody>
                {result.months.map((m) => (
                  <tr key={m.month}>
                    <td>M{m.month}</td><td className="r">{fmt.num(Math.round(m.totalSubscribers))}</td>
                    <td className="r">{fmt.num(Math.round(m.newSubscribers))}</td><td className="r">{fmt.num(Math.round(m.churned))}</td>
                    <td className="r">{fmt.moneyShort(m.revenue)}</td><td className="r">{fmt.moneyShort(m.productCost + m.perBoxCost + m.storeCost)}</td>
                    <td className="r">{fmt.moneyShort(m.fees + m.taxes)}</td><td className="r">{fmt.moneyShort(m.contribution)}</td>
                    <td className="r">{fmt.moneyShort(m.fixed + m.marketing + m.acquisition)}</td>
                    <td className={`r ${m.result < 0 ? 'adm-neg' : ''}`}>{fmt.moneyShort(m.result)}</td>
                    <td className={`r ${m.cumulative < 0 ? 'adm-neg' : ''}`}>{fmt.moneyShort(m.cumulative)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </div>
  );
}
