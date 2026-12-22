import { useEffect, useMemo, useRef, useState } from 'react';
import { adminApi, type BoxFill, type BoxStock, type CompositionPanel, useAdminApi } from '../api';
import { Badge, Btn, Drawer, ErrorBox, fmt, Kpi, Loading, MoneyInput, useAction } from '../ui';

const BASIS: Record<string, string> = {
  chosen: 'custo dos escolhidos',
  stock: 'média do estoque',
  catalog: 'sem estoque: média do cadastro',
  none: 'sem produto',
  value: 'média por caixa',
};

type Plan = Record<number, Record<string, number>>;
type Budgets = Record<number, number | null>;

const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b);
const cleanPlan = (p: Record<string, number>) => Object.fromEntries(Object.entries(p).filter(([, v]) => v > 0));

/** Montar o box com o estoque: para cada vaga, os produtos da loja que podem entrar, com saldo e custo, e o painel
 * financeiro da composição (orçamento, valor na loja, economia, margem e a matriz), recalculado a cada mudança. */
export default function BoxStockDrawer({ id, onClose, onChange }: { id: number; onClose: () => void; onChange: () => void }) {
  const { data, error, reload } = useAdminApi<BoxStock>(`/admin/composition-stock/${id}/`);
  const [result, setResult] = useState<BoxStock | null>(null);
  const [pick, setPick] = useState<Record<number, number[]>>({});
  const [plan, setPlan] = useState<Plan>({});
  const [budgets, setBudgets] = useState<Budgets>({});
  const [preview, setPreview] = useState<BoxStock | null>(null);
  const [onlyStock, setOnlyStock] = useState(true);
  const { busy, run } = useAction();
  const view = result ?? data;
  useEffect(() => {
    if (!view) return;
    setPick(Object.fromEntries(view.lines.map((l) => [l.line_id, l.chosen])));
    setPlan(Object.fromEntries(view.lines.map((l) => [l.line_id, { ...l.planned }])));
    setBudgets(Object.fromEntries(view.lines.map((l) => [l.line_id, l.budget_cents])));
    setPreview(null);
  }, [view]);

  const saved = useMemo(() => view ? {
    pick: Object.fromEntries(view.lines.map((l) => [l.line_id, [...l.chosen].sort()])),
    plan: Object.fromEntries(view.lines.map((l) => [l.line_id, cleanPlan(l.planned)])),
    budgets: Object.fromEntries(view.lines.map((l) => [l.line_id, l.budget_cents])),
  } : null, [view]);
  const cur = {
    pick: Object.fromEntries(Object.entries(pick).map(([k, v]) => [k, [...v].sort()])),
    plan: Object.fromEntries(Object.entries(plan).map(([k, v]) => [k, cleanPlan(v)])),
    budgets,
  };
  const dirtyPick = !!saved && !same(cur.pick, saved.pick);
  const dirtyPlan = !!saved && !same(cur.plan, saved.plan);
  const dirtyBudget = !!saved && !same(cur.budgets, saved.budgets);
  const dirty = dirtyPick || dirtyPlan || dirtyBudget;

  // Recalcula o painel com a edição em curso (nada é gravado).
  const timer = useRef<number | undefined>(undefined);
  const key = JSON.stringify(cur);
  useEffect(() => {
    if (!view || !dirty) { setPreview(null); return; }
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => {
      adminApi.post<BoxStock>(`/composition-stock/${id}/`, { choices: cur.pick, planned: cur.plan, budgets: cur.budgets })
        .then((res) => setPreview(res)).catch(() => setPreview(null));
    }, 350);
    return () => window.clearTimeout(timer.current);
  }, [key, view, dirty, id]);

  const toggle = (line: number, sku: number) => setPick((p) => {
    const c = p[line] ?? [];
    return { ...p, [line]: c.includes(sku) ? c.filter((x) => x !== sku) : [...c, sku] };
  });
  const setUnits = (line: number, sku: number, units: number) =>
    setPlan((p) => ({ ...p, [line]: { ...(p[line] ?? {}), [String(sku)]: Math.max(0, Math.floor(units) || 0) } }));
  const save = () => run(async () => {
    const body: Record<string, unknown> = {};
    if (dirtyPick) body.choices = cur.pick;
    if (dirtyPlan) body.planned = cur.plan;
    if (dirtyBudget) body.budgets = cur.budgets;
    const res = await adminApi.put<BoxStock>(`/composition-stock/${id}/`, body);
    setResult(res);
    onChange();
  }, 'Composição do box salva');

  const shown = preview ?? view;
  const fin = shown?.finance ?? null;
  const fill = shown?.fill ?? null;
  const canPlan = !!view?.can_edit;
  const canBudget = !!view?.can_edit_budget;
  const over = view?.max_cost_cents && view.estimated_cost_cents ? view.estimated_cost_cents > view.max_cost_cents : false;
  return (
    <Drawer open wide title={view ? `${view.plan} · montar com o estoque` : 'Montar com o estoque'} onClose={onClose}
      footer={(canPlan || canBudget) ? <Btn variant="primary" busy={busy} disabled={!dirty} onClick={save}>Salvar composição do box</Btn> : undefined}>
      {error ? <ErrorBox error={error} retry={reload} /> : !view ? <Loading /> : (
        <div className="adm-grid">
          <p className="adm-note" style={{ margin: 0 }}>
            {fill ? <>A curadoria põe itens na caixa até a soma deles na loja chegar ao preço do box no Mensal, com pelo menos um de cada
              vaga. Marque os produtos que você quer que entrem primeiro; sem marcação, vale qualquer produto da vaga com estoque.</>
              : <>Todo item do box sai do estoque da loja. Marque, em cada vaga, os produtos que entram no box deste mês. A curadoria usa
                primeiro os marcados, se servirem para o cão e houver saldo; sem marcação, vale qualquer produto da vaga com estoque.
                O estoque é reservado quando o kit fecha e baixa na expedição. Orçamento e distribuição são referência: não mudam
                quantidades, restrições nem a escolha para cada cão.</>}
          </p>
          {fill && fin && <FillPanel fill={fill} fin={fin} live={!!preview} />}
          {fin && !fill && <FinancePanel fin={fin} live={!!preview} canBudget={canBudget}
            onSuggest={() => setBudgets(Object.fromEntries(Object.entries(fin.budget.suggested).map(([k, v]) => [Number(k), v])))}
            budgets={budgets} setBudget={(line, v) => setBudgets((b) => ({ ...b, [line]: v }))} />}
          {!fill && <div className="adm-grid adm-grid--3">
            <Kpi label="Boxes possíveis com o estoque" value={fmt.num(view.boxes_possible)}
              hint={view.bottleneck ? `Vaga que limita: ${view.bottleneck}` : undefined} tone={view.boxes_possible ? undefined : 'danger'} />
            <Kpi label="Custo estimado do box" value={fmt.money(view.estimated_cost_cents)}
              hint={view.max_cost_cents ? `Orçamento ${fmt.money(view.max_cost_cents)}` : undefined} tone={over ? 'danger' : undefined} />
            <Kpi label="Base do custo" value={view.from_stock ? 'Estoque' : 'Incompleta'}
              hint={view.from_stock ? 'Vai para o Preço dos boxes' : 'Há vaga sem produto em estoque'} tone={view.from_stock ? undefined : 'warn'} />
          </div>}
          {view.lines_without_product.map((l) => <div key={l} className="adm-callout adm-callout--danger">{l}: nenhum produto cadastrado nas categorias da vaga.</div>)}
          <label className="adm-check"><input type="checkbox" checked={onlyStock} onChange={(e) => setOnlyStock(e.target.checked)} /> Mostrar só produtos com estoque</label>

          {view.lines.map((line) => {
            const chosen = pick[line.line_id] ?? [];
            const units = plan[line.line_id] ?? {};
            const rows = line.products.filter((p) => !onlyStock || p.available > 0 || chosen.includes(p.sku_id) || (units[String(p.sku_id)] ?? 0) > 0);
            const fl = fin?.lines.find((r) => r.line_id === line.line_id);
            return (
              <div key={line.line_id} className="adm-sub-card">
                <div className="adm-row" style={{ justifyContent: 'space-between', flexWrap: 'wrap' }}>
                  <div>
                    <strong>{fill ? line.label : `${line.quantity} × ${line.label}`}</strong>
                    <div className="adm-cell-sub">{line.categories.join(' ou ')} · {line.in_stock} produto{line.in_stock === 1 ? '' : 's'} com estoque</div>
                  </div>
                  {!fill && <div className="adm-row">
                    <Badge tone={line.boxes_possible ? 'ok' : 'danger'}>{fmt.num(line.boxes_possible)} boxes</Badge>
                    <Badge tone={line.cost_basis === 'chosen' ? 'info' : line.cost_basis === 'stock' ? '' : 'warn'}>
                      {fmt.money(line.cost_cents)} · {BASIS[line.cost_basis]}</Badge>
                    {fl && fl.method === 'weighted' && <Badge tone="info">{fmt.money(fl.cost_cents)} · média ponderada</Badge>}
                  </div>}
                </div>
                {line.chosen_out_of_stock.length > 0 && (
                  <div className="adm-callout adm-callout--warn" style={{ marginTop: '0.5rem' }}>Sem estoque: {line.chosen_out_of_stock.join(', ')}. A curadoria usa outro produto da vaga.</div>
                )}
                <div className="adm-table-wrap" style={{ marginTop: '0.5rem' }}>
                  <table className="adm-table">
                    <thead><tr><th style={{ width: 36 }}></th><th>Produto</th><th className="r">Disponível</th><th className="r">Reservado</th><th className="r">Custo</th><th className="r">Preço</th>
                      {!fill && <th className="r" title="Unidades previstas deste produto no mês. Com elas, a vaga usa a média ponderada.">Unid. planejadas</th>}</tr></thead>
                    <tbody>
                      {rows.length === 0 && <tr><td colSpan={fill ? 6 : 7} className="adm-cell-sub">Nenhum produto com estoque nesta vaga. Dê entrada em Produtos e estoque.</td></tr>}
                      {rows.map((p) => (
                        <tr key={p.sku_id}>
                          <td><input type="checkbox" aria-label={`Usar ${p.name}`} disabled={!canPlan} checked={chosen.includes(p.sku_id)} onChange={() => toggle(line.line_id, p.sku_id)} /></td>
                          <td>{p.name}<div className="adm-cell-sub">{p.code} · {p.category}{!p.profile_ready && <> · <Badge tone="warn">cadastro de porte incompleto</Badge></>}</div></td>
                          <td className="r">{p.available > 0 ? fmt.num(p.available) : <Badge tone="danger">0</Badge>}</td>
                          <td className="r adm-cell-sub">{fmt.num(p.reserved)}</td>
                          <td className="r">{fmt.money(p.cost_cents)}</td>
                          <td className="r adm-cell-sub">{fmt.money(p.price_cents)}</td>
                          {!fill && <td className="r">
                            <input type="number" min={0} step={1} style={{ width: 72, textAlign: 'right' }} aria-label={`Unidades planejadas de ${p.name}`}
                              disabled={!canPlan} value={units[String(p.sku_id)] ?? ''} placeholder="—"
                              onChange={(e) => setUnits(line.line_id, p.sku_id, Number(e.target.value))} />
                          </td>}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            );
          })}
        </div>
      )}
    </Drawer>
  );
}

const FILL_STATUS: Record<BoxFill['status'], { tone: 'ok' | 'warn' | 'danger'; label: string }> = {
  ok: { tone: 'ok', label: 'Chega ao preço do box' },
  empty_slot: { tone: 'danger', label: 'Vaga sem produto' },
  short: { tone: 'danger', label: 'Não chega ao preço do box' },
  over_cost: { tone: 'warn', label: 'Custo acima do limite' },
  over_value: { tone: 'warn', label: 'Passa da folga' },
};

/** O box montado pelo valor: uma caixa de exemplo com o estoque de hoje e o que sobra em cada modalidade. */
function FillPanel({ fill, fin, live }: { fill: BoxFill; fin: CompositionPanel; live: boolean }) {
  const status = FILL_STATUS[fill.status];
  const v = fin.estimated;
  const ex = fill.example;
  const missing = fill.target_cents - ex.value_cents;
  return (
    <div className="adm-sub-card">
      <div className="adm-row" style={{ justifyContent: 'space-between', flexWrap: 'wrap' }}>
        <div><strong>Caixa de exemplo com o estoque de hoje</strong>
          <div className="adm-cell-sub">A curadoria adapta a cada cão (porte, restrições, preferências).{live ? ' Prévia, ainda não salva.' : ''}</div></div>
        <Badge tone={status.tone}>{status.label}</Badge>
      </div>
      {fill.empty_slots.length > 0 && <div className="adm-callout adm-callout--danger" style={{ marginTop: '0.5rem' }}>Sem produto com estoque e “Indicação para o box” preenchida em: {fill.empty_slots.join(', ')}. O kit vai para revisão.</div>}
      {missing > 0 && <div className="adm-callout adm-callout--warn" style={{ marginTop: '0.5rem' }}>Com o estoque de hoje faltam {fmt.money(missing)} para chegar a {fmt.money(fill.target_cents)}. O kit vai para revisão com esse aviso.</div>}
      <div className="adm-table-wrap" style={{ marginTop: '0.5rem' }}>
        <table className="adm-table">
          <thead><tr><th>Item</th><th className="r">Preço na loja</th><th className="r">Custo</th></tr></thead>
          <tbody>
            {ex.items.map((i) => <tr key={i.sku_id}><td>{i.name}<div className="adm-cell-sub">{i.line}</div></td>
              <td className="r">{i.price_cents ? fmt.money(i.price_cents) : 'não soma'}</td><td className="r">{fmt.money(i.cost_cents)}</td></tr>)}
            <tr className="is-total"><td>Total · o box custa {fmt.money(fill.target_cents)} no Mensal</td>
              <td className="r">{fmt.money(ex.value_cents)}</td><td className="r">{fmt.money(ex.cost_cents)}</td></tr>
          </tbody>
        </table>
      </div>
      <div className="adm-grid adm-grid--3" style={{ marginTop: '0.8rem' }}>
        <Kpi label="Caixas que o estoque monta" value={`${fmt.num(fill.boxes_possible)}${fill.boxes_limit_reached ? ' ou mais' : ''}`}
          hint="Só para este box: os outros usam o mesmo estoque" tone={fill.boxes_possible ? undefined : 'danger'} />
        <Kpi label="Valor na loja, em média" value={fmt.money(v.store_value_cents)} hint={`entre ${fmt.money(fill.target_cents)} e ${fmt.money(fill.max_value_cents)}`} />
        <Kpi label="Custo dos itens, em média" value={fmt.money(v.cost_cents)} hint={fill.max_cost_cents !== null ? `limite ${fmt.money(fill.max_cost_cents)}` : undefined} />
      </div>
      {v.by_modality && (
        <div className="adm-table-wrap" style={{ marginTop: '0.8rem' }}>
          <table className="adm-table">
            <thead><tr><th>Modalidade à venda</th><th className="r">Preço</th><th className="r">Abaixo da loja</th><th className="r">Sobra por caixa</th></tr></thead>
            <tbody>
              {v.by_modality.map((m) => (
                <tr key={m.commitment_months}><td>{m.label}</td><td className="r">{fmt.money(m.price_cents)}</td><td className="r">{fmt.pct(m.economy)}</td>
                  <td className="r">{fmt.money(m.after_variable_cents)} {m.after_variable_cents !== null && m.after_variable_cents < fin.min_contribution_cents
                    && <Badge tone="danger">abaixo da trava</Badge>}</td></tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <p className="adm-cell-sub" style={{ margin: '0.5rem 0 0' }}>Folga, máximo de itens e trava por caixa ({fmt.money(fin.min_contribution_cents)}) ficam em Financeiro › Preço dos boxes › Regra dos boxes.</p>
    </div>
  );
}

function FinancePanel({ fin, live, canBudget, budgets, setBudget, onSuggest }: {
  fin: CompositionPanel; live: boolean; canBudget: boolean; budgets: Budgets;
  setBudget: (line: number, v: number | null) => void; onSuggest: () => void;
}) {
  const v = fin.current_view === 'planned' && fin.planned ? fin.planned : fin.estimated;
  const ev = v.evaluation;
  const b = fin.budget;
  const used = Math.min(1, Math.max(0, b.used_pct ?? 0));
  const pr = v.price_range;
  return (
    <div className="adm-sub-card">
      <div className="adm-row" style={{ justifyContent: 'space-between', flexWrap: 'wrap' }}>
        <div>
          <strong>{fin.plan.name}</strong>
          <div className="adm-cell-sub">
            {v.method}{fin.modality ? ` · conta no ${fin.modality.label}, preço pela regra` : ''}{live ? ' · prévia, ainda não salvo' : ''}
          </div>
        </div>
        <div className="adm-row">
          {b.within !== null && <Badge tone={b.within ? 'ok' : 'danger'}>{b.within ? 'Dentro do orçamento' : 'Acima do orçamento'}</Badge>}
          <Badge tone={fin.status.tone}>{fin.status.label}</Badge>
        </div>
      </div>
      <p className="adm-cell-sub" style={{ margin: '0.3rem 0 0.6rem' }}>{fin.status.text}</p>

      <div className="adm-grid adm-grid--kpi">
        <Kpi label="Orçamento de produtos" value={fmt.money(b.total_cents)} hint="Custo máximo interno do box" />
        <Kpi label="Custo da composição" value={fmt.money(b.used_cents)}
          hint={v.ranges?.cost ? `de ${fmt.money(v.ranges.cost.min)} a ${fmt.money(v.ranges.cost.max)}` : undefined}
          tone={b.within === false ? 'danger' : undefined} />
        <Kpi label="Valor na loja" value={fmt.money(ev.store_value_cents)} hint="Preço público dos mesmos produtos" />
        <Kpi label={`Preço pela regra (${fin.modality?.label ?? 'Anual'})`} value={fmt.money(ev.price_cents)}
          hint={fin.modality ? `itens na loja − ${fmt.pct(fin.modality.discount_bp / 10000, 0)} · publicado hoje ${fmt.money(fin.modality.published_cents)}` : undefined} />
        <Kpi label="Economia do assinante" value={fmt.pct(ev.economy)} hint={`Meta do ${fin.modality?.label ?? 'Anual'}: ${fmt.pct(ev.economy_target_bp / 10000, 0)} (Regra dos boxes)`}
          tone={ev.status.advantage_ok === false ? 'warn' : undefined} />
        <Kpi label="Margem bruta" value={fmt.pct(ev.gross_margin)} hint="Antes de embalagem, frete do box e taxas" />
        <Kpi label="Margem após custos variáveis" value={fmt.pct(ev.after_variable_margin)}
          hint={`${fmt.money(ev.after_variable_cents)} por box · trava ${fmt.money(fin.min_contribution_cents)}`}
          tone={ev.status.profitability_ok === false ? 'warn' : undefined} />
      </div>

      {b.total_cents !== null && b.used_pct !== null && (
        <div style={{ margin: '0.8rem 0' }}>
          <div style={{ height: 10, borderRadius: 999, background: 'var(--a-surface-2, #eee)', overflow: 'hidden' }}>
            <div style={{ width: `${used * 100}%`, height: '100%', borderRadius: 999, background: b.within === false ? 'var(--a-danger, #b42318)' : '#3B674B' }} />
          </div>
          <div className="adm-cell-sub" style={{ marginTop: '0.3rem' }}>
            {fmt.pct(b.used_pct, 0)} do orçamento usado · {b.available_cents !== null && b.available_cents >= 0
              ? `${fmt.money(b.available_cents)} disponíveis` : `${fmt.money(Math.abs(b.available_cents ?? 0))} acima`}
          </div>
        </div>
      )}

      <div className="adm-table-wrap">
        <table className="adm-table">
          <thead><tr><th>Vaga</th><th className="r">Meta</th><th className="r">Real</th><th className="r">Diferença</th><th className="r">Valor na loja</th><th>Cálculo</th></tr></thead>
          <tbody>
            {fin.lines.map((l) => (
              <tr key={l.line_id}>
                <td>{l.quantity} × {l.label}</td>
                <td className="r" style={{ minWidth: 130 }}>
                  {canBudget
                    ? <MoneyInput value={budgets[l.line_id] ?? null} onChange={(c) => setBudget(l.line_id, c)} placeholder="—" aria-label={`Meta de ${l.label}`} />
                    : fmt.money(l.budget_cents)}
                </td>
                <td className="r">{fmt.money(l.cost_cents)}</td>
                <td className="r">{l.diff_cents === null ? '—' : <Badge tone={l.over_budget ? 'warn' : 'ok'}>{l.diff_cents > 0 ? '+' : ''}{fmt.money(l.diff_cents)}</Badge>}</td>
                <td className="r adm-cell-sub">{fmt.money(l.public_cents)}</td>
                <td className="adm-cell-sub">{l.method === 'weighted' ? `Ponderada (${fmt.num(l.planned_units)} unid.)` : 'Média simples'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {canBudget && b.total_cents !== null && (
        <div className="adm-row" style={{ marginTop: '0.5rem', gap: '0.6rem', flexWrap: 'wrap' }}>
          <Btn onClick={onSuggest}>Distribuir orçamento pelas vagas</Btn>
          <span className="adm-cell-sub">Sugere metas na proporção do custo de hoje, somando {fmt.money(b.total_cents)}. Só vale depois de salvar.</span>
        </div>
      )}

      <div className="adm-grid adm-grid--3" style={{ marginTop: '0.8rem' }}>
        <Kpi label="Preço mínimo (trava por caixa)" value={fmt.money(pr.floor_cents)} hint={`Custo completo + ${fmt.money(pr.min_contribution_cents)}`} />
        <Kpi label={`Preço máximo no ${fin.modality?.label ?? 'Anual'}`} value={fmt.money(pr.ceiling_cents)}
          hint={`Valor na loja − ${fmt.pct(pr.adequate_bp / 10000, 0)}, desconto do ${fin.modality?.label ?? 'Anual'} na Regra dos boxes`} />
        <Kpi label="Faixa de preço" value={pr.compatible === null ? '—' : pr.compatible ? 'Viável' : 'Sem faixa'}
          hint={pr.compatible === false ? 'O mínimo passa do máximo' : undefined} tone={pr.compatible === false ? 'danger' : undefined} />
      </div>
      {v.by_modality && v.by_modality.length > 0 && (
        <div className="adm-table-wrap" style={{ marginTop: '0.8rem' }}>
          <table className="adm-table">
            <thead><tr><th>Modalidade à venda</th><th className="r">Preço pela regra</th><th className="r">Economia do assinante</th>
              <th className="r">Sobra por caixa</th><th className="r">Publicado hoje</th><th>Situação</th></tr></thead>
            <tbody>
              {v.by_modality.map((m) => (
                <tr key={m.commitment_months}>
                  <td>{m.label}<div className="adm-cell-sub">{m.discount_bp ? `itens na loja − ${fmt.pct(m.discount_bp / 10000, 0)}` : 'igual à loja (sem fidelidade)'}</div></td>
                  <td className="r"><strong>{fmt.money(m.price_cents)}</strong></td>
                  <td className="r">{fmt.pct(m.economy)}<div className="adm-cell-sub">meta {fmt.pct(m.economy_target_bp / 10000, 0)}</div></td>
                  <td className="r">{fmt.money(m.after_variable_cents)}<div className="adm-cell-sub">trava {fmt.money(fin.min_contribution_cents)}</div></td>
                  <td className="r adm-cell-sub">{fmt.money(m.published_cents)}</td>
                  <td><Badge tone={m.status.key === 'ideal' ? 'ok' : m.status.key === 'critical' ? 'danger' : m.status.key === 'unknown' ? '' : 'warn'}>{m.status.label}</Badge></td>
                </tr>
              ))}
            </tbody>
          </table>
          <div className="adm-cell-sub" style={{ marginTop: '0.3rem' }}>
            Só as modalidades ligadas na loja (Boxes e preços › Na loja). Os cartões acima usam a de maior desconto ({fin.modality?.label}), a de menor sobra.
          </div>
        </div>
      )}
      {fin.rule_price && fin.rule_price.closes === false && (
        <div className="adm-callout adm-callout--warn" style={{ marginTop: '0.6rem' }}>
          Não fecha a trava de {fmt.money(fin.rule_price.rule.min_contribution_cents)} por caixa: precisa valer {fmt.money(fin.rule_price.store_value_needed_cents)} na loja pelo mesmo custo, ou custar {fmt.money(fin.rule_price.cost_reduction_needed_cents)} a menos.
        </div>
      )}
      {fin.planned && fin.current_view === 'planned' && (
        <p className="adm-cell-sub" style={{ margin: '0.5rem 0 0' }}>
          Estimada (média simples): custo {fmt.money(fin.estimated.cost_cents)}, valor na loja {fmt.money(fin.estimated.store_value_cents)},
          {' '}{fin.estimated.evaluation.status.label}.
        </p>
      )}
      {fin.alerts.map((al) => (
        <div key={al.text} className={`adm-callout${al.level === 'danger' ? ' adm-callout--danger' : al.level === 'warn' ? ' adm-callout--warn' : ''}`} style={{ marginTop: '0.4rem' }}>{al.text}</div>
      ))}
      {fin.exclusive_box_products.length > 0 && (
        <p className="adm-cell-sub" style={{ margin: '0.5rem 0 0' }}>Exclusivos do box (sem preço na loja): {fin.exclusive_box_products.join(', ')}.</p>
      )}
    </div>
  );
}
