import { Link } from 'react-router-dom';
import { useState } from 'react';
import { adminApi, type AdminPlan, type OfferRow, type PlanEconomics, useAdminApi } from '../api';
import { boxColor } from '../charts';
import BoxStockDrawer from './BoxStockDrawer';
import { grams } from './MelhorEnvio';
import SlotsDrawer from './SlotsDrawer';
import { Badge, Btn, Card, Drawer, ErrorBox, Field, fmt, Loading, MarginBar, MoneyInput, PageHeader, statusTone, useAction, useAdmin } from '../ui';

const MODALITIES = [1, 3, 6, 12];
const LABEL: Record<number, string> = { 1: 'Mensal', 3: 'Trimestral', 6: 'Semestral', 12: 'Anual' };

export default function Plans() {
  const { me } = useAdmin();
  const { data, error, reload } = useAdminApi<AdminPlan[]>('/admin/plans/');
  const [editPlan, setEditPlan] = useState<AdminPlan | null>(null);
  const [priceFor, setPriceFor] = useState<AdminPlan | null>(null);
  const [slotsFor, setSlotsFor] = useState<number | null>(null);
  const [stockFor, setStockFor] = useState<number | null>(null);
  const { busy, run } = useAction();
  const gestor = me.can.plans_edit;

  const offerAction = (o: OfferRow, verb: 'approve' | 'publish' | 'archive') => {
    let note = '';
    if (verb === 'approve') {
      note = window.prompt('Registre a aprovação: quem decidiu e onde (ex.: "Felipe, reunião 02/12").') || '';
      if (!note) return;
    }
    if (verb === 'publish' && !window.confirm(`Publicar a oferta v${o.version}? Ela passa a valer agora para novas assinaturas. Contratos fechados não mudam.`)) return;
    if (verb === 'archive' && !window.confirm(`Arquivar a oferta v${o.version}?`)) return;
    run(async () => { await adminApi.post(`/offers/${o.id}/${verb}/`, { note }); reload(); },
      verb === 'approve' ? 'Oferta aprovada' : verb === 'publish' ? 'Oferta publicada' : 'Oferta arquivada');
  };

  const toggleModality = (p: AdminPlan, m: number) => {
    const hidden = p.hidden_commitments.includes(m) ? p.hidden_commitments.filter((x) => x !== m) : [...p.hidden_commitments, m];
    run(async () => { await adminApi.patch(`/plans/${p.id}/`, { hidden_commitments: hidden }); reload(); },
      p.hidden_commitments.includes(m) ? `${LABEL[m]} de volta na loja` : `${LABEL[m]} fora da loja`);
  };

  const compAction = (id: number, verb: 'submit' | 'approve' | 'publish' | 'clone') =>
    run(async () => { await adminApi.post(`/compositions/${id}/${verb}/`); reload(); },
      { submit: 'Enviada para revisão', approve: 'Composição aprovada', publish: 'Composição publicada', clone: 'Rascunho criado' }[verb]);

  return (
    <div>
      <PageHeader title="Boxes e preços"
        subtitle="Os três boxes do Club, a tabela de preços por modalidade, o teto de custo e a margem de cada um. Mudar preço cria uma nova versão da oferta, que precisa ser aprovada e publicada; contratos fechados não mudam."
        actions={<Link className="adm-btn adm-btn--sm" to="/admin/configuracoes/categorias">Categorias dos boxes</Link>} />
      {error ? <ErrorBox error={error} retry={reload} /> : !data ? <Loading /> : (
        <div className="adm-grid adm-grid--3">
          {data.map((p, i) => {
            const current = p.offers.find((o) => o.id === p.current_offer_id);
            const pending = p.offers.filter((o) => o.status === 'draft' || o.status === 'in_review' || o.status === 'approved');
            const econ = p.economics;
            const comp = p.compositions[0];
            return (
              <Card key={p.id} title={<><span className="adm-box-dot" style={{ background: boxColor(p.code, i) }} />{p.name}</>}
                subtitle={p.tagline} actions={<>{p.highlight && <Badge tone="info">Destaque</Badge>}{!p.is_active && <Badge tone="danger">Inativo</Badge>}</>}>
                <div className="adm-list" style={{ marginBottom: '0.75rem' }}>
                  <div className="adm-list__item"><span>Assinantes ativos</span><strong className="adm-num">{p.active_subscriptions}</strong></div>
                  <div className="adm-list__item"><span>Teto de custo por box</span><strong className="adm-num">{fmt.money(p.max_cost_cents)}</strong></div>
                  {econ && <div className="adm-list__item"><span>Custo médio real</span><strong className="adm-num">{econ.avg_real_cost_cents !== null ? fmt.money(econ.avg_real_cost_cents) : 'sem kits fechados'}</strong></div>}
                  {p.stock && <div className="adm-list__item"><span>Custo pelo estoque</span><strong className="adm-num">{fmt.money(p.stock.estimated_cost_cents)}</strong></div>}
                  <div className="adm-list__item"><span>Peso da caixa vazia</span>
                    <strong className="adm-num">{p.box_weight_g ? grams(p.box_weight_g) : <Badge tone="warn">não cadastrado</Badge>}</strong></div>
                  {p.stock?.items_weight_g ? <div className="adm-list__item"><span>{p.box_weight_g ? 'Peso estimado do envio' : 'Peso estimado dos itens'}</span>
                    <strong className="adm-num" title={`Caixa ${grams(p.box_weight_g ?? 0)} + itens ${grams(p.stock.items_weight_g)} (média dos produtos escolhidos)`}>
                      {grams((p.box_weight_g ?? 0) + p.stock.items_weight_g)}</strong></div> : null}
                  {p.stock && <div className="adm-list__item"><span>Boxes possíveis com o estoque</span>
                    <strong className="adm-num">{p.stock.boxes_possible ? `${fmt.num(p.stock.boxes_possible)}${p.stock.fill?.boxes_limit_reached ? ' ou mais' : ''}` : <Badge tone="danger">0</Badge>}</strong></div>}
                  {p.stock?.fill && <div className="adm-list__item"><span>Itens valem na loja pelo menos</span><strong className="adm-num">{fmt.money(p.stock.fill.target_cents)}</strong></div>}
                </div>
                {p.stock && (
                  <div className="adm-row" style={{ marginBottom: '0.75rem' }}>
                    <Btn size="sm" variant="primary" onClick={() => setStockFor(p.stock!.composition_id)}>Montar com o estoque</Btn>
                    {p.stock.bottleneck && <span className="adm-cell-sub">Vaga que limita: {p.stock.bottleneck}</span>}
                  </div>
                )}
                <div className="adm-plan-card__price">
                  {MODALITIES.map((m) => {
                    const price = current?.prices.find((x) => x.commitment_months === m)?.price_cents;
                    const e = econ?.prices.find((x) => x.commitment_months === m);
                    const off = p.hidden_commitments.includes(m);
                    return (
                      <div key={m} className={`adm-price-cell${off ? ' adm-price-cell--off' : ''}`}>
                        <span>{LABEL[m]}</span>
                        <strong>{price ? fmt.money(price) : '—'}</strong>
                        {e && <MarginBar value={e.margin} target={boxTarget(econ)} />}
                        {price ? (
                          <label className="adm-check adm-price-cell__toggle" title="Mostrar esta modalidade na página do box e no checkout">
                            <input type="checkbox" checked={!off} disabled={!gestor || busy} onChange={() => toggleModality(p, m)} />
                            {off ? 'Fora da loja' : 'Na loja'}
                          </label>
                        ) : null}
                      </div>
                    );
                  })}
                </div>
                <p className="adm-note" style={{ margin: '0.5rem 0 0.75rem' }}>
                  {current ? `Oferta v${current.version} publicada em ${fmt.date(current.valid_from)}.` : 'Sem oferta publicada.'} Margem de contribuição teórica por box.
                  {' '}Desmarque “Na loja” para tirar a modalidade da página do box e do checkout; quem já assinou nela não muda.
                </p>

                {pending.length > 0 && (
                  <div className="adm-sub-card" style={{ marginBottom: '0.75rem' }}>
                    <strong>Ofertas aguardando</strong>
                    {pending.map((o) => (
                      <div key={o.id} className="adm-list__item">
                        <div><Badge tone={statusTone(o.status)}>v{o.version} · {o.status_label}</Badge>
                          <div className="adm-cell-sub">{o.prices.map((x) => `${x.label.split(' ')[0]} ${fmt.money(x.price_cents)}`).join(' · ')}</div></div>
                        {gestor && <div className="adm-row">
                          {(o.status === 'draft' || o.status === 'in_review') && <Btn size="sm" busy={busy} onClick={() => offerAction(o, 'approve')}>Aprovar</Btn>}
                          {o.status === 'approved' && <Btn size="sm" variant="primary" busy={busy} onClick={() => offerAction(o, 'publish')}>Publicar</Btn>}
                          <Btn size="sm" variant="ghost" onClick={() => offerAction(o, 'archive')}>Arquivar</Btn>
                        </div>}
                      </div>
                    ))}
                  </div>
                )}

                {comp && (
                  <div className="adm-sub-card" style={{ marginBottom: '0.75rem' }}>
                    <div className="adm-row" style={{ justifyContent: 'space-between' }}>
                      <strong>Composição v{comp.version}</strong><Badge tone={statusTone(comp.status)}>{comp.status_label}</Badge>
                    </div>
                    <ul style={{ margin: 0, paddingLeft: '1rem', fontSize: '0.85rem', color: 'var(--a-ink-2)' }}>
                      {comp.lines.map((l) => <li key={l.label}>{p.stock?.fill ? l.label : `${l.quantity} × ${l.label}`}</li>)}
                    </ul>
                    <div className="adm-row">
                      {comp.status === 'draft' && <Btn size="sm" onClick={() => compAction(comp.id, 'submit')}>Enviar para revisão</Btn>}
                      {(comp.status === 'draft' || comp.status === 'in_review') && <Btn size="sm" onClick={() => compAction(comp.id, 'approve')}>Aprovar</Btn>}
                      {comp.status === 'approved' && gestor && <Btn size="sm" variant="primary" onClick={() => compAction(comp.id, 'publish')}>Publicar</Btn>}
                      {comp.status === 'published' && <Btn size="sm" onClick={() => compAction(comp.id, 'clone')}>Criar rascunho para editar</Btn>}
                      <Btn size="sm" variant="ghost" onClick={() => setSlotsFor(comp.id)}>{comp.status === 'draft' ? 'Editar vagas' : 'Ver vagas'}</Btn>
                      {comp.status === 'draft' && <Btn size="sm" variant="ghost" onClick={() => setStockFor(comp.id)}>Produtos do estoque</Btn>}
                    </div>
                  </div>
                )}

                {gestor && (
                  <div className="adm-row">
                    <Btn size="sm" variant="primary" onClick={() => setPriceFor(p)}>Nova tabela de preços</Btn>
                    <Btn size="sm" onClick={() => setEditPlan(p)}>Editar box</Btn>
                  </div>
                )}
              </Card>
            );
          })}
        </div>
      )}

      <PlanDrawer plan={editPlan} onClose={() => setEditPlan(null)} onSaved={() => { setEditPlan(null); reload(); }} />
      <PriceDrawer plan={priceFor} onClose={() => setPriceFor(null)} onSaved={() => { setPriceFor(null); reload(); }} />
      {slotsFor !== null && <SlotsDrawer id={slotsFor} onClose={() => setSlotsFor(null)} onChange={reload} />}
      {stockFor !== null && <BoxStockDrawer id={stockFor} onClose={() => setStockFor(null)} onChange={reload} />}
    </div>
  );
}

