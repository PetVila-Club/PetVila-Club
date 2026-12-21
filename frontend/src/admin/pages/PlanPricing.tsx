import { useEffect, useMemo, useState } from 'react';
import {
  adminApi, type AdvantageBands, type BoxAdvantage, type PlanMonth, type PlanPricingDetail, type PlanPricingOverview,
  type PlanPricingRow, type PlanPriceRule, type PriceRule, useAdminApi,
} from '../api';
import { Badge, Btn, Card, Drawer, ErrorBox, Field, fmt, Kpi, Loading, MoneyInput, PageHeader, useAction, useAdmin } from '../ui';

// Precificação de assinaturas (PDR Financeiro, etapa 3). Só simula: nunca muda preço publicado.
// "Usar este preço" cria uma oferta em rascunho, que segue o fluxo normal (revisão, aprovação e publicação pelo gestor).

const BASIS_LABEL: Record<string, string> = {
  real: 'média dos kits já montados', composition: 'produtos do box em estoque (custo médio)', min: 'produtos do box em estoque (mais barato)',
  max: 'produtos do box em estoque (mais caro)', simulated: 'composição simulada', budget: 'teto de custo do box',
};
const PAYMENT: { value: string; label: string }[] = [
  { value: 'CREDIT_CARD', label: 'Cartão de crédito' }, { value: 'PIX', label: 'Pix' }, { value: 'BOLETO', label: 'Boleto' },
];

type Params = {
  commitment_months: number; price_cents: number | null; cost_basis: string; payment_method: string; anticipation: boolean;
  include_allocation: boolean; boxes_per_month: number | null; target_level: string;
  simulated_items: { sku_id: number; quantity: number }[] | null;
};

const initial: Params = {
  commitment_months: 1, price_cents: null, cost_basis: '', payment_method: 'CREDIT_CARD', anticipation: false,
  include_allocation: true, boxes_per_month: null, target_level: 'contribution', simulated_items: null,
};

export default function PlanPricing() {
  const { data, error, reload } = useAdminApi<PlanPricingOverview>('/admin/pricing/plans/');
  const [planId, setPlanId] = useState<number | null>(null);
  const [targetOpen, setTargetOpen] = useState(false);
  const [bandsOpen, setBandsOpen] = useState(false);
  const [ruleOpen, setRuleOpen] = useState(false);
  const selected = planId ?? data?.plans[0]?.id ?? null;

  return (
    <div>
      <PageHeader title="Precificação de assinaturas"
        subtitle="Quanto cada box custa, quanto sobra em cada modalidade e qual preço entrega a meta. Nada aqui muda o preço publicado: para usar um preço, crie uma oferta em rascunho, que o gestor aprova e publica."
        actions={data && <span className="adm-row" style={{ gap: '0.4rem' }}>
          <Btn variant="primary" onClick={() => setRuleOpen(true)}>Regra de preço</Btn>
          <Btn onClick={() => setBandsOpen(true)}>Metas de vantagem</Btn>
          <Btn onClick={() => setTargetOpen(true)}>Meta de margem: {fmt.pct(data.target_margin_bp / 10000, 0)}</Btn></span>} />
      {error && <ErrorBox error={error} retry={reload} />}
      {!data ? <Loading /> : (
        <>
          <div className="adm-grid adm-grid--kpi">
            {data.plans.map((p) => <PlanCard key={p.id} p={p} target={data.target_margin_bp} active={p.id === selected} onClick={() => setPlanId(p.id)} />)}
          </div>
          {!data.plans.length && <p className="adm-cell-sub">Nenhum box ativo.</p>}
          {selected && <PlanDetail key={selected} planId={selected} target={data.target_margin_bp} onChanged={reload} />}
        </>
      )}
      <TargetDrawer open={targetOpen} current={data?.target_margin_bp ?? 3000} onClose={() => setTargetOpen(false)}
        onSaved={() => { setTargetOpen(false); reload(); }} />
      {data?.price_rule && <RuleDrawer open={ruleOpen} current={data.price_rule} onClose={() => setRuleOpen(false)} onSaved={() => { setRuleOpen(false); reload(); }} />}
      {data && <BandsDrawer open={bandsOpen} data={data} onClose={() => setBandsOpen(false)} onSaved={() => { setBandsOpen(false); reload(); }} />}
    </div>
  );
}

function PlanCard({ p, target, active, onClick }: { p: PlanPricingRow; target: number; active: boolean; onClick: () => void }) {
  const below = p.contribution_margin !== null && p.contribution_margin * 10000 < target;
  return (
    <button type="button" onClick={onClick} className="adm-kpi" aria-pressed={active}
      style={{ textAlign: 'left', cursor: 'pointer', outline: active ? '2px solid var(--a-accent, #2f6f4f)' : undefined }}>
      <span className="adm-kpi__label">{p.name}</span>
      <strong style={{ fontSize: '1.3rem' }}>{fmt.money(p.price_cents)}<small className="adm-cell-sub"> /mês</small></strong>
      <span className="adm-cell-sub">Produtos {fmt.money(p.product_cost_cents)} · {BASIS_LABEL[p.cost_basis] ?? p.cost_basis}</span>
      <span>
        <Badge tone={p.contribution_margin === null ? '' : p.contribution_margin < 0 ? 'danger' : below ? 'warn' : 'ok'}>
          margem {fmt.pct(p.contribution_margin)}
        </Badge>{' '}
        {p.alerts > 0 && <Badge tone="warn">{p.alerts} alerta{p.alerts > 1 ? 's' : ''}</Badge>}
      </span>
      {p.advantage && (
        <span><Badge tone={p.advantage.level.tone}>{p.advantage.level.label}</Badge>{' '}
          <span className="adm-cell-sub">economia {fmt.pct(p.advantage.pct)} no {p.advantage.label}{p.advantage.partial ? ' (parcial)' : ''}</span></span>
      )}
    </button>
  );
}

