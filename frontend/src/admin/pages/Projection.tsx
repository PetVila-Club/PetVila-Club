import { useEffect, useMemo, useState } from 'react';
import { adminApi, type ProjectionInputs, type ProjectionStoreInputs, type Scenario, useAdminApi } from '../api';
import { BarChart, boxColor, LineChart } from '../charts';
import { COMMITMENTS, defaultChurnByCommitment, legacyStore, type SimulationResponse, withStore } from '../projection';
import { Btn, Card, ErrorBox, Field, fmt, Kpi, Loading, MoneyInput, PageHeader, PercentInput, useAction } from '../ui';

const C_LABEL: Record<number, string> = { 1: 'Mensal', 3: 'Trimestral', 6: 'Semestral', 12: 'Anual' };
const SOURCE_LABEL: Record<string, string> = {
  real: 'real, últimos 90 dias', catalog: 'do catálogo à venda', costs: 'dos custos cadastrados',
  reference: 'referência (ainda sem histórico)',
};
const STORE_COLORS = { member: 'var(--s1)', food: 'var(--s3)', guest: 'var(--s2)' };

export default function Projection() {
  const defaults = useAdminApi<ProjectionInputs>('/admin/projection/defaults/');
  const scenarios = useAdminApi<Scenario[]>('/admin/scenarios/');
  const [inputs, setInputs] = useState<ProjectionInputs | null>(null);
  const [scenarioId, setScenarioId] = useState<number | null>(null);
  const [showTable, setShowTable] = useState(false);
  const { busy, run } = useAction();

  useEffect(() => {
    if (defaults.data && !inputs) {
      setInputs(withStore({ ...defaults.data, churn_by_commitment: defaultChurnByCommitment(defaults.data) }));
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

  const current = scenarioId ? scenarios.data?.find((s) => s.id === scenarioId) : undefined;
  const toggleOverview = () => {
    if (!current) return;
    run(async () => {
      await adminApi.patch(`/scenarios/${current.id}/`, { use_in_overview: !current.use_in_overview });
      scenarios.reload();
    }, current.use_in_overview ? 'A Visão geral voltou para a base padrão' : 'A Visão geral passa a usar este cenário');
  };

  const load = (id: string) => {
    if (!id) {
      setScenarioId(null);
      if (defaults.data) setInputs(withStore({ ...defaults.data, churn_by_commitment: defaultChurnByCommitment(defaults.data) }));
      return;
    }
    const sc = scenarios.data?.find((s) => s.id === Number(id));
    if (sc) { setScenarioId(sc.id); setInputs(withStore({ ...sc.inputs })); }
  };

  const store: ProjectionStoreInputs = inputs.store ?? legacyStore(inputs);
  const setStore = (patch: Partial<ProjectionStoreInputs>) => set({ store: { ...store, ...patch } });
  const sourceOf = (key: keyof ProjectionStoreInputs) => {
    const src = scenarioId ? undefined : defaults.data?.store?.source?.[key];
    const real = defaults.data?.store?.[key];
    if (!src || real === undefined || real !== store[key]) return undefined;
    return SOURCE_LABEL[src];
  };
  const first = result.months[0];
  const lastM = result.months[result.months.length - 1];
  const memberMarginLow = result.memberStoreMargin < 0.1;

  const labels = result.months.map((m) => `M${m.month}`);
  const be = result.breakEvenMonth;

  return (
    <div>
      <PageHeader title="Calculadora de projeção"
        subtitle="Simule crescimento, churn, preços e custos. As premissas começam com os números reais de hoje; tudo é editável e a conta é refeita no servidor a cada mudança. Simular não muda preço, custo nem assinatura."
        actions={<>
          <select value={scenarioId ?? ''} onChange={(e) => load(e.target.value)} aria-label="Cenário">
            <option value="">Dados atuais (sem salvar)</option>
            {scenarios.data?.map((s) => <option key={s.id} value={s.id}>{s.name}{s.use_in_overview ? ' (na Visão geral)' : ''}</option>)}
          </select>
          <Btn onClick={saveAs} busy={busy}>Salvar cenário</Btn>
          {current && (
            <Btn onClick={toggleOverview} busy={busy}>{current.use_in_overview ? 'Tirar da Visão geral' : 'Usar na Visão geral'}</Btn>
          )}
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
        <Kpi label={`Loja no mês ${inputs.horizon_months}`} value={fmt.money(result.endStoreRevenue)}
          hint={`${fmt.pct(result.storeShare)} do faturamento em ${inputs.horizon_months} meses`} />
        <Kpi label="Loja por assinante" value={`${fmt.money(result.storeRevenuePerSubscriber)}/mês`}
          hint={`deixa ${fmt.money(result.storeContributionPerSubscriber)} de contribuição`}
          tone={result.storeContributionPerSubscriber < 0 ? 'danger' : undefined} />
        <Kpi label="Contribuição por assinante" value={fmt.money(result.contributionPerSubscriber)}
          hint={`box ${fmt.money(result.contributionPerBox)} + loja ${fmt.money(result.storeContributionPerSubscriber)}`} />
        <Kpi label="LTV com a loja" value={fmt.money(result.ltvWithStore)}
          hint={result.ltvCacWithStore !== null ? `LTV / CAC ${result.ltvCacWithStore.toFixed(1).replace('.', ',')}× (só box: ${result.ltvCac !== null ? result.ltvCac.toFixed(1).replace('.', ',') : '—'}×)` : `só box: ${fmt.money(result.ltv)}`}
          tone={result.ltvCacWithStore !== null ? (result.ltvCacWithStore >= 3 ? 'ok' : result.ltvCacWithStore < 1 ? 'danger' : 'warn') : undefined} />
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
                  ['Receita da loja', (x: SimulationResponse['result']) => (x.totalStoreRevenue !== undefined ? fmt.moneyShort(x.totalStoreRevenue) : '—')],
                  ['Loja por assinante', (x: SimulationResponse['result']) => (x.storeRevenuePerSubscriber !== undefined ? fmt.money(x.storeRevenuePerSubscriber) : '—')],
                  ['LTV com a loja', (x: SimulationResponse['result']) => fmt.money(x.ltvWithStore)],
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
            <Field label="Caixa inicial"><MoneyInput value={inputs.initial_cash_cents} onChange={(v) => set({ initial_cash_cents: v ?? 0 })} /></Field>
          </div>
        </Card>
      </div>

      <h2 className="adm-section-title">Loja avulsa</h2>
      <p className="adm-note">
        Compras na loja além do box. A parte dos assinantes acompanha a base simulada acima (se a base cresce ou cai, a loja vai junto);
        quem não é assinante cresce com o crescimento dos novos ao mês. Taxas e impostos das premissas gerais também valem para a loja.
      </p>
      <div className="adm-grid adm-grid--3">
        <Card title={<><span className="adm-box-dot" style={{ background: STORE_COLORS.member }} />Assinantes que compram além do box</>}>
          <div className="adm-form">
            <Field label="% da base que compra no mês" hint={sourceOf('member_buyer_rate')}>
              <PercentInput value={store.member_buyer_rate} step={1} onChange={(v) => setStore({ member_buyer_rate: v })} />
            </Field>
            <Field label="Pedidos por mês de quem compra" hint={sourceOf('member_orders_per_buyer')}>
              <input type="number" min={0} step={0.1} value={store.member_orders_per_buyer}
                onChange={(e) => setStore({ member_orders_per_buyer: Number(e.target.value) || 0 })} />
            </Field>
            <Field label="Ticket médio na loja (preço de membro)" hint={sourceOf('member_ticket_cents') ?? 'Produtos, sem frete'} wide>
              <MoneyInput value={store.member_ticket_cents} onChange={(v) => setStore({ member_ticket_cents: v ?? 0 })} />
            </Field>
            <p className="adm-note" style={{ gridColumn: '1 / -1' }}>
              No mês 1: {fmt.num(Math.round(first.totalSubscribers * store.member_buyer_rate))} assinantes comprando, {fmt.money(first.storeMemberRevenue)}.
              No mês {inputs.horizon_months}: {fmt.money(lastM.storeMemberRevenue)}.
            </p>
          </div>
        </Card>
        <Card title={<><span className="adm-box-dot" style={{ background: STORE_COLORS.food }} />Ração todo mês</>}>
          <div className="adm-form">
            <Field label="% da base com ração recorrente" hint={sourceOf('food_rate')}>
              <PercentInput value={store.food_rate} step={1} onChange={(v) => setStore({ food_rate: v })} />
            </Field>
            <Field label="Margem bruta da ração" hint={sourceOf('food_margin')}>
              <PercentInput value={store.food_margin} step={1} onChange={(v) => setStore({ food_margin: v })} />
            </Field>
            <Field label="Valor por mês da ração" hint={sourceOf('food_ticket_cents')} wide>
              <MoneyInput value={store.food_ticket_cents} onChange={(v) => setStore({ food_ticket_cents: v ?? 0 })} />
            </Field>
            <p className="adm-note" style={{ gridColumn: '1 / -1' }}>
              No mês {inputs.horizon_months}: {fmt.num(Math.round(lastM.totalSubscribers * store.food_rate))} assinaturas de ração, {fmt.money(lastM.storeFoodRevenue)}.
            </p>
          </div>
        </Card>
        <Card title={<><span className="adm-box-dot" style={{ background: STORE_COLORS.guest }} />Clientes sem assinatura</>}>
          <div className="adm-form">
            <Field label="Pedidos por mês hoje" hint={sourceOf('guest_orders') ?? `crescem ${fmt.pct(inputs.growth_rate)} ao mês`}>
              <input type="number" min={0} step={1} value={store.guest_orders}
                onChange={(e) => setStore({ guest_orders: Number(e.target.value) || 0 })} />
            </Field>
            <Field label="Ticket médio (preço cheio)" hint={sourceOf('guest_ticket_cents') ?? 'Produtos, sem frete'}>
              <MoneyInput value={store.guest_ticket_cents} onChange={(v) => setStore({ guest_ticket_cents: v ?? 0 })} />
            </Field>
            <p className="adm-note" style={{ gridColumn: '1 / -1' }}>
              No mês {inputs.horizon_months}: {fmt.num(Math.round(store.guest_orders * (1 + inputs.growth_rate) ** (inputs.horizon_months - 1)))} pedidos, {fmt.money(lastM.storeGuestRevenue)}.
            </p>
          </div>
        </Card>
      </div>
      <div className="adm-grid adm-grid--2 adm-section">
        <Card title="Margens e custos da loja">
          <div className="adm-form">
            <Field label="Margem bruta a preço cheio" hint={sourceOf('margin') ?? 'Preço da loja x custo do produto'}>
              <PercentInput value={store.margin} step={1} onChange={(v) => setStore({ margin: v })} />
            </Field>
            <Field label="Desconto médio do preço de membro" hint={sourceOf('member_discount')}>
              <PercentInput value={store.member_discount} step={1} onChange={(v) => setStore({ member_discount: v })} />
            </Field>
            <Field label="Custo por pedido" hint={sourceOf('cost_per_order_cents') ?? 'Frete que a loja paga (frete grátis) + embalagem'} wide>
              <MoneyInput value={store.cost_per_order_cents} onChange={(v) => setStore({ cost_per_order_cents: v ?? 0 })} />
            </Field>
            <p className={`adm-note ${memberMarginLow ? 'adm-neg' : ''}`} style={{ gridColumn: '1 / -1' }}>
              Margem bruta na venda a preço de membro: {fmt.pct(result.memberStoreMargin)}
              {memberMarginLow ? '. O desconto de membro está comendo quase toda a margem.' : '.'}
              {' '}Contribuição da loja em {inputs.horizon_months} meses: {fmt.moneyShort(result.totalStoreContribution)}.
            </p>
          </div>
        </Card>
        <Card title="Receita da loja por origem">
          <BarChart labels={labels} format={fmt.moneyAxis} totalLabel="Loja"
            series={[
              { key: 'member', name: 'Assinantes', color: STORE_COLORS.member, values: result.months.map((m) => m.storeMemberRevenue) },
              { key: 'food', name: 'Ração todo mês', color: STORE_COLORS.food, values: result.months.map((m) => m.storeFoodRevenue) },
              { key: 'guest', name: 'Sem assinatura', color: STORE_COLORS.guest, values: result.months.map((m) => m.storeGuestRevenue) },
            ]} />
        </Card>
      </div>

      <Card title="Mês a mês" className="adm-section" flush
        actions={<Btn size="sm" onClick={() => setShowTable((v) => !v)}>{showTable ? 'Esconder tabela' : 'Mostrar tabela'}</Btn>}>
        {showTable && (
          <div className="adm-table-wrap">
            <table className="adm-table">
              <thead><tr><th>Mês</th><th className="r">Assinantes</th><th className="r">Novos</th><th className="r">Saídas</th>
                <th className="r">Receita</th><th className="r">Loja</th><th className="r">Produtos</th><th className="r">Taxas + impostos</th>
                <th className="r">Contribuição</th><th className="r">Fixos + marketing</th><th className="r">Resultado</th><th className="r">Caixa</th></tr></thead>
              <tbody>
                {result.months.map((m) => (
                  <tr key={m.month}>
                    <td>M{m.month}</td><td className="r">{fmt.num(Math.round(m.totalSubscribers))}</td>
                    <td className="r">{fmt.num(Math.round(m.newSubscribers))}</td><td className="r">{fmt.num(Math.round(m.churned))}</td>
                    <td className="r">{fmt.moneyShort(m.revenue)}</td><td className="r">{fmt.moneyShort(m.storeRevenue)}</td>
                    <td className="r">{fmt.moneyShort(m.productCost + m.perBoxCost + m.storeCost + m.storeOrderCost)}</td>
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