function PlanDrawer({ plan, onClose, onSaved }: { plan: AdminPlan | null; onClose: () => void; onSaved: () => void }) {
  const [d, setD] = useState<Partial<AdminPlan> | null>(null);
  const { busy, run } = useAction();
  const cur = d ?? plan;
  const set = (patch: Partial<AdminPlan>) => setD({ ...cur, ...patch });
  const close = () => { setD(null); onClose(); };
  const save = () => run(async () => {
    await adminApi.patch(`/plans/${plan!.id}/`, { name: cur?.name, tagline: cur?.tagline, purpose: cur?.purpose, description: cur?.description,
      max_cost_cents: cur?.max_cost_cents, highlight: cur?.highlight, is_active: cur?.is_active, base_item_count: cur?.base_item_count,
      box_weight_g: cur?.box_weight_g ?? null, box_length_cm: cur?.box_length_cm || null, box_width_cm: cur?.box_width_cm || null,
      box_height_cm: cur?.box_height_cm || null });
    setD(null);
    onSaved();
  }, 'Box atualizado');
  return (
    <Drawer open={!!plan} title={`Editar ${plan?.name ?? ''}`} onClose={close}
      footer={<><Btn onClick={close}>Cancelar</Btn><Btn variant="primary" busy={busy} onClick={save}>Salvar</Btn></>}>
      {cur && (
        <div className="adm-form">
          <Field label="Nome"><input value={cur.name || ''} onChange={(e) => set({ name: e.target.value })} /></Field>
          <Field label="Frase" hint='Ex.: "Para brincar."'><input value={cur.tagline || ''} onChange={(e) => set({ tagline: e.target.value })} /></Field>
          <Field label="Tema" wide><input value={cur.purpose || ''} onChange={(e) => set({ purpose: e.target.value })} /></Field>
          <Field label="Descrição" wide><textarea value={cur.description || ''} onChange={(e) => set({ description: e.target.value })} /></Field>
          <Field label="Teto de custo por box" hint="Interno. A curadoria não aprova kit acima disso sem o gestor."><MoneyInput value={cur.max_cost_cents} onChange={(v) => set({ max_cost_cents: v })} /></Field>
          <Field label="Itens de referência (interno)"><input type="number" value={cur.base_item_count ?? ''} onChange={(e) => set({ base_item_count: e.target.value ? Number(e.target.value) : null })} /></Field>
          <h4 style={{ gridColumn: '1 / -1', margin: '0.5rem 0 0' }}>Caixa do box para envio</h4>
          <p className="adm-note" style={{ gridColumn: '1 / -1', margin: 0 }}>Na venda do box, o frete e a etiqueta do Melhor Envio usam um volume só: esta caixa vazia + o peso com embalagem de cada item do kit.</p>
          <Field label="Peso da caixa vazia (g)" hint="Pese a caixa montada, com fita e enchimento, sem os itens.">
            <input type="number" min="0" step="1" value={cur.box_weight_g ?? ''} onChange={(e) => set({ box_weight_g: e.target.value ? Number(e.target.value) : null })} /></Field>
          <Field label="Comprimento (cm)"><input inputMode="decimal" value={cur.box_length_cm ?? ''} onChange={(e) => set({ box_length_cm: e.target.value })} /></Field>
          <Field label="Largura (cm)"><input inputMode="decimal" value={cur.box_width_cm ?? ''} onChange={(e) => set({ box_width_cm: e.target.value })} /></Field>
          <Field label="Altura (cm)" hint="Sem medidas, o envio usa 30 × 22 × 12 cm."><input inputMode="decimal" value={cur.box_height_cm ?? ''} onChange={(e) => set({ box_height_cm: e.target.value })} /></Field>
          <label className="adm-check"><input type="checkbox" checked={!!cur.highlight} onChange={(e) => set({ highlight: e.target.checked })} /> Destaque na loja</label>
          <label className="adm-check"><input type="checkbox" checked={cur.is_active ?? true} onChange={(e) => set({ is_active: e.target.checked })} /> Ativo para venda</label>
        </div>
      )}
    </Drawer>
  );
}

