import { useState } from 'react';
import { adminApi, MAX_PRODUCT_IMAGES, PACKING_FLAGS, type PackingFlags, type RemoveResult, uploadProductImages, useAdminApi } from '../api';
import {
  Badge, Btn, BulkBar, Card, ConfirmDelete, Drawer, EmptyState, ErrorBox, Field, fmt, Kpi, Loading, MarginBar, MoneyInput, PageHeader,
  SelectAllBox, SelectBox, Tabs, useAction, useAdmin, useSelection,
} from '../ui';
import { MemberPriceField } from '../memberPrice';

/* Produtos › Rações (18/12/2026): fórmulas (produto principal) com pesos (SKUs) sob demanda, fornecedores, preços,
   disponibilidade comercial, publicação e o abastecimento dos pedidos pagos. */

interface Opt { value: string; label: string }
interface Offer {
  id: number; supplier_id?: number; supplier: string; supplier_code?: string; is_primary: boolean; is_active?: boolean;
  cost_cents?: number | null; inbound_freight_cents?: number; effective_cost_cents?: number | null; lead_time_value?: number;
  lead_time_unit?: 'hours' | 'days'; lead_time_business?: boolean; lead_time_label: string; available: boolean;
  min_order_qty?: number | null; commercial_terms?: string; cost_updated_at?: string | null; cost_updated_by?: string;
}
interface FoodSku extends PackingFlags {
  id: number; code: string; variant_name: string; net_weight_g: number | null; weight_g: number | null;
  length_cm: string | null; width_cm: string | null; height_cm: string | null; gtin: string;
  price_cents: number | null; member_price_cents: number | null; promo_price_cents: number | null;
  member_price_auto: boolean; member_discount_bp: number | null;
  promo_starts_at: string | null; promo_ends_at: string | null; promo_active: boolean; min_price_cents: number | null;
  cost_cents: number | null; is_active: boolean; supply_mode: string; commercial_status: string; commercial_status_label: string;
  commercial_status_at: string | null; commercial_status_by: string; stale: boolean; supply_notes: string; image: string | null;
  sellable: boolean; lead_time_label: string; extra_days: number | null; supplier: string; offers: Offer[];
  physical: number; reserved: number;
  margin: { gross: number | null; contribution: number | null; contribution_cents: number; missing: string[]; promo_contribution?: number | null } | null;
}
interface FoodRow {
  id: number; name: string; slug: string; brand: string; line: string; flavor: string; source_code: string; category: string;
  category_id: number; published: boolean; picture: string; life_stages: string[]; sizes: string[]; breed: string; features: string[];
  variations: number; active_variations: number; sellable_variations: number; unavailable_variations: number;
  stale_variations: number; from_price_cents: number | null; weights: string[]; publish_problems: string[]; archived: boolean;
}
interface FoodDetail extends FoodRow {
  short_description: string; description: string; conservation: string; composition: string; nutrition: string;
  feeding_guide: string; images: { id: number; url: string }[]; skus: FoodSku[];
  cost_history?: { at: string; sku: string; supplier: string; before_cents: number | null; after_cents: number | null; freight_after_cents: number; by: string; reason: string }[];
}
interface Indicators {
  formulas: number; variations: number; active: number; drafts: number; unavailable: number; stale: number;
  awaiting_supply: number; late_supply: number; pending_purchase_cents: number;
  sales_by_brand: { brand: string; units: number; revenue_cents: number }[];
  sales_by_formula: { product_id: number; name: string; units: number; revenue_cents: number }[];
}
interface FoodLookups {
  categories: { id: number; name: string }[]; suppliers: { id: number; name: string }[]; sizes: Opt[]; life_stages: Opt[];
  statuses: Opt[]; supply_statuses: Opt[]; problems: Opt[]; prep_days: number;
}
interface FoodList {
  products: FoodRow[]; indicators: Indicators; lookups: FoodLookups;
  can: { catalog: boolean; commercial: boolean; publish: boolean; supply: boolean };
}

const STATUS_TONE: Record<string, 'ok' | 'warn' | 'danger' | 'info' | ''> = {
  available: 'ok', unavailable: 'danger', awaiting: 'warn', inactive: '',
  awaiting_purchase: 'warn', requested: 'info', awaiting_receipt: 'info', received: 'ok', released: 'ok', problem: 'danger', canceled: '',
};
const kg = (g: number | null) => (g ? `${(g / 1000).toLocaleString('pt-BR', { maximumFractionDigits: 3 })} kg` : '—');

export default function Food() {
  const [view, setView] = useState<'formulas' | 'supply' | 'perf'>('formulas');
  const [q, setQ] = useState('');
  const { data, error, loading, reload } = useAdminApi<FoodList>(`/admin/food/?q=${encodeURIComponent(q)}`);
  const k = data?.indicators;
  return (
    <div className="adm-food">
      <PageHeader title="Rações" subtitle="Cada fórmula é um produto da loja com um SKU por peso. Sem estoque próprio: a compra no fornecedor nasce do pagamento confirmado." />
      {k && (
        <div className="adm-grid adm-grid--kpi adm-section">
          <Kpi label="Fórmulas" value={fmt.num(k.formulas)} hint={`${fmt.num(k.variations)} pesos (SKUs)`} />
          <Kpi label="Publicadas" value={fmt.num(k.active)} hint={`${fmt.num(k.drafts)} em rascunho`} />
          <Kpi label="Pesos indisponíveis" value={fmt.num(k.unavailable)} tone={k.unavailable ? 'warn' : undefined}
            hint={k.stale ? `${k.stale} para confirmar de novo` : 'disponibilidade do fornecedor'} />
          <Kpi label="Aguardando abastecimento" value={fmt.num(k.awaiting_supply)} tone={k.late_supply ? 'danger' : undefined}
            hint={k.late_supply ? `${k.late_supply} atrasado(s)` : 'nenhum atraso'} />
          {data?.can.commercial && <Kpi label="Compras pendentes" value={fmt.money(k.pending_purchase_cents)} hint="custo previsto" />}
        </div>
      )}
      <Tabs value={view} onChange={setView} items={[
        { value: 'formulas', label: 'Fórmulas e pesos' },
        { value: 'supply', label: <>Abastecimento{k?.awaiting_supply ? <> <Badge tone={k.late_supply ? 'danger' : 'warn'}>{k.awaiting_supply}</Badge></> : null}</> },
        { value: 'perf', label: 'Vendas por marca' },
      ]} />
      {error ? <ErrorBox error={error} retry={reload} /> : !data ? <Loading /> : view === 'formulas' ? (
        <Formulas data={data} q={q} setQ={setQ} loading={loading} reload={reload} />
      ) : view === 'supply' ? <Supply lookups={data.lookups} onChange={reload} /> : <Performance k={data.indicators} />}
    </div>
  );
}