function PlanDetail({ planId, target, onChanged }: { planId: number; target: number; onChanged: () => void }) {
  const [params, setParams] = useState<Params>(initial);
  const [data, setData] = useState<PlanPricingDetail | null>(null);
  const [err, setErr] = useState<unknown>(null);
  const [loading, setLoading] = useState(false);
  const [mode, setMode] = useState<'price' | 'margin'>('price');
  const [wantedMargin, setWantedMargin] = useState<number>(target / 100);
  // Meta nova salva: o campo "margem desejada" acompanha (antes ficava com a meta antiga até recarregar a página).
  useEffect(() => { setWantedMargin(target / 100); }, [target]);
  const [simOpen, setSimOpen] = useState(false);
  const [offerOpen, setOfferOpen] = useState(false);
  const [offerPreset, setOfferPreset] = useState<Record<number, number> | null>(null);

  const body = useMemo(() => ({
    ...params, target_margin_bp: mode === 'margin' ? Math.round(wantedMargin * 100) : target,
    cost_basis: params.cost_basis || undefined, price_cents: params.price_cents || undefined,
    simulated_items: params.simulated_items || undefined,
  }), [params, mode, wantedMargin, target]);

  useEffect(() => {
    let alive = true;
    setLoading(true);
    const t = setTimeout(() => {
      adminApi.post<PlanPricingDetail>(`/pricing/plans/${planId}/`, body)
        .then((d) => { if (alive) { setData(d); setErr(null); } })
        .catch((e) => { if (alive) setErr(e); })
        .finally(() => { if (alive) setLoading(false); });
    }, 250);
    return () => { alive = false; clearTimeout(t); };
  }, [planId, body]);

  const set = <K extends keyof Params>(k: K, v: Params[K]) => setParams((p) => ({ ...p, [k]: v }));
  if (err && !data) return <ErrorBox error={err} retry={() => setParams({ ...params })} />;
  if (!data) return <Loading />;
  const b = data.breakdown;
  const suggestion = data.suggested_price_cents;
  const modalityPrices = data.offer?.prices ?? {};

  return (
    <div style={{ opacity: loading ? 0.6 : 1 }}>
      <Card className="adm-section" title={`${data.plan.name} · simulação`}
        subtitle={data.offer ? `Oferta publicada v${data.offer.version}. Preço atual desta modalidade: ${fmt.money(data.params.current_price_cents)}.` : 'Box sem oferta publicada.'}>
        <div className="adm-form">
          <Field label="Modalidade">
            <select value={params.commitment_months} onChange={(e) => setParams((p) => ({ ...p, commitment_months: Number(e.target.value), price_cents: null }))}>
              {[1, 3, 6, 12].filter((m) => !data.offer || modalityPrices[String(m)]).map((m) => (
                <option key={m} value={m}>{m === 1 ? 'Mensal' : m === 3 ? 'Trimestral' : m === 6 ? 'Semestral' : 'Anual'}</option>
              ))}
            </select>
          </Field>
          <Field label="Meio de pagamento" hint="Todas as modalidades cobram mês a mês no Asaas.">
            <select value={params.payment_method} onChange={(e) => set('payment_method', e.target.value)}>
              {PAYMENT.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
            </select>
          </Field>
          <Field label="Custo dos produtos">
            <select value={params.simulated_items ? 'simulated' : params.cost_basis || data.params.cost_basis}
              onChange={(e) => { if (e.target.value === 'simulated') setSimOpen(true); else setParams((p) => ({ ...p, cost_basis: e.target.value, simulated_items: null })); }}>
              {data.costs.real && <option value="real">Média dos {data.costs.real.kits} kits montados</option>}
              {data.costs.composition && <>
                <option value="composition">Produtos do box em estoque · custo médio</option>
                <option value="min">Produtos do box em estoque · mais barato</option>
                <option value="max">Produtos do box em estoque · mais caro</option>
              </>}
              {!data.costs.composition && !data.costs.real && <option value="budget">Teto de custo do box</option>}
              <option value="simulated">Simular outra composição…</option>
            </select>
          </Field>
          <Field label="Boxes por mês para o rateio" hint="Vazio usa as assinaturas ativas.">
            <input type="number" min={1} value={params.boxes_per_month ?? ''} placeholder="assinantes ativos"
              onChange={(e) => set('boxes_per_month', e.target.value ? Number(e.target.value) : null)} />
          </Field>
          <Field label="Opções">
            <span style={{ display: 'grid', gap: '0.3rem' }}>
              <label><input type="checkbox" checked={params.anticipation} onChange={(e) => set('anticipation', e.target.checked)} /> Antecipar o recebimento</label>
              <label><input type="checkbox" checked={params.include_allocation} onChange={(e) => set('include_allocation', e.target.checked)} /> Incluir rateio das despesas fixas</label>
            </span>
          </Field>
          <Field label="Calcular por">
            <select value={mode} onChange={(e) => setMode(e.target.value as 'price' | 'margin')}>
              <option value="price">Preço → margem</option>
              <option value="margin">Margem desejada → preço</option>
            </select>
          </Field>
          {mode === 'price' ? (
            <Field label="Preço mensal simulado" hint={params.price_cents ? 'Apague para voltar ao preço publicado.' : 'Hoje: preço publicado.'}>
              <MoneyInput value={params.price_cents ?? data.params.price_cents} onChange={(c) => set('price_cents', c)} />
            </Field>
          ) : (
            <>
              <Field label="Margem desejada">
                <span className="adm-input-affix adm-input-affix--end">
                  <input type="number" min={0} max={95} step="0.5" value={wantedMargin} onChange={(e) => setWantedMargin(Number(e.target.value))} /><span>%</span>
                </span>
              </Field>
              <Field label="Sobre">
                <select value={params.target_level} onChange={(e) => set('target_level', e.target.value)}>
                  <option value="contribution">Margem após custos variáveis</option>
                  <option value="after_allocation">Resultado após rateio</option>
                </select>
              </Field>
            </>
          )}
        </div>
        {mode === 'margin' && (
          <p style={{ marginTop: '0.8rem' }}>
            {suggestion ? <>Preço necessário: <strong>{fmt.money(suggestion)}</strong> por mês.{' '}
              <Btn size="sm" onClick={() => { set('price_cents', suggestion); setMode('price'); }}>Simular este preço</Btn></>
              : <span className="adm-callout adm-callout--warn">Margem impossível com os custos percentuais atuais.</span>}
          </p>
        )}
      </Card>

      {data.alerts.length > 0 && (
        <div style={{ display: 'grid', gap: '0.4rem', margin: '1rem 0' }}>
          {data.alerts.map((a, i) => <div key={i} className={`adm-callout ${a.level === 'info' ? '' : `adm-callout--${a.level}`}`}>{a.text}</div>)}
        </div>
      )}

      {b && (
        <>
          <div className="adm-grid adm-grid--kpi">
            <Kpi label="Margem bruta" value={fmt.money(b.gross_margin_cents)} hint={`${fmt.pct(b.gross_margin)} · preço − produtos`} />
            <Kpi label="Margem após custos variáveis" value={fmt.money(b.contribution_cents)} hint={fmt.pct(b.contribution_margin)}
              tone={b.contribution_cents < 0 ? 'danger' : (b.contribution_margin ?? 0) * 10000 < target ? 'warn' : 'ok'} />
            <Kpi label="Resultado após rateio" value={fmt.money(b.after_allocation_cents)} hint={b.allocation_note ? `${fmt.pct(b.after_allocation_margin)} · ${b.allocation_note}` : fmt.pct(b.after_allocation_margin)}
              tone={b.after_allocation_cents < 0 ? 'danger' : undefined} />
            <Kpi label={`Preço para ${fmt.pct((mode === 'margin' ? wantedMargin * 100 : target) / 10000, 0)} de margem`} value={fmt.money(suggestion)}
              hint={params.target_level === 'after_allocation' ? 'após rateio' : 'após custos variáveis'} />
          </div>

          <div className="adm-grid" style={{ gridTemplateColumns: 'repeat(auto-fit, minmax(320px, 1fr))', gap: '1rem' }}>
            <Card className="adm-section" flush title="Composição do preço (por box, por mês)"
              actions={<Btn size="sm" variant="primary" onClick={() => setOfferOpen(true)}>Usar este preço</Btn>}>
              <table className="adm-table">
                <tbody>
                  <tr className="is-total"><td>Preço mensal</td><td className="r">{fmt.money(b.price_cents)}</td><td className="r adm-cell-sub">100%</td></tr>
                  <Line label={`Custo dos produtos (${BASIS_LABEL[data.params.cost_basis] ?? data.params.cost_basis})`} v={b.product_cost_cents} p={b.price_cents} />
                  <tr className="is-total"><td>Margem bruta</td><td className="r">{fmt.money(b.gross_margin_cents)}</td><td className="r adm-cell-sub">{fmt.pct(b.gross_margin)}</td></tr>
                  {Object.entries(b.variable_costs).map(([k, v]) => (
                    <Line key={k} label={k} v={v} p={b.price_cents} estimated={b.estimated.includes(k)} />
                  ))}
                  <tr className="is-total"><td>Margem após custos variáveis</td><td className="r">{fmt.money(b.contribution_cents)}</td><td className="r adm-cell-sub">{fmt.pct(b.contribution_margin)}</td></tr>
                  <Line label="Rateio das despesas fixas" v={b.allocated_fixed_cents} p={b.price_cents} />
                  <tr className="is-total"><td>Resultado após rateio</td><td className="r">{fmt.money(b.after_allocation_cents)}</td><td className="r adm-cell-sub">{fmt.pct(b.after_allocation_margin)}</td></tr>
                </tbody>
              </table>
            </Card>
            <CompositionCard data={data} onSimulate={() => setSimOpen(true)} />
          </div>
        </>
      )}

      {data.price_rule && <RuleCard r={data.price_rule} onOffer={(prices) => { setOfferPreset(prices); setOfferOpen(true); }} />}

      {data.advantage && <AdvantageCard a={data.advantage} selected={params.commitment_months} />}

      <MonthCard planId={planId} />

      <Card className="adm-section" flush title="Modalidades"
        subtitle="Cada modalidade é cobrada mês a mês (fidelidade de 1, 3, 6 ou 12 meses): uma cobrança, uma nota, uma notificação e um envio por mês. Antecipação e parcelamento só entram se marcados acima.">
        {!data.modalities.length ? <p className="adm-cell-sub" style={{ padding: '1rem' }}>Sem oferta publicada.</p> : (
          <div className="adm-table-wrap">
            <table className="adm-table">
              <thead><tr>
                <th>Modalidade</th><th className="r">Preço/mês</th><th className="r">Desconto</th><th className="r">Contrato</th>
                <th className="r">Boxes · cobranças · notas</th><th className="r">Margem após variáveis</th><th className="r">Após rateio</th><th className="r">Margem no contrato</th>
              </tr></thead>
              <tbody>
                {data.modalities.map((m) => {
                  const low = m.contribution_margin !== null && m.contribution_margin * 10000 < target;
                  return (
                    <tr key={m.commitment_months} className={m.commitment_months === params.commitment_months ? 'is-selected' : ''}>
                      <td><div className="adm-cell-title">{m.label}</div><div className="adm-cell-sub">{m.billing}</div></td>
                      <td className="r">{fmt.money(m.monthly_price_cents)}</td>
                      <td className="r">{m.discount_vs_monthly ? fmt.pct(m.discount_vs_monthly) : '—'}</td>
                      <td className="r">{fmt.money(m.contract_total_cents)}</td>
                      <td className="r">{m.boxes} · {m.charges} · {m.invoices}</td>
                      <td className="r">{fmt.money(m.contribution_cents)}<div className="adm-cell-sub">{low ? <Badge tone="warn">{fmt.pct(m.contribution_margin)}</Badge> : fmt.pct(m.contribution_margin)}</div></td>
                      <td className="r">{fmt.money(m.after_allocation_cents)}<div className="adm-cell-sub">{fmt.pct(m.after_allocation_margin)}</div></td>
                      <td className="r">{fmt.money(m.contract_contribution_cents)}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      <SimulateDrawer open={simOpen} data={data} onClose={() => setSimOpen(false)}
        onApply={(items) => { setParams((p) => ({ ...p, simulated_items: items })); setSimOpen(false); }} />
      <OfferDrawer open={offerOpen} data={data} preset={offerPreset} onClose={() => { setOfferOpen(false); setOfferPreset(null); }}
        onSaved={() => { setOfferOpen(false); setOfferPreset(null); onChanged(); }} />
    </div>
  );
}

function Line({ label, v, p, estimated }: { label: string; v: number; p: number; estimated?: boolean }) {
  return (
    <tr>
      <td style={{ paddingLeft: '1.6rem' }}>(−) {label}{estimated && <> <Badge tone="info">estimado</Badge></>}</td>
      <td className="r">{v ? fmt.money(-v) : fmt.money(0)}</td>
      <td className="r adm-cell-sub">{p ? fmt.pct(v / p) : '—'}</td>
    </tr>
  );
}

function CompositionCard({ data, onSimulate }: { data: PlanPricingDetail; onSimulate: () => void }) {
  const { real, composition, budget_cents } = data.costs;
  return (
    <Card className="adm-section" flush title="Custo dos produtos do box" subtitle={budget_cents ? `Teto de custo do box: ${fmt.money(budget_cents)}` : undefined}
      actions={composition && <Btn size="sm" onClick={onSimulate}>Simular composição</Btn>}>
      <table className="adm-table">
        <thead><tr><th>Base</th><th className="r">Mais barata</th><th className="r">Média</th><th className="r">Mais cara</th></tr></thead>
        <tbody>
          {real && <tr><td>Kits já montados ({real.kits})</td><td className="r">{fmt.money(real.min_cents)}</td><td className="r">{fmt.money(real.avg_cents)}</td><td className="r">{fmt.money(real.max_cents)}</td></tr>}
          {composition && <tr className="is-total"><td>Produtos do box em estoque (composição v{composition.version})</td><td className="r">{fmt.money(composition.min_cents)}</td><td className="r">{fmt.money(composition.avg_cents)}</td><td className="r">{fmt.money(composition.max_cents)}</td></tr>}
          {composition?.lines.map((l) => (
            <tr key={l.label}>
              <td style={{ paddingLeft: '1.6rem' }}>{l.quantity}× {l.label}<div className="adm-cell-sub">{!l.skus ? <Badge tone="warn">sem produto com custo</Badge>
                : l.cost_basis === 'chosen' ? `${l.skus} escolhido${l.skus > 1 ? 's' : ''} do estoque`
                : l.cost_basis === 'catalog' ? <Badge tone="warn">sem estoque: média do cadastro</Badge>
                : `${l.skus} produto${l.skus > 1 ? 's' : ''} em estoque`}</div></td>
              <td className="r">{fmt.money(l.min_cents)}</td><td className="r">{fmt.money(l.avg_cents)}</td><td className="r">{fmt.money(l.max_cents)}</td>
            </tr>
          ))}
          {composition?.boxes_possible !== undefined && <tr><td colSpan={4} className="adm-cell-sub">Estoque de hoje monta {fmt.num(composition.boxes_possible)} box{composition.boxes_possible === 1 ? '' : 'es'}. Escolha os produtos em Boxes e preços › Montar com o estoque.</td></tr>}
          {!real && !composition && <tr><td colSpan={4} className="adm-cell-sub">Sem composição publicada nem kits montados: usando o teto de custo do box.</td></tr>}
        </tbody>
      </table>
    </Card>
  );
}

function SimulateDrawer({ open, data, onClose, onApply }: {
  open: boolean; data: PlanPricingDetail; onClose: () => void; onApply: (items: { sku_id: number; quantity: number }[]) => void;
}) {
  const lines = data.costs.composition?.lines ?? [];
  const [pick, setPick] = useState<Record<number, number | ''>>({});
  const total = lines.reduce((acc, l, i) => {
    const sku = l.options.find((o) => o.sku_id === pick[i]);
    return acc + (sku ? sku.cost_cents * l.quantity : 0);
  }, 0);
  const items = lines.map((l, i) => ({ sku_id: pick[i], quantity: l.quantity })).filter((x): x is { sku_id: number; quantity: number } => !!x.sku_id);
  return (
    <Drawer open={open} title="Simular composição" onClose={onClose} wide
      footer={<><Btn onClick={onClose}>Cancelar</Btn><Btn variant="primary" disabled={!items.length} onClick={() => onApply(items)}>Usar na simulação</Btn></>}>
      <p className="adm-note">Escolha um produto por linha da composição. Só serve para o cálculo: a curadoria e os kits não mudam.</p>
      <div className="adm-form">
        {lines.map((l, i) => (
          <Field key={l.label} label={`${l.quantity}× ${l.label}`} wide>
            <select value={pick[i] ?? ''} onChange={(e) => setPick((p) => ({ ...p, [i]: e.target.value ? Number(e.target.value) : '' }))}>
              <option value="">(não incluir)</option>
              {l.options.map((o) => <option key={o.sku_id} value={o.sku_id}>{o.chosen ? '★ ' : ''}{o.name} · {fmt.money(o.cost_cents)}{o.available !== undefined ? ` · ${o.available} em estoque` : ''}</option>)}
            </select>
          </Field>
        ))}
      </div>
      <p style={{ marginTop: '1rem' }}>Custo da composição simulada: <strong>{fmt.money(total)}</strong>
        {data.costs.budget_cents ? <> · teto {fmt.money(data.costs.budget_cents)} {total > data.costs.budget_cents && <Badge tone="warn">acima do teto</Badge>}</> : null}</p>
    </Drawer>
  );
}

const MODS: [number, string][] = [[1, 'Mensal'], [3, 'Trimestral'], [6, 'Semestral'], [12, 'Anual']];

function OfferDrawer({ open, data, preset, onClose, onSaved }: {
  open: boolean; data: PlanPricingDetail; preset?: Record<number, number> | null; onClose: () => void; onSaved: () => void;
}) {
  const { busy, run } = useAction();
  const { me } = useAdmin();
  const [prices, setPrices] = useState<Record<number, number | null>>({});
  const [notes, setNotes] = useState('');
  const [review, setReview] = useState(true);
  const [loadedFor, setLoadedFor] = useState<string | null>(null);
  const key = open ? `${data.plan.id}-${data.params.commitment_months}-${data.params.price_cents}-${preset ? JSON.stringify(preset) : ''}` : null;
  if (open && key !== loadedFor && preset) {
    setLoadedFor(key);
    setPrices({ ...preset });
    setNotes('Preços pela regra: soma dos itens na loja − desconto do box, com a escada das modalidades.');
  } else if (open && key !== loadedFor) {
    setLoadedFor(key);
    const base: Record<number, number | null> = {};
    MODS.forEach(([m]) => { base[m] = data.offer?.prices[String(m)] ?? null; });
    base[data.params.commitment_months] = data.params.price_cents;
    setPrices(base);
    setNotes(`Proposta da Precificação de assinaturas: ${fmt.money(data.params.price_cents)} no ${MODS.find(([m]) => m === data.params.commitment_months)?.[1]}.`);
  }
  const save = () => run(async () => {
    const res = await adminApi.post<{ id: number; version: number }>(`/plans/${data.plan.id}/offers/`, {
      prices: Object.fromEntries(Object.entries(prices).filter(([, v]) => v)), internal_notes: notes,
    });
    if (review) await adminApi.post(`/offers/${res.id}/review/`, { note: notes });
    setLoadedFor(null);
    onSaved();
  }, review ? 'Oferta criada e enviada para revisão' : 'Oferta criada em rascunho');
  const isGestor = me?.roles.includes('gestor');
  return (
    <Drawer open={open} title={`Nova oferta · ${data.plan.name}`} onClose={() => { setLoadedFor(null); onClose(); }}
      footer={<><Btn onClick={onClose}>Cancelar</Btn><Btn variant="primary" busy={busy} disabled={!prices[1]} onClick={save}>Criar oferta</Btn></>}>
      <p className="adm-note">A oferta nasce em rascunho e não muda nada na loja. {isGestor ? 'Você aprova e publica em Boxes e preços.' : 'O gestor revisa, aprova e publica em Boxes e preços.'}</p>
      <div className="adm-form">
        {MODS.map(([m, label]) => (
          <Field key={m} label={label} hint={data.offer?.prices[String(m)] ? `Hoje ${fmt.money(data.offer.prices[String(m)])}` : 'Hoje não oferecida'}>
            <MoneyInput value={prices[m] ?? null} onChange={(c) => setPrices((p) => ({ ...p, [m]: c }))} />
          </Field>
        ))}
        <Field label="Justificativa" wide><input value={notes} onChange={(e) => setNotes(e.target.value)} /></Field>
        <Field label="Fluxo" wide>
          <label><input type="checkbox" checked={review} onChange={(e) => setReview(e.target.checked)} /> Enviar direto para revisão</label>
        </Field>
      </div>
    </Drawer>
  );
}

function TargetDrawer({ open, current, onClose, onSaved }: { open: boolean; current: number; onClose: () => void; onSaved: () => void }) {
  const { busy, run } = useAction();
  const [pct, setPct] = useState(current / 100);
  const [reason, setReason] = useState('');
  const [wasOpen, setWasOpen] = useState(false);
  if (open !== wasOpen) { setWasOpen(open); if (open) { setPct(current / 100); setReason(''); } }
  const save = () => run(async () => {
    await adminApi.post('/pricing/plans/', { target_margin_bp: Math.round(pct * 100), reason });
    onSaved();
  }, 'Meta de margem salva');
  return (
    <Drawer open={open} title="Meta de margem dos boxes" onClose={onClose}
      footer={<><Btn onClick={onClose}>Cancelar</Btn><Btn variant="primary" busy={busy} disabled={pct < 0 || pct >= 100} onClick={save}>Salvar</Btn></>}>
      <p className="adm-note">Margem após custos variáveis que cada box deve entregar. Serve para os alertas e para o preço sugerido. Não muda preço nenhum.</p>
      <div className="adm-form">
        <Field label="Meta">
          <span className="adm-input-affix adm-input-affix--end">
            <input type="number" min={0} max={95} step="0.5" value={pct} onChange={(e) => setPct(Number(e.target.value))} /><span>%</span>
          </span>
        </Field>
        <Field label="Justificativa" hint="Fica na auditoria." wide><input value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
      </div>
    </Drawer>
  );
}

const BASE_LABEL: Record<string, string> = {
  public: 'Preço público', member: 'Preço de membro', promo: 'Com promoções vigentes', avulso: 'Avulso com frete',
};

/** Vantagem comercial do box (PDR Precificação, fase 2): economia = (valor na loja − box) ÷ valor na loja. */
function AdvantageCard({ a, selected }: { a: BoxAdvantage; selected: number }) {
  const [months, setMonths] = useState<number>(selected);
  useEffect(() => { setMonths(selected); }, [selected]);
  const m = a.modalities.find((x) => x.commitment_months === months) ?? a.modalities[0];
  if (!m) return null;
  const pub = m.bases.public;
  const target = a.bands.adequate_bp / 10000;
  const width = pub.pct === null ? 0 : Math.max(0, Math.min(1, pub.pct / Math.max(a.bands.excellent_bp / 10000, 0.01)));
  const v = a.values;
  return (
    <Card className="adm-section" title={`Vantagem comercial · ${a.plan.name}`}
      subtitle="Quanto o assinante economiza comparado com comprar os mesmos produtos na loja. A economia é calculada sobre o valor na loja. Só informação: nenhum preço muda aqui."
      actions={<Badge tone={m.level.tone}>{m.level.label}</Badge>}>
      <div className="adm-row" style={{ gap: '0.3rem', flexWrap: 'wrap', marginBottom: '0.8rem' }} role="tablist" aria-label="Modalidade">
        {a.modalities.map((x) => (
          <Btn key={x.commitment_months} size="sm" variant={x.commitment_months === m.commitment_months ? 'primary' : 'ghost'}
            onClick={() => setMonths(x.commitment_months)}>{x.label}{x.simulated ? ' (simulado)' : ''}</Btn>
        ))}
      </div>
      <div className="adm-grid adm-grid--kpi">
        <Kpi label="Custo dos produtos" value={fmt.money(v.cost?.avg)} hint={v.cost ? `de ${fmt.money(v.cost.min)} a ${fmt.money(v.cost.max)}` : undefined} />
        <Kpi label="Valor individual na loja" value={fmt.money(pub.value_cents)} hint={v.public ? `de ${fmt.money(v.public.min)} a ${fmt.money(v.public.max)}` : undefined} />
        <Kpi label="Preço da assinatura" value={fmt.money(m.price_cents)} hint={`${m.label} por mês`} />
        <Kpi label="Economia do assinante" value={fmt.money(pub.saving_cents)} hint={pub.pct === null ? 'sem dados' : fmt.pct(pub.pct)} />
      </div>
      <div style={{ margin: '0.8rem 0' }}>
        <div className="adm-row" style={{ justifyContent: 'space-between' }}><span>Vantagem comercial</span><strong>{fmt.pct(pub.pct)}</strong></div>
        <div style={{ height: 12, borderRadius: 999, background: 'var(--a-surface-2, #eee)', overflow: 'hidden', margin: '0.3rem 0' }}>
          <div style={{ width: `${width * 100}%`, height: '100%', borderRadius: 999,
            background: m.level.tone === 'danger' ? 'var(--a-danger, #b42318)' : m.level.tone === 'warn' ? 'var(--a-warn, #b54708)' : '#3B674B' }} />
        </div>
        <div className="adm-row" style={{ justifyContent: 'space-between' }}>
          <span className="adm-cell-sub">Meta mínima: {fmt.pct(target, 0)} · Excelente a partir de {fmt.pct(a.bands.excellent_bp / 10000, 0)}{a.bands.source === 'plan' ? ' (deste box)' : ''}</span>
          <Badge tone={pub.pct !== null && pub.pct >= target ? 'ok' : 'warn'}>{pub.pct !== null && pub.pct >= target ? 'Meta atingida' : 'Abaixo da meta'}</Badge>
        </div>
      </div>
      {m.alerts.map((al) => <div key={al.text} className={`adm-callout${al.level === 'danger' ? ' adm-callout--danger' : ''}`} style={{ marginBottom: '0.4rem' }}>{al.text}</div>)}
      <div className="adm-table-wrap">
        <table className="adm-table">
          <thead><tr><th>Comparação</th><th className="r">Valor na loja</th><th className="r">Economia</th><th className="r">Pior composição</th><th className="r">Melhor composição</th></tr></thead>
          <tbody>
            {(['public', 'member', 'promo'] as const).map((k) => {
              const b = m.bases[k];
              return (
                <tr key={k}>
                  <td>{BASE_LABEL[k]}{b.partial && <> <Badge tone="info">parcial</Badge></>}</td>
                  <td className="r">{fmt.money(b.value_cents)}</td>
                  <td className="r">{fmt.money(b.saving_cents)}<div className="adm-cell-sub">{fmt.pct(b.pct)}</div></td>
                  <td className="r">{fmt.pct(b.worst.pct)}</td>
                  <td className="r">{fmt.pct(b.best.pct)}</td>
                </tr>
              );
            })}
            <tr>
              <td>{BASE_LABEL.avulso}<div className="adm-cell-sub">Frete {fmt.money(m.bases.avulso.shipping_cents)} ({m.bases.avulso.shipping_source === 'orders' ? 'média de 90 dias' : 'frete de reserva'}), separado da economia em produtos</div></td>
              <td className="r">{fmt.money(m.bases.avulso.value_cents)}</td>
              <td className="r">{fmt.money(m.bases.avulso.saving_cents)}<div className="adm-cell-sub">{fmt.pct(m.bases.avulso.pct)}</div></td>
              <td className="r adm-cell-sub">—</td><td className="r adm-cell-sub">—</td>
            </tr>
          </tbody>
        </table>
      </div>
      <div className="adm-grid" style={{ gridTemplateColumns: 'repeat(auto-fit, minmax(240px, 1fr))', gap: '1rem', marginTop: '1rem' }}>
        <table className="adm-table">
          <tbody>
            <tr><td>Valor mínimo na loja para a meta</td><td className="r">{fmt.money(m.required_store_value_cents)}</td></tr>
            <tr><td>Diferença para a meta</td><td className="r">{m.gap_to_target_cents === null ? '—' : m.gap_to_target_cents > 0 ? `faltam ${fmt.money(m.gap_to_target_cents)}` : 'meta atingida'}</td></tr>
            <tr><td>Kits já montados</td><td className="r">{m.kits.count ? `${m.kits.count} · ${fmt.pct((m.kits.pct?.min ?? 0) / 10000)} a ${fmt.pct((m.kits.pct?.max ?? 0) / 10000)}` : 'nenhum ainda'}</td></tr>
          </tbody>
        </table>
        {m.financial && (
          <table className="adm-table">
            <tbody>
              <tr><td>Margem bruta<div className="adm-cell-sub">só o custo dos produtos</div></td><td className="r">{fmt.money(m.financial.gross_margin_cents)}<div className="adm-cell-sub">{fmt.pct(m.financial.gross_margin)}</div></td></tr>
              <tr><td>Custo operacional completo</td><td className="r">{fmt.money(m.financial.operating_cost_cents)}</td></tr>
              <tr><td>Margem após custos variáveis</td><td className="r">{fmt.money(m.financial.after_variable_cents)}<div className="adm-cell-sub">{fmt.pct(m.financial.after_variable_margin)}</div></td></tr>
              <tr><td>Resultado após rateio</td><td className="r">{fmt.money(m.financial.after_allocation_cents)}<div className="adm-cell-sub">{fmt.pct(m.financial.after_allocation_margin)}</div></td></tr>
            </tbody>
          </table>
        )}
      </div>
      {v.lines.length > 0 && (
        <details style={{ marginTop: '1rem' }}>
          <summary>Por vaga: menor, médio e maior valor na loja e custo</summary>
          <table className="adm-table">
            <thead><tr><th>Vaga</th><th className="r">Público (mín · méd · máx)</th><th className="r">Custo (mín · méd · máx)</th></tr></thead>
            <tbody>{v.lines.map((l) => (
              <tr key={l.label}><td>{l.quantity}× {l.label}<div className="adm-cell-sub">{l.products} produto(s)</div></td>
                <td className="r">{l.public ? `${fmt.money(l.public.min)} · ${fmt.money(l.public.avg)} · ${fmt.money(l.public.max)}` : <Badge tone="warn">sem preço na loja</Badge>}</td>
                <td className="r">{l.cost ? `${fmt.money(l.cost.min)} · ${fmt.money(l.cost.avg)} · ${fmt.money(l.cost.max)}` : '—'}</td></tr>
            ))}</tbody>
          </table>
        </details>
      )}
      {v.exclusive_box_products.length > 0 && <p className="adm-note">Benefício exclusivo do box (sem preço na loja, fora da comparação): {v.exclusive_box_products.join(', ')}.</p>}
      {(a.history?.length ?? 0) > 1 && (
        <details style={{ marginTop: '0.6rem' }}>
          <summary>Histórico ({a.history!.length} dias)</summary>
          <table className="adm-table">
            <thead><tr><th>Dia</th>{a.modalities.map((x) => <th key={x.commitment_months} className="r">{x.label}</th>)}</tr></thead>
            <tbody>{a.history!.map((h) => (
              <tr key={h.day}><td>{new Date(`${h.day}T12:00:00`).toLocaleDateString('pt-BR')}</td>
                {a.modalities.map((x) => { const r = h.modalities.find((y) => y.commitment_months === x.commitment_months); return <td key={x.commitment_months} className="r">{r ? fmt.pct(r.public) : '—'}</td>; })}</tr>
            ))}</tbody>
          </table>
        </details>
      )}
    </Card>
  );
}

function BandsDrawer({ open, data, onClose, onSaved }: { open: boolean; data: PlanPricingOverview; onClose: () => void; onSaved: () => void }) {
  const { busy, run } = useAction();
  const cfg = data.advantage_bands ?? { default: { adequate_bp: 1500, excellent_bp: 2000 }, plans: {} };
  const toPct = (b?: AdvantageBands) => (b ? { a: String(b.adequate_bp / 100), e: String(b.excellent_bp / 100) } : { a: '', e: '' });
  const [def, setDef] = useState(toPct(cfg.default));
  const [plans, setPlans] = useState<Record<string, { a: string; e: string }>>({});
  const [reason, setReason] = useState('');
  const [wasOpen, setWasOpen] = useState(false);
  if (open !== wasOpen) {
    setWasOpen(open);
    if (open) {
      setDef(toPct(cfg.default)); setReason('');
      setPlans(Object.fromEntries(data.plans.map((p) => [String(p.id), toPct(cfg.plans[String(p.id)])])));
    }
  }
  const bp = (v: string) => Math.round(Number(v) * 100);
  const save = () => run(async () => {
    await adminApi.post('/pricing/plans/', {
      reason, advantage_default: { adequate_bp: bp(def.a), excellent_bp: bp(def.e) },
      advantage_plans: Object.fromEntries(Object.entries(plans).map(([id, v]) => [id, v.a === '' && v.e === '' ? null : { adequate_bp: bp(v.a), excellent_bp: bp(v.e) }])),
    });
    onSaved();
  }, 'Metas de vantagem salvas');
  return (
    <Drawer open={open} title="Metas de vantagem comercial" onClose={onClose}
      footer={<><Btn onClick={onClose}>Cancelar</Btn><Btn variant="primary" busy={busy} onClick={save}>Salvar</Btn></>}>
      <p className="adm-note">Economia sobre o valor na loja (preço público). Abaixo de 0% é Crítico; de 0% até a meta, Atenção; da meta até Excelente, Adequado. Box em branco usa o padrão. Só classifica: nenhum preço muda.</p>
      <div className="adm-form">
        <Field label="Meta (Adequado a partir de)"><span className="adm-input-affix adm-input-affix--end"><input type="number" step="0.5" value={def.a} onChange={(e) => setDef({ ...def, a: e.target.value })} /><span>%</span></span></Field>
        <Field label="Excelente a partir de"><span className="adm-input-affix adm-input-affix--end"><input type="number" step="0.5" value={def.e} onChange={(e) => setDef({ ...def, e: e.target.value })} /><span>%</span></span></Field>
      </div>
      <table className="adm-table" style={{ marginTop: '1rem' }}>
        <thead><tr><th>Box</th><th className="r">Meta (%)</th><th className="r">Excelente (%)</th></tr></thead>
        <tbody>{data.plans.map((p) => (
          <tr key={p.id}><td>{p.name}</td>
            <td className="r"><input type="number" step="0.5" style={{ width: 90 }} placeholder={def.a} value={plans[String(p.id)]?.a ?? ''} onChange={(e) => setPlans((x) => ({ ...x, [String(p.id)]: { ...x[String(p.id)], a: e.target.value } }))} /></td>
            <td className="r"><input type="number" step="0.5" style={{ width: 90 }} placeholder={def.e} value={plans[String(p.id)]?.e ?? ''} onChange={(e) => setPlans((x) => ({ ...x, [String(p.id)]: { ...x[String(p.id)], e: e.target.value } }))} /></td></tr>
        ))}</tbody>
      </table>
      <div className="adm-form" style={{ marginTop: '1rem' }}>
        <Field label="Justificativa" hint="Fica na auditoria." wide><input value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
      </div>
    </Drawer>
  );
}

/** Rentabilidade consolidada do box no mês: kits fechados (valores do fechamento) somados em reais, ou simulação. */
function MonthCard({ planId }: { planId: number }) {
  const today = new Date();
  const [month, setMonth] = useState(`${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, '0')}`);
  const [boxes, setBoxes] = useState(30);
  const { data, error, reload } = useAdminApi<PlanMonth>(`/admin/pricing/plans/${planId}/month/?month=${month}&boxes=${boxes}`);
  const t = data?.totals;
  return (
    <Card className="adm-section" title="Rentabilidade no mês"
      subtitle="Boxes fechados no mês, com custo e valor na loja do dia do fechamento. Margens sobre os totais em reais."
      actions={<div className="adm-row">
        <input type="month" aria-label="Mês" value={month} onChange={(e) => e.target.value && setMonth(e.target.value)} />
        {data?.kind === 'simulation' && <label className="adm-row adm-cell-sub" style={{ gap: '0.3rem' }}>Boxes
          <input type="number" min={1} style={{ width: 70 }} value={boxes} onChange={(e) => setBoxes(Math.max(1, Number(e.target.value) || 1))} /></label>}
      </div>}>
      {error ? <ErrorBox error={error} retry={reload} /> : !data ? <Loading /> : !t ? (
        <p className="adm-cell-sub">Sem composição publicada para simular.</p>
      ) : (
        <>
          <div className="adm-row" style={{ justifyContent: 'space-between', flexWrap: 'wrap', marginBottom: '0.6rem' }}>
            <span className="adm-cell-sub">
              {data.kind === 'realized' ? `${fmt.num(t.boxes)} box${t.boxes === 1 ? '' : 'es'} montado${t.boxes === 1 ? '' : 's'} em ${fmt.month(data.month, true)}`
                : `Simulação: nenhum box fechado em ${fmt.month(data.month, true)}. ${fmt.num(data.boxes)} boxes da composição atual (${data.method}), preço do ${data.modality?.label ?? 'Mensal'}.`}
            </span>
            <Badge tone={t.status.tone}>{t.status.label}</Badge>
          </div>
          <div className="adm-grid adm-grid--kpi">
            <Kpi label="Receita do plano" value={fmt.money(t.revenue_cents)} />
            <Kpi label="Custo dos produtos" value={fmt.money(t.product_cost_cents)} hint={`média ${fmt.money(t.avg_cost_cents)} · de ${fmt.money(t.min_cost_cents)} a ${fmt.money(t.max_cost_cents)}`} />
            <Kpi label="Margem bruta" value={fmt.money(t.gross_margin_cents)} hint={fmt.pct(t.gross_margin)} />
            <Kpi label="Custos operacionais" value={fmt.money(t.variable_costs_cents)} hint="Embalagem, frete do box, taxas e imposto" />
            <Kpi label="Margem após custos variáveis" value={fmt.money(t.after_variable_cents)} hint={`${fmt.pct(t.after_variable_margin)} · meta ${fmt.pct(data.target_margin_bp / 10000, 0)}`}
              tone={t.status.profitability_ok === false ? 'warn' : undefined} />
            <Kpi label="Resultado" value={t.net_cents === null ? 'Incompleto' : fmt.money(t.net_cents)}
              hint={t.net_cents === null ? `Falta lançar: ${t.missing_costs.join(', ')}` : `${fmt.pct(t.net_margin)} · após rateio das despesas fixas`} />
            <Kpi label="Economia média do assinante" value={fmt.pct(t.avg_economy)} hint={`${fmt.money(t.saving_cents)} no total · meta ${fmt.pct(data.bands.adequate_bp / 10000, 0)}`}
              tone={t.status.advantage_ok === false ? 'warn' : undefined} />
            <Kpi label="Fora das metas" value={`${fmt.num(t.over_budget)} · ${fmt.num(t.below_commercial_target)}`} hint="acima do orçamento · abaixo da meta de economia" />
          </div>
          {!!data.current_prices && <div className="adm-callout" style={{ marginTop: '0.6rem' }}>{fmt.num(data.current_prices)} box(es) fechado(s) antes de 21/12/2026 usam o preço de hoje na loja (o do fechamento não foi guardado).</div>}
          {data.kits.length > 0 && (
            <div className="adm-table-wrap" style={{ marginTop: '0.8rem' }}>
              <table className="adm-table">
                <thead><tr><th>Box</th><th className="r">Preço</th><th className="r">Custo</th><th className="r">Valor na loja</th><th className="r">Economia</th>
                  <th className="r">Margem bruta</th><th className="r">Após variáveis</th><th>Situação</th></tr></thead>
                <tbody>
                  {data.kits.map((k) => (
                    <tr key={k.kit_id}>
                      <td>{k.cycle}<div className="adm-cell-sub">{k.dog} · {new Date(k.closed_at).toLocaleDateString('pt-BR')}</div></td>
                      <td className="r">{fmt.money(k.price_cents)}</td>
                      <td className="r">{fmt.money(k.product_cost_cents)}{k.over_budget && <div><Badge tone="warn">acima do orçamento</Badge></div>}</td>
                      <td className="r">{fmt.money(k.store_value_cents)}{k.partial && <div className="adm-cell-sub">parcial</div>}</td>
                      <td className="r">{fmt.pct(k.evaluation.economy)}</td>
                      <td className="r">{fmt.pct(k.evaluation.gross_margin)}</td>
                      <td className="r">{fmt.money(k.evaluation.after_variable_cents)}</td>
                      <td><Badge tone={k.evaluation.status.tone}>{k.evaluation.status.label}</Badge></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </>
      )}
    </Card>
  );
}

/** A regra aplicada ao box: soma dos itens na loja, preço sugerido por modalidade e o que sobra por caixa. */
function RuleCard({ r, onOffer }: { r: PlanPriceRule; onOffer: (prices: Record<number, number>) => void }) {
  const rule = r.rule;
  return (
    <Card className="adm-section" title="Preço pela regra"
      subtitle={`Preço do box = soma dos itens na loja − ${fmt.pct(rule.box_discount_bp / 10000, 0)}. Quem montar o mesmo kit na loja paga mais. Nada muda até você publicar uma oferta.`}
      actions={r.modalities.length > 0 && <Btn variant="primary" onClick={() => onOffer(Object.fromEntries(r.modalities.map((m) => [m.commitment_months, m.suggested_cents])))}>Criar oferta com estes preços</Btn>}>
      <div className="adm-grid adm-grid--kpi">
        <Kpi label="Itens do box na loja" value={fmt.money(r.store_value_cents)} hint={r.store_value_range ? `de ${fmt.money(r.store_value_range.min)} a ${fmt.money(r.store_value_range.max)}` : 'média da composição'} />
        <Kpi label="Custo dos itens" value={fmt.money(r.product_cost_cents)} hint={r.budget_cents ? `orçamento ${fmt.money(r.budget_cents)}` : undefined} />
        <Kpi label="Mensal pela regra" value={fmt.money(r.mensal_cents)} hint={`${fmt.pct(rule.box_discount_bp / 10000, 0)} abaixo da loja`} />
        <Kpi label="Trava por caixa" value={r.closes === null ? '—' : r.closes ? 'Fecha' : 'Não fecha'}
          hint={`mínimo ${fmt.money(rule.min_contribution_cents)} após custos variáveis`} tone={r.closes === false ? 'danger' : r.closes ? 'ok' : undefined} />
      </div>
      {r.closes === false && (
        <div className="adm-callout adm-callout--warn" style={{ marginTop: '0.6rem' }}>
          Para fechar a conta, o box precisa valer {fmt.money(r.store_value_needed_cents)} na loja pelo mesmo custo, ou custar {fmt.money(r.cost_reduction_needed_cents)} a menos.
        </div>
      )}
      {r.modalities.length > 0 && (
        <div className="adm-table-wrap" style={{ marginTop: '0.8rem' }}>
          <table className="adm-table">
            <thead><tr><th>Modalidade</th><th className="r">Desconto extra</th><th className="r">Preço sugerido</th><th className="r">Abaixo da loja</th>
              <th className="r">Sobra por caixa</th><th className="r">Publicado hoje</th></tr></thead>
            <tbody>
              {r.modalities.map((m) => (
                <tr key={m.commitment_months}>
                  <td>{m.label}</td>
                  <td className="r adm-cell-sub">{m.discount_bp ? fmt.pct(m.discount_bp / 10000, 0) : '—'}</td>
                  <td className="r"><strong>{fmt.money(m.suggested_cents)}</strong></td>
                  <td className="r">{fmt.pct(m.store_discount)}</td>
                  <td className="r">{fmt.money(m.after_variable_cents)} {m.below_floor && <Badge tone="danger">abaixo da trava</Badge>}</td>
                  <td className="r adm-cell-sub">{fmt.money(m.current_cents)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {r.alerts.filter((a) => a.level !== 'warn' || r.closes !== false).map((a) => (
        <div key={a.text} className={`adm-callout${a.level === 'warn' ? ' adm-callout--warn' : ''}`} style={{ marginTop: '0.4rem' }}>{a.text}</div>
      ))}
      <p className="adm-cell-sub" style={{ margin: '0.6rem 0 0' }}>Os itens saem de Boxes e preços › Montar com o estoque: troque os produtos lá e o preço sugerido acompanha.</p>
    </Card>
  );
}

function RuleDrawer({ open, current, onClose, onSaved }: { open: boolean; current: PriceRule; onClose: () => void; onSaved: () => void }) {
  const { busy, run } = useAction();
  const [v, setV] = useState<PriceRule>(current);
  const [reason, setReason] = useState('');
  useEffect(() => { if (open) setV(current); }, [open, current]);
  const pct = (bp: number) => Number((bp / 100).toFixed(2));
  const bp = (x: string) => Math.round((Number(x.replace(',', '.')) || 0) * 100);
  const save = () => run(async () => {
    await adminApi.post('/pricing/plans/', { price_rule: v, reason });
    onSaved();
  }, 'Regra de preço salva');
  return (
    <Drawer open={open} title="Regra de preço dos boxes" onClose={onClose}
      footer={<><Btn onClick={onClose}>Cancelar</Btn><Btn variant="primary" busy={busy} onClick={save}>Salvar regra</Btn></>}>
      <p className="adm-note">O preço do box sai dos itens: soma dos preços dos itens no site menos o desconto do box. A regra só sugere: preço novo vira oferta em rascunho, que o gestor publica.</p>
      <div className="adm-form">
        <Field label="Desconto do box sobre a loja (%)" hint="Quem montar o mesmo kit na loja paga este tanto a mais.">
          <input type="number" step="0.5" min={0} value={pct(v.box_discount_bp)} onChange={(e) => setV({ ...v, box_discount_bp: bp(e.target.value) })} />
        </Field>
        {(['3', '6', '12'] as const).map((m) => (
          <Field key={m} label={`Desconto extra de ${m} meses (%)`} hint="Sobre o preço Mensal do box.">
            <input type="number" step="0.5" min={0} value={pct(v.ladder_bp[m])} onChange={(e) => setV({ ...v, ladder_bp: { ...v.ladder_bp, [m]: bp(e.target.value) } })} />
          </Field>
        ))}
        <Field label="Trava por caixa" hint="Mínimo que sobra por box após custos variáveis, na modalidade com mais desconto.">
          <MoneyInput value={v.min_contribution_cents} onChange={(c) => setV({ ...v, min_contribution_cents: c ?? 0 })} />
        </Field>
        <Field label="Teto de compra (% do preço público)" hint="Produto do box com custo acima disto aparece em alerta na montagem.">
          <input type="number" step="1" min={1} max={100} value={pct(v.max_purchase_bp)} onChange={(e) => setV({ ...v, max_purchase_bp: bp(e.target.value) })} />
        </Field>
        <Field label="Motivo (fica na auditoria)" wide><input value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
      </div>
    </Drawer>
  );
}
