import { useMemo, useRef, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { adminApi, MAX_PRODUCT_IMAGES, PACKING_FLAGS, uploadProductImages, type AdminProduct, type AdminSKU, type CategoryOption, type Lookups, type PurgePreview, type PurgeResult, type RemoveResult, useAdminApi } from '../api';
import { Badge, BulkBar, Btn, Card, ConfirmDelete, Drawer, EmptyState, ErrorBox, Field, fmt, Kpi, Loading, MarginBar, MoneyInput, PageHeader, SelectAllBox, SelectBox, Tabs, useAction, useAdmin, useBulk, useSelection } from '../ui';
import { currentMemberPrice, MemberPriceField } from '../memberPrice';

/** Frequências da ração recorrente (dias). 14 = quinzenal no Asaas (cobra a cada 14 dias). */
const FOOD_FREQS: [number, string][] = [[14, 'Quinzenal (a cada 14 dias)'], [30, 'Todo mês'], [60, 'A cada 60 dias']];

// Disponibilidade do produto (17/12/2026): exclusivo do box aparece no catálogo sem venda; exclusivo para membros
// aparece para todos, mas só o membro do Club compra.
const PURPOSE_HINT: Record<string, string> = {
  store_box: 'Vende na loja para todos e pode entrar nos boxes.',
  store: 'Vende na loja para todos. Não entra nos boxes.',
  box: 'Aparece no catálogo com o selo “Só no box” e o convite para assinar. Não vende avulso. Entra nos boxes.',
  members: 'Aparece no catálogo para todos com o selo “Exclusivo para membros”. Só quem é membro do Club compra. Entra nos boxes.',
  operational: 'Insumo da operação: não aparece na loja nem nos boxes.',
  promo: 'Brinde: não aparece na loja nem nos boxes.',
  internal: 'Uso interno: não aparece na loja nem nos boxes.',
};

type Filter = 'all' | 'active' | 'low' | 'blocked' | 'box' | 'inactive';

const BOX_PURPOSES = ['store_box', 'box', 'members'];

/** SKU de categoria de box que a curadoria ainda não pode usar: falta porte ou conferência. */
const boxIncomplete = (p: AdminProduct, s: AdminSKU, boxCats: Set<number>) => p.is_active && s.is_active && boxCats.has(p.category)
  && BOX_PURPOSES.includes(s.purpose || 'store_box') && (s.missing_box_data?.length ?? 0) > 0;

/** Categoria única (14/12/2026): um campo só. Ele decide menu da loja, boxes, margem e prefixo do SKU. */
function CategoryField({ value, options, disabled, onChange }: { value?: number; options: CategoryOption[]; disabled?: boolean; onChange: (id: number) => void }) {
  const picked = options.find((c) => c.id === value);
  const roots = options.filter((c) => c.parent === null);
  const hint = picked
    ? `${picked.in_store ? 'Aparece na loja' : 'Não aparece na loja'} · ${picked.boxes.length ? `pode entrar no ${picked.boxes.join(', ')}` : 'fora dos boxes'}. Regras em Configurações › Categorias.`
    : 'Define o menu da loja, os boxes, a margem e o prefixo do SKU. Edite as categorias em Configurações › Categorias.';
  return (
    <Field label="Categoria" hint={hint}>
      <select value={value ?? ''} onChange={(e) => onChange(Number(e.target.value))} disabled={disabled}>
        <option value="" disabled>Escolha</option>
        {roots.map((r) => r.has_children
          ? <optgroup key={r.id} label={r.name}>{options.filter((c) => c.parent === r.id).map((c) => <option key={c.id} value={c.id}>{c.name.split(' › ').pop()}</option>)}</optgroup>
          : <option key={r.id} value={r.id}>{r.name}</option>)}
        {picked && picked.has_children && <option value={picked.id} disabled>{picked.name} (escolha uma subcategoria)</option>}
      </select>
    </Field>
  );
}

/** Outras categorias em que o produto também aparece na loja (ex.: o mordedor bolinha porta-petisco também em Brinquedos). */
function ExtraCategoriesField({ main, value, options, disabled, onChange }: {
  main?: number; value: number[]; options: CategoryOption[]; disabled?: boolean; onChange: (ids: number[]) => void;
}) {
  const label = (c: CategoryOption) => c.name; // já vem "Departamento › Subcategoria"
  const picked = value.map((id) => options.find((c) => c.id === id)).filter((c): c is CategoryOption => !!c);
  const free = (c: CategoryOption) => c.id !== main && !value.includes(c.id);
  const roots = options.filter((c) => c.parent === null);
  return (
    <Field label="Também aparece em" wide
      hint="Opcional. O produto aparece também nessas categorias da loja (menu, vitrine e busca). Boxes, margem, prefixo do SKU e NF-e seguem a categoria principal.">
      <div className="adm-extra-cats">
        {picked.map((c) => (
          <span key={c.id} className="adm-extra-cats__item">
            {label(c)}{!c.in_store && <small> (fora da loja)</small>}
            {!disabled && <button type="button" aria-label={`Tirar ${label(c)}`} title="Tirar" onClick={() => onChange(value.filter((id) => id !== c.id))}>✕</button>}
          </span>
        ))}
        {!disabled && (
          <select value="" onChange={(e) => e.target.value && onChange([...value, Number(e.target.value)])} aria-label="Adicionar categoria">
            <option value="">{picked.length ? '+ Adicionar outra' : '+ Adicionar categoria'}</option>
            {roots.map((r) => r.has_children
              ? <optgroup key={r.id} label={r.name}>
                  {free(r) && <option value={r.id}>{r.name} (departamento todo)</option>}
                  {options.filter((c) => c.parent === r.id && free(c)).map((c) => <option key={c.id} value={c.id}>{c.name.split(' › ').pop()}</option>)}
                </optgroup>
              : free(r) && <option key={r.id} value={r.id}>{r.name}</option>)}
          </select>
        )}
        {disabled && picked.length === 0 && <span className="adm-note">Nenhuma.</span>}
      </div>
    </Field>
  );
}

/** Ids que o filtro de categoria aceita: a própria categoria e, se for um departamento, as subcategorias dele. */
function categoryScope(id: number, options: CategoryOption[]): Set<number> {
  const ids = new Set([id]);
  for (const c of options) if (c.parent === id) ids.add(c.id);
  return ids;
}

/** O produto está na categoria pela principal ou por "Também aparece em". */
const inCategories = (p: AdminProduct, ids: Set<number>) => ids.has(p.category) || (p.extra_categories || []).some((c) => ids.has(c));

export default function Products() {
  const { me, lookups } = useAdmin();
  const categories = lookups?.categories ?? [];
  const lowAt = lowStockAt(lookups);
  const [params, setParams] = useSearchParams();
  const catId = Number(params.get('categoria')) || null;
  const setCat = (id: number | null) => setParams((cur) => {
    const next = new URLSearchParams(cur);
    if (id) next.set('categoria', String(id)); else next.delete('categoria');
    return next;
  }, { replace: true });
  const canStock = me.roles.includes('gestor') || me.roles.includes('operacao') || me.is_superuser;
  const [q, setQ] = useState('');
  const [filter, setFilter] = useState<Filter>('active');
  const { data, error, reload } = useAdminApi<AdminProduct[]>('/admin/products/');
  const [editing, setEditing] = useState<Partial<AdminProduct> | null>(null);
  const [purging, setPurging] = useState<number[] | null>(null);
  const [boxBulk, setBoxBulk] = useState(false);
  const archived = useMemo(() => (data || []).filter((p) => !p.is_active), [data]);

  const boxCats = useMemo(() => new Set(categories.filter((c) => c.boxes.length > 0).map((c) => c.id)), [categories]);
  const boxPending = useMemo(() => (data || []).filter((p) => p.skus.some((s) => boxIncomplete(p, s, boxCats))).length, [data, boxCats]);

  // Busca + aba, sem a categoria: base das contagens que aparecem ao lado de cada categoria no filtro.
  const matched = useMemo(() => {
    const term = q.trim().toLowerCase();
    return (data || []).filter((p) => {
      if (term && !p.name.toLowerCase().includes(term) && !p.skus.some((s) => s.code.toLowerCase().includes(term))) return false;
      if (filter === 'active') return p.is_active;
      if (filter === 'inactive') return !p.is_active;
      if (filter === 'low') return p.is_active && p.skus.some((s) => s.is_active && s.available <= lowAt);
      if (filter === 'blocked') return p.is_active && p.skus.some((s) => s.is_active && s.missing_sale_data.length > 0);
      if (filter === 'box') return p.skus.some((s) => boxIncomplete(p, s, boxCats));
      return true;
    });
  }, [data, q, filter, lowAt, boxCats]);

  const catScope = useMemo(() => (catId ? categoryScope(catId, categories) : null), [catId, categories]);
  const rows = useMemo(() => (catScope ? matched.filter((p) => inCategories(p, catScope)) : matched), [matched, catScope]);

  const catCounts = useMemo(() => {
    const out = new Map<number, number>();
    for (const c of categories) out.set(c.id, matched.filter((p) => inCategories(p, categoryScope(c.id, categories))).length);
    return out;
  }, [matched, categories]);
  const catName = categories.find((c) => c.id === catId)?.name;

  const canEdit = !!me.can.catalog_edit;
  const sel = useSelection(canEdit ? rows.map((p) => p.id) : []);
  const bulk = useBulk();
  const setActive = async (active: boolean) => {
    await bulk.run(sel.selected, (id) => adminApi.patch(`/products/${id}/`, { is_active: active }),
      active ? 'Produtos ativados' : 'Produtos desativados');
    sel.clear();
    reload();
  };

  const stats = useMemo(() => {
    const skus = (data || []).filter((p) => p.is_active).flatMap((p) => p.skus.filter((s) => s.is_active));
    const stockValue = skus.reduce((a, s) => a + s.physical * s.cost_cents, 0);
    const priced = skus.filter((s) => s.margin !== null);
    return {
      skus: skus.length,
      stockValue,
      avgMargin: priced.length ? priced.reduce((a, s) => a + (s.margin || 0), 0) / priced.length : null,
      blocked: skus.filter((s) => s.missing_sale_data.length).length,
      low: skus.filter((s) => s.available <= lowAt).length,
    };
  }, [data, lowAt]);

  return (
    <div>
      <PageHeader title="Produtos e estoque"
        subtitle="Cadastro de produtos e variações (SKUs) com preço, preço de membro, custo e margem na hora. Clique na quantidade disponível para alterar o estoque."
        actions={me.can.catalog_edit && <Btn variant="primary" onClick={() => setEditing({ is_active: true, skus: [] })}>Novo produto</Btn>} />

      <div className="adm-grid adm-grid--kpi">
        <Kpi label="SKUs ativos" value={fmt.num(stats.skus)} />
        <Kpi label="Estoque a custo" value={fmt.money(stats.stockValue)} />
        <Kpi label="Margem média (preço cheio)" value={fmt.pct(stats.avgMargin)} />
        <Kpi label="Bloqueados para venda" value={fmt.num(stats.blocked)} tone={stats.blocked ? 'warn' : undefined} hint="faltam dados" />
        <Kpi label={`Estoque baixo (≤ ${lowAt})`} value={fmt.num(stats.low)} tone={stats.low ? 'warn' : undefined} />
      </div>

      <div className="adm-row adm-section">
        <input className="adm-search" type="search" placeholder="Buscar por nome ou SKU" value={q} onChange={(e) => setQ(e.target.value)} />
        <select className="adm-cat-filter" value={catId ?? ''} onChange={(e) => setCat(Number(e.target.value) || null)} aria-label="Filtrar por categoria">
          <option value="">Todas as categorias</option>
          {categories.filter((c) => c.parent === null).map((r) => {
            const subs = categories.filter((c) => c.parent === r.id);
            return subs.length
              ? <optgroup key={r.id} label={r.name}>
                  <option value={r.id}>{r.name} (todo) · {catCounts.get(r.id) ?? 0}</option>
                  {subs.map((c) => <option key={c.id} value={c.id}>{c.name.split(' › ').pop()} · {catCounts.get(c.id) ?? 0}</option>)}
                </optgroup>
              : <option key={r.id} value={r.id}>{r.name} · {catCounts.get(r.id) ?? 0}</option>;
          })}
        </select>
        {catId && <Btn size="sm" variant="ghost" onClick={() => setCat(null)}>Limpar categoria</Btn>}
        <Tabs value={filter} onChange={setFilter} items={[
          { value: 'active', label: 'Ativos' }, { value: 'low', label: 'Estoque baixo' }, { value: 'blocked', label: 'Bloqueados' },
          { value: 'box', label: `Falta para o box (${boxPending})` },
          { value: 'inactive', label: 'Arquivados' }, { value: 'all', label: 'Todos' }]} />
        {me.can.products_purge && filter === 'inactive' && archived.length > 0 && <>
          <span className="adm-spacer" />
          <Btn size="sm" variant="danger" onClick={() => setPurging([])}>Excluir definitivamente…</Btn>
        </>}
      </div>

      <BulkBar sel={sel}>
        <Btn size="sm" variant="primary" busy={bulk.busy} onClick={() => setActive(true)}>Ativar</Btn>
        <Btn size="sm" busy={bulk.busy} onClick={() => setActive(false)}>Desativar</Btn>
        <Btn size="sm" onClick={() => setBoxBulk(true)}>Indicação para o box…</Btn>
      </BulkBar>

      <Card className="adm-section" flush>
        {error ? <ErrorBox error={error} retry={reload} /> : !data ? <Loading /> : rows.length === 0 ? <EmptyState title={catName ? `Nenhum produto em ${catName} neste filtro` : 'Nenhum produto neste filtro'} /> : (
          <div className="adm-table-wrap">
            <table className="adm-table">
              <thead><tr>{canEdit && <th className="adm-check"><SelectAllBox sel={sel} /></th>}<th /><th>Produto</th><th>SKU</th><th className="r">Preço</th><th className="r">Membro</th><th className="r">Custo</th><th>Margem</th><th className="r">Disponível</th><th>Venda</th></tr></thead>
              <tbody>
                {rows.flatMap((p) => (p.skus.length ? p.skus : [null]).map((s, i) => (
                  <tr key={`${p.id}-${s?.id ?? 'x'}`} className="is-click" onClick={() => setEditing(p)}>
                    {canEdit && <td className="adm-check">{i === 0 && <SelectBox sel={sel} id={p.id} label={p.name} />}</td>}
                    <td>{i === 0 && (p.picture ? <img src={p.picture} alt="" className="adm-thumb" /> : <span className="adm-thumb" style={{ display: 'block' }} />)}</td>
                    <td>{i === 0 && <><div className="adm-cell-title">{p.name}</div><div className="adm-cell-sub">{p.category_name}{catScope && !catScope.has(p.category) && ' · também aparece aqui'}{!p.is_active && ' · arquivado'}</div></>}</td>
                    {s ? <>
                      <td><div>{s.code}</div><div className="adm-cell-sub">{s.variant_name}</div></td>
                      <td className="r">{fmt.money(s.price_cents)}</td><td className="r">{fmt.money(s.member_price_cents)}</td>
                      <td className="r">{fmt.money(s.cost_cents)}</td><td><MarginBar value={s.margin} /></td>
                      <td className="r" onClick={(e) => canStock && s.is_active && e.stopPropagation()}>
                        {canStock && s.is_active ? <StockCell sku={s} onSaved={reload} /> : <Badge tone={s.available <= 0 ? 'danger' : s.available <= lowAt ? 'warn' : ''}>{s.available}</Badge>}
                      </td>
                      <td>{!s.is_active ? <Badge>Inativo</Badge> : s.missing_sale_data.length ? <Badge tone="warn">Falta {s.missing_sale_data.join(', ')}</Badge> : s.sellable ? <Badge tone="ok">Vendável</Badge> : <Badge>Sem estoque</Badge>}
                        {boxIncomplete(p, s, boxCats) && <div className="adm-cell-sub">box: falta {s.missing_box_data!.join(' e ')}</div>}</td>
                    </> : <td colSpan={7} className="adm-muted">Sem SKU cadastrado</td>}
                  </tr>
                )))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      {boxBulk && <BoxProfileBulk products={(data || []).filter((p) => sel.has(p.id))} tags={lookups?.sku_tags ?? []}
        onClose={() => setBoxBulk(false)} onDone={() => { setBoxBulk(false); sel.clear(); reload(); }} />}
      <ProductDrawer product={editing} onClose={() => setEditing(null)} onChanged={reload}
        onPurge={me.can.products_purge ? (id) => { setEditing(null); setPurging([id]); } : undefined} />
      <PurgeDrawer open={purging !== null} initial={purging || []} archived={archived} onClose={() => setPurging(null)} onDone={reload} />
    </div>
  );
}

/** Configurações › Estoque baixo: SKU com até esta quantidade disponível fica em alerta (padrão 5). */
function lowStockAt(lookups: Lookups | null): number {
  return lookups?.low_stock_threshold ?? 5;
}

/** Quantidade disponível editável direto na tabela: clica, digita, Enter (Esc cancela). */
function StockCell({ sku, onSaved }: { sku: AdminSKU; onSaved: () => void }) {
  const [editing, setEditing] = useState(false);
  const [val, setVal] = useState(String(sku.available));
  const { busy, run } = useAction();
  const saving = useRef(false);
  const lowAt = lowStockAt(useAdmin().lookups);
  const tone = sku.available <= 0 ? 'danger' : sku.available <= lowAt ? 'warn' : '';
  const save = async () => {
    const n = Number(val);
    if (saving.current) return;
    if (val === '' || !Number.isInteger(n) || n === sku.available) { setEditing(false); setVal(String(sku.available)); return; }
    saving.current = true;
    const ok = await run(() => adminApi.post(`/skus/${sku.id}/stock/`, { kind: 'set', quantity: n }), `${sku.code}: ${n} disponíveis`);
    saving.current = false;
    if (ok) { setEditing(false); onSaved(); }
  };
  if (!editing) {
    return (
      <button type="button" className="adm-stock-btn" title="Alterar quantidade disponível" onClick={() => { setVal(String(sku.available)); setEditing(true); }}>
        <Badge tone={tone}>{sku.available}</Badge><span className="adm-stock-btn__edit" aria-hidden>✎</span>
      </button>
    );
  }
  return (
    <input className="adm-stock-input" style={{ width: 84 }} type="number" min={0} autoFocus value={val} disabled={busy} aria-label={`Quantidade disponível de ${sku.code}`}
      onChange={(e) => setVal(e.target.value)} onBlur={save}
      onKeyDown={(e) => { if (e.key === 'Enter') save(); if (e.key === 'Escape') { setEditing(false); setVal(String(sku.available)); } }} />
  );
}

/** Botão que pede um segundo clique antes de excluir. */
function ProductDrawer({ product, onClose, onChanged, onPurge }: {
  product: Partial<AdminProduct> | null; onClose: () => void; onChanged: () => void; onPurge?: (id: number) => void;
}) {
  const { lookups, me, toast } = useAdmin();
  const [d, setD] = useState<Partial<AdminProduct> | null>(null);
  const [skus, setSkus] = useState<AdminSKU[] | null>(null);
  const { busy, run } = useAction();
  const cur = d ?? product;
  const list = skus ?? product?.skus ?? [];
  const canEdit = me.can.catalog_edit;
  const set = (patch: Partial<AdminProduct>) => setD({ ...cur, ...patch });
  const close = () => { setD(null); setSkus(null); onClose(); };

  const save = () => run(async () => {
    const body = { name: cur?.name, category: cur?.category, extra_categories: (cur?.extra_categories || []).filter((id) => id !== cur?.category), short_description: cur?.short_description || '',
      description: cur?.description || '', conservation: cur?.conservation || '', image_url: cur?.image_url || '', is_active: cur?.is_active ?? true,
      is_recurring_food: !!cur?.is_recurring_food,
      ...(cur?.is_recurring_food ? { recurring_frequencies: cur?.recurring_frequencies?.length ? cur.recurring_frequencies : [30] } : {}), brand: cur?.brand || '', supplier: cur?.supplier || '' };
    const saved = cur?.id ? await adminApi.patch<AdminProduct>(`/products/${cur.id}/`, body) : await adminApi.post<AdminProduct>('/products/', body);
    setD(saved);
    setSkus(saved.skus);
    onChanged();
  }, 'Produto salvo');

  const photos = cur?.images ?? [];
  const photoAction = (fn: () => Promise<AdminProduct>, msg: string) => run(async () => {
    const fresh = await fn();
    setD({ ...cur, images: fresh.images, picture: fresh.picture });
    onChanged();
  }, msg);
  const upload = (files: File[]) => cur?.id && files.length > 0 && photoAction(() => uploadProductImages(cur.id!, files),
    files.length > 1 ? `${files.length} fotos enviadas` : 'Foto enviada');
  const removePhoto = (imgId: number) => photoAction(() => adminApi.del<AdminProduct>(`/products/${cur!.id}/images/${imgId}/`), 'Foto removida');
  const movePhoto = (from: number, to: number) => {
    const ids = photos.map((p) => p.id as number);
    const [moved] = ids.splice(from, 1);
    ids.splice(to, 0, moved);
    return photoAction(() => adminApi.post<AdminProduct>(`/products/${cur!.id}/images/order/`, { ids }), to === 0 ? 'Foto principal definida' : 'Ordem atualizada');
  };

  const updateSku = (s: AdminSKU) => { setSkus(list.map((x) => (x.id === s.id ? s : x))); onChanged(); };

  const remove = () => cur?.id && run(async () => {
    const r = await adminApi.del<RemoveResult>(`/products/${cur.id}/`);
    toast(r.message);
    onChanged();
    close();
  });

  const skuRemoved = (s: AdminSKU, r: RemoveResult) => {
    toast(r.message);
    setSkus(r.result === 'deleted' ? list.filter((x) => x.id !== s.id) : list.map((x) => (x.id === s.id ? { ...x, is_active: false, sellable_in_store: false } : x)));
    onChanged();
  };

  return (
    <Drawer open={!!product} wide title={cur?.id ? cur.name || 'Produto' : 'Novo produto'} onClose={close}
      footer={canEdit ? <>
        {cur?.id ? (cur.is_active === false && product?.is_active === false
          ? onPurge && <Btn size="sm" variant="danger" onClick={() => onPurge(cur.id!)}>Excluir definitivamente…</Btn>
          : <ConfirmDelete label="Excluir produto" busy={busy} onConfirm={remove} />) : null}
        <span className="adm-spacer" />
        <Btn onClick={close}>Fechar</Btn><Btn variant="primary" busy={busy} onClick={save}>{cur?.id ? 'Salvar produto' : 'Criar produto'}</Btn></> : undefined}>
      {cur && (
        <>
          <div className="adm-form">
            <Field label="Nome" wide><input value={cur.name || ''} onChange={(e) => set({ name: e.target.value })} disabled={!canEdit} /></Field>
            <CategoryField value={cur.category} options={lookups?.categories ?? []} disabled={!canEdit} onChange={(category) => set({ category })} />
            <ExtraCategoriesField main={cur.category} value={(cur.extra_categories || []).filter((id) => id !== cur.category)} options={lookups?.categories ?? []}
              disabled={!canEdit} onChange={(extra_categories) => set({ extra_categories })} />
            <Field label="Marca"><input value={cur.brand || ''} onChange={(e) => set({ brand: e.target.value })} disabled={!canEdit} /></Field>
            <Field label="Fornecedor" hint="Interno. Usado nos filtros da precificação."><input value={cur.supplier || ''} onChange={(e) => set({ supplier: e.target.value })} disabled={!canEdit} /></Field>
            <Field label="Resumo" wide><input value={cur.short_description || ''} onChange={(e) => set({ short_description: e.target.value })} disabled={!canEdit} /></Field>
            <Field label="Descrição" wide><textarea value={cur.description || ''} onChange={(e) => set({ description: e.target.value })} disabled={!canEdit} /></Field>
            <Field label="Conservação" wide><input value={cur.conservation || ''} onChange={(e) => set({ conservation: e.target.value })} disabled={!canEdit} /></Field>
            <Field label={`Fotos (até ${MAX_PRODUCT_IMAGES})`} wide
              hint={!cur.id ? 'Salve o produto para enviar as fotos.' : 'JPG, PNG ou WebP. A primeira é a foto principal da vitrine. Use as setas para mudar a ordem.'}>
              <div className="adm-photos">
                {photos.map((ph, i) => (
                  <figure key={ph.id ?? ph.url} className="adm-photo">
                    <img src={ph.url} alt={`Foto ${i + 1}`} />
                    {i === 0 && <span className="adm-photo__main">Principal</span>}
                    {canEdit && ph.id !== null && (
                      <figcaption className="adm-photo__actions">
                        <button type="button" disabled={busy || i === 0} onClick={() => movePhoto(i, i - 1)} aria-label="Mover para a esquerda" title="Mover para a esquerda">←</button>
                        {i > 0 && <button type="button" disabled={busy} onClick={() => movePhoto(i, 0)} title="Tornar principal" aria-label="Tornar principal">★</button>}
                        <button type="button" disabled={busy || i === photos.length - 1} onClick={() => movePhoto(i, i + 1)} aria-label="Mover para a direita" title="Mover para a direita">→</button>
                        <button type="button" className="is-danger" disabled={busy} onClick={() => removePhoto(ph.id as number)} aria-label="Remover foto" title="Remover foto">✕</button>
                      </figcaption>
                    )}
                  </figure>
                ))}
                {canEdit && cur.id && photos.length < MAX_PRODUCT_IMAGES && (
                  <label className={`adm-photo adm-photo--add ${busy ? 'is-busy' : ''}`}>
                    <input type="file" accept="image/jpeg,image/png,image/webp" multiple disabled={busy}
                      onChange={(e) => {
                        const files = Array.from(e.target.files || []).slice(0, MAX_PRODUCT_IMAGES - photos.length);
                        e.target.value = '';
                        upload(files);
                      }} />
                    <span aria-hidden>+</span>
                    <small>{photos.length === 0 ? 'Adicionar fotos' : `Mais ${MAX_PRODUCT_IMAGES - photos.length}`}</small>
                  </label>
                )}
                {photos.length === 0 && !cur.id && <span className="adm-note">Nenhuma foto ainda.</span>}
                {photos.length === 0 && cur.id && cur.picture && <img src={cur.picture} alt="" className="adm-photo" />}
              </div>
            </Field>
            <label className="adm-check"><input type="checkbox" checked={cur.is_active ?? true} onChange={(e) => set({ is_active: e.target.checked })} disabled={!canEdit} /> Produto ativo</label>
            <label className="adm-check"><input type="checkbox" checked={!!cur.is_recurring_food} onChange={(e) => set({ is_recurring_food: e.target.checked })} disabled={!canEdit} /> Pode virar pedido recorrente (ração: o cliente escolhe a frequência ao pôr no carrinho)</label>
            {cur.is_recurring_food && (
              <Field label="Frequências que o cliente pode escolher" hint="Para pacotes menores, libere a quinzenal. Marque ao menos uma. Quem já assina mantém a frequência contratada.">
                <div className="adm-row" style={{ gap: '1rem', flexWrap: 'wrap' }}>
                  {FOOD_FREQS.map(([days, text]) => {
                    const list = cur.recurring_frequencies?.length ? cur.recurring_frequencies : [30];
                    const on = list.includes(days);
                    return (
                      <label className="adm-check" key={days}>
                        <input type="checkbox" checked={on} disabled={!canEdit || (on && list.length === 1)}
                          onChange={(e) => set({ recurring_frequencies: e.target.checked ? [...list, days].sort((a, b) => a - b) : list.filter((f) => f !== days) })} /> {text}
                      </label>
                    );
                  })}
                </div>
              </Field>
            )}
          </div>

          {cur.id && (
            <div>
              <div className="adm-row" style={{ justifyContent: 'space-between', margin: '0.5rem 0' }}>
                <h3>Variações (SKUs)</h3>
                {canEdit && <Btn size="sm" onClick={() => setSkus([...list, { id: 0, product: cur.id!, code: '', variant_name: '', unit_description: '1 unidade', price_cents: null, member_price_cents: null, cost_cents: 0 } as AdminSKU])}>Adicionar SKU</Btn>}
              </div>
              <div className="adm-grid">
                {list.map((s, i) => <SkuEditor key={s.id ? `${s.id}-${s.is_active}` : `new-${i}`} sku={s} canEdit={canEdit} canStock={me.roles.includes('gestor') || me.roles.includes('operacao') || me.is_superuser}
                  onSaved={(saved) => { if (!s.id) setSkus(list.map((x) => (x === s ? saved : x))); else updateSku(saved); onChanged(); }}
                  onRemoved={(r) => skuRemoved(s, r)} onDiscard={() => setSkus(list.filter((x) => x !== s))} />)}
                {list.length === 0 && <p className="adm-note">Nenhum SKU. Sem SKU o produto não pode ser vendido.</p>}
              </div>
            </div>
          )}
        </>
      )}
    </Drawer>
  );
}

const ORIGINS: [number, string][] = [[0, 'Nacional'], [1, 'Importado direto'], [2, 'Importado comprado no Brasil'],
  [3, 'Nacional com mais de 40% importado'], [5, 'Nacional com até 40% importado'], [6, 'Importado direto sem similar nacional'],
  [7, 'Importado no Brasil sem similar nacional'], [8, 'Nacional com mais de 70% importado']];

function SkuEditor({ sku, canEdit, canStock, onSaved, onRemoved, onDiscard }: {
  sku: AdminSKU; canEdit: boolean; canStock: boolean; onSaved: (s: AdminSKU) => void; onRemoved: (r: RemoveResult) => void; onDiscard: () => void;
}) {
  const [s, setS] = useState<AdminSKU>(sku);
  const [stockQty, setStockQty] = useState(sku.id ? String(sku.available ?? 0) : '');
  const [saved, setSaved] = useState<AdminSKU>(sku);
  const { lookups } = useAdmin();
  const lowAt = lowStockAt(lookups);
  const { busy, run } = useAction();
  const set = (patch: Partial<AdminSKU>) => setS((cur) => ({ ...cur, ...patch }));
  const margin = s.price_cents ? (s.price_cents - s.cost_cents) / s.price_cents : null;
  const memberBp = s.id ? s.member_discount_bp : lookups?.member_discount_bp;
  const memberPrice = currentMemberPrice(s, s.id ? saved : undefined, memberBp);
  const memberMargin = memberPrice ? (memberPrice - s.cost_cents) / memberPrice : null;

  const save = () => run(async () => {
    const body = { product: s.product, code: s.code, variant_name: s.variant_name, unit_description: s.unit_description, price_cents: s.price_cents,
      member_price_cents: s.member_price_cents, member_price_auto: s.member_price_auto ?? true, cost_cents: s.cost_cents, weight_g: s.weight_g, length_cm: s.length_cm, width_cm: s.width_cm,
      height_cm: s.height_cm, ...Object.fromEntries(PACKING_FLAGS.map((f) => [f.key, s[f.key] ?? f.standard])), is_active: s.is_active ?? true, sellable_in_store: s.sellable_in_store ?? true, ncm: s.ncm || '',
      icms_origin: s.icms_origin ?? null, promo_price_cents: s.promo_price_cents ?? null, promo_starts_at: s.promo_starts_at || null,
      promo_ends_at: s.promo_ends_at || null, min_price_cents: s.min_price_cents ?? null,
      gtin: s.gtin || '', cest: s.cest || '', ncm_status: s.ncm_status || '', purpose: s.purpose || 'store_box',
      suitable_sizes: s.suitable_sizes || [], suitable_bite: s.suitable_bite || [], suitable_life_stages: s.suitable_life_stages || [],
      contains: s.contains || [], attributes_complete: !!s.attributes_complete };
    const fresh = s.id ? await adminApi.patch<AdminSKU>(`/skus/${s.id}/`, body) : await adminApi.post<AdminSKU>('/skus/', body);
    setS(fresh);
    setSaved(fresh);
    onSaved(fresh);
  }, 'SKU salvo');

  const setStock = () => run(async () => {
    const saved = await adminApi.post<AdminSKU>(`/skus/${s.id}/stock/`, { kind: 'set', quantity: Number(stockQty) });
    setS(saved);
    setStockQty(String(saved.available));
    onSaved(saved);
  }, 'Estoque atualizado');

  const remove = () => run(async () => onRemoved(await adminApi.del<RemoveResult>(`/skus/${s.id}/`)));

  const dim = (v: string | null | undefined) => v ?? '';
  return (
    <div className="adm-sub-card">
      <div className="adm-row" style={{ justifyContent: 'space-between' }}>
        <strong>{s.code || 'Novo SKU'} {s.variant_name && <span className="adm-muted">· {s.variant_name}</span>}</strong>
        {s.id ? <span className="adm-row"><Badge tone={s.available <= 0 ? 'danger' : s.available <= lowAt ? 'warn' : 'ok'}>{s.available} disponíveis</Badge>
          {s.reserved > 0 && <Badge>{s.reserved} reservados</Badge>}</span> : null}
      </div>
      <div className="adm-form">
        <Field label="Código SKU"><input value={s.code} onChange={(e) => set({ code: e.target.value })} disabled={!canEdit} /></Field>
        <Field label="Variante"><input value={s.variant_name} onChange={(e) => set({ variant_name: e.target.value })} placeholder="300 g, tamanho M" disabled={!canEdit} /></Field>
        <Field label="Preço"><MoneyInput value={s.price_cents} onChange={(v) => set({ price_cents: v })} disabled={!canEdit} /></Field>
        <MemberPriceField value={s} saved={s.id ? saved : undefined} discountBp={memberBp} onChange={set} disabled={!canEdit} />
        <Field label="Preço promocional" hint={s.promo_active ? 'Promoção valendo agora na loja.' : 'Vale só no período abaixo. Não entra na ração recorrente.'}>
          <MoneyInput value={s.promo_price_cents ?? null} onChange={(v) => set({ promo_price_cents: v })} disabled={!canEdit} /></Field>
        <Field label="Promoção de / até" hint="Vazio = sem limite.">
          <div className="adm-row" style={{ flexWrap: 'nowrap' }}>
            <input type="datetime-local" value={toLocalInput(s.promo_starts_at)} onChange={(e) => set({ promo_starts_at: fromLocalInput(e.target.value) })} aria-label="Início da promoção" disabled={!canEdit} />
            <input type="datetime-local" value={toLocalInput(s.promo_ends_at)} onChange={(e) => set({ promo_ends_at: fromLocalInput(e.target.value) })} aria-label="Fim da promoção" disabled={!canEdit} />
          </div>
        </Field>
        <Field label="Preço mínimo" hint="Piso: nenhum preço pode ficar abaixo."><MoneyInput value={s.min_price_cents ?? null} onChange={(v) => set({ min_price_cents: v })} disabled={!canEdit} /></Field>
        <Field label="Custo" hint="Interno. Nunca aparece para o cliente."><MoneyInput value={s.cost_cents} onChange={(v) => set({ cost_cents: v ?? 0 })} disabled={!canEdit} /></Field>
        <Field label="Margem"><div className="adm-row"><MarginBar value={margin} /><span className="adm-note">membro</span><MarginBar value={memberMargin} /></div></Field>
        <Field label="Peso bruto do produto (g)" hint="Com a embalagem dele, sem a caixa de envio."><input type="number" value={s.weight_g ?? ''} onChange={(e) => set({ weight_g: e.target.value ? Number(e.target.value) : null })} disabled={!canEdit} /></Field>
        <Field label="Dimensões C × L × A (cm)">
          <div className="adm-row" style={{ flexWrap: 'nowrap' }}>
            <input value={dim(s.length_cm)} onChange={(e) => set({ length_cm: e.target.value || null })} aria-label="Comprimento" disabled={!canEdit} />
            <input value={dim(s.width_cm)} onChange={(e) => set({ width_cm: e.target.value || null })} aria-label="Largura" disabled={!canEdit} />
            <input value={dim(s.height_cm)} onChange={(e) => set({ height_cm: e.target.value || null })} aria-label="Altura" disabled={!canEdit} />
          </div>
        </Field>
        <Field label="Na expedição" hint="Usado para escolher a embalagem do frete na loja." wide>
          <span className="adm-row">{PACKING_FLAGS.map((f) => <label key={f.key} className="adm-check"><input type="checkbox" checked={s[f.key] ?? f.standard} onChange={(e) => set({ [f.key]: e.target.checked })} disabled={!canEdit} /> {f.label}</label>)}</span></Field>
        <Field label="NCM" hint="8 dígitos, definido com o contador. Obrigatório para a NF-e.">
          <input value={s.ncm || ''} inputMode="numeric" maxLength={10} placeholder="00000000" onChange={(e) => set({ ncm: e.target.value })} disabled={!canEdit} /></Field>
        <Field label="Origem da mercadoria" hint="Vazio usa a origem padrão das regras da NF-e.">
          <select value={s.icms_origin ?? ''} onChange={(e) => set({ icms_origin: e.target.value === '' ? null : Number(e.target.value) })} disabled={!canEdit}>
            <option value="">Padrão das regras da NF-e</option>
            {ORIGINS.map(([v, label]) => <option key={v} value={v}>{v} · {label}</option>)}
          </select></Field>
        <Field label="Situação do NCM" hint="Vem como 'informado pelo fornecedor' da nota de compra. Marque validado depois de conferir com o contador.">
          <select value={s.ncm_status || ''} onChange={(e) => set({ ncm_status: e.target.value })} disabled={!canEdit}>
            <option value="">Sem NCM</option><option value="supplier">Informado pelo fornecedor</option>
            <option value="validated">Validado</option><option value="divergent">Divergente</option></select></Field>
        <Field label="CEST" hint="Quando houver substituição tributária.">
          <input value={s.cest || ''} inputMode="numeric" maxLength={7} onChange={(e) => set({ cest: e.target.value })} disabled={!canEdit} /></Field>
        <Field label="EAN / GTIN" hint="Código de barras. Usado para reconhecer o produto nas notas de compra.">
          <input value={s.gtin || ''} inputMode="numeric" maxLength={14} onChange={(e) => set({ gtin: e.target.value })} disabled={!canEdit} /></Field>
        <Field label="Disponibilidade" hint={PURPOSE_HINT[s.purpose || 'store_box']}>
          <select value={s.purpose || 'store_box'} onChange={(e) => set({ purpose: e.target.value })} disabled={!canEdit}>
            <option value="store_box">Loja e boxes</option><option value="store">Só loja</option>
            <option value="box">Exclusivo do box</option><option value="members">Exclusivo para membros</option>
            <option value="operational">Insumo operacional</option><option value="promo">Brinde</option><option value="internal">Uso interno</option></select></Field>
        {!!s.last_cost_cents && <p className="adm-muted" style={{ margin: 0 }}>Custo médio {fmt.money(s.cost_cents)} · última compra {fmt.money(s.last_cost_cents)}</p>}
        <label className="adm-check"><input type="checkbox" checked={s.is_active ?? true} onChange={(e) => set({ is_active: e.target.checked })} disabled={!canEdit} /> SKU ativo</label>
        <label className="adm-check"><input type="checkbox" checked={s.sellable_in_store ?? true} onChange={(e) => set({ sellable_in_store: e.target.checked })} disabled={!canEdit} /> Vende na loja avulsa</label>
      </div>
      {BOX_PURPOSES.includes(s.purpose || 'store_box') && <BoxProfile sku={s} tags={lookups?.sku_tags ?? []} disabled={!canEdit} onChange={set} />}
      {s.id > 0 && s.missing_sale_data?.length > 0 && <div className="adm-callout adm-callout--warn">Bloqueado para venda: falta {s.missing_sale_data.join(', ')}.</div>}
      {s.id > 0 && !s.missing_sale_data?.length && (s.recommended_data?.length ?? 0) > 0 && <div className="adm-callout">Pode vender, mas vale completar: {s.recommended_data!.join(', ')}. Sem medidas, o frete usa o pacote padrão.</div>}
      {s.id > 0 && canStock && s.is_active && (
        <div className="adm-stock-set">
          <label htmlFor={`stock-${s.id}`}>Quantidade disponível</label>
          <input id={`stock-${s.id}`} style={{ width: 110 }} type="number" min={0} value={stockQty} onChange={(e) => setStockQty(e.target.value)}
            onKeyDown={(e) => e.key === 'Enter' && stockQty !== '' && setStock()} />
          <Btn size="sm" busy={busy} disabled={stockQty === '' || Number(stockQty) === s.available} onClick={setStock}>Atualizar estoque</Btn>
          {s.reserved > 0 && <span className="adm-note">{s.reserved} reservados para pedidos e boxes, fora desta conta.</span>}
        </div>
      )}
      <div className="adm-row">
        {canEdit && <Btn size="sm" variant="primary" busy={busy} onClick={save}>{s.id ? 'Salvar SKU' : 'Criar SKU'}</Btn>}
        <span className="adm-spacer" />
        {canEdit && (s.id > 0 ? <ConfirmDelete label="Excluir SKU" busy={busy} onConfirm={remove} />
          : <Btn size="sm" variant="ghost" onClick={onDiscard}>Descartar</Btn>)}
      </div>
    </div>
  );
}

const SIZES: [string, string][] = [['pequeno', 'Pequeno'], ['medio', 'Médio'], ['grande', 'Grande']];
const BITES: [string, string][] = [['leve', 'Leve'], ['moderada', 'Moderada'], ['forte', 'Forte (destruidor)']];
const STAGES: [string, string][] = [['filhote', 'Filhote (até 1 ano)'], ['adulto', 'Adulto'], ['senior', 'Sênior (8 anos ou mais)']];

function CheckGroup({ label, hint, options, value, disabled, onChange }: {
  label: string; hint: string; options: [string, string][]; value: string[]; disabled: boolean; onChange: (v: string[]) => void;
}) {
  return (
    <div className="adm-box-profile__group" role="group" aria-label={label}>
      <strong>{label}</strong> <span className="adm-note">{hint}</span>
      <div className="adm-row" style={{ gap: '0.4rem 1rem', flexWrap: 'wrap', marginTop: '0.3rem' }}>
        {options.map(([v, text]) => (
          <label key={v} className="adm-check"><input type="checkbox" checked={value.includes(v)} disabled={disabled}
            onChange={(e) => onChange(e.target.checked ? [...value, v] : value.filter((x) => x !== v))} /> {text}</label>
        ))}
      </div>
    </div>
  );
}

/** O que a curadoria precisa saber para pôr o SKU num box. Sem porte e sem a conferência, ela não usa o produto. */
function BoxProfile({ sku, tags, disabled, many, onChange }: {
  many?: boolean; sku: Pick<AdminSKU, 'suitable_sizes' | 'suitable_bite' | 'suitable_life_stages' | 'contains' | 'attributes_complete'>; tags: NonNullable<Lookups['sku_tags']>; disabled: boolean; onChange: (patch: Partial<AdminSKU>) => void;
}) {
  const sizes = sku.suitable_sizes || [];
  return (
    <section className="adm-box-profile">
      <h4>Indicação para o box</h4>
      <p className="adm-note">A curadoria só usa este produto nos boxes com o porte marcado e a conferência feita.</p>
      <CheckGroup label="Portes" hint="Obrigatório. Marque todos os que podem usar." options={SIZES} value={sizes} disabled={disabled}
        onChange={(v) => onChange({ suitable_sizes: v, ...(v.length ? {} : { attributes_complete: false }) })} />
      <CheckGroup label="Mordida" hint="Vazio = qualquer." options={BITES} value={sku.suitable_bite || []} disabled={disabled} onChange={(v) => onChange({ suitable_bite: v })} />
      <CheckGroup label="Fase de vida" hint="Vazio = qualquer." options={STAGES} value={sku.suitable_life_stages || []} disabled={disabled} onChange={(v) => onChange({ suitable_life_stages: v })} />
      {tags.length > 0
        ? <CheckGroup label="Contém" hint="Ingredientes e materiais. É o que tira o produto do box de um cão com restrição." options={tags.map((t) => [t.code, t.name])}
            value={sku.contains || []} disabled={disabled} onChange={(v) => onChange({ contains: v })} />
        : <p className="adm-note">Nenhum ingrediente ou material cadastrado. Crie em Configurações › Categorias e atributos › Atributos.</p>}
      <label className="adm-check"><input type="checkbox" checked={!!sku.attributes_complete} disabled={disabled || sizes.length === 0}
        onChange={(e) => onChange({ attributes_complete: e.target.checked })} /> Conferi o porte, os ingredientes e os materiais {many ? 'de todos os produtos da lista' : 'deste produto'}</label>
    </section>
  );
}

/** Mesma indicação para vários produtos parecidos. Os ingredientes marcados somam aos que cada produto já tem. */
function BoxProfileBulk({ products, tags, onClose, onDone }: {
  products: AdminProduct[]; tags: NonNullable<Lookups['sku_tags']>; onClose: () => void; onDone: () => void;
}) {
  const [v, setV] = useState<Partial<AdminSKU>>({ suitable_sizes: [], suitable_bite: [], suitable_life_stages: [], contains: [], attributes_complete: false });
  const bulk = useBulk();
  const skus = products.flatMap((p) => p.skus.filter((s) => s.is_active && BOX_PURPOSES.includes(s.purpose || 'store_box')).map((s) => ({ p, s })));
  const save = async () => {
    await bulk.run(skus.map(({ s }) => s.id), (id) => {
      const own = skus.find((x) => x.s.id === id)!.s.contains || [];
      return adminApi.patch(`/skus/${id}/`, { ...v, contains: [...new Set([...own, ...(v.contains || [])])] });
    }, 'Indicação para o box salva');
    onDone();
  };
  return (
    <Drawer open wide title={`Indicação para o box · ${products.length} produto(s)`} onClose={onClose} footer={<>
      <span className="adm-spacer" /><Btn onClick={onClose}>Cancelar</Btn>
      <Btn variant="primary" busy={bulk.busy} disabled={!skus.length || !v.suitable_sizes?.length} onClick={save}>Salvar em {skus.length} SKU(s)</Btn></>}>
      <div className="adm-callout adm-callout--warn">Vale igual para todos os produtos abaixo, no lugar do porte, da mordida e da fase que eles tinham. Junte só produtos parecidos: um ingrediente que ficar sem marcar pode levar o produto a um cão com restrição.</div>
      <ul>{skus.map(({ p, s }) => <li key={s.id}>{p.name}{s.variant_name && ` · ${s.variant_name}`}{(s.contains?.length ?? 0) > 0 && <span className="adm-note"> já contém: {s.contains!.map((c) => tags.find((t) => t.code === c)?.name ?? c).join(', ')}</span>}</li>)}</ul>
      {skus.length === 0 && <p className="adm-muted">Nenhum SKU ativo que possa entrar em box na seleção.</p>}
      <BoxProfile many sku={v as AdminSKU} tags={tags} disabled={false} onChange={(patch) => setV((cur) => ({ ...cur, ...patch }))} />
    </Drawer>
  );
}

/**
 * Exclusão definitiva de produtos de teste já arquivados. Mostra antes tudo o que sai junto (pedidos, boxes, envios,
 * cobranças de teste) e só apaga depois de digitar a palavra de confirmação. Só gestor.
 */
function PurgeDrawer({ open, initial, archived, onClose, onDone }: {
  open: boolean; initial: number[]; archived: AdminProduct[]; onClose: () => void; onDone: () => void;
}) {
  const { toast } = useAdmin();
  const [sel, setSel] = useState<Set<number>>(new Set());
  const [preview, setPreview] = useState<PurgePreview | null>(null);
  const [word, setWord] = useState('');
  const { busy, run } = useAction();
  const key = initial.join(',');
  const [openedWith, setOpenedWith] = useState<string | null>(null);
  if (open && openedWith !== key) { setOpenedWith(key); setSel(new Set(initial)); setPreview(null); setWord(''); }
  if (!open && openedWith !== null) setOpenedWith(null);

  const toggle = (id: number) => { const n = new Set(sel); if (n.has(id)) n.delete(id); else n.add(id); setSel(n); setPreview(null); setWord(''); };
  const all = archived.length > 0 && archived.every((p) => sel.has(p.id));
  const toggleAll = () => { setSel(all ? new Set() : new Set(archived.map((p) => p.id))); setPreview(null); setWord(''); };
  const ids = [...sel].sort((a, b) => a - b);

  const check = () => run(async () => setPreview(await adminApi.get<PurgePreview>(`/products/purge-preview/?ids=${ids.join(',')}`)));
  const confirm = () => run(async () => {
    const r = await adminApi.post<PurgeResult>('/products/purge/', { ids, confirm: word });
    toast(r.message);
    onDone();
    onClose();
  });
  const ready = !!preview && preview.blockers.length === 0 && word.trim().toUpperCase() === preview.confirm_word;

  return (
    <Drawer open={open} wide title="Excluir produtos de teste definitivamente" onClose={onClose}
      footer={<>
        <span className="adm-spacer" />
        <Btn onClick={onClose}>Cancelar</Btn>
        {!preview
          ? <Btn variant="primary" busy={busy} disabled={ids.length === 0} onClick={check}>Ver o que sai junto</Btn>
          : <Btn variant="danger" busy={busy} disabled={!ready} onClick={confirm}>Excluir {ids.length} produto(s) de vez</Btn>}
      </>}>
      <div className="adm-callout adm-callout--warn">
        Use só para produtos fictícios. Além do produto, saem os SKUs, o estoque e os lotes dele e, inteiros, os pedidos,
        boxes, envios e cobranças de teste em que ele aparece. Clientes, cães, boxes do Club, cupons e categorias ficam.
        Uma cópia do que foi apagado fica guardada e a ação vai para a auditoria. Não dá para desfazer pelo painel.
      </div>

      <div className="adm-section">
        <label className="adm-check"><input type="checkbox" checked={all} onChange={toggleAll} /> <strong>Marcar todos os arquivados ({archived.length})</strong></label>
        <div style={{ display: 'grid', gap: '0.35rem', marginTop: '0.6rem' }}>
          {archived.map((p) => (
            <label key={p.id} className="adm-check">
              <input type="checkbox" checked={sel.has(p.id)} onChange={() => toggle(p.id)} />
              <span>{p.name} <span className="adm-muted">· {p.skus.map((s) => s.code).join(', ') || 'sem SKU'}</span></span>
            </label>
          ))}
        </div>
      </div>

      {preview && (
        <div className="adm-section">
          <h3 style={{ margin: '0 0 0.5rem' }}>O que vai ser apagado</h3>
          {preview.blockers.map((b) => <div key={b} className="adm-callout adm-callout--danger" style={{ marginBottom: '0.5rem' }}>{b}</div>)}
          <table className="adm-table">
            <tbody>
              {preview.groups.map((g) => (
                <tr key={g.key}>
                  <td>{g.label}{g.examples.length > 0 && <div className="adm-cell-sub">{g.examples.join(' · ')}{g.count > g.examples.length ? ' …' : ''}</div>}</td>
                  <td className="r"><strong>{g.count}</strong></td>
                </tr>
              ))}
            </tbody>
          </table>
          {preview.blockers.length === 0 && (
            <Field label={`Para confirmar, digite ${preview.confirm_word}`} wide>
              <input value={word} onChange={(e) => setWord(e.target.value)} autoComplete="off" placeholder={preview.confirm_word} />
            </Field>
          )}
        </div>
      )}
    </Drawer>
  );
}

function toLocalInput(iso: string | null | undefined): string {
  if (!iso) return '';
  const d = new Date(iso);
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

function fromLocalInput(v: string): string | null {
  return v ? new Date(v).toISOString() : null;
}