/** Meta de margem dos boxes, a mesma de Financeiro › Preço dos boxes (antes a barra usava 30% fixo). */
function boxTarget(e?: PlanEconomics | null): number {
  return (e?.target_margin_bp ?? 3000) / 10000;
}

function PriceDrawer({ plan, onClose, onSaved }: { plan: AdminPlan | null; onClose: () => void; onSaved: () => void }) {
  const current = plan?.offers.find((o) => o.id === plan.current_offer_id);
  const [prices, setPrices] = useState<Record<number, number | null> | null>(null);
  const [notes, setNotes] = useState('');
  const { busy, run } = useAction();
  const base: Record<number, number | null> = Object.fromEntries(MODALITIES.map((m) => [m, current?.prices.find((x) => x.commitment_months === m)?.price_cents ?? null]));
  const cur = prices ?? base;
  const cost = (plan?.economics?.reference_cost_cents ?? 0) + (plan?.economics?.per_box_costs_cents ?? 0);
  const fee = (plan?.economics?.fee_rate ?? 0) + (plan?.economics?.tax_rate ?? 0);
  const close = () => { setPrices(null); setNotes(''); onClose(); };
  const save = () => run(async () => {
    await adminApi.post(`/plans/${plan!.id}/offers/`, { prices: Object.fromEntries(Object.entries(cur).filter(([, v]) => v)), internal_notes: notes });
    close();
    onSaved();
  }, 'Rascunho criado. Aprove e publique para valer.');
  return (
    <Drawer open={!!plan} title={`Nova tabela de preços · ${plan?.name ?? ''}`} onClose={close}
      footer={<><Btn onClick={close}>Cancelar</Btn><Btn variant="primary" busy={busy} onClick={save}>Criar rascunho</Btn></>}>
      {plan && (
        <>
          <p className="adm-note">Valor mensal cobrado em cada modalidade. A nova oferta nasce como rascunho; depois de aprovada e publicada, vale para novas assinaturas. Quem já assinou continua com o preço contratado.</p>
          <div className="adm-table-wrap">
            <table className="adm-table">
              <thead><tr><th>Modalidade</th><th>Hoje</th><th>Novo valor mensal</th><th>Margem estimada</th></tr></thead>
              <tbody>
                {MODALITIES.map((m) => {
                  const v = cur[m];
                  const margin = v ? (v - cost - v * fee) / v : null;
                  return (
                    <tr key={m}>
                      <td>{LABEL[m]}</td>
                      <td className="adm-num">{fmt.money(base[m])}</td>
                      <td style={{ minWidth: 150 }}><MoneyInput value={v} onChange={(x) => setPrices({ ...cur, [m]: x })} /></td>
                      <td><MarginBar value={margin} target={boxTarget(plan.economics)} /></td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          <p className="adm-note">Custo considerado: {fmt.money(cost)} por box (produtos + custos por box), taxa de pagamento e impostos {fmt.pct(fee)}.
            Meta de margem: {fmt.pct(boxTarget(plan.economics), 0)} (muda em Financeiro › Preço dos boxes).</p>
          <Field label="Observação interna"><textarea value={notes} onChange={(e) => setNotes(e.target.value)} placeholder="Por que o preço mudou" /></Field>
        </>
      )}
    </Drawer>
  );
}
