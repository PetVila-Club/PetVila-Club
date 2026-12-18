import { useEffect, useMemo, useState } from 'react';
import {
  adminApi, BOX_MOD_LABEL, type BoxStoreValue, type BoxValueBasis, type PlanPricingDetail, type PlanPricingOverview, type PlanPricingRow, useAdminApi,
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
  const [premiumOpen, setPremiumOpen] = useState(false);
  const selected = planId ?? data?.plans[0]?.id ?? null;

  return (
    <div>
      <PageHeader title="Precificação de assinaturas"
        subtitle="Quanto cada box custa, quanto sobra em cada modalidade e qual preço entrega a meta. Nada aqui muda o preço publicado: para usar um preço, crie uma oferta em rascunho, que o gestor aprova e publica."
        actions={data && <span className="adm-row" style={{ gap: '0.4rem' }}>
          <Btn onClick={() => setPremiumOpen(true)}>Valor na loja: {data.box_value_basis === 'off' ? 'desligado'
            : `+${fmt.pct(data.box_value_premium_bp / 10000, 0)} sobre ${data.box_value_basis === 'cheapest' ? 'o mais barato' : `o ${BOX_MOD_LABEL[data.box_value_basis]}`}`}</Btn>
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
      <PremiumDrawer open={premiumOpen} current={data?.box_value_premium_bp ?? 3000} currentBasis={data?.box_value_basis ?? 'cheapest'} onClose={() => setPremiumOpen(false)}
        onSaved={() => { setPremiumOpen(false); reload(); }} />
      <TargetDrawer open={targetOpen} current={data?.target_margin_bp ?? 3000} onClose={() => setTargetOpen(false)}
        onSaved={() => { setTargetOpen(false); reload(); }} />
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
      {p.store_total_cents ? (
        <span className="adm-cell-sub">Na loja {fmt.money(p.store_total_cents)}{' '}
          <Badge tone={p.store_value_enabled === false ? '' : p.store_value_ok ? 'ok' : 'warn'}>{(p.store_value_pct ?? 0) >= 0 ? '+' : ''}{fmt.pct(p.store_value_pct)} vs. box</Badge></span>
      ) : null}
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
            <StoreValueCard v={data.store_value} />
          </div>
        </>
      )}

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
      <OfferDrawer open={offerOpen} data={data} onClose={() => setOfferOpen(false)} onSaved={() => { setOfferOpen(false); onChanged(); }} />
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

/** Regra do valor do box (17/12/2026): quem procurar na loja os produtos do box tem que achar mais caro. */
function StoreValueCard({ v }: { v: BoxStoreValue }) {
  const premium = fmt.pct(v.premium_bp / 10000, 0);
  const diff = v.value_pct;
  return (
    <Card className="adm-section" flush title="Valor do box na loja"
      subtitle={v.enabled
        ? `Soma dos produtos do box no preço que o assinante vê na loja (preço de membro, sem promoção). Meta: ficar pelo menos ${premium} acima do box ${v.basis_mode === 'cheapest' ? 'na modalidade mais barata à venda' : `no ${BOX_MOD_LABEL[v.basis_mode]}`}.`
        : 'Soma dos produtos do box no preço que o assinante vê na loja. Comparação desligada: só para consulta.'}>
      <table className="adm-table">
        <tbody>
          <tr><td>Preço do box{v.box_price_label ? ` (${v.box_price_label}${v.basis_mode === 'cheapest' && v.box_price_months ? ', a mais barata' : ''})` : ''}</td><td className="r">{fmt.money(v.box_price_cents)}</td></tr>
          {v.lines.map((l) => (
            <tr key={l.label}>
              <td style={{ paddingLeft: '1.6rem' }}>{l.quantity}× {l.label}<div className="adm-cell-sub">
                {l.unit_store_cents === null ? <Badge tone="warn">sem produto com preço na loja</Badge>
                  : `${fmt.money(l.unit_store_cents)} cada · média de ${l.products} produto${l.products > 1 ? 's' : ''}`}</div></td>
              <td className="r">{fmt.money(l.store_cents)}</td>
            </tr>
          ))}
          <tr className="is-total"><td>Soma na loja</td><td className="r">{fmt.money(v.store_total_cents)}
            {diff !== null && <div className="adm-cell-sub">{diff >= 0 ? '+' : ''}{fmt.pct(diff)} vs. box</div>}</td></tr>
          {v.enabled && <tr><td>Meta (box + {premium})</td><td className="r">{fmt.money(v.required_cents)}</td></tr>}
        </tbody>
      </table>
      <div style={{ padding: '0.8rem 1rem' }}>
        {!v.box_price_cents ? <span className="adm-cell-sub">Box sem oferta publicada.</span>
          : !v.enabled ? <span className="adm-cell-sub">Comparação desligada. Para ligar: botão “Valor na loja” no topo.</span>
          : v.ok ? <div className="adm-callout">Na meta: comprando fora do box, os mesmos produtos saem {fmt.pct(diff)} mais caros.</div>
          : v.lines_without_price.length ? <div className="adm-callout">Falta produto com preço na loja em: {v.lines_without_price.join(', ')}.</div>
          : <div className="adm-callout adm-callout--warn">Abaixo da meta. Para chegar lá, suba os produtos do box em <strong>{fmt.pct(v.raise_pct, 0)}</strong> na loja
            (Precificação de produtos › filtro “Produtos dos boxes”) ou reveja o preço do box.</div>}
      </div>
    </Card>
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
const BASIS_OPTIONS: [BoxValueBasis, string][] = [['cheapest', 'Modalidade mais barata à venda (recomendado)'], ['1', 'Mensal'],
  ['3', 'Trimestral'], ['6', 'Semestral'], ['12', 'Anual'], ['off', 'Desligado: eu acompanho por conta']];

function OfferDrawer({ open, data, onClose, onSaved }: { open: boolean; data: PlanPricingDetail; onClose: () => void; onSaved: () => void }) {
  const { busy, run } = useAction();
  const { me } = useAdmin();
  const [prices, setPrices] = useState<Record<number, number | null>>({});
  const [notes, setNotes] = useState('');
  const [review, setReview] = useState(true);
  const [loadedFor, setLoadedFor] = useState<string | null>(null);
  const key = open ? `${data.plan.id}-${data.params.commitment_months}-${data.params.price_cents}` : null;
  if (open && key !== loadedFor) {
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

function PremiumDrawer({ open, current, currentBasis, onClose, onSaved }: { open: boolean; current: number; currentBasis: BoxValueBasis; onClose: () => void; onSaved: () => void }) {
  const { busy, run } = useAction();
  const [pct, setPct] = useState(current / 100);
  const [basis, setBasis] = useState<BoxValueBasis>(currentBasis);
  const [reason, setReason] = useState('');
  const [wasOpen, setWasOpen] = useState(false);
  if (open !== wasOpen) { setWasOpen(open); if (open) { setPct(current / 100); setBasis(currentBasis); setReason(''); } }
  const save = () => run(async () => {
    await adminApi.post('/pricing/plans/', { box_value_basis: basis, box_value_premium_bp: Math.round(pct * 100), reason });
    onSaved();
  }, 'Valor do box na loja salvo');
  return (
    <Drawer open={open} title="Valor do box na loja" onClose={onClose}
      footer={<><Btn onClick={onClose}>Cancelar</Btn><Btn variant="primary" busy={busy} disabled={pct < 0 || pct > 500} onClick={save}>Salvar</Btn></>}>
      <p className="adm-note">Se o assinante procurar na loja os produtos que recebeu no box, a soma tem que ficar pelo menos esta porcentagem acima do preço do box. A regra aparece aqui, em cada box, e em Precificação de produtos, nos produtos dos boxes. Não muda preço nenhum.</p>
      <div className="adm-form">
        <Field label="Comparar com" wide hint={basis === 'cheapest' ? 'O menor preço por mês entre as modalidades ligadas na loja (o que paga quem mais economiza). Se vale nele, vale em todas.'
          : basis === 'off' ? 'Sem alertas nem selos de "abaixo da regra". A soma na loja continua aparecendo para consulta.'
          : `O preço por mês do ${BOX_MOD_LABEL[basis]}, esteja ele ligado na loja ou não.`}>
          <select value={basis} onChange={(e) => setBasis(e.target.value as BoxValueBasis)}>
            {BASIS_OPTIONS.map(([v, label]) => <option key={v} value={v}>{label}</option>)}
          </select>
        </Field>
        {basis !== 'off' && <Field label="Soma na loja acima do box">
          <span className="adm-input-affix adm-input-affix--end">
            <input type="number" min={0} max={500} step="5" value={pct} onChange={(e) => setPct(Number(e.target.value))} /><span>%</span>
          </span>
        </Field>}
        <Field label="Justificativa" hint="Fica na auditoria." wide><input value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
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
