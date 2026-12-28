import { useState } from 'react';
import { Link } from 'react-router-dom';
import { adminApi, useAdminApi, type ShippingPackage } from '../api';
import { Badge, Btn, BulkBar, Card, ConfirmDelete, Drawer, EmptyState, ErrorBox, Field, fmt, Loading, MoneyInput, PageHeader, SelectAllBox, SelectBox, useAction, useBulk, useSelection } from '../ui';
import { grams } from './MelhorEnvio';
import { VolumeList, type Volume } from './PackingConference';

type Payload = {
  packages: ShippingPackage[]; kinds: { value: string; label: string }[]; supplies: { id: number; code: string; name: string }[];
  gaps: { id: number; code: string; name: string; missing: string[] }[]; products: { sku_id: number; code: string; name: string }[]; can_edit: boolean;
};
const NEW: Partial<ShippingPackage> = { kind: 'box', is_active: true, needs_protection: false, cost_cents: 0, protection_weight_g: 0, protection_cost_cents: 0, protection_clearance_cm: '1' };
const dims = (p: ShippingPackage, side: 'inner' | 'outer') => [p[`${side}_length_cm`], p[`${side}_width_cm`], p[`${side}_height_cm`]].map((v) => Number(v).toLocaleString('pt-BR')).join(' × ');

/** Embalagens de expedição: caixas e envelopes que o sistema pode escolher para os pedidos da loja. */
export default function ShippingPackages() {
  const { data, error, reload } = useAdminApi<Payload>('/admin/shipping-packages/');
  const [editing, setEditing] = useState<Partial<ShippingPackage> | null>(null);
  const [showGaps, setShowGaps] = useState(false);
  const canEdit = !!data?.can_edit;
  const sel = useSelection(canEdit ? (data?.packages ?? []).map((p) => p.id) : []);
  const bulk = useBulk();
  const all = async (fn: (id: number) => Promise<unknown>, done: string) => { await bulk.run(sel.selected, fn, done); sel.clear(); reload(); };
  if (error) return <ErrorBox error={error} retry={reload} />;
  if (!data) return <Loading />;
  const active = data.packages.filter((p) => p.is_active).length;
  return <div className="adm-ship">
    <PageHeader title="Embalagens de expedição" subtitle="O checkout escolhe entre as ativas para calcular peso e medidas do frete. O box do Club usa a caixa cadastrada em Boxes e preços."
      actions={canEdit && <Btn variant="primary" onClick={() => setEditing(NEW)}>Nova embalagem</Btn>} />
    {active === 0 && <div className="adm-callout adm-callout--warn">Sem embalagem ativa, o frete usa as medidas dos produtos com folga de 1 cm e o peso padrão de embalagem de Configurações. Pese e meça as caixas que você usa e cadastre aqui.</div>}
    {data.gaps.length > 0 && <div className="adm-callout adm-callout--warn">
      {data.gaps.length === 1 ? '1 produto à venda está' : `${data.gaps.length} produtos à venda estão`} sem peso ou medidas; o frete deles sai estimado.{' '}
      <Btn size="sm" variant="ghost" onClick={() => setShowGaps((v) => !v)}>{showGaps ? 'Esconder' : 'Ver quais'}</Btn>
      {showGaps && <ul>{data.gaps.map((g) => <li key={g.id}>{g.name} ({g.code}): falta {g.missing.join(' e ')}</li>)}</ul>}
      {showGaps && <Link to="/admin/produtos">Completar em Produtos</Link>}</div>}
    <BulkBar sel={sel}>
      <Btn size="sm" busy={bulk.busy} onClick={() => all((id) => adminApi.patch(`/shipping-packages/${id}/`, { is_active: true }), 'Embalagens ativadas')}>Ativar</Btn>
      <Btn size="sm" busy={bulk.busy} onClick={() => all((id) => adminApi.patch(`/shipping-packages/${id}/`, { is_active: false }), 'Embalagens desativadas')}>Desativar</Btn>
      <ConfirmDelete label="Excluir" busy={bulk.busy} onConfirm={() => all((id) => adminApi.del(`/shipping-packages/${id}/`), 'Embalagens excluídas')} />
    </BulkBar>
    <Card flush>
      {data.packages.length === 0 ? <EmptyState title="Nenhuma embalagem cadastrada">Cadastre cada caixa ou envelope com o peso vazio e as medidas de dentro e de fora.</EmptyState> :
        <div className="adm-table-wrap"><table className="adm-table"><thead><tr>{canEdit && <th><SelectAllBox sel={sel} /></th>}
          <th>Embalagem</th><th>Interna (cm)</th><th>Externa (cm)</th><th className="r">Vazia</th><th className="r">Aguenta</th><th className="r">Custo</th><th className="r">Envios</th><th /></tr></thead>
          <tbody>{data.packages.map((p) => <tr key={p.id}>{canEdit && <td><SelectBox sel={sel} id={p.id} label={p.name} /></td>}
            <td><strong>{p.name}</strong> {!p.is_active && <Badge>Inativa</Badge>} {p.needs_protection && <Badge tone="info">Com proteção</Badge>}<span className="adm-cell-sub">{p.code} · {p.kind_label}</span></td>
            <td>{dims(p, 'inner')}</td><td>{dims(p, 'outer')}</td><td className="r">{grams(p.weight_g)}</td><td className="r">{grams(p.max_weight_g)}</td>
            <td className="r">{fmt.money(p.cost_cents)}</td><td className="r">{fmt.num(p.uses)}</td>
            <td>{canEdit && <Btn size="sm" onClick={() => setEditing(p)}>Editar</Btn>}</td></tr>)}</tbody></table></div>}
    </Card>
    <Simulator products={data.products} />
    {editing && <PackageForm value={editing} data={data} onClose={() => setEditing(null)} onSaved={() => { setEditing(null); reload(); }} />}
  </div>;
}