/* ------------------------------------------------------------------ fórmulas */

function Formulas({ data, q, setQ, loading, reload }: { data: FoodList; q: string; setQ: (v: string) => void; loading: boolean; reload: () => void }) {
  const [open, setOpen] = useState<number | 'new' | null>(null);
  const [brand, setBrand] = useState('');
  const [status, setStatus] = useState('');
  const { busy, run } = useAction();
  const { toast } = useAdmin();
  const brands = Array.from(new Set(data.products.map((p) => p.brand))).sort();
  const rows = data.products.filter((p) => (!brand || p.brand === brand)
    && (!status || (status === 'published' ? p.published : status === 'draft' ? !p.published : p.unavailable_variations > 0)));
  const sel = useSelection(rows.map((r) => r.id));

  const publish = (published: boolean) => run(async () => {
    const r = await adminApi.post<{ done: number[]; errors: { name: string; error: string }[] }>('/food/publish/', { ids: sel.selected, published });
    if (r.errors.length) toast(`${r.done.length} ${published ? 'publicada(s)' : 'despublicada(s)'}. ${r.errors.length} com pendência: ${r.errors[0].name}: ${r.errors[0].error}`, 'error');
    else toast(`${r.done.length} ${published ? 'publicada(s)' : 'despublicada(s)'}`);
    sel.clear();
    reload();
  });
  const availability = (st: string) => run(async () => {
    const ids: number[] = [];
    for (const id of sel.selected) {
      const d = await adminApi.get<FoodDetail>(`/food/${id}/`);
      ids.push(...d.skus.filter((s) => s.is_active).map((s) => s.id));
    }
    await adminApi.post('/food/availability/', { sku_ids: ids, status: st });
    sel.clear();
    reload();
  }, 'Disponibilidade atualizada');
  const [confirmRemove, setConfirmRemove] = useState(false);
  const remove = () => run(async () => {
    const r = await adminApi.post<{ deleted: { name: string }[]; archived: { name: string }[] }>('/food/remove/', { ids: sel.selected });
    toast(r.archived.length
      ? `${r.deleted.length} excluída(s). ${r.archived.length} com venda ou abastecimento foi(ram) arquivada(s): saíram da loja e os pedidos antigos continuam intactos.`
      : `${r.deleted.length} ração(ões) excluída(s).`);
    setConfirmRemove(false);
    sel.clear();
    reload();
  });
  const importCatalog = () => run(async () => {
    const r = await adminApi.post<{ products_created: number; skus_created: number }>('/food/import/');
    toast(`Catálogo inicial: ${r.products_created} fórmulas e ${r.skus_created} pesos criados em rascunho.`);
    reload();
  });

  return (
    <>
      <div className="adm-row adm-section">
        <input className="adm-search" type="search" placeholder="Fórmula, marca ou SKU" value={q} onChange={(e) => setQ(e.target.value)} />
        <select value={brand} onChange={(e) => setBrand(e.target.value)} aria-label="Marca">
          <option value="">Todas as marcas</option>{brands.map((b) => <option key={b}>{b}</option>)}
        </select>
        <select value={status} onChange={(e) => setStatus(e.target.value)} aria-label="Situação">
          <option value="">Todas</option><option value="published">Publicadas</option><option value="draft">Rascunho</option>
          <option value="unavailable">Com peso indisponível</option>
        </select>
        <span className="adm-spacer" />
        {data.can.publish && <Btn busy={busy} onClick={importCatalog}>Importar catálogo inicial</Btn>}
        {data.can.catalog && <Btn variant="primary" onClick={() => setOpen('new')}>Nova fórmula</Btn>}
      </div>
      <BulkBar sel={sel}>
        {data.can.publish && <><Btn size="sm" busy={busy} onClick={() => publish(true)}>Publicar</Btn>
          <Btn size="sm" busy={busy} onClick={() => publish(false)}>Despublicar</Btn></>}
        {(data.can.catalog || data.can.commercial) && <>
          <Btn size="sm" busy={busy} onClick={() => availability('available')}>Confirmar disponível</Btn>
          <Btn size="sm" busy={busy} onClick={() => availability('unavailable')}>Indisponível</Btn></>}
        {data.can.catalog && (confirmRemove
          ? <><Btn size="sm" variant="danger" busy={busy} onClick={remove}>Confirmar exclusão de {sel.selected.length}</Btn>
            <Btn size="sm" variant="ghost" onClick={() => setConfirmRemove(false)}>Cancelar</Btn></>
          : <Btn size="sm" variant="danger" onClick={() => setConfirmRemove(true)}>Excluir</Btn>)}
      </BulkBar>
      <Card className="adm-section" flush>
        {!rows.length ? (
          <EmptyState title="Nenhuma ração cadastrada">Use “Importar catálogo inicial” para criar as 31 fórmulas e 38 pesos do PDR em rascunho, ou cadastre uma fórmula nova.</EmptyState>
        ) : (
          <div className="adm-table-wrap" style={{ opacity: loading ? 0.6 : 1 }}><table className="adm-table">
            <thead><tr><th><SelectAllBox sel={sel} /></th><th>Fórmula</th><th>Pesos</th><th className="r">A partir de</th><th>Disponibilidade</th><th>Situação</th></tr></thead>
            <tbody>{rows.map((p) => (
              <tr key={p.id} className="adm-tr-link" onClick={() => setOpen(p.id)}>
                <td><SelectBox sel={sel} id={p.id} label={p.name} /></td>
                <td><span className="adm-cell-title">{p.name}</span>
                  <span className="adm-cell-sub">{[p.source_code, p.line, p.flavor].filter(Boolean).join(' · ') || p.category}</span></td>
                <td>{p.weights.join(', ') || '—'}</td>
                <td className="r adm-num">{fmt.money(p.from_price_cents)}</td>
                <td>{p.sellable_variations ? <Badge tone="ok">{p.sellable_variations} vendável(is)</Badge> : null}{' '}
                  {p.unavailable_variations ? <Badge tone="warn">{p.unavailable_variations} indisponível(is)</Badge> : null}{' '}
                  {p.stale_variations ? <Badge tone="info">confirmar de novo</Badge> : null}</td>
                <td>{p.published ? <Badge tone="ok">Publicada</Badge> : p.archived ? <Badge>Arquivada</Badge> : <Badge tone="warn">Rascunho</Badge>}
                  {!p.published && !p.archived && p.publish_problems.length > 0 && <span className="adm-cell-sub">{p.publish_problems.length} pendência(s) para publicar</span>}</td>
              </tr>))}</tbody>
          </table></div>
        )}
      </Card>
      {open !== null && <FoodDrawer id={open} lookups={data.lookups} can={data.can} onClose={() => { setOpen(null); reload(); }} onCreated={(id) => setOpen(id)} />}
    </>
  );
}

