import { useMemo, useState } from 'react';
import { useApi } from '../../lib/useApi';
import { adminApi, uploadProductImage, type AdminProduct, type AdminSKU } from '../api';
import { Badge, Btn, Card, Drawer, EmptyState, ErrorBox, Field, fmt, Kpi, Loading, MarginBar, MoneyInput, PageHeader, Tabs, useAction, useAdmin } from '../ui';

type Filter = 'all' | 'active' | 'low' | 'blocked' | 'inactive';

export default function Products() {
  const { me } = useAdmin();
  const [q, setQ] = useState('');
  const [filter, setFilter] = useState<Filter>('active');
  const { data, error, reload } = useApi<AdminProduct[]>('/admin/products/');
  const [editing, setEditing] = useState<Partial<AdminProduct> | null>(null);

  const rows = useMemo(() => {
    const term = q.trim().toLowerCase();
    return (data || []).filter((p) => {
      if (term && !p.name.toLowerCase().includes(term) && !p.skus.some((s) => s.code.toLowerCase().includes(term))) return false;
      if (filter === 'active') return p.is_active;
      if (filter === 'inactive') return !p.is_active;
      if (filter === 'low') return p.is_active && p.skus.some((s) => s.is_active && s.available <= 5);
      if (filter === 'blocked') return p.is_active && p.skus.some((s) => s.is_active && s.missing_sale_data.length > 0);
      return true;
    });
  }, [data, q, filter]);

  const stats = useMemo(() => {
    const skus = (data || []).filter((p) => p.is_active).flatMap((p) => p.skus.filter((s) => s.is_active));
    const stockValue = skus.reduce((a, s) => a + s.physical * s.cost_cents, 0);
    const priced = skus.filter((s) => s.margin !== null);
    return {
      skus: skus.length,
      stockValue,
      avgMargin: priced.length ? priced.reduce((a, s) => a + (s.margin || 0), 0) / priced.length : null,
      blocked: skus.filter((s) => s.missing_sale_data.length).length,
      low: skus.filter((s) => s.available <= 5).length,
    };
  }, [data]);

  return (
    <div>
      <PageHeader title="Produtos e estoque"
        subtitle="Cadastro de produtos e variações (SKUs) com preço, preço de membro, custo e margem na hora. Entrada e ajuste de estoque direto daqui."
        actions={me.can.catalog_edit && <Btn variant="primary" onClick={() => setEditing({ is_active: true, skus: [] })}>Novo produto</Btn>} />

      <div className="adm-grid adm-grid--kpi">
        <Kpi label="SKUs ativos" value={fmt.num(stats.skus)} />
        <Kpi label="Estoque a custo" value={fmt.money(stats.stockValue)} />
        <Kpi label="Margem média (preço cheio)" value={fmt.pct(stats.avgMargin)} />
        <Kpi label="Bloqueados para venda" value={fmt.num(stats.blocked)} tone={stats.blocked ? 'warn' : undefined} hint="faltam dados" />
        <Kpi label="Estoque baixo (≤ 5)" value={fmt.num(stats.low)} tone={stats.low ? 'warn' : undefined} />
      </div>

      <div className="adm-row adm-section">
        <input className="adm-search" type="search" placeholder="Buscar por nome ou SKU" value={q} onChange={(e) => setQ(e.target.value)} />
        <Tabs value={filter} onChange={setFilter} items={[
          { value: 'active', label: 'Ativos' }, { value: 'low', label: 'Estoque baixo' }, { value: 'blocked', label: 'Bloqueados' },
          { value: 'inactive', label: 'Inativos' }, { value: 'all', label: 'Todos' }]} />
      </div>

      <Card className="adm-section" flush>
        {error ? <ErrorBox error={error} retry={reload} /> : !data ? <Loading /> : rows.length === 0 ? <EmptyState title="Nenhum produto neste filtro" /> : (
          <div className="adm-table-wrap">
            <table className="adm-table">
              <thead><tr><th /><th>Produto</th><th>SKU</th><th className="r">Preço</th><th className="r">Membro</th><th className="r">Custo</th><th>Margem</th><th className="r">Disponível</th><th>Venda</th></tr></thead>
              <tbody>
                {rows.flatMap((p) => (p.skus.length ? p.skus : [null]).map((s, i) => (
                  <tr key={`${p.id}-${s?.id ?? 'x'}`} className="is-click" onClick={() => setEditing(p)}>
                    <td>{i === 0 && (p.picture ? <img src={p.picture} alt="" className="adm-thumb" /> : <span className="adm-thumb" style={{ display: 'block' }} />)}</td>
                    <td>{i === 0 && <><div className="adm-cell-title">{p.name}</div><div className="adm-cell-sub">{p.store_category_name || p.category_name}{!p.is_active && ' · inativo'}</div></>}</td>
                    {s ? <>
                      <td><div>{s.code}</div><div className="adm-cell-sub">{s.variant_name}</div></td>
                      <td className="r">{fmt.money(s.price_cents)}</td><td className="r">{fmt.money(s.member_price_cents)}</td>
                      <td className="r">{fmt.money(s.cost_cents)}</td><td><MarginBar value={s.margin} /></td>
                      <td className="r"><Badge tone={s.available <= 0 ? 'danger' : s.available <= 5 ? 'warn' : ''}>{s.available}</Badge></td>
                      <td>{!s.is_active ? <Badge>Inativo</Badge> : s.missing_sale_data.length ? <Badge tone="warn">Falta {s.missing_sale_data.join(', ')}</Badge> : s.sellable ? <Badge tone="ok">Vendável</Badge> : <Badge>Sem estoque</Badge>}</td>
                    </> : <td colSpan={7} className="adm-muted">Sem SKU cadastrado</td>}
                  </tr>
                )))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      <ProductDrawer product={editing} onClose={() => setEditing(null)} onChanged={reload} />
    </div>
  );
}

function ProductDrawer({ product, onClose, onChanged }: { product: Partial<AdminProduct> | null; onClose: () => void; onChanged: () => void }) {
  const { lookups, me } = useAdmin();
  const [d, setD] = useState<Partial<AdminProduct> | null>(null);
  const [skus, setSkus] = useState<AdminSKU[] | null>(null);
  const { busy, run } = useAction();
  const cur = d ?? product;
  const list = skus ?? product?.skus ?? [];
  const canEdit = me.can.catalog_edit;
  const set = (patch: Partial<AdminProduct>) => setD({ ...cur, ...patch });
  const close = () => { setD(null); setSkus(null); onClose(); };

  const save = () => run(async () => {
    const body = { name: cur?.name, category: cur?.category, store_category: cur?.store_category ?? null, short_description: cur?.short_description || '',
      description: cur?.description || '', conservation: cur?.conservation || '', image_url: cur?.image_url || '', is_active: cur?.is_active ?? true,
      is_recurring_food: !!cur?.is_recurring_food };
    const saved = cur?.id ? await adminApi.patch<AdminProduct>(`/products/${cur.id}/`, body) : await adminApi.post<AdminProduct>('/products/', body);
    setD(saved);
    setSkus(saved.skus);
    onChanged();
  }, 'Produto salvo');

  const upload = (file: File) => cur?.id && run(async () => {
    await uploadProductImage(cur.id!, file);
    const fresh = await adminApi.get<AdminProduct>(`/products/${cur.id}/`);
    setD(fresh);
    onChanged();
  }, 'Foto enviada');

  const updateSku = (s: AdminSKU) => { setSkus(list.map((x) => (x.id === s.id ? s : x))); onChanged(); };

  return (
    <Drawer open={!!product} wide title={cur?.id ? cur.name || 'Produto' : 'Novo produto'} onClose={close}
      footer={canEdit ? <><Btn onClick={close}>Fechar</Btn><Btn variant="primary" busy={busy} onClick={save}>{cur?.id ? 'Salvar produto' : 'Criar produto'}</Btn></> : undefined}>
      {cur && (
        <>
          <div className="adm-form">
            <Field label="Nome" wide><input value={cur.name || ''} onChange={(e) => set({ name: e.target.value })} disabled={!canEdit} /></Field>
            <Field label="Categoria (curadoria e box)"><select value={cur.category ?? ''} onChange={(e) => set({ category: Number(e.target.value) })} disabled={!canEdit}>
              <option value="" disabled>Escolha</option>{lookups?.kit_categories.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select></Field>
            <Field label="Categoria na loja"><select value={cur.store_category ?? ''} onChange={(e) => set({ store_category: e.target.value ? Number(e.target.value) : null })} disabled={!canEdit}>
              <option value="">Não aparece no menu</option>{lookups?.store_categories.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select></Field>
            <Field label="Resumo" wide><input value={cur.short_description || ''} onChange={(e) => set({ short_description: e.target.value })} disabled={!canEdit} /></Field>
            <Field label="Descrição" wide><textarea value={cur.description || ''} onChange={(e) => set({ description: e.target.value })} disabled={!canEdit} /></Field>
            <Field label="Conservação" wide><input value={cur.conservation || ''} onChange={(e) => set({ conservation: e.target.value })} disabled={!canEdit} /></Field>
            <Field label="Foto" wide hint={cur.id ? 'JPG ou PNG. Substitui a foto atual.' : 'Salve o produto para enviar a foto.'}>
              <div className="adm-row">
                {cur.picture && <img src={cur.picture} alt="" className="adm-thumb" style={{ width: 64, height: 64 }} />}
                <input type="file" accept="image/*" disabled={!cur.id || !canEdit} onChange={(e) => e.target.files?.[0] && upload(e.target.files[0])} />
              </div>
            </Field>
            <label className="adm-check"><input type="checkbox" checked={cur.is_active ?? true} onChange={(e) => set({ is_active: e.target.checked })} disabled={!canEdit} /> Produto ativo</label>
            <label className="adm-check"><input type="checkbox" checked={!!cur.is_recurring_food} onChange={(e) => set({ is_recurring_food: e.target.checked })} disabled={!canEdit} /> Disponível como ração recorrente</label>
          </div>

          {cur.id && (
            <div>
              <div className="adm-row" style={{ justifyContent: 'space-between', margin: '0.5rem 0' }}>
                <h3>Variações (SKUs)</h3>
                {canEdit && <Btn size="sm" onClick={() => setSkus([...list, { id: 0, product: cur.id!, code: '', variant_name: '', unit_description: '1 unidade', price_cents: null, member_price_cents: null, cost_cents: 0 } as AdminSKU])}>Adicionar SKU</Btn>}
              </div>
              <div className="adm-grid">
                {list.map((s, i) => <SkuEditor key={s.id || `new-${i}`} sku={s} canEdit={canEdit} canStock={me.roles.includes('gestor') || me.roles.includes('operacao') || me.is_superuser}
                  onSaved={(saved) => { if (!s.id) setSkus(list.map((x) => (x === s ? saved : x))); else updateSku(saved); onChanged(); }} />)}
                {list.length === 0 && <p className="adm-note">Nenhum SKU. Sem SKU o produto não pode ser vendido.</p>}
              </div>
            </div>
          )}
        </>
      )}
    </Drawer>
  );
}

function SkuEditor({ sku, canEdit, canStock, onSaved }: { sku: AdminSKU; canEdit: boolean; canStock: boolean; onSaved: (s: AdminSKU) => void }) {
  const [s, setS] = useState<AdminSKU>(sku);
  const [stockQty, setStockQty] = useState('');
  const [stockReason, setStockReason] = useState('');
  const { busy, run } = useAction();
  const set = (patch: Partial<AdminSKU>) => setS((cur) => ({ ...cur, ...patch }));
  const margin = s.price_cents ? (s.price_cents - s.cost_cents) / s.price_cents : null;
  const memberMargin = s.member_price_cents ? (s.member_price_cents - s.cost_cents) / s.member_price_cents : null;

  const save = () => run(async () => {
    const body = { product: s.product, code: s.code, variant_name: s.variant_name, unit_description: s.unit_description, price_cents: s.price_cents,
      member_price_cents: s.member_price_cents, cost_cents: s.cost_cents, weight_g: s.weight_g, length_cm: s.length_cm, width_cm: s.width_cm,
      height_cm: s.height_cm, is_active: s.is_active ?? true, sellable_in_store: s.sellable_in_store ?? true, ncm: s.ncm || '' };
    const saved = s.id ? await adminApi.patch<AdminSKU>(`/skus/${s.id}/`, body) : await adminApi.post<AdminSKU>('/skus/', body);
    setS(saved);
    onSaved(saved);
  }, 'SKU salvo');

  const moveStock = (kind: 'entry' | 'adjust') => run(async () => {
    const saved = await adminApi.post<AdminSKU>(`/skus/${s.id}/stock/`, { kind, quantity: Number(stockQty), reason: stockReason });
    setS(saved);
    setStockQty('');
    setStockReason('');
    onSaved(saved);
  }, kind === 'entry' ? 'Entrada registrada' : 'Ajuste registrado');

  const dim = (v: string | null | undefined) => v ?? '';
  return (
    <div className="adm-sub-card">
      <div className="adm-row" style={{ justifyContent: 'space-between' }}>
        <strong>{s.code || 'Novo SKU'} {s.variant_name && <span className="adm-muted">· {s.variant_name}</span>}</strong>
        {s.id ? <span className="adm-row"><Badge tone={s.available <= 0 ? 'danger' : s.available <= 5 ? 'warn' : 'ok'}>{s.available} disponíveis</Badge>
          {s.reserved > 0 && <Badge>{s.reserved} reservados</Badge>}</span> : null}
      </div>
      <div className="adm-form">
        <Field label="Código SKU"><input value={s.code} onChange={(e) => set({ code: e.target.value })} disabled={!canEdit} /></Field>
        <Field label="Variante"><input value={s.variant_name} onChange={(e) => set({ variant_name: e.target.value })} placeholder="300 g, tamanho M" disabled={!canEdit} /></Field>
        <Field label="Preço"><MoneyInput value={s.price_cents} onChange={(v) => set({ price_cents: v })} disabled={!canEdit} /></Field>
        <Field label="Preço de membro"><MoneyInput value={s.member_price_cents} onChange={(v) => set({ member_price_cents: v })} disabled={!canEdit} /></Field>
        <Field label="Custo" hint="Interno. Nunca aparece para o cliente."><MoneyInput value={s.cost_cents} onChange={(v) => set({ cost_cents: v ?? 0 })} disabled={!canEdit} /></Field>
        <Field label="Margem"><div className="adm-row"><MarginBar value={margin} /><span className="adm-note">membro</span><MarginBar value={memberMargin} /></div></Field>
        <Field label="Peso com embalagem (g)"><input type="number" value={s.weight_g ?? ''} onChange={(e) => set({ weight_g: e.target.value ? Number(e.target.value) : null })} disabled={!canEdit} /></Field>
        <Field label="Dimensões C × L × A (cm)">
          <div className="adm-row" style={{ flexWrap: 'nowrap' }}>
            <input value={dim(s.length_cm)} onChange={(e) => set({ length_cm: e.target.value || null })} aria-label="Comprimento" disabled={!canEdit} />
            <input value={dim(s.width_cm)} onChange={(e) => set({ width_cm: e.target.value || null })} aria-label="Largura" disabled={!canEdit} />
            <input value={dim(s.height_cm)} onChange={(e) => set({ height_cm: e.target.value || null })} aria-label="Altura" disabled={!canEdit} />
          </div>
        </Field>
        <label className="adm-check"><input type="checkbox" checked={s.is_active ?? true} onChange={(e) => set({ is_active: e.target.checked })} disabled={!canEdit} /> SKU ativo</label>
        <label className="adm-check"><input type="checkbox" checked={s.sellable_in_store ?? true} onChange={(e) => set({ sellable_in_store: e.target.checked })} disabled={!canEdit} /> Vende na loja avulsa</label>
      </div>
      {s.id > 0 && s.missing_sale_data?.length > 0 && <div className="adm-callout adm-callout--warn">Bloqueado para venda: falta {s.missing_sale_data.join(', ')}.</div>}
      <div className="adm-row">
        {canEdit && <Btn size="sm" variant="primary" busy={busy} onClick={save}>{s.id ? 'Salvar SKU' : 'Criar SKU'}</Btn>}
        {s.id > 0 && canStock && (
          <>
            <span className="adm-spacer" />
            <input type="number" placeholder="Qtd." value={stockQty} onChange={(e) => setStockQty(e.target.value)} style={{ width: 80 }} aria-label="Quantidade" />
            <input placeholder="Motivo (ajuste)" value={stockReason} onChange={(e) => setStockReason(e.target.value)} style={{ width: 160 }} aria-label="Motivo" />
            <Btn size="sm" disabled={!stockQty} onClick={() => moveStock('entry')}>Entrada</Btn>
            <Btn size="sm" disabled={!stockQty} onClick={() => moveStock('adjust')}>Ajuste ±</Btn>
          </>
        )}
      </div>
    </div>
  );
}