function PackageForm({ value, data, onClose, onSaved }: { value: Partial<ShippingPackage>; data: Payload; onClose: () => void; onSaved: () => void }) {
  const [p, setP] = useState(value);
  const { busy, run } = useAction();
  const set = (patch: Partial<ShippingPackage>) => setP((cur) => ({ ...cur, ...patch }));
  const save = () => run(async () => {
    if (p.id) await adminApi.patch(`/shipping-packages/${p.id}/`, p); else await adminApi.post('/shipping-packages/', p);
    onSaved();
  }, 'Embalagem salva');
  const number = (key: 'weight_g' | 'max_weight_g' | 'protection_weight_g') => <input type="number" min={0} value={p[key] ?? ''} onChange={(e) => set({ [key]: e.target.value === '' ? undefined : Number(e.target.value) })} />;
  const sides = (side: 'inner' | 'outer', label: string) => <div className="adm-row" style={{ flexWrap: 'nowrap' }}>
    {([['length', 'comprimento'], ['width', 'largura'], ['height', 'altura']] as const).map(([k, name]) => {
      const key = `${side}_${k}_cm` as const;
      return <input key={k} inputMode="decimal" aria-label={`${label}, ${name}`} value={p[key] ?? ''} onChange={(e) => set({ [key]: e.target.value.replace(',', '.') })} />;
    })}</div>;
  return <Drawer open title={p.id ? `Editar ${value.name}` : 'Nova embalagem'} onClose={onClose} footer={<><Btn variant="primary" busy={busy} onClick={save}>Salvar embalagem</Btn><Btn variant="ghost" onClick={onClose}>Cancelar</Btn></>}>
    <div className="adm-form">
      <Field label="Nome"><input value={p.name ?? ''} maxLength={80} placeholder="Caixa M" onChange={(e) => set({ name: e.target.value })} /></Field>
      <Field label="Código interno"><input value={p.code ?? ''} maxLength={40} placeholder="CX-M" onChange={(e) => set({ code: e.target.value.toUpperCase() })} /></Field>
      <Field label="Tipo"><select value={p.kind} onChange={(e) => set({ kind: e.target.value })}>{data.kinds.map((k) => <option key={k.value} value={k.value}>{k.label}</option>)}</select></Field>
      <Field label="Peso vazia (g)" hint="Com fita e etiqueta, se quiser incluir.">{number('weight_g')}</Field>
      <Field label="Medidas internas úteis C × L × A (cm)" hint="Definem o que cabe dentro.">{sides('inner', 'Medida interna')}</Field>
      <Field label="Medidas externas C × L × A (cm)" hint="Vão para o Melhor Envio. Em envelope, meça cheio.">{sides('outer', 'Medida externa')}</Field>
      <Field label="Aguenta até (g)" hint="Peso dos produtos, sem a embalagem.">{number('max_weight_g')}</Field>
      <Field label="Custo por unidade"><MoneyInput value={p.cost_cents} onChange={(v) => set({ cost_cents: v ?? 0 })} /></Field>
      <Field label="Insumo do estoque (opcional)" hint="Com a baixa de insumos ligada, sai 1 unidade por envio e o custo vem do estoque.">
        <select value={p.supply_sku ?? ''} onChange={(e) => set({ supply_sku: e.target.value ? Number(e.target.value) : null })}><option value="">Nenhum</option>
          {data.supplies.map((s) => <option key={s.id} value={s.id}>{s.code} · {s.name}</option>)}</select></Field>
      <label className="adm-check"><input type="checkbox" checked={!!p.is_active} onChange={(e) => set({ is_active: e.target.checked })} /> Ativa</label>
      <label className="adm-check"><input type="checkbox" checked={!!p.needs_protection} onChange={(e) => set({ needs_protection: e.target.checked })} /> Sempre leva material de proteção</label>
    </div>
    <h4>Material de proteção</h4>
    <p className="adm-muted">Vale quando a caixa sempre leva proteção ou quando um produto é frágil ou pede proteção extra.</p>
    <div className="adm-form">
      <Field label="Peso da proteção (g)">{number('protection_weight_g')}</Field>
      <Field label="Custo da proteção"><MoneyInput value={p.protection_cost_cents} onChange={(v) => set({ protection_cost_cents: v ?? 0 })} /></Field>
      <Field label="Folga em cada lado (cm)"><input inputMode="decimal" value={p.protection_clearance_cm ?? ''} onChange={(e) => set({ protection_clearance_cm: e.target.value.replace(',', '.') })} /></Field>
    </div>
  </Drawer>;
}

