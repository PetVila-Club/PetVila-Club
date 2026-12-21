import { useState } from 'react';
import { adminApi, useAdminApi } from '../api';
import type { Option } from '../api';
import { Badge, Btn, Card, Drawer, ErrorBox, Field, Loading, PageHeader, Tabs, useAction } from '../ui';

/** Categoria única (14/12/2026): a mesma árvore manda no menu da loja, nos boxes, na precificação e nas notas. */
interface Inherited { margin_target_bp: number | null; margin_min_bp: number | null; member_discount_bp: number | null; sku_prefix: string | null }
interface Cat {
  id: number; name: string; path: string; slug: string; parent: number | null; description: string;
  show_in_store: boolean; in_store: boolean; sort: number; shared_between_boxes: boolean;
  box_ids: number[]; boxes: string[]; boxes_inherited: boolean;
  margin_target_bp: number | null; margin_min_bp: number | null; member_discount_bp: number | null; sku_prefix: string;
  inherited: Inherited; products: number;
}
interface Review { product_id: number; product: string; from: string; from_store: string; to: string; now: string; reason: string }
interface TagRow { id: number; name: string; code: string; kind: string; kind_label: string }
interface Taxonomy { can_edit: boolean; plans: { id: number; name: string }[]; categories: Cat[]; review: Review[]; tags: TagRow[]; tag_kinds: Option[] }
type Kind = 'category' | 'tag';
type Tab = 'category' | 'tag' | 'review';
type Editing = { kind: Kind; item: Record<string, unknown> };

const pct = (bp: number | null | undefined) => (bp === null || bp === undefined ? '' : (bp / 100).toLocaleString('pt-BR'));

function PercentInput({ value, inherited, onChange, max = 99.99 }: { value: unknown; inherited: number | null | undefined; onChange: (v: number | null) => void; max?: number }) {
  const v = value === null || value === undefined || value === '' ? '' : Number(value) / 100;
  return <input type="number" min="0" max={max} step="0.5" value={v} placeholder={inherited != null ? `${pct(inherited)} (do departamento)` : ''}
    onChange={(e) => onChange(e.target.value === '' ? null : Math.round(Number(e.target.value) * 100))} />;
}

