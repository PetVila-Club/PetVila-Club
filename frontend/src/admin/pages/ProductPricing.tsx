import { useEffect, useMemo, useState } from 'react';
import {
  adminApi, type MemberShippingContext, type PriceProposalData, type ProductPricingList, type ProductPricingRow, type ProductSimulation, useAdminApi,
} from '../api';
import { Badge, Btn, Card, Drawer, ErrorBox, Field, fmt, Kpi, Loading, MoneyInput, PageHeader, useAction, useAdmin } from '../ui';
import { MemberDiscountCard } from './MemberDiscount';

// Precificação de produtos da loja (PDR Financeiro, etapa 4). Só calcula: o preço muda pelo cadastro do produto
// ou por uma proposta de preço que o gestor aprova e publica.

const LEVEL: Record<string, { tone: 'ok' | 'warn' | 'danger'; label: string }> = {
  ok: { tone: 'ok', label: 'Na meta' }, warn: { tone: 'warn', label: 'Abaixo da meta' }, danger: { tone: 'danger', label: 'Crítico' },
  nodata: { tone: 'warn', label: 'Informação insuficiente' },
};
const BELOW_LABEL: Record<string, string> = { price_cents: 'público', member_price_cents: 'membro', promo_price_cents: 'promoção', recurring: 'recorrente' };
const PRICE_LABEL: Record<string, string> = {
  price_cents: 'Preço público', member_price_cents: 'Preço de membro', promo_price_cents: 'Preço promocional',
  min_price_cents: 'Preço mínimo', promo_starts_at: 'Promoção a partir de', promo_ends_at: 'Promoção até',
};

function Margin({ v, target }: { v: number | null | undefined; target: number }) {
  if (v === null || v === undefined) return <span className="adm-cell-sub">—</span>;
  const tone = v < 0 ? 'danger' : v * 10000 < target ? 'warn' : '';
  return tone ? <Badge tone={tone}>{fmt.pct(v)}</Badge> : <span className="adm-cell-sub">{fmt.pct(v)}</span>;
}

const FREIGHT_SOURCE = {
  orders: 'média dos pedidos pagos dos últimos 90 dias', reserve: 'frete de reserva, até haver 5 pedidos pagos',
  limit: 'o limite da regra, até haver 5 pedidos pagos', simulated: 'simulação',
};
const units = (n: number) => String(Math.round(n * 10) / 10).replace('.', ',');

/** Regra e frete usados na conta do assinante, com aviso quando a regra está desligada. */
function FreightRules({ ctx }: { ctx: MemberShippingContext }) {
  return (
    <>
      {ctx.rules.map((r) => (
        <div key={r.id ?? 'sim'} className="adm-cell-sub">
          {r.name && <><strong>{r.name}</strong> {!r.live && <Badge tone="warn">desligada</Badge>} · </>}
          frete por pedido: <strong>{fmt.money(r.shipping_cents)}</strong> ({FREIGHT_SOURCE[r.source]})
          {r.min_merchandise_cents > 0 && <> · pedido a partir de {fmt.money(r.min_merchandise_cents)}</>}
          {!r.members_only && <> · vale também para quem não assina</>}
        </div>
      ))}
      {ctx.registered_cents > 0 && <div className="adm-cell-sub">Custos já tem {fmt.money(ctx.registered_cents)} de frete por pedido; aqui só entra o que passar disso.</div>}
    </>
  );
}