function Chips({ options, value, onChange, disabled }: { options: Opt[]; value: string[]; onChange: (v: string[]) => void; disabled?: boolean }) {
  return (
    <div className="adm-row">
      {options.map((o) => (
        <label key={o.value} className="adm-check"><input type="checkbox" disabled={disabled} checked={value.includes(o.value)}
          onChange={(e) => onChange(e.target.checked ? [...value, o.value] : value.filter((v) => v !== o.value))} /> {o.label}</label>
      ))}
    </div>
  );
}

const TEXTS: [keyof FoodDetail, string, boolean?][] = [
  ['name', 'Nome da fórmula', true], ['brand', 'Marca'], ['line', 'Linha'], ['flavor', 'Sabor'], ['breed', 'Raça específica'],
  ['slug', 'Endereço na loja (slug)'], ['short_description', 'Descrição resumida', true],
];
const LONG: [keyof FoodDetail, string][] = [
  ['description', 'Descrição completa'], ['composition', 'Composição'], ['nutrition', 'Informações nutricionais (níveis de garantia)'],
  ['feeding_guide', 'Orientações de consumo do fabricante'], ['conservation', 'Conservação'],
];

function FoodDrawer({ id, lookups, can, onClose, onCreated }: { id: number | 'new'; lookups: FoodLookups; can: FoodList['can']; onClose: () => void; onCreated: (id: number) => void }) {
  const { data, error, reload } = useAdminApi<FoodDetail>(id === 'new' ? null : `/admin/food/${id}/`);
  const [f, setF] = useState<Partial<FoodDetail> | null>(id === 'new' ? { life_stages: [], sizes: [], features: [] } : null);
  const [newWeight, setNewWeight] = useState('');
  const [codeBase, setCodeBase] = useState('');
  const { busy, run } = useAction();
  const form = (f ?? data ?? {}) as Partial<FoodDetail>;
  const set = (patch: Partial<FoodDetail>) => setF({ ...(f ?? data ?? {}), ...patch });
  const pick = (d: Partial<FoodDetail>) => {
    const out: Record<string, unknown> = {};
    for (const [k] of [...TEXTS, ...LONG]) if (d[k] !== undefined) out[k] = d[k];
    return { ...out, life_stages: d.life_stages, sizes: d.sizes, features: d.features, category_id: d.category_id };
  };
  const save = () => run(async () => {
    if (id === 'new') {
      const created = await adminApi.post<FoodDetail>('/food/', pick(form));
      onCreated(created.id);
    } else {
      await adminApi.patch(`/food/${id}/`, pick(form));
      setF(null);
      reload();
    }
  }, 'Ração salva');
  const publish = (published: boolean) => run(async () => {
    const r = await adminApi.post<{ errors: { error: string }[] }>('/food/publish/', { ids: [id], published });
    if (r.errors.length) throw new Error(r.errors[0].error);
    reload();
  }, published ? 'Publicada na loja' : 'Despublicada');
  const addWeight = () => run(async () => {
    const grams = Math.round(Number(newWeight.replace(',', '.')) * 1000);
    await adminApi.post(`/food/${id}/skus/`, { net_weight_g: grams, code_base: codeBase });
    setNewWeight('');
    reload();
  }, 'Peso adicionado');
  const { toast } = useAdmin();
  const removeFood = () => run(async () => {
    const r = await adminApi.del<RemoveResult>(`/food/${id}/`);
    toast(r.message);
    onClose();
  });
  const addPhotos = (files: FileList | null) => files && run(async () => { await uploadProductImages(id as number, Array.from(files)); reload(); }, 'Foto enviada');

  return (
    <Drawer open xl title={id === 'new' ? 'Nova fórmula' : data?.name || 'Ração'} onClose={onClose}
      footer={<>
        {data && can.catalog && <ConfirmDelete label="Excluir ração" busy={busy} onConfirm={removeFood} />}
        {data && can.publish && (data.published
          ? <Btn busy={busy} onClick={() => publish(false)}>Despublicar</Btn>
          : <Btn variant="primary" busy={busy} disabled={data.publish_problems.length > 0} onClick={() => publish(true)}>Publicar na loja</Btn>)}
        <span className="adm-spacer" />
        {can.catalog && <Btn variant={data?.published === false ? 'default' : 'primary'} busy={busy} disabled={!f} onClick={save}>Salvar ficha</Btn>}
      </>}>
      {error ? <ErrorBox error={error} retry={reload} /> : id !== 'new' && !data ? <Loading /> : (
        <div className="adm-grid">
          {data && !data.published && data.publish_problems.length > 0 && (
            <div className="adm-callout adm-callout--warn"><strong>Para publicar, falta:</strong> {data.publish_problems.join('; ')}.</div>
          )}
          <div className="adm-form">
            {TEXTS.map(([k, label, wide]) => (
              <Field key={k} label={label} wide={wide}><input disabled={!can.catalog} value={String(form[k] ?? '')} onChange={(e) => set({ [k]: e.target.value })} /></Field>
            ))}
            <Field label="Categoria" hint="Alimentos › Ração seca, como no menu da loja.">
              <select disabled={!can.catalog} value={form.category_id ?? ''} onChange={(e) => set({ category_id: Number(e.target.value) })}>
                {id === 'new' && <option value="">Ração seca (padrão)</option>}
                {lookups.categories.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
              </select></Field>
            <Field label="Espécie"><input disabled value="Cães" /></Field>
            <Field label="Fase da vida" wide><Chips disabled={!can.catalog} options={lookups.life_stages} value={form.life_stages ?? []} onChange={(v) => set({ life_stages: v })} /></Field>
            <Field label="Porte" wide><Chips disabled={!can.catalog} options={lookups.sizes} value={form.sizes ?? []} onChange={(v) => set({ sizes: v })} /></Field>
            <Field label="Características especiais" wide hint="Separe por vírgula. Ex.: castrados, ambientes internos, pele sensível.">
              <input disabled={!can.catalog} value={(form.features ?? []).join(', ')} onChange={(e) => set({ features: e.target.value.split(',').map((s) => s.trim()).filter(Boolean) })} /></Field>
            {LONG.map(([k, label]) => (
              <Field key={k} label={label} wide><textarea rows={3} disabled={!can.catalog} value={String(form[k] ?? '')} onChange={(e) => set({ [k]: e.target.value })} /></Field>
            ))}
          </div>
          {data && <>
            <strong>Fotos (a primeira é a principal)</strong>
            <div className="adm-row">
              {data.images.map((i) => <img key={i.id} src={i.url} alt="" className="adm-food__thumb" />)}
              {can.catalog && data.images.length < MAX_PRODUCT_IMAGES && (
                <label className="adm-btn adm-btn--default">Enviar foto<input type="file" accept="image/*" multiple hidden onChange={(e) => addPhotos(e.target.files)} /></label>
              )}
            </div>
            <strong>Pesos (cada um é um SKU com preço, fornecedor e disponibilidade próprios)</strong>
            {data.skus.map((s) => <SkuCard key={s.id} sku={s} lookups={lookups} can={can} onChange={reload} />)}
            {can.catalog && (
              <div className="adm-row">
                <input style={{ width: '8rem' }} inputMode="decimal" placeholder="Peso em kg" value={newWeight} onChange={(e) => setNewWeight(e.target.value)} />
                {!data.source_code && <input style={{ width: '9rem' }} placeholder="Código-base (RAC-XX-01)" value={codeBase} onChange={(e) => setCodeBase(e.target.value.toUpperCase())} />}
                <Btn busy={busy} disabled={!newWeight} onClick={addWeight}>Adicionar peso</Btn>
                <span className="adm-muted">O SKU fica {data.source_code || codeBase || 'CÓDIGO'}-{newWeight ? Math.round(Number(newWeight.replace(',', '.')) * 1000) : 'gramas'}.</span>
              </div>
            )}
            {data.cost_history && data.cost_history.length > 0 && <>
              <strong>Histórico de custo dos fornecedores</strong>
              <div className="adm-table-wrap"><table className="adm-table adm-table--dense">
                <thead><tr><th>Quando</th><th>SKU</th><th>Fornecedor</th><th className="r">Antes</th><th className="r">Depois</th><th>Por</th><th>Motivo</th></tr></thead>
                <tbody>{data.cost_history.map((c, i) => <tr key={i}><td>{fmt.date(c.at)}</td><td>{c.sku}</td><td>{c.supplier}</td>
                  <td className="r">{fmt.money(c.before_cents)}</td><td className="r">{fmt.money(c.after_cents)}{c.freight_after_cents ? ` + ${fmt.money(c.freight_after_cents)} frete` : ''}</td><td>{c.by}</td><td>{c.reason}</td></tr>)}</tbody>
              </table></div></>}
          </>}
        </div>
      )}
    </Drawer>
  );
}

function SkuCard({ sku, lookups, can, onChange }: { sku: FoodSku; lookups: FoodLookups; can: FoodList['can']; onChange: () => void }) {
  const [f, setF] = useState<Partial<FoodSku>>({});
  const [offer, setOffer] = useState<Partial<Offer> | null>(null);
  const { busy, run } = useAction();
  const v = { ...sku, ...f };
  const dirty = Object.keys(f).length > 0;
  const save = () => run(async () => { await adminApi.patch(`/food/skus/${sku.id}/`, f); setF({}); onChange(); }, `${sku.code} salvo`);
  const status = (st: string) => run(async () => { await adminApi.post('/food/availability/', { sku_ids: [sku.id], status: st }); onChange(); }, 'Disponibilidade atualizada');
  const { toast } = useAdmin();
  const remove = () => run(async () => {
    const r = await adminApi.del<RemoveResult>(`/food/skus/${sku.id}/`);
    toast(r.message);
    onChange();
  });
  const saveOffer = () => offer && run(async () => {
    if (offer.id) await adminApi.patch(`/food/skus/${sku.id}/offers/${offer.id}/`, offer);
    else await adminApi.post(`/food/skus/${sku.id}/offers/`, offer);
    setOffer(null);
    onChange();
  }, 'Fornecedor salvo');
  const num = (k: keyof FoodSku) => (
    <input inputMode="numeric" disabled={!can.catalog} value={v[k] === null || v[k] === undefined ? '' : String(v[k])}
      onChange={(e) => setF({ ...f, [k]: e.target.value === '' ? null : e.target.value })} />
  );
  return (
    <Card title={<>{sku.variant_name || kg(sku.net_weight_g)} <span className="adm-muted">· {sku.code}</span></>}
      subtitle={<>
        <Badge tone={STATUS_TONE[sku.commercial_status]}>{sku.commercial_status_label}</Badge>{' '}
        {sku.sellable ? <Badge tone="ok">À venda</Badge> : <Badge>Fora da venda</Badge>}{' '}
        {sku.stale && <Badge tone="info">Confirmar de novo</Badge>}{' '}
        {sku.commercial_status_at && <span className="adm-muted">Confirmado {fmt.date(sku.commercial_status_at)}{sku.commercial_status_by ? ` por ${sku.commercial_status_by}` : ''}</span>}
      </>}
      actions={(can.catalog || can.commercial) && <>
        {sku.commercial_status !== 'available' && <Btn size="sm" busy={busy} onClick={() => status('available')}>Confirmar disponível</Btn>}
        {sku.commercial_status !== 'unavailable' && <Btn size="sm" busy={busy} onClick={() => status('unavailable')}>Indisponível</Btn>}
        {sku.commercial_status !== 'awaiting' && <Btn size="sm" variant="ghost" busy={busy} onClick={() => status('awaiting')}>Aguardar fornecedor</Btn>}
      </>}>
      <div className="adm-form">
        <Field label="Peso líquido (g)" hint="2,5 kg = 2500">{num('net_weight_g')}</Field>
        <Field label="Peso bruto (g)" hint="Com o saco, sem a caixa de envio">{num('weight_g')}</Field>
        <Field label="Comprimento (cm)">{num('length_cm')}</Field>
        <Field label="Largura (cm)">{num('width_cm')}</Field>
        <Field label="Altura (cm)">{num('height_cm')}</Field>
        <Field label="Na expedição" wide><span className="adm-row">{PACKING_FLAGS.map((x) => <label key={x.key} className="adm-check">
          <input type="checkbox" disabled={!can.catalog} checked={v[x.key] ?? x.standard} onChange={(e) => setF({ ...f, [x.key]: e.target.checked })} /> {x.label}</label>)}</span></Field>
        <Field label="EAN/GTIN"><input disabled={!can.catalog} value={v.gtin ?? ''} onChange={(e) => setF({ ...f, gtin: e.target.value })} /></Field>
        <Field label="Preço de venda"><MoneyInput disabled={!can.commercial} value={v.price_cents} onChange={(c) => setF({ ...f, price_cents: c })} /></Field>
        <MemberPriceField value={v} saved={sku} discountBp={sku.member_discount_bp} disabled={!can.commercial} onChange={(p) => setF({ ...f, ...p })} />
        <Field label="Preço promocional"><MoneyInput disabled={!can.commercial} value={v.promo_price_cents} onChange={(c) => setF({ ...f, promo_price_cents: c })} /></Field>
        <Field label="Promoção até"><input type="date" disabled={!can.commercial} value={(v.promo_ends_at || '').slice(0, 10)} onChange={(e) => setF({ ...f, promo_ends_at: e.target.value ? `${e.target.value}T23:59:00` : null })} /></Field>
        <Field label="Observações do abastecimento" wide><input disabled={!can.catalog} value={v.supply_notes ?? ''} onChange={(e) => setF({ ...f, supply_notes: e.target.value })} /></Field>
        <label className="adm-check"><input type="checkbox" disabled={!can.catalog} checked={v.is_active} onChange={(e) => setF({ ...f, is_active: e.target.checked })} /> Peso ativo</label>
      </div>
      {can.commercial && sku.margin && (
        <p className="adm-row"><span className="adm-muted">Custo {fmt.money(sku.cost_cents)} · margem de contribuição</span>
          <MarginBar value={sku.margin.contribution} /><span className="adm-muted">({fmt.money(sku.margin.contribution_cents)} por unidade{sku.margin.promo_contribution !== undefined ? `, na promoção ${fmt.pct(sku.margin.promo_contribution)}` : ''})</span>
          {sku.margin.missing.length > 0 && <span className="adm-muted">Falta em Financeiro › Custos: {sku.margin.missing.join(', ')}.</span>}</p>
      )}
      <p className="adm-muted">Prazo: {sku.lead_time_label || 'sem fornecedor'}{sku.extra_days !== null ? ` · soma ${sku.extra_days} dia(s) útil(eis) ao prazo da primeira entrega (inclui ${lookups.prep_days} de preparação)` : ''}.
        {sku.physical > 0 && ` Em casa: ${sku.physical} (${sku.reserved} reservadas a pedidos).`}</p>
      <div className="adm-table-wrap"><table className="adm-table adm-table--dense">
        <thead><tr><th>Fornecedor</th>{can.commercial && <><th>Código</th><th className="r">Custo</th><th className="r">Frete abast.</th></>}<th>Prazo</th><th>Tem o produto</th><th /></tr></thead>
        <tbody>{sku.offers.map((o) => (
          <tr key={o.id}><td>{o.supplier} {o.is_primary && <Badge tone="info">Principal</Badge>}</td>
            {can.commercial && <><td>{o.supplier_code || '—'}</td><td className="r">{fmt.money(o.cost_cents)}</td><td className="r">{fmt.money(o.inbound_freight_cents)}</td></>}
            <td>{o.lead_time_label}</td><td>{o.available ? 'Sim' : <Badge tone="danger">Não</Badge>}</td>
            <td>{can.commercial && <Btn size="sm" variant="ghost" onClick={() => setOffer(o)}>Editar</Btn>}</td></tr>))}
          {!sku.offers.length && <tr><td colSpan={7} className="adm-muted">Nenhum fornecedor. Sem fornecedor com custo o peso não vende.</td></tr>}</tbody>
      </table></div>
      {offer && (
        <div className="adm-form adm-food__offer">
          {!offer.id && <Field label="Fornecedor" hint="Cadastre em Compras › Fornecedores.">
            <select value={offer.supplier_id ?? ''} onChange={(e) => setOffer({ ...offer, supplier_id: Number(e.target.value) })}>
              <option value="">Escolha</option>{lookups.suppliers.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}</select></Field>}
          <Field label="Código no fornecedor"><input value={offer.supplier_code ?? ''} onChange={(e) => setOffer({ ...offer, supplier_code: e.target.value })} /></Field>
          <Field label="Custo de aquisição"><MoneyInput value={offer.cost_cents} onChange={(c) => setOffer({ ...offer, cost_cents: c })} /></Field>
          <Field label="Frete de abastecimento por unidade"><MoneyInput value={offer.inbound_freight_cents ?? 0} onChange={(c) => setOffer({ ...offer, inbound_freight_cents: c ?? 0 })} /></Field>
          <Field label="Prazo"><span className="adm-row">
            <input style={{ width: '5rem' }} inputMode="numeric" value={offer.lead_time_value ?? 72} onChange={(e) => setOffer({ ...offer, lead_time_value: Number(e.target.value) || 0 })} />
            <select value={offer.lead_time_unit ?? 'hours'} onChange={(e) => setOffer({ ...offer, lead_time_unit: e.target.value as 'hours' | 'days' })}><option value="hours">horas</option><option value="days">dias</option></select>
            <select value={offer.lead_time_business === false ? 'c' : 'u'} onChange={(e) => setOffer({ ...offer, lead_time_business: e.target.value === 'u' })}><option value="u">úteis</option><option value="c">corridos</option></select>
          </span></Field>
          <Field label="Pedido mínimo (unidades)"><input inputMode="numeric" value={offer.min_order_qty ?? ''} onChange={(e) => setOffer({ ...offer, min_order_qty: e.target.value ? Number(e.target.value) : null })} /></Field>
          <Field label="Condições comerciais" wide><input value={offer.commercial_terms ?? ''} onChange={(e) => setOffer({ ...offer, commercial_terms: e.target.value })} /></Field>
          <label className="adm-check"><input type="checkbox" checked={offer.available !== false} onChange={(e) => setOffer({ ...offer, available: e.target.checked })} /> Fornecedor tem o produto</label>
          <label className="adm-check"><input type="checkbox" checked={!!offer.is_primary || (!offer.id && !sku.offers.length)} onChange={(e) => setOffer({ ...offer, is_primary: e.target.checked })} /> Fornecedor principal</label>
          {offer.id && <label className="adm-check"><input type="checkbox" checked={offer.is_active !== false} onChange={(e) => setOffer({ ...offer, is_active: e.target.checked })} /> Vínculo ativo</label>}
          <div className="adm-row adm-field--wide"><Btn variant="primary" busy={busy} onClick={saveOffer}>Salvar fornecedor</Btn><Btn variant="ghost" onClick={() => setOffer(null)}>Cancelar</Btn></div>
        </div>
      )}
      <div className="adm-row">
        {can.commercial && !offer && <Btn size="sm" onClick={() => setOffer({ lead_time_value: 72, lead_time_unit: 'hours', lead_time_business: true, available: true })}>Adicionar fornecedor</Btn>}
        <span className="adm-spacer" />
        {can.catalog && <ConfirmDelete label="Excluir peso" busy={busy} onConfirm={remove} />}
        {dirty && <Btn size="sm" variant="primary" busy={busy} onClick={save}>Salvar peso</Btn>}
      </div>
    </Card>
  );
}

/* ------------------------------------------------------------------ abastecimento */

interface SupplyRow {
  id: number; status: string; status_label: string; late: boolean; order_id: number | null; order_number: string; order_status: string;
  cycle: string; customer: string; product: string; sku: string; weight: string; quantity: number; received_quantity: number;
  rejected_quantity: number; pending_quantity: number; supplier_id: number | null; supplier: string; supplier_code: string;
  expected_unit_cost_cents: number | null; actual_unit_cost_cents: number | null; sold_at: string; due_at: string | null;
  requested_at: string | null; supplier_order_ref: string; expected_at: string | null; received_at: string | null;
  invoice_ref: string; lot_code: string; expires_on: string | null; tracks_lots: boolean; problem: string; problem_label: string;
  problem_note: string; history: { at: string; by: string; text: string }[];
  alternatives: { id: number; supplier: string; available: boolean; effective_cost_cents: number | null; lead_time_label: string }[];
}
interface SupplyData {
  requests: SupplyRow[]; by_supplier: { supplier: string; items: number; units: number; cost_cents: number; ids: number[] }[];
  forecast: { subscription: string; customer: string; sku: string; product: string; quantity: number; next_billing_date: string; supplier: string; lead_time_label: string; buy_by: string | null; physical_free: number }[];
  can_act: boolean; show_cost: boolean;
}

function Supply({ lookups, onChange }: { lookups: FoodLookups; onChange: () => void }) {
  const [status, setStatus] = useState('open');
  const [late, setLate] = useState(false);
  const [open, setOpen] = useState<SupplyRow | null>(null);
  const [group, setGroup] = useState<{ supplier: string; ids: number[] } | null>(null);
  const { data, error, loading, reload } = useAdminApi<SupplyData>(`/admin/food/supply/?status=${status}${late ? '&late=1' : ''}`);
  const refresh = () => { reload(); onChange(); };
  return (
    <>
      <div className="adm-row adm-section">
        <select value={status} onChange={(e) => setStatus(e.target.value)} aria-label="Situação">
          <option value="open">Em aberto</option><option value="all">Todas</option>
          {lookups.supply_statuses.map((s) => <option key={s.value} value={s.value}>{s.label}</option>)}
        </select>
        <label className="adm-check"><input type="checkbox" checked={late} onChange={(e) => setLate(e.target.checked)} /> Só atrasados</label>
      </div>
      {error ? <ErrorBox error={error} retry={reload} /> : !data ? <Loading /> : <>
        {data.by_supplier.length > 0 && (
          <Card className="adm-section" title="Compras a fazer por fornecedor" subtitle="Itens aguardando compra, agrupados para um pedido só ao fornecedor.">
            <div className="adm-table-wrap"><table className="adm-table adm-table--dense">
              <thead><tr><th>Fornecedor</th><th className="r">Itens</th><th className="r">Unidades</th>{data.show_cost && <th className="r">Custo previsto</th>}<th /></tr></thead>
              <tbody>{data.by_supplier.map((g) => <tr key={g.supplier}><td>{g.supplier}</td><td className="r">{g.items}</td><td className="r">{g.units}</td>
                {data.show_cost && <td className="r">{fmt.money(g.cost_cents)}</td>}
                <td>{data.can_act && g.supplier !== 'Sem fornecedor' && <Btn size="sm" onClick={() => setGroup(g)}>Registrar compra consolidada</Btn>}</td></tr>)}</tbody>
            </table></div>
          </Card>
        )}
        <Card className="adm-section" flush>
          {!data.requests.length ? <EmptyState title="Nada aguardando abastecimento">Quando um pedido com ração for pago, a compra a fazer aparece aqui.</EmptyState> : (
            <div className="adm-table-wrap" style={{ opacity: loading ? 0.6 : 1 }}><table className="adm-table">
              <thead><tr><th>Pedido</th><th>Cliente</th><th>Produto</th><th className="r">Qtd.</th><th>Fornecedor</th>{data.show_cost && <th className="r">Custo prev./real</th>}
                <th>Venda</th><th>Pedido ao fornecedor</th><th>Previsão</th><th>Situação</th></tr></thead>
              <tbody>{data.requests.map((r) => (
                <tr key={r.id} className="adm-tr-link" onClick={() => setOpen(r)}>
                  <td>{r.order_number || r.cycle}<span className="adm-cell-sub">{r.order_status}</span></td>
                  <td>{r.customer}</td>
                  <td><span className="adm-cell-title">{r.product}</span><span className="adm-cell-sub">{r.sku} · {r.weight}</span></td>
                  <td className="r">{r.received_quantity ? `${r.received_quantity}/` : ''}{r.quantity}</td>
                  <td>{r.supplier || '—'}</td>
                  {data.show_cost && <td className="r adm-num">{fmt.money(r.expected_unit_cost_cents)}{r.actual_unit_cost_cents !== null ? ` / ${fmt.money(r.actual_unit_cost_cents)}` : ''}</td>}
                  <td>{fmt.date(r.sold_at)}</td>
                  <td>{r.requested_at ? fmt.date(r.requested_at) : '—'}{r.supplier_order_ref && <span className="adm-cell-sub">{r.supplier_order_ref}</span>}</td>
                  <td>{r.expected_at ? fmt.date(r.expected_at) : r.due_at ? <span className="adm-muted">até {fmt.date(r.due_at)}</span> : '—'}</td>
                  <td><Badge tone={STATUS_TONE[r.status]}>{r.status_label}</Badge>{r.late && <> <Badge tone="danger">Atrasado</Badge></>}
                    {r.problem_label && <span className="adm-cell-sub">{r.problem_label}</span>}</td>
                </tr>))}</tbody>
            </table></div>
          )}
        </Card>
        {data.forecast.length > 0 && (
          <Card className="adm-section" title="Ração recorrente: comprar com antecedência"
            subtitle="Assinaturas de ração com cobrança nos próximos 21 dias. Comprando antes da data, a ração entra no estoque e é reservada sozinha na cobrança, sem somar prazo de fornecedor.">
            <div className="adm-table-wrap"><table className="adm-table adm-table--dense">
              <thead><tr><th>Assinatura</th><th>Cliente</th><th>Ração</th><th className="r">Qtd.</th><th>Cobrança</th><th>Comprar até</th><th>Fornecedor</th><th className="r">Livre em casa</th></tr></thead>
              <tbody>{data.forecast.map((f) => <tr key={f.subscription}><td>{f.subscription}</td><td>{f.customer}</td><td>{f.product}<span className="adm-cell-sub">{f.sku}</span></td>
                <td className="r">{f.quantity}</td><td>{fmt.date(f.next_billing_date)}</td><td>{fmt.date(f.buy_by)}</td><td>{f.supplier} <span className="adm-muted">{f.lead_time_label}</span></td><td className="r">{f.physical_free}</td></tr>)}</tbody>
            </table></div>
          </Card>
        )}
      </>}
      {open && <SupplyDrawer row={open} lookups={lookups} canAct={!!data?.can_act} showCost={!!data?.show_cost} onClose={() => setOpen(null)} onDone={(r) => { setOpen(r); refresh(); }} />}
      {group && <GroupDrawer group={group} onClose={() => setGroup(null)} onDone={() => { setGroup(null); refresh(); }} />}
    </>
  );
}

function GroupDrawer({ group, onClose, onDone }: { group: { supplier: string; ids: number[] }; onClose: () => void; onDone: () => void }) {
  const [ref, setRef] = useState('');
  const [expected, setExpected] = useState('');
  const { busy, run } = useAction();
  return (
    <Drawer open title={`Compra consolidada · ${group.supplier}`} onClose={onClose}
      footer={<><span className="adm-spacer" /><Btn variant="primary" busy={busy} onClick={() => run(async () => {
        await adminApi.post('/food/supply/bulk-request/', { ids: group.ids, supplier_order_ref: ref, expected_at: expected || null });
        onDone();
      }, 'Compra registrada')}>Registrar pedido</Btn></>}>
      <div className="adm-form">
        <p className="adm-field--wide">{group.ids.length} item(ns) deste fornecedor ficam como pedidos com a mesma referência.</p>
        <Field label="Nº do pedido no fornecedor"><input value={ref} onChange={(e) => setRef(e.target.value)} /></Field>
        <Field label="Previsão de recebimento"><input type="date" value={expected} onChange={(e) => setExpected(e.target.value)} /></Field>
      </div>
    </Drawer>
  );
}

function SupplyDrawer({ row, lookups, canAct, showCost, onClose, onDone }: { row: SupplyRow; lookups: FoodLookups; canAct: boolean; showCost: boolean; onClose: () => void; onDone: (r: SupplyRow) => void }) {
  const [mode, setMode] = useState<'' | 'request' | 'receive' | 'problem' | 'switch' | 'cancel'>('');
  const [f, setF] = useState<Record<string, unknown>>({});
  const { busy, run } = useAction();
  const act = (verb: string, body: Record<string, unknown> = {}) => run(async () => {
    const r = await adminApi.post<SupplyRow>(`/food/supply/${row.id}/${verb}/`, body);
    setMode('');
    setF({});
    onDone(r);
  }, 'Abastecimento atualizado');
  const closed = ['released', 'canceled'].includes(row.status);
  const input = (k: string, type = 'text') => <input type={type} value={String(f[k] ?? '')} onChange={(e) => setF({ ...f, [k]: e.target.value })} />;
  return (
    <Drawer open wide title={`${row.product} · ${row.weight}`} onClose={onClose}>
      <div className="adm-grid">
        <p><Badge tone={STATUS_TONE[row.status]}>{row.status_label}</Badge>{row.late && <> <Badge tone="danger">Atrasado</Badge></>}{' '}
          {row.order_number ? <a className="adm-link" href={`/admin/pedidos?pedido=${row.order_id}`}>Pedido {row.order_number}</a> : `Ração recorrente ${row.cycle}`} · {row.customer}</p>
        <dl className="adm-dl">
          <dt>SKU</dt><dd>{row.sku} · {row.quantity} un. ({row.received_quantity} recebidas{row.rejected_quantity ? `, ${row.rejected_quantity} recusadas` : ''})</dd>
          <dt>Fornecedor</dt><dd>{row.supplier || '—'}{row.supplier_code ? ` · código ${row.supplier_code}` : ''}</dd>
          {showCost && <><dt>Custo previsto / real</dt><dd>{fmt.money(row.expected_unit_cost_cents)} / {fmt.money(row.actual_unit_cost_cents)}</dd></>}
          <dt>Venda</dt><dd>{fmt.date(row.sold_at)} · receber até {fmt.date(row.due_at)}</dd>
          <dt>Pedido ao fornecedor</dt><dd>{row.requested_at ? `${fmt.date(row.requested_at)} ${row.supplier_order_ref}` : '—'}{row.expected_at ? ` · previsão ${fmt.date(row.expected_at)}` : ''}</dd>
          {row.invoice_ref && <><dt>Documento fiscal</dt><dd>{row.invoice_ref}{row.lot_code ? ` · lote ${row.lot_code}` : ''}{row.expires_on ? ` · validade ${fmt.date(row.expires_on)}` : ''}</dd></>}
          {row.problem_label && <><dt>Problema</dt><dd>{row.problem_label}: {row.problem_note}</dd></>}
        </dl>
        {canAct && !closed && (
          <div className="adm-row">
            {['awaiting_purchase', 'requested', 'problem'].includes(row.status) && <Btn onClick={() => setMode('request')}>Registrar pedido ao fornecedor</Btn>}
            {row.status !== 'received' && <Btn variant="primary" onClick={() => setMode('receive')}>Registrar recebimento</Btn>}
            {row.status === 'received' && <Btn variant="primary" busy={busy} onClick={() => act('release')}>Liberar para expedição</Btn>}
            {row.status !== 'received' && <Btn onClick={() => setMode('problem')}>Problema</Btn>}
            {row.alternatives.length > 0 && row.status !== 'received' && <Btn onClick={() => setMode('switch')}>Outro fornecedor</Btn>}
            <Btn variant="danger" onClick={() => setMode('cancel')}>Cancelar compra</Btn>
          </div>
        )}
        {mode === 'request' && <div className="adm-form">
          <Field label="Nº do pedido no fornecedor">{input('supplier_order_ref')}</Field>
          <Field label="Previsão de recebimento">{input('expected_at', 'date')}</Field>
          <div className="adm-row adm-field--wide"><Btn variant="primary" busy={busy} onClick={() => act('request', f)}>Salvar</Btn></div></div>}
        {mode === 'receive' && <div className="adm-form">
          <Field label={`Unidades boas (faltam ${row.pending_quantity})`}>{input('quantity')}</Field>
          <Field label="Unidades recusadas">{input('rejected')}</Field>
          <Field label="Motivo da recusa" hint="Ex.: avaria, produto incorreto">{input('reject_reason')}</Field>
          <Field label="Custo real por unidade"><MoneyInput value={(f.unit_cost_cents as number) ?? null} onChange={(c) => setF({ ...f, unit_cost_cents: c })} /></Field>
          <Field label="Documento fiscal (NF-e)">{input('invoice_ref')}</Field>
          <Field label={row.tracks_lots ? 'Lote (obrigatório)' : 'Lote'}>{input('lot_code')}</Field>
          <Field label="Validade">{input('expires_on', 'date')}</Field>
          <label className="adm-check"><input type="checkbox" checked={f.release_now !== false} onChange={(e) => setF({ ...f, release_now: e.target.checked })} /> Liberar para expedição ao completar</label>
          <div className="adm-row adm-field--wide"><Btn variant="primary" busy={busy} onClick={() => act('receive', { ...f, quantity: Number(f.quantity || 0), rejected: Number(f.rejected || 0), key: `${row.id}-${Date.now()}` })}>Confirmar recebimento</Btn></div></div>}
        {mode === 'problem' && <div className="adm-form">
          <Field label="Tipo"><select value={String(f.problem ?? '')} onChange={(e) => setF({ ...f, problem: e.target.value })}><option value="">Escolha</option>
            {lookups.problems.map((p) => <option key={p.value} value={p.value}>{p.label}</option>)}</select></Field>
          <Field label="O que aconteceu" wide>{input('note')}</Field>
          <label className="adm-check"><input type="checkbox" checked={!!f.suspend_sales} onChange={(e) => setF({ ...f, suspend_sales: e.target.checked })} /> Suspender novas vendas deste peso</label>
          <p className="adm-muted adm-field--wide">Nunca troque fórmula, marca ou peso sem o cliente autorizar. Para devolver o dinheiro, cancele o pedido em Pedidos (o estorno é o de sempre).</p>
          <div className="adm-row adm-field--wide"><Btn variant="primary" busy={busy} onClick={() => act('problem', f)}>Registrar problema</Btn></div></div>}
        {mode === 'switch' && <div className="adm-form">
          <Field label="Fornecedor alternativo (mesmo SKU)" wide><select value={String(f.link_id ?? '')} onChange={(e) => setF({ link_id: Number(e.target.value) })}><option value="">Escolha</option>
            {row.alternatives.map((a) => <option key={a.id} value={a.id}>{a.supplier} · {a.lead_time_label}{a.effective_cost_cents !== null ? ` · ${fmt.money(a.effective_cost_cents)}` : ''}{a.available ? '' : ' · sem o produto'}</option>)}</select></Field>
          <div className="adm-row adm-field--wide"><Btn variant="primary" busy={busy} onClick={() => act('switch', f)}>Trocar fornecedor</Btn></div></div>}
        {mode === 'cancel' && <div className="adm-form">
          <Field label="Motivo" wide>{input('reason')}</Field>
          <p className="adm-muted adm-field--wide">Cancela só a compra. O pedido do cliente continua; para cancelar e estornar, use o pedido.</p>
          <div className="adm-row adm-field--wide"><Btn variant="danger" busy={busy} onClick={() => act('cancel', f)}>Cancelar compra</Btn></div></div>}
        {row.history.length > 0 && <>
          <strong>Histórico</strong>
          {row.history.slice().reverse().map((h, i) => <span key={i} className="adm-muted">{fmt.date(h.at)} · {h.by}: {h.text}</span>)}
        </>}
      </div>
    </Drawer>
  );
}

/* ------------------------------------------------------------------ desempenho */

function Performance({ k }: { k: Indicators }) {
  return (
    <div className="adm-grid adm-grid--2 adm-section">
      <Card title="Vendas por marca" subtitle="Pedidos pagos dos últimos 90 dias." flush>
        {!k.sales_by_brand.length ? <EmptyState title="Sem vendas de ração ainda" /> : (
          <table className="adm-table"><thead><tr><th>Marca</th><th className="r">Unidades</th><th className="r">Receita</th></tr></thead>
            <tbody>{k.sales_by_brand.map((b) => <tr key={b.brand}><td>{b.brand}</td><td className="r">{b.units}</td><td className="r">{fmt.money(b.revenue_cents)}</td></tr>)}</tbody></table>)}
      </Card>
      <Card title="Fórmulas mais vendidas" subtitle="Top 10 por receita, últimos 90 dias." flush>
        {!k.sales_by_formula.length ? <EmptyState title="Sem vendas de ração ainda" /> : (
          <table className="adm-table"><thead><tr><th>Fórmula</th><th className="r">Unidades</th><th className="r">Receita</th></tr></thead>
            <tbody>{k.sales_by_formula.map((b) => <tr key={b.product_id}><td>{b.name}</td><td className="r">{b.units}</td><td className="r">{fmt.money(b.revenue_cents)}</td></tr>)}</tbody></table>)}
      </Card>
    </div>
  );
}