function Simulator({ products }: { products: Payload['products'] }) {
  const { busy, run } = useAction();
  const [items, setItems] = useState<{ sku_id: number; quantity: number }[]>([]);
  const [plans, setPlans] = useState<{ volumes: Volume[]; gross_weight_g: number; estimated: boolean }[] | null>(null);
  const change = (next: typeof items) => { setItems(next); setPlans(null); };
  const name = (id: number) => products.find((p) => p.sku_id === id)?.name ?? '';
  return <Card title="Testar uma compra" subtitle="Veja qual embalagem o sistema escolhe para um carrinho. Não cota nem grava nada.">
    <div className="adm-form">
      <Field label="Adicionar produto"><select value="" onChange={(e) => e.target.value && change([...items.filter((i) => i.sku_id !== Number(e.target.value)), { sku_id: Number(e.target.value), quantity: 1 }])}>
        <option value="">Escolha</option>{products.map((p) => <option key={p.sku_id} value={p.sku_id}>{p.name} · {p.code}</option>)}</select></Field>
      {items.map((i) => <Field key={i.sku_id} label={name(i.sku_id)}><span className="adm-row" style={{ flexWrap: 'nowrap' }}>
        <input type="number" min={1} max={200} value={i.quantity} onChange={(e) => change(items.map((x) => (x.sku_id === i.sku_id ? { ...x, quantity: Number(e.target.value) } : x)))} />
        <Btn size="sm" variant="ghost" onClick={() => change(items.filter((x) => x.sku_id !== i.sku_id))}>Tirar</Btn></span></Field>)}
    </div>
    <Btn className="adm-ship__calc" busy={busy} disabled={!items.length} onClick={() => run(async () => { setPlans((await adminApi.post<{ plans: typeof plans & object }>('/shipping-packages/simulate/', { items })).plans); })}>Calcular embalagem</Btn>
    {plans && <div className="adm-grid" style={{ marginTop: '0.75rem' }}>{plans.map((p, i) => <div key={i} className="adm-sub-card">
      <strong>{i === 0 ? 'Primeira opção' : `Alternativa ${i}`} · {grams(p.gross_weight_g)}</strong>{p.estimated && <> <Badge tone="warn">Estimado</Badge></>}
      <VolumeList volumes={p.volumes} /></div>)}
      {plans.length > 1 && <p className="adm-muted">No checkout, as duas primeiras são cotadas e vale a de menor frete mais embalagem.</p>}</div>}
  </Card>;
}
