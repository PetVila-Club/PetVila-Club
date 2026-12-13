import { useState } from 'react';
import { adminApi, useAdminApi } from '../api';
import type { Option } from '../api';
import { Badge, Btn, Card, Drawer, ErrorBox, Field, Loading, PageHeader, Tabs, useAction } from '../ui';

interface KitCat { id: number; name: string; slug: string; description: string; is_kit_category: boolean; shared_between_boxes: boolean; show_in_store: boolean; sort: number; boxes: string[]; box_ids: number[]; products: number; member_discount_bp?: number | null; sku_prefix?: string }
interface StoreCat { id: number; name: string; slug: string; parent: number | null; sort: number; is_active: boolean }
interface TagRow { id: number; name: string; code: string; kind: string; kind_label: string }
interface Taxonomy { can_edit: boolean; plans: { id: number; name: string }[]; kit_categories: KitCat[]; store_categories: StoreCat[]; tags: TagRow[]; tag_kinds: Option[] }
type Kind = 'store-category' | 'kit-category' | 'tag';
type Editing = { kind: Kind; item: Record<string, unknown> };

function Editor({ editing, data, onClose, onSaved }: { editing: Editing; data: Taxonomy; onClose: () => void; onSaved: (t: Taxonomy) => void }) {
  const { busy, run } = useAction();
  const [f, setF] = useState<Record<string, unknown>>(editing.item);
  const set = (k: string, v: unknown) => setF({ ...f, [k]: v });
  const id = f.id as number | undefined;
  const save = () => run(async () => {
    const { id: _id, slug: _s, code: _c, boxes: _b, products: _p, kind_label: _k, ...body } = f;
    if (editing.kind !== 'kit-category') delete body.box_ids;
    const res = id ? await adminApi.patch<Taxonomy>(`/taxonomy/${editing.kind}/${id}/`, body) : await adminApi.post<Taxonomy>(`/taxonomy/${editing.kind}/`, body);
    onSaved(res); onClose();
  }, 'Salvo');
  const [armed, setArmed] = useState(false);
  const remove = () => run(async () => {
    onSaved(await adminApi.del<Taxonomy>(`/taxonomy/${editing.kind}/${id}/`)); onClose();
  }, 'Excluído');
  const title = { 'store-category': 'Departamento ou subcategoria da loja', 'kit-category': 'Categoria de produto', tag: 'Atributo' }[editing.kind];
  return (
    <Drawer open title={id ? `${title}: ${String(editing.item.name)}` : `Novo: ${title.toLowerCase()}`} onClose={onClose} footer={<>
      {id ? (armed
        ? <span className="adm-row"><Btn size="sm" variant="danger" busy={busy} onClick={remove}>Confirmar exclusão</Btn><Btn size="sm" variant="ghost" onClick={() => setArmed(false)}>Cancelar</Btn></span>
        : <Btn size="sm" variant="danger" onClick={() => setArmed(true)}>Excluir</Btn>) : null}
      <span className="adm-spacer" />
      <Btn variant="primary" busy={busy} disabled={!String(f.name || '').trim()} onClick={save}>Salvar</Btn></>}>
      <div className="adm-form">
        <Field label="Nome" wide><input value={String(f.name || '')} onChange={(e) => set('name', e.target.value)} autoFocus /></Field>
        {editing.kind === 'store-category' && <>
          <Field label="Fica dentro de"><select value={String(f.parent ?? '')} onChange={(e) => set('parent', e.target.value ? Number(e.target.value) : null)}>
            <option value="">Nenhum (é um departamento do menu)</option>
            {data.store_categories.filter((c) => c.parent === null && c.id !== id).map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select></Field>
          <Field label="Ordem"><input type="number" min="0" value={Number(f.sort ?? 0)} onChange={(e) => set('sort', Number(e.target.value))} /></Field>
          <label className="adm-check adm-field--wide"><input type="checkbox" checked={f.is_active !== false} onChange={(e) => set('is_active', e.target.checked)} /> Exibir no menu da loja</label>
        </>}
        {editing.kind === 'kit-category' && <>
          <Field label="Descrição" wide><input value={String(f.description || '')} onChange={(e) => set('description', e.target.value)} /></Field>
          <Field label="Ordem"><input type="number" min="0" value={Number(f.sort ?? 0)} onChange={(e) => set('sort', Number(e.target.value))} /></Field>
          <label className="adm-check adm-field--wide"><input type="checkbox" checked={!!f.is_kit_category} onChange={(e) => set('is_kit_category', e.target.checked)} /> Usada nas vagas dos boxes</label>
          {!!f.is_kit_category && <div className="adm-field--wide"><span className="adm-field__label">Pode entrar nos boxes</span>
            <div className="adm-row" style={{ flexWrap: 'wrap' }}>{data.plans.map((p) => {
              const ids = (f.box_ids as number[] | undefined) ?? [];
              return <label key={p.id} className="adm-check"><input type="checkbox" checked={ids.includes(p.id)}
                onChange={(e) => setF({ ...f, box_ids: e.target.checked ? [...ids, p.id] : ids.filter((x) => x !== p.id),
                  ...(e.target.checked && ids.length >= 1 ? { shared_between_boxes: true } : {}) })} /> {p.name}</label>;
            })}</div>
            <p className="adm-muted" style={{ margin: '0.25rem 0 0' }}>Depois, use a categoria nas vagas do box em Boxes e preços › Ver vagas (num rascunho da composição).</p></div>}
          <label className="adm-check adm-field--wide"><input type="checkbox" checked={!!f.shared_between_boxes} onChange={(e) => set('shared_between_boxes', e.target.checked)} /> Compartilhada entre boxes</label>
          <label className="adm-check adm-field--wide"><input type="checkbox" checked={f.show_in_store !== false} onChange={(e) => set('show_in_store', e.target.checked)} /> Exibir na loja</label>
          <Field label="Prefixo do código (SKU)" hint="Até 4 letras. Produtos novos das notas recebem prefixo + número, ex.: MDN-00042.">
            <input value={String(f.sku_prefix || '')} maxLength={4} onChange={(e) => set('sku_prefix', e.target.value.toUpperCase())} /></Field>
          <Field label="Desconto de assinante sugerido (%)" hint="Usado para sugerir o preço de membro. Vazio: o preço de assinante fica pendente.">
            <input type="number" min="0" max="90" step="0.5" value={f.member_discount_bp === null || f.member_discount_bp === undefined || f.member_discount_bp === '' ? '' : Number(f.member_discount_bp) / 100}
              onChange={(e) => set('member_discount_bp', e.target.value === '' ? null : Math.round(Number(e.target.value) * 100))} /></Field>
        </>}
        {editing.kind === 'tag' && <Field label="Tipo"><select value={String(f.kind || 'feature')} onChange={(e) => set('kind', e.target.value)}>
          {data.tag_kinds.map((k) => <option key={k.value} value={k.value}>{k.label}</option>)}</select></Field>}
      </div>
      {editing.kind === 'tag' && <p className="adm-muted">Atributos marcam ingredientes, materiais e características dos produtos, e as preferências, restrições e condições de saúde dos cães.</p>}
    </Drawer>
  );
}

export default function TaxonomyPage() {
  const { data: loaded, error, reload } = useAdminApi<Taxonomy>('/admin/taxonomy/');
  const [override, setOverride] = useState<Taxonomy | null>(null);
  const data = override ?? loaded;
  const [tab, setTab] = useState<Kind>('store-category');
  const [editing, setEditing] = useState<Editing | null>(null);
  const can = !!data?.can_edit;
  const open = (kind: Kind, item: Record<string, unknown>) => can && setEditing({ kind, item });
  return (
    <div>
      <PageHeader title="Categorias e atributos" subtitle="Menu da loja (departamentos e subcategorias), categorias de produto usadas nas vagas dos boxes e atributos de produtos e cães." />
      <Tabs value={tab} onChange={setTab} items={[{ value: 'store-category', label: 'Menu da loja' }, { value: 'kit-category', label: 'Categorias de produto' }, { value: 'tag', label: 'Atributos' }]} />
      {error ? <ErrorBox error={error} retry={reload} /> : !data ? <Loading /> : (
        <>
          {can && <div className="adm-section"><Btn variant="primary" onClick={() => open(tab, tab === 'tag' ? { kind: 'feature' } : tab === 'kit-category' ? { is_kit_category: true, show_in_store: true, box_ids: [] } : { is_active: true })}>
            {tab === 'store-category' ? 'Novo departamento ou subcategoria' : tab === 'kit-category' ? 'Nova categoria' : 'Novo atributo'}</Btn></div>}
          {tab === 'store-category' && <div className="adm-grid adm-grid--2 adm-section">
            {data.store_categories.filter((c) => c.parent === null).map((d) => (
              <Card key={d.id} title={<button type="button" className="adm-link" style={{ fontSize: '1rem', fontWeight: 700 }} onClick={() => open('store-category', { ...d })}>{d.name}</button>}
                actions={!d.is_active ? <Badge>oculto</Badge> : undefined}>
                <ul style={{ margin: 0, paddingLeft: '1rem' }}>{data.store_categories.filter((c) => c.parent === d.id).map((c) => (
                  <li key={c.id}><button type="button" className="adm-link" onClick={() => open('store-category', { ...c })}>{c.name}</button>{!c.is_active && ' (oculta)'}</li>))}</ul>
              </Card>))}
          </div>}
          {tab === 'kit-category' && <Card className="adm-section" flush><div className="adm-table-wrap"><table className="adm-table">
            <thead><tr><th>Categoria</th><th>Boxes</th><th className="r">Produtos</th><th>Vagas</th><th>Loja</th><th>Prefixo</th><th className="r">Desc. assinante</th></tr></thead>
            <tbody>{data.kit_categories.map((c) => (
              <tr key={c.id} className={can ? 'is-click' : ''} onClick={() => open('kit-category', { ...c })}>
                <td className="adm-cell-title">{c.name}<div className="adm-cell-sub">{c.description}</div></td><td>{c.boxes.join(', ') || '—'}</td>
                <td className="r">{c.products}</td><td>{c.is_kit_category ? 'Sim' : '—'}</td><td>{c.show_in_store ? 'Exibe' : 'Oculta'}</td><td>{c.sku_prefix || '—'}</td><td className="r">{c.member_discount_bp == null ? 'pendente' : `${(c.member_discount_bp / 100).toLocaleString('pt-BR')}%`}</td></tr>))}</tbody>
          </table></div></Card>}
          {tab === 'tag' && <div className="adm-grid adm-grid--2 adm-section">
            {data.tag_kinds.map((k) => (
              <Card key={k.value} title={k.label}>
                <div className="adm-row" style={{ flexWrap: 'wrap' }}>{data.tags.filter((t) => t.kind === k.value).map((t) => (
                  <button key={t.id} type="button" className="adm-badge" style={{ cursor: can ? 'pointer' : 'default' }} onClick={() => open('tag', { ...t })}>{t.name}</button>))}</div>
              </Card>))}
          </div>}
        </>
      )}
      {editing && data && <Editor editing={editing} data={data} onClose={() => setEditing(null)} onSaved={setOverride} />}
    </div>
  );
}