function Editor({ editing, data, onClose, onSaved }: { editing: Editing; data: Taxonomy; onClose: () => void; onSaved: (t: Taxonomy) => void }) {
  const { busy, run } = useAction();
  const [f, setF] = useState<Record<string, unknown>>(editing.item);
  const set = (k: string, v: unknown) => setF({ ...f, [k]: v });
  const id = f.id as number | undefined;
  const isCat = editing.kind === 'category';
  const parent = isCat ? data.categories.find((c) => c.id === f.parent) : undefined;
  const save = () => run(async () => {
    const body: Record<string, unknown> = isCat
      ? { name: f.name, description: f.description || '', parent: f.parent ?? null, show_in_store: f.show_in_store !== false, sort: Number(f.sort ?? 0),
          box_ids: f.box_ids ?? [], shared_between_boxes: !!f.shared_between_boxes, margin_target_bp: f.margin_target_bp ?? null,
          margin_min_bp: f.margin_min_bp ?? null, member_discount_bp: f.member_discount_bp ?? null, sku_prefix: f.sku_prefix || '' }
      : { name: f.name, kind: f.kind };
    if (isCat && !id && f.sort === undefined) delete body.sort;
    const res = id ? await adminApi.patch<Taxonomy>(`/taxonomy/${editing.kind}/${id}/`, body) : await adminApi.post<Taxonomy>(`/taxonomy/${editing.kind}/`, body);
    onSaved(res); onClose();
  }, 'Salvo');
  const [armed, setArmed] = useState(false);
  const remove = () => run(async () => {
    onSaved(await adminApi.del<Taxonomy>(`/taxonomy/${editing.kind}/${id}/`)); onClose();
  }, 'Excluído');
  const title = isCat ? (f.parent ? 'Subcategoria' : 'Departamento') : 'Atributo';
  const ids = (f.box_ids as number[] | undefined) ?? [];
  const parentBoxes = parent ? data.plans.filter((p) => parent.box_ids.includes(p.id)).map((p) => p.name) : [];
  return (
    <Drawer open title={id ? `${title}: ${String(editing.item.name)}` : `Novo: ${title.toLowerCase()}`} onClose={onClose} footer={<>
      {id ? (armed
        ? <span className="adm-row"><Btn size="sm" variant="danger" busy={busy} onClick={remove}>Confirmar exclusão</Btn><Btn size="sm" variant="ghost" onClick={() => setArmed(false)}>Cancelar</Btn></span>
        : <Btn size="sm" variant="danger" onClick={() => setArmed(true)}>Excluir</Btn>) : null}
      <span className="adm-spacer" />
      <Btn variant="primary" busy={busy} disabled={!String(f.name || '').trim()} onClick={save}>Salvar</Btn></>}>
      <div className="adm-form">
        <Field label="Nome" wide><input value={String(f.name || '')} onChange={(e) => set('name', e.target.value)} autoFocus /></Field>
        {isCat && <>
          <Field label="Fica dentro de"><select value={String(f.parent ?? '')} onChange={(e) => set('parent', e.target.value ? Number(e.target.value) : null)}>
            <option value="">Nenhum (é um departamento)</option>
            {data.categories.filter((c) => c.parent === null && c.id !== id).map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select></Field>
          <Field label="Ordem"><input type="number" min="0" value={Number(f.sort ?? 0)} onChange={(e) => set('sort', Number(e.target.value))} /></Field>
          <Field label="Descrição" wide><input value={String(f.description || '')} onChange={(e) => set('description', e.target.value)} /></Field>
          <label className="adm-check adm-field--wide"><input type="checkbox" checked={f.show_in_store !== false} onChange={(e) => set('show_in_store', e.target.checked)} />
            {' '}Exibir na loja {f.parent ? '(no menu e nos produtos desta subcategoria)' : '(o departamento e tudo dentro dele)'}</label>

          <div className="adm-field--wide"><span className="adm-field__label">Pode entrar nos boxes</span>
            <div className="adm-row" style={{ flexWrap: 'wrap' }}>{data.plans.map((p) => (
              <label key={p.id} className="adm-check"><input type="checkbox" checked={ids.includes(p.id)}
                onChange={(e) => setF({ ...f, box_ids: e.target.checked ? [...ids, p.id] : ids.filter((x) => x !== p.id),
                  ...(e.target.checked && ids.length >= 1 ? { shared_between_boxes: true } : {}) })} /> {p.name}</label>))}</div>
            <p className="adm-muted" style={{ margin: '0.25rem 0 0' }}>
              {f.parent ? (ids.length === 0 ? (parentBoxes.length ? `Nenhum marcado: vale o do departamento (${parentBoxes.join(', ')}).` : 'Nenhum marcado: fica fora dos boxes.') : 'Marcado aqui, vale só para esta subcategoria.')
                : 'Vale para todas as subcategorias que não tiverem boxes próprios.'} Cada categoria compõe um único box, salvo as compartilhadas.</p></div>
          <label className="adm-check adm-field--wide"><input type="checkbox" checked={!!f.shared_between_boxes} onChange={(e) => set('shared_between_boxes', e.target.checked)} /> Compartilhada entre boxes (exceção, ex.: mordedores)</label>

          <Field label="Meta de margem (%)" hint="Precificação. Vazio: vale a do departamento ou a padrão da loja.">
            <PercentInput value={f.margin_target_bp} inherited={parent?.margin_target_bp ?? null} onChange={(v) => set('margin_target_bp', v)} /></Field>
          <Field label="Margem mínima (%)" hint="Abaixo dela o preço fica em alerta.">
            <PercentInput value={f.margin_min_bp} inherited={parent?.margin_min_bp ?? null} onChange={(v) => set('margin_min_bp', v)} /></Field>
          <Field label="Desconto de membro (%)" hint="Só para esta categoria. Vazio: vale o do departamento ou o da loja (Financeiro › Preço dos produtos).">
            <PercentInput value={f.member_discount_bp} inherited={parent?.member_discount_bp ?? null} max={90} onChange={(v) => set('member_discount_bp', v)} /></Field>
          <Field label="Prefixo do código (SKU)" hint="Até 4 letras. Produtos novos das notas recebem prefixo + número, ex.: MDN-00042.">
            <input value={String(f.sku_prefix || '')} maxLength={4} placeholder={parent?.sku_prefix ? `${parent.sku_prefix} (do departamento)` : ''} onChange={(e) => set('sku_prefix', e.target.value.toUpperCase())} /></Field>
        </>}
        {editing.kind === 'tag' && <Field label="Tipo"><select value={String(f.kind || 'feature')} onChange={(e) => set('kind', e.target.value)}>
          {data.tag_kinds.map((k) => <option key={k.value} value={k.value}>{k.label}</option>)}</select></Field>}
      </div>
      {editing.kind === 'tag' && <p className="adm-muted">Atributos marcam ingredientes, materiais e características dos produtos, e as preferências, restrições e condições de saúde dos cães.</p>}
    </Drawer>
  );
}

function rule(own: number | null, inherited: number | null) {
  if (own !== null) return `${pct(own)}%`;
  if (inherited !== null) return <span className="adm-muted">{pct(inherited)}%</span>;
  return '—';
}

export default function TaxonomyPage() {
  const { data: loaded, error, reload } = useAdminApi<Taxonomy>('/admin/taxonomy/');
  const [override, setOverride] = useState<Taxonomy | null>(null);
  const data = override ?? loaded;
  const [tab, setTab] = useState<Tab>('category');
  const [editing, setEditing] = useState<Editing | null>(null);
  const can = !!data?.can_edit;
  const open = (kind: Kind, item: Record<string, unknown>) => can && setEditing({ kind, item });
  const tabs: { value: Tab; label: string }[] = [{ value: 'category', label: 'Categorias' }, { value: 'tag', label: 'Atributos' }];
  if (data?.review.length) tabs.push({ value: 'review', label: `Para revisar (${data.review.length})` });
  return (
    <div>
      <PageHeader title="Categorias e atributos"
        subtitle="Um cadastro só para as categorias: o que está aqui manda no menu da loja, nos boxes, na precificação, nas notas de compra e no financeiro." />
      <Tabs value={tab} onChange={setTab} items={tabs} />
      {error ? <ErrorBox error={error} retry={reload} /> : !data ? <Loading /> : (
        <>
          {can && tab !== 'review' && <div className="adm-section adm-row">
            {tab === 'category' ? <>
              <Btn variant="primary" onClick={() => open('category', { parent: null, show_in_store: true, box_ids: [] })}>Novo departamento</Btn>
              <Btn onClick={() => open('category', { parent: data.categories.find((c) => c.parent === null)?.id ?? null, show_in_store: true, box_ids: [] })}>Nova subcategoria</Btn>
            </> : <Btn variant="primary" onClick={() => open('tag', { kind: 'feature' })}>Novo atributo</Btn>}
          </div>}
          {tab === 'category' && <Card className="adm-section" flush><div className="adm-table-wrap"><table className="adm-table">
            <thead><tr><th>Categoria</th><th>Loja</th><th>Boxes</th><th className="r">Meta de margem</th><th className="r">Margem mín.</th><th className="r">Desc. assinante</th><th>Prefixo</th><th className="r">Produtos</th></tr></thead>
            <tbody>{data.categories.map((c) => {
              const dept = c.parent === null;
              return (
                <tr key={c.id} className={can ? 'is-click' : ''} onClick={() => open('category', { ...c })} style={dept ? { background: 'var(--adm-bg-soft, rgba(0,0,0,0.03))' } : undefined}>
                  <td className="adm-cell-title" style={dept ? undefined : { paddingLeft: '2rem' }}>{dept ? <strong>{c.name}</strong> : c.name}
                    {c.description && <div className="adm-cell-sub">{c.description}</div>}</td>
                  <td>{c.in_store ? <Badge tone="ok">Exibe</Badge> : <Badge>Oculta</Badge>}</td>
                  <td>{c.boxes.length ? (c.boxes_inherited ? <span className="adm-muted">{c.boxes.join(', ')}</span> : c.boxes.join(', ')) : '—'}</td>
                  <td className="r">{rule(c.margin_target_bp, c.inherited.margin_target_bp)}</td>
                  <td className="r">{rule(c.margin_min_bp, c.inherited.margin_min_bp)}</td>
                  <td className="r">{c.member_discount_bp === null && c.inherited.member_discount_bp === null ? <span className="adm-muted">pendente</span> : rule(c.member_discount_bp, c.inherited.member_discount_bp)}</td>
                  <td>{c.sku_prefix || (c.inherited.sku_prefix ? <span className="adm-muted">{c.inherited.sku_prefix}</span> : '—')}</td>
                  <td className="r">{c.products}</td>
                </tr>);
            })}</tbody>
          </table></div>
            <p className="adm-muted" style={{ padding: '0.5rem 1rem' }}>Em cinza: herdado do departamento. Clique numa linha para editar.</p></Card>}
          {tab === 'review' && <Card className="adm-section" flush
            title="Produtos para conferir depois da categoria única">
            <p className="adm-muted" style={{ padding: '0 1rem' }}>A categoria foi escolhida automaticamente ou o produto mudou de box. Se estiver errada, troque em Produtos. A lista some quando o produto for excluído.</p>
            <div className="adm-table-wrap"><table className="adm-table">
              <thead><tr><th>Produto</th><th>Antes</th><th>Agora</th><th>Motivo</th></tr></thead>
              <tbody>{data.review.map((r) => (
                <tr key={r.product_id}><td className="adm-cell-title">{r.product}</td>
                  <td>{r.from}{r.from_store && <div className="adm-cell-sub">Menu: {r.from_store}</div>}</td>
                  <td>{r.now}</td><td>{r.reason}</td></tr>))}</tbody>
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