export default function ProductPricing() {
  const [filters, setFilters] = useState({ q: '', category: '', brand: '', supplier: '', level: '', inactive: '1', payment_method: 'CREDIT_CARD', box: '', shipping_rule: '', items_per_order: '' });
  const qs = new URLSearchParams(Object.entries(filters).filter(([, v]) => v)).toString();
  const { data, error, reload, loading } = useAdminApi<ProductPricingList>(`/admin/pricing/products/?${qs}`);
  const proposals = useAdminApi<PriceProposalData[]>('/admin/pricing/proposals/');
  const [sim, setSim] = useState<ProductPricingRow | null>(null);
  const [targetsOpen, setTargetsOpen] = useState(false);
  const set = (k: keyof typeof filters, v: string) => setFilters((f) => ({ ...f, [k]: v }));
  const refresh = () => { reload(); proposals.reload(); };

  return (
    <div>
      <PageHeader title="Precificação de produtos"
        subtitle="Margem de cada produto da loja no preço público, de membro e promocional, comparada com a meta da categoria. Para mudar um preço, simule e envie uma proposta: o gestor aprova e publica."
        actions={data && <Btn onClick={() => setTargetsOpen(true)}>Metas de margem</Btn>} />
      {error && <ErrorBox error={error} retry={reload} />}
      {!data ? <Loading /> : (
        <div style={{ opacity: loading ? 0.6 : 1 }}>
          <div className="adm-grid adm-grid--kpi">
            <Kpi label="Produtos" value={fmt.num(data.summary.skus)} hint={`meta padrão ${fmt.pct(data.targets.target_bp / 10000, 0)} · mínimo ${fmt.pct(data.targets.min_bp / 10000, 0)}`} />
            <Kpi label="Críticos" value={fmt.num(data.summary.danger)} hint="abaixo do custo, da margem mínima ou do piso" tone={data.summary.danger ? 'danger' : 'ok'} />
            <Kpi label="Abaixo da meta" value={fmt.num(data.summary.warn)} hint="preço público" tone={data.summary.warn ? 'warn' : 'ok'} />
            <Kpi label="Propostas abertas" value={fmt.num(data.summary.pending)} hint={`${data.summary.promo} em promoção · ${data.summary.without_cost} sem custo${data.summary.below_cost ? ` · ${data.summary.below_cost} abaixo do custo` : ''}`} />
            <Kpi label="Produtos dos boxes" value={fmt.num(data.summary.in_boxes ?? 0)} hint="entram em algum box; o preço segue a margem da categoria" />
          </div>

          <MemberDiscountCard currentBp={data.member_discount_bp} onChanged={refresh} />

          <ProposalsCard list={proposals.data ?? []} onChanged={refresh} />

          <Card className="adm-section" title="Assinante com frete grátis"
            subtitle="Quanto sobra quando o assinante compra avulso e a PetVila paga o frete. O frete do pedido é dividido pelos produtos do pedido. Mudar aqui só muda a conta; as regras ficam em Configurações › Frete.">
            <div className="adm-form">
              <Field label="Regra de frete grátis" hint="Usada só nesta conta."><select value={filters.shipping_rule} onChange={(e) => set('shipping_rule', e.target.value)}>
                <option value="">{data.member_shipping.options.some((o) => o.live) ? 'As que estão ligadas' : 'Automática (nenhuma ligada)'}</option>
                {data.member_shipping.options.map((o) => <option key={o.id} value={o.id}>{o.name}{o.live ? '' : ' (desligada)'}</option>)}
              </select></Field>
              <Field label="Produtos por pedido" hint={filters.items_per_order ? 'Simulação: divide também os outros custos por pedido da lista.' : data.items_per_order_note}>
                <select value={filters.items_per_order} onChange={(e) => set('items_per_order', e.target.value)}>
                  <option value="">Média real</option>{[1, 2, 3, 4, 5, 6, 8, 10].map((n) => <option key={n} value={n}>{n}</option>)}
                </select></Field>
            </div>
            <div style={{ marginTop: '0.6rem' }}>
              {data.member_shipping.rules.length ? <>
                <FreightRules ctx={data.member_shipping} />
                <div style={{ marginTop: '0.5rem' }}>
                  {data.summary.member_shipping_loss > 0
                    ? <><Badge tone="danger">{fmt.num(data.summary.member_shipping_loss)} com prejuízo</Badge> dos {fmt.num(data.summary.skus)} produtos da lista, no pedido médio. <Btn size="sm" variant="ghost" onClick={() => set('level', 'member_shipping_loss')}>Ver só eles</Btn></>
                    : <Badge tone="ok">Nenhum produto com prejuízo no pedido médio</Badge>}
                </div></>
                : <div className="adm-cell-sub">Nenhuma regra de frete grátis vale para o assinante. Escolha uma regra para simular, ou crie em Configurações › Frete.</div>}
              {data.member_shipping.rules.length > 0 && !data.member_shipping.live && (
                <div className="adm-callout adm-callout--warn" style={{ marginTop: '0.5rem' }}>Esta regra está desligada: hoje o assinante paga o frete. A conta mostra como fica se você ligar.</div>)}
            </div>
          </Card>

          <Card className="adm-section" flush title="Produtos"
            subtitle={`Custos por pedido divididos por ${String(data.items_per_order).replace('.', ',')} produto(s) por pedido (${data.items_per_order_note}).`}>
            <div className="adm-row" style={{ padding: '0.8rem 1rem', gap: '0.5rem', flexWrap: 'wrap' }}>
              <input placeholder="Buscar produto ou SKU" value={filters.q} onChange={(e) => set('q', e.target.value)} style={{ minWidth: 200 }} />
              <select value={filters.category} onChange={(e) => set('category', e.target.value)} aria-label="Categoria">
                <option value="">Todas as categorias</option>
                {data.categories.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
              </select>
              <select value={filters.brand} onChange={(e) => set('brand', e.target.value)} aria-label="Marca">
                <option value="">Todas as marcas</option>{data.brands.map((b) => <option key={b}>{b}</option>)}
              </select>
              <select value={filters.supplier} onChange={(e) => set('supplier', e.target.value)} aria-label="Fornecedor">
                <option value="">Todos os fornecedores</option>{data.suppliers.map((b) => <option key={b}>{b}</option>)}
              </select>
              <select value={filters.level} onChange={(e) => set('level', e.target.value)} aria-label="Situação">
                <option value="">Todas as situações</option><option value="warn">Abaixo da meta ou crítico</option><option value="danger">Só críticos</option>
                <option value="below_cost">Preço abaixo do custo</option><option value="nodata">Sem custo cadastrado</option>
                <option value="member_shipping_loss">Prejuízo com frete grátis</option>
              </select>
              <select value={filters.box} onChange={(e) => set('box', e.target.value)} aria-label="Boxes">
                <option value="">Todos os produtos</option><option value="1">Produtos dos boxes</option>
              </select>
              <select value={filters.inactive} onChange={(e) => set('inactive', e.target.value)} aria-label="Situação do cadastro">
                <option value="1">Ativos e rascunhos</option><option value="">Só ativos</option>
              </select>
              <select value={filters.payment_method} onChange={(e) => set('payment_method', e.target.value)} aria-label="Meio de pagamento">
                <option value="CREDIT_CARD">Cartão de crédito</option><option value="PIX">Pix</option><option value="BOLETO">Boleto</option>
              </select>
            </div>
            <div className="adm-table-wrap">
              <table className="adm-table">
                <thead><tr>
                  <th>Produto</th><th className="r">Custo</th><th className="r">Público</th><th className="r">Membro</th><th className="r">Membro c/ frete grátis</th><th className="r">Promoção</th>
                  <th className="r">Meta</th><th className="r">Preço p/ meta</th><th>Situação</th><th />
                </tr></thead>
                <tbody>
                  {data.rows.map((r) => (
                    <tr key={r.id}>
                      <td><div className="adm-cell-title">{r.name} {!r.is_active && <Badge tone="warn">rascunho</Badge>}
                        {r.exclusive === 'box' && <Badge tone="info">só no box</Badge>}{r.exclusive === 'members' && <Badge tone="info">só membros</Badge>}</div>
                        {r.box && <div className="adm-cell-sub">No {r.box.plans.join(', ')}</div>}
                        <div className="adm-cell-sub">{r.code} · {r.category}{r.brand ? ` · ${r.brand}` : ''}{r.supplier ? ` · ${r.supplier}` : ''}</div></td>
                      <td className="r">{r.cost_cents ? fmt.money(r.cost_cents) : <Badge tone="warn">sem custo</Badge>}</td>
                      <td className="r">{fmt.money(r.price_cents)}<div><Margin v={r.margins.price?.contribution} target={r.target_bp} /></div></td>
                      <td className="r">{r.member_price_cents ? <>{fmt.money(r.member_price_cents)}<div><Margin v={r.margins.member?.contribution} target={r.min_bp} /></div></> : <span className="adm-cell-sub">—</span>}
                        {data.member_discount_bp !== null && !r.member_price_auto && <div className="adm-cell-sub">à mão</div>}
                        {!!r.member_limited_by && <div className="adm-cell-sub">desconto limitado</div>}</td>
                      <td className="r">{r.member_shipping ? <>{fmt.money(r.member_shipping.average.contribution_cents)}
                        <div><Margin v={r.member_shipping.average.contribution} target={r.min_bp} /></div>
                        <div className="adm-cell-sub">frete −{fmt.money(r.member_shipping.average.shipping_cents)}</div>
                        {r.member_shipping.smallest.contribution_cents < r.member_shipping.average.contribution_cents
                          && <div className="adm-cell-sub">{r.member_shipping.smallest.order_units === 1 ? 'sozinho no pedido' : 'menor pedido'}: {fmt.money(r.member_shipping.smallest.contribution_cents)}</div>}</> : <span className="adm-cell-sub">—</span>}</td>
                      <td className="r">{r.promo_price_cents ? <>{fmt.money(r.promo_price_cents)}<div>{r.promo_active ? <Badge tone="info">valendo</Badge> : <span className="adm-cell-sub">fora do período</span>} <Margin v={r.margins.promo?.contribution} target={r.min_bp} /></div></> : <span className="adm-cell-sub">—</span>}</td>
                      <td className="r">{fmt.pct(r.target_bp / 10000, 0)}<div className="adm-cell-sub">{r.target_source === 'category' ? 'da categoria' : 'padrão'}</div></td>
                      <td className="r">{fmt.money(r.suggested_price_cents)}{r.floor_price_cents && <div className="adm-cell-sub">mín. {fmt.money(r.floor_price_cents)}</div>}</td>
                      <td>
                        <Badge tone={LEVEL[r.level].tone}>{LEVEL[r.level].label}</Badge>
                        {!!r.below_cost?.length && <div><Badge tone="danger">abaixo do custo: {r.below_cost.map((k) => BELOW_LABEL[k] ?? k).join(', ')}</Badge></div>}
                        {r.pending_proposal && <div><Badge tone="info">proposta aberta</Badge></div>}
                        {r.alerts.filter((a) => a.level !== 'info').slice(0, 2).map((a) => <div key={a.text} className="adm-cell-sub">{a.text}</div>)}
                      </td>
                      <td className="r"><Btn size="sm" onClick={() => setSim(r)}>Simular</Btn></td>
                    </tr>
                  ))}
                  {!data.rows.length && <tr><td colSpan={10} className="adm-cell-sub">Nenhum produto com esses filtros.</td></tr>}
                </tbody>
              </table>
            </div>
          </Card>
        </div>
      )}
      <SimulateDrawer row={sim} paymentMethod={filters.payment_method} shippingRule={filters.shipping_rule} itemsPerOrder={filters.items_per_order} onClose={() => setSim(null)} onSaved={() => { setSim(null); refresh(); }} />
      {data && <TargetsDrawer open={targetsOpen} data={data} onClose={() => setTargetsOpen(false)} onSaved={() => { setTargetsOpen(false); reload(); }} />}
    </div>
  );
}

function fmtValue(k: string, v: number | string | null | undefined) {
  if (v === null || v === undefined || v === '') return '—';
  if (k.endsWith('_at')) return new Date(String(v)).toLocaleString('pt-BR', { timeZone: 'America/Sao_Paulo', dateStyle: 'short', timeStyle: 'short' });
  return fmt.money(Number(v));
}

function ProposalsCard({ list, onChanged }: { list: PriceProposalData[]; onChanged: () => void }) {
  const { me } = useAdmin();
  const { busy, run } = useAction();
  const [showAll, setShowAll] = useState(false);
  const [sel, setSel] = useState<number[]>([]);
  const gestor = !!me?.roles.includes('gestor');
  const open = list.filter((p) => ['draft', 'in_review', 'approved'].includes(p.status));
  const shown = showAll ? list.slice(0, 30) : open;
  const selectable = gestor ? shown.filter((p) => ['draft', 'in_review', 'approved'].includes(p.status)).map((p) => p.id) : [];
  const picked = sel.filter((id) => selectable.includes(id));
  const allPicked = selectable.length > 0 && picked.length === selectable.length;
  const toggle = (id: number) => setSel((s) => (s.includes(id) ? s.filter((x) => x !== id) : [...s, id]));
  const bulk = () => run(async () => {
    const r = await adminApi.post<{ done: number[]; errors: Record<string, string> }>('/pricing/proposals/bulk/', { ids: picked, action: 'approve_publish' });
    setSel([]); onChanged();
    const failed = Object.entries(r.errors);
    if (failed.length) throw new Error(`${r.done.length} publicada(s). Não publicadas: ${failed.map(([id, msg]) => `#${id} ${msg}`).join(' · ')}`);
  }, 'Propostas aprovadas e publicadas');
  const act = (p: PriceProposalData, verb: string, label: string) => {
    let note = '';
    if (verb === 'reject') {
      note = window.prompt('Por que a proposta foi recusada?') || '';
      if (!note) return;
    }
    if (verb === 'approve' && p.allows_loss) {
      note = window.prompt('Esta proposta vende abaixo do custo. Por que você aprova?') || '';
      if (!note) return;
    }
    run(async () => { await adminApi.post(`/pricing/proposals/${p.id}/${verb}/`, { note }); onChanged(); }, label);
  };
  return (
    <Card className="adm-section" flush title="Propostas de preço"
      subtitle="O financeiro propõe; o gestor aprova e publica. Só ao publicar o preço muda na loja, e o antes e depois ficam no histórico."
      actions={<span className="adm-row" style={{ gap: '0.4rem' }}>
        {gestor && picked.length > 0 && <Btn size="sm" variant="primary" busy={busy} onClick={bulk}>Aprovar e publicar selecionadas ({picked.length})</Btn>}
        <Btn size="sm" variant="ghost" onClick={() => setShowAll(!showAll)}>{showAll ? 'Só as abertas' : 'Ver todas'}</Btn></span>}>
      {!shown.length ? <p className="adm-cell-sub" style={{ padding: '1rem' }}>{showAll ? 'Nenhuma proposta ainda.' : 'Nenhuma proposta aguardando.'}</p> : (
        <div className="adm-table-wrap">
          <table className="adm-table">
            <thead><tr>{gestor && <th style={{ width: 32 }}><input type="checkbox" aria-label="Selecionar todas" checked={allPicked} disabled={!selectable.length}
              onChange={() => setSel(allPicked ? [] : selectable)} /></th>}<th>Produto</th><th>Mudança</th><th>Justificativa</th><th>Situação</th><th /></tr></thead>
            <tbody>
              {shown.map((p) => (
                <tr key={p.id}>
                  {gestor && <td>{selectable.includes(p.id) && <input type="checkbox" aria-label={`Selecionar ${p.sku_name}`} checked={picked.includes(p.id)} onChange={() => toggle(p.id)} />}</td>}
                  <td><div className="adm-cell-title">{p.sku_name}</div><div className="adm-cell-sub">{p.sku_code} · por {p.created_by ?? '—'}</div></td>
                  <td>{Object.keys(p.proposed).filter((k) => p.proposed[k] !== p.current[k]).map((k) => (
                    <div key={k} className="adm-cell-sub">{PRICE_LABEL[k] ?? k}: {fmtValue(k, p.current[k])} → <strong>{fmtValue(k, p.proposed[k])}</strong></div>
                  ))}</td>
                  <td><div className="adm-cell-sub" style={{ maxWidth: 260 }}>{p.reason}</div>
                    {p.allows_loss && <div><Badge tone="danger">venda abaixo do custo</Badge><div className="adm-cell-sub" style={{ maxWidth: 260 }}>{p.loss_reason}</div></div>}
                    {p.decision_note && <div className="adm-cell-sub">Decisão: {p.decision_note}</div>}</td>
                  <td><Badge tone={p.status === 'published' ? 'ok' : p.status === 'rejected' ? 'danger' : p.status === 'archived' ? '' : 'info'}>{p.status_label}</Badge></td>
                  <td className="r">
                    <span className="adm-row" style={{ justifyContent: 'flex-end', gap: '0.3rem' }}>
                      {p.status === 'draft' && <Btn size="sm" busy={busy} onClick={() => act(p, 'review', 'Enviada para revisão')}>Enviar para revisão</Btn>}
                      {gestor && ['draft', 'in_review'].includes(p.status) && <Btn size="sm" busy={busy} onClick={() => act(p, 'approve', 'Proposta aprovada')}>Aprovar</Btn>}
                      {gestor && p.status === 'approved' && <Btn size="sm" variant="primary" busy={busy} onClick={() => act(p, 'publish', 'Preço publicado')}>Publicar</Btn>}
                      {gestor && ['draft', 'in_review', 'approved'].includes(p.status) && <Btn size="sm" variant="ghost" busy={busy} onClick={() => act(p, 'reject', 'Proposta recusada')}>Recusar</Btn>}
                      {!gestor && ['draft', 'in_review', 'approved'].includes(p.status) && <Btn size="sm" variant="ghost" busy={busy} onClick={() => act(p, 'archive', 'Proposta arquivada')}>Arquivar</Btn>}
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  );
}

type Vals = { price_cents: number | null; member_price_cents: number | null; promo_price_cents: number | null; min_price_cents: number | null;
  promo_starts_at: string | null; promo_ends_at: string | null };

function toLocal(iso: string | null | undefined) {
  if (!iso) return '';
  const d = new Date(iso); const p = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}T${p(d.getHours())}:${p(d.getMinutes())}`;
}

function SimulateDrawer({ row, paymentMethod, shippingRule, itemsPerOrder, onClose, onSaved }: { row: ProductPricingRow | null; paymentMethod: string;
  shippingRule: string; itemsPerOrder: string; onClose: () => void; onSaved: () => void }) {
  const { busy, run } = useAction();
  const [vals, setVals] = useState<Vals | null>(null);
  const [cost, setCost] = useState<number | null>(null);
  const [freight, setFreight] = useState<number | null>(null);
  const [perOrder, setPerOrder] = useState('');
  const [sim, setSim] = useState<ProductSimulation | null>(null);
  const [reason, setReason] = useState('');
  const [submit, setSubmit] = useState(true);
  const [allowLoss, setAllowLoss] = useState(false);
  const [lossReason, setLossReason] = useState('');
  const [loadedFor, setLoadedFor] = useState<number | null>(null);
  if (row && loadedFor !== row.id) {
    setLoadedFor(row.id);
    setVals({ price_cents: row.price_cents, member_price_cents: row.member_price_cents, promo_price_cents: row.promo_price_cents,
      min_price_cents: row.min_price_cents, promo_starts_at: row.promo_starts_at, promo_ends_at: row.promo_ends_at });
    setCost(row.cost_cents); setReason(''); setSim(null); setAllowLoss(false); setLossReason('');
    setFreight(null); setPerOrder(itemsPerOrder);
  }
  const body = useMemo(() => vals && ({ ...vals, cost_cents: cost, payment_method: paymentMethod, allow_loss: allowLoss,
    shipping_rule: shippingRule, shipping_cents: freight, items_per_order: perOrder || null }), [vals, cost, paymentMethod, allowLoss, shippingRule, freight, perOrder]);
  const loss = !!sim?.below_cost?.length;
  useEffect(() => {
    if (!row || !body) return;
    let alive = true;
    const t = setTimeout(() => {
      adminApi.post<ProductSimulation>(`/pricing/products/${row.id}/simulate/`, body).then((d) => { if (alive) setSim(d); }).catch(() => undefined);
    }, 250);
    return () => { alive = false; clearTimeout(t); };
  }, [row, body]);
  const set = (k: keyof Vals, v: number | string | null) => setVals((cur) => (cur ? { ...cur, [k]: v } : cur));
  const changed = !!(row && vals && (Object.keys(vals) as (keyof Vals)[]).some((k) => (vals[k] ?? null) !== ((row as unknown as Vals)[k] ?? null)));
  const save = () => row && vals && run(async () => {
    await adminApi.post('/pricing/proposals/', { sku: row.id, ...vals, reason, submit, allow_loss: loss && allowLoss, loss_reason: loss && allowLoss ? lossReason : '' });
    setLoadedFor(null); onSaved();
  }, submit ? 'Proposta enviada para revisão' : 'Proposta salva em rascunho');

  return (
    <Drawer open={!!row} wide title={row ? `Simular preço · ${row.name}` : ''} onClose={() => { setLoadedFor(null); onClose(); }}
      footer={<><Btn onClick={onClose}>Fechar</Btn><Btn variant="primary" busy={busy} disabled={!changed || !reason.trim() || !!sim?.errors.length || (loss && allowLoss && !lossReason.trim())} onClick={save}>Enviar proposta</Btn></>}>
      {row && vals && (
        <>
          <div className="adm-form">
            <Field label="Preço público"><MoneyInput value={vals.price_cents} onChange={(v) => set('price_cents', v)} /></Field>
            {row.member_discount_bp !== null && row.member_price_auto
              ? <Field label="Preço de membro" hint={`Automático: ${(row.member_discount_bp / 100).toLocaleString('pt-BR')}% abaixo do público.`}>
                <input disabled readOnly value={sim?.values.member_price_cents ? fmt.money(Number(sim.values.member_price_cents)) : 'Sem desconto'} /></Field>
              : <Field label="Preço de membro"><MoneyInput value={vals.member_price_cents} onChange={(v) => set('member_price_cents', v)} /></Field>}
            <Field label="Preço promocional"><MoneyInput value={vals.promo_price_cents} onChange={(v) => set('promo_price_cents', v)} /></Field>
            <Field label="Preço mínimo (piso)"><MoneyInput value={vals.min_price_cents} onChange={(v) => set('min_price_cents', v)} /></Field>
            <Field label="Promoção de"><input type="datetime-local" value={toLocal(vals.promo_starts_at)} onChange={(e) => set('promo_starts_at', e.target.value ? new Date(e.target.value).toISOString() : null)} /></Field>
            <Field label="Promoção até"><input type="datetime-local" value={toLocal(vals.promo_ends_at)} onChange={(e) => set('promo_ends_at', e.target.value ? new Date(e.target.value).toISOString() : null)} /></Field>
            <Field label="Custo do produto (simulação)" hint="Só para o cálculo. O custo do cadastro não muda."><MoneyInput value={cost} onChange={setCost} /></Field>
          </div>
          {sim && (
            <>
              <p style={{ margin: '0.8rem 0' }}>
                Meta {fmt.pct(sim.targets.target_bp / 10000, 0)} ({sim.targets.source === 'category' ? 'da categoria' : 'padrão da loja'}): preço sugerido <strong>{fmt.money(sim.suggested_price_cents)}</strong>.
                {' '}Margem mínima {fmt.pct(sim.targets.min_bp / 10000, 0)}: não vender abaixo de <strong>{fmt.money(sim.floor_price_cents)}</strong>.
                {sim.suggested_price_cents && <> <Btn size="sm" onClick={() => set('price_cents', sim.suggested_price_cents)}>Usar sugerido</Btn></>}
              </p>
              {(sim.boxes ?? []).map((b) => (
                <div key={b.plan} className="adm-callout" style={{ marginBottom: '0.4rem' }}>
                  <strong>{b.plan}</strong>, com estes preços: comprando avulso, os produtos do box saem {fmt.money(b.avulso_total_cents)}
                  {' '}({fmt.money(b.public_total_cents)} no preço público + {fmt.money(b.shipping_cents)} de frete); para o membro, {fmt.money(b.store_total_cents)}.
                  {' '}O box {b.box_price_label ? `${b.box_price_label} ` : ''}sai por {fmt.money(b.box_price_cents)}. Só para consulta: o preço do produto segue a margem.
                </div>
              ))}
              {sim.errors.map((e) => <div key={e} className="adm-callout adm-callout--danger" style={{ marginBottom: '0.4rem' }}>{e}</div>)}
              {(sim.warnings ?? []).map((w) => <div key={w} className="adm-callout adm-callout--warn" style={{ marginBottom: '0.4rem' }}>{w}</div>)}
              {loss && (
                <div className="adm-callout adm-callout--danger" style={{ marginBottom: '0.4rem' }}>
                  <label><input type="checkbox" checked={allowLoss} onChange={(e) => setAllowLoss(e.target.checked)} /> <strong>Venda abaixo do custo (campanha)</strong></label>
                  <div className="adm-cell-sub">{sim.below_cost!.map((b) => `${b.label}: ${fmt.money(b.price_cents)}`).join(' · ')} · custo {fmt.money(sim.cost_cents)}.
                    {' '}Só vale com justificativa e aprovação do gestor, e fica registrado na auditoria.</div>
                  {allowLoss && <input style={{ marginTop: '0.4rem', width: '100%' }} value={lossReason} onChange={(e) => setLossReason(e.target.value)}
                    placeholder="Por que vender abaixo do custo? Ex.: campanha de aquisição de dezembro, até 31/12" />}
                </div>
              )}
              <div className="adm-table-wrap">
                <table className="adm-table">
                  <thead><tr><th>Por unidade</th>{sim.points.map((p) => <th key={p.key} className="r">{p.label}</th>)}</tr></thead>
                  <tbody>
                    <tr className="is-total"><td>Preço</td>{sim.points.map((p) => <td key={p.key} className="r">{fmt.money(p.price_cents)}{sim.current[p.key] !== undefined && sim.current[p.key] !== p.price_cents && <div className="adm-cell-sub">hoje {fmt.money(sim.current[p.key])}</div>}</td>)}</tr>
                    <tr><td style={{ paddingLeft: '1.6rem' }}>(−) Custo do produto</td>{sim.points.map((p) => <td key={p.key} className="r">{fmt.money(-p.breakdown.product_cost_cents)}</td>)}</tr>
                    <tr className="is-total"><td>Margem bruta</td>{sim.points.map((p) => <td key={p.key} className="r">{fmt.money(p.breakdown.gross_margin_cents)}<div className="adm-cell-sub">{fmt.pct(p.breakdown.gross_margin)}</div></td>)}</tr>
                    {Object.keys(sim.points[0]?.breakdown.variable_costs ?? {}).map((k) => (
                      <tr key={k}><td style={{ paddingLeft: '1.6rem' }}>(−) {k}{sim.points[0].breakdown.estimated.includes(k) && <> <Badge tone="info">estimado</Badge></>}</td>
                        {sim.points.map((p) => <td key={p.key} className="r">{fmt.money(-(p.breakdown.variable_costs[k] ?? 0))}</td>)}</tr>
                    ))}
                    <tr className="is-total"><td>Margem após custos variáveis</td>{sim.points.map((p) => <td key={p.key} className="r">{fmt.money(p.breakdown.contribution_cents)}<div><Margin v={p.breakdown.contribution_margin} target={p.key === 'price' ? sim.targets.target_bp : sim.targets.min_bp} /></div></td>)}</tr>
                  </tbody>
                </table>
              </div>
              <h4 style={{ margin: '1.1rem 0 0.3rem' }}>Assinante com frete grátis</h4>
              <div className="adm-form" style={{ marginBottom: '0.6rem' }}>
                <Field label="Frete do pedido (simulação)" hint="Vazio usa o frete da regra."><MoneyInput value={freight} onChange={setFreight} /></Field>
                <Field label="Produtos no pedido (simulação)" hint={`Agora: ${units(sim.items_per_order)}. Vale para a simulação toda.`}>
                  <select value={perOrder} onChange={(e) => setPerOrder(e.target.value)}>
                    <option value="">Média real</option>{[1, 2, 3, 4, 5, 6, 8, 10].map((n) => <option key={n} value={n}>{n}</option>)}
                  </select></Field>
              </div>
              <FreightRules ctx={sim.member_shipping} />
              {!sim.member_shipping_points.length ? <p className="adm-note">{sim.cost_cents ? 'Sem regra de frete grátis para o assinante. Digite um frete para simular.' : 'Cadastre o custo para ver a margem.'}</p> : (
                <div className="adm-table-wrap" style={{ marginTop: '0.5rem' }}>
                  <table className="adm-table">
                    <thead><tr><th>Por unidade</th>{sim.member_shipping_points.map((p) => <th key={p.key} className="r">{p.label}</th>)}</tr></thead>
                    <tbody>
                      <tr><td>Preço</td>{sim.member_shipping_points.map((p) => <td key={p.key} className="r">{fmt.money(p.price_cents)}</td>)}</tr>
                      {([['average', 'Sobra no pedido médio'], ['smallest', 'Sobra no menor pedido com frete grátis']] as const).map(([k, label]) => (
                        <tr key={k} className="is-total"><td>{label}</td>{sim.member_shipping_points.map((p) => (
                          <td key={p.key} className="r">{fmt.money(p[k].contribution_cents)}<div><Margin v={p[k].contribution} target={sim.targets.min_bp} /></div>
                            <div className="adm-cell-sub">frete −{fmt.money(p[k].shipping_cents)} · {units(p[k].order_units)} un. no pedido</div></td>))}</tr>
                      ))}
                      <tr><td>Menor preço que mantém a margem mínima (pedido médio)</td>{sim.member_shipping_points.map((p) => <td key={p.key} className="r">{fmt.money(p.min_price_cents)}</td>)}</tr>
                    </tbody>
                  </table>
                </div>
              )}
              {sim.points[0]?.breakdown.missing.length > 0 && <p className="adm-note">Custos não cadastrados: {sim.points[0].breakdown.missing.join(', ')}.</p>}
            </>
          )}
          <div className="adm-form" style={{ marginTop: '1rem' }}>
            <Field label="Justificativa da proposta" wide><input value={reason} onChange={(e) => setReason(e.target.value)} placeholder="Ex.: fornecedor reajustou o custo em 8%" /></Field>
            <Field label="Fluxo" wide><label><input type="checkbox" checked={submit} onChange={(e) => setSubmit(e.target.checked)} /> Enviar direto para revisão do gestor</label></Field>
          </div>
        </>
      )}
    </Drawer>
  );
}

function TargetsDrawer({ open, data, onClose, onSaved }: { open: boolean; data: ProductPricingList; onClose: () => void; onSaved: () => void }) {
  const { busy, run } = useAction();
  const [t, setT] = useState(data.targets.target_bp / 100);
  const [m, setM] = useState(data.targets.min_bp / 100);
  const [cats, setCats] = useState<Record<number, { t: string; m: string; d: string }>>({});
  const [reason, setReason] = useState('');
  const [wasOpen, setWasOpen] = useState(false);
  if (open !== wasOpen) {
    setWasOpen(open);
    if (open) {
      setT(data.targets.target_bp / 100); setM(data.targets.min_bp / 100); setReason('');
      setCats(Object.fromEntries(data.categories.map((c) => [c.id, {
        t: c.margin_target_bp === null ? '' : String(c.margin_target_bp / 100), m: c.margin_min_bp === null ? '' : String(c.margin_min_bp / 100),
        d: c.member_discount_bp === null || c.member_discount_bp === undefined ? '' : String(c.member_discount_bp / 100) }])));
    }
  }
  const bp = (v: string) => (v === '' ? null : Math.round(Number(v) * 100));
  const save = () => run(async () => {
    await adminApi.post('/pricing/products/', {
      target_bp: Math.round(t * 100), min_bp: Math.round(m * 100), reason,
      categories: Object.entries(cats).map(([id, v]) => ({ id: Number(id), margin_target_bp: bp(v.t), margin_min_bp: bp(v.m), member_discount_bp: bp(v.d) })),
    });
    onSaved();
  }, 'Metas salvas');
  return (
    <Drawer open={open} wide title="Metas de margem da loja" onClose={onClose}
      footer={<><Btn onClick={onClose}>Cancelar</Btn><Btn variant="primary" busy={busy} disabled={m > t} onClick={save}>Salvar</Btn></>}>
      <p className="adm-note">Margem após custos variáveis. A meta vale para o preço público; a mínima vale para todos os preços (membro e promoção) e define o preço mínimo sustentável. Categoria em branco usa o padrão. O desconto de membro em branco usa o da loja (botão Desconto de membro); preenchido, vale só para a categoria. Preço abaixo do custo nunca é aceito na edição direta.</p>
      <div className="adm-form">
        <Field label="Meta padrão"><span className="adm-input-affix adm-input-affix--end"><input type="number" step="0.5" value={t} onChange={(e) => setT(Number(e.target.value))} /><span>%</span></span></Field>
        <Field label="Mínima padrão"><span className="adm-input-affix adm-input-affix--end"><input type="number" step="0.5" value={m} onChange={(e) => setM(Number(e.target.value))} /><span>%</span></span></Field>
      </div>
      <table className="adm-table" style={{ marginTop: '1rem' }}>
        <thead><tr><th>Categoria</th><th className="r">Meta (%)</th><th className="r">Mínima (%)</th><th className="r">Desconto de membro (%)</th></tr></thead>
        <tbody>
          {data.categories.map((c) => (
            <tr key={c.id}>
              <td>{c.name}<div className="adm-cell-sub">{c.skus} SKU{c.skus === 1 ? '' : 's'}</div></td>
              <td className="r"><input type="number" step="0.5" style={{ width: 90 }} placeholder={String(t)} value={cats[c.id]?.t ?? ''} onChange={(e) => setCats((x) => ({ ...x, [c.id]: { ...x[c.id], t: e.target.value } }))} /></td>
              <td className="r"><input type="number" step="0.5" style={{ width: 90 }} placeholder={String(m)} value={cats[c.id]?.m ?? ''} onChange={(e) => setCats((x) => ({ ...x, [c.id]: { ...x[c.id], m: e.target.value } }))} /></td>
              <td className="r"><input type="number" step="0.5" style={{ width: 90 }} placeholder={c.inherited_member_discount_bp != null ? String(c.inherited_member_discount_bp / 100) : data.member_discount_bp !== null ? String(data.member_discount_bp / 100) : '—'} value={cats[c.id]?.d ?? ''} onChange={(e) => setCats((x) => ({ ...x, [c.id]: { ...x[c.id], d: e.target.value } }))} /></td>
            </tr>
          ))}
        </tbody>
      </table>
      <div className="adm-form" style={{ marginTop: '1rem' }}>
        <Field label="Justificativa" hint="Fica na auditoria." wide><input value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
      </div>
    </Drawer>
  );
}
