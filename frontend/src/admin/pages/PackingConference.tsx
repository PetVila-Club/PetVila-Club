import { useState } from 'react';
import { ApiError } from '../../api/client';
import { dateTime } from '../../lib/format';
import { adminApi, useAdminApi, type ShippingPackage } from '../api';
import { Badge, Btn, ErrorBox, Field, fmt, Loading, useAction } from '../ui';
import { grams } from './MelhorEnvio';

export type VolumeItem = { sku_id: number; sku_code: string; name: string; quantity: number };
export type Volume = {
  kind: 'package' | 'own' | 'custom'; package_id: number | null; package_name: string; items: VolumeItem[]; products_weight_g: number;
  package_weight_g: number; protection_weight_g: number; gross_weight_g: number | null; length_cm: number | string; width_cm: number | string;
  height_cm: number | string; package_cost_cents: number; protection_cost_cents: number;
};
type Plan = { volumes: Volume[]; missing: Record<string, string[]>; estimated: boolean; gross_weight_g: number; service?: string; quoted_cents?: number; quoted_at?: string; eta_days?: number | null };
type Costs = {
  charged_cents: number; estimated_cents: number | null; requoted_cents: number | null; label_cents: number; adjustments_cents: number;
  package_cents: number; protection_cents: number; canceled_cents: number; refund_pending_cents: number; refund_confirmed_cents: number;
  lost_cents: number; final_cents: number;
};
export type ConferenceInfo = {
  confirmed_at: string | null; confirmed_by: string | null; estimate: Plan | null; volumes: Volume[]; freight_cents: number | null;
  service_id: number | null; service: string; charged_cents: number; can_edit: boolean; reissue: boolean; costs: Costs;
};
type Item = { sku_id: number; code: string; name: string; quantity: number; weight_g: number | null; missing: string[] };
type Detail = ConferenceInfo & { items: Item[]; suggestion: Plan; packages: ShippingPackage[] };
type Change = { field: string; label: string; before: string | number; after: string | number; relevant: boolean };
type Option = { id: number; label: string; full_price_cents: number; eta_days: number | null };
type Preview = { volumes: Volume[]; warnings: string[]; changes: Change[]; options: Option[]; service_id: number | null; freight_cents: number | null };

const size = (v: Volume) => [v.length_cm, v.width_cm, v.height_cm].map((n) => Number(n).toLocaleString('pt-BR', { maximumFractionDigits: 1 })).join(' × ');

export function VolumeList({ volumes }: { volumes: Volume[] }) {
  return <div className="adm-list adm-ship">{volumes.map((v, i) => <div key={i} className="adm-list__item">
    <span><strong>{volumes.length > 1 ? `Volume ${i + 1}: ` : ''}{v.package_name}</strong>
      <span className="adm-cell-sub">{v.items.map((x) => `${x.quantity}× ${x.name}`).join(' · ')}</span>
      <span className="adm-cell-sub">produtos {grams(v.products_weight_g)} + embalagem {grams(v.package_weight_g + v.protection_weight_g)} · {size(v)} cm</span></span>
    <strong className="adm-num">{grams(v.gross_weight_g)}</strong>
  </div>)}</div>;
}

/** Conferência de expedição (pedidos da loja): embalagem, peso, medidas e frete confirmados antes da etiqueta. */
export function PackingConference({ shipmentId, info, onChange }: { shipmentId: number; info: ConferenceInfo; onChange: () => Promise<void> }) {
  const { busy, run } = useAction();
  const [editing, setEditing] = useState(false);
  const open = info.can_edit && (editing || !info.confirmed_at);
  const estimate = info.estimate;
  return <section className="adm-grid adm-ship"><h4>Conferência de expedição{' '}
    {info.confirmed_at ? <Badge tone="ok">Confirmada</Badge> : <Badge tone="warn">{info.reissue ? 'Conferir de novo' : 'Aguardando conferência'}</Badge>}</h4>
    {estimate && <div className="adm-sub-card"><strong>Estimado na compra</strong>
      <VolumeList volumes={estimate.volumes} />
      <p className="adm-muted">{estimate.service || 'Frete de reserva'} · cotado {fmt.money(estimate.quoted_cents ?? info.costs.estimated_cents)} · cobrado do cliente {fmt.money(info.charged_cents)}
        {estimate.eta_days != null && ` · ${estimate.eta_days} dias úteis`}{estimate.quoted_at && ` · ${dateTime(estimate.quoted_at)}`}</p>
      {estimate.estimated && <p className="adm-muted">Estimativa com dado faltando no cadastro. Pese e meça antes de confirmar.</p>}</div>}
    {!estimate && <p className="adm-muted">Este envio não tem embalagem calculada na compra. Cobrado do cliente: {fmt.money(info.charged_cents)}.</p>}
    {info.confirmed_at && !open && <div className="adm-sub-card"><strong>Confirmado para a etiqueta</strong>
      <VolumeList volumes={info.volumes} />
      <p className="adm-muted">Por {info.confirmed_by || 'Sistema'} em {dateTime(info.confirmed_at)}
        {info.freight_cents != null && ` · ${info.service} · frete ${fmt.money(info.freight_cents)}`}</p>
      {info.can_edit && <div className="adm-row"><Btn size="sm" onClick={() => setEditing(true)}>Corrigir</Btn>
        <Btn size="sm" variant="ghost" busy={busy} onClick={() => run(async () => { await adminApi.post(`/shipments/${shipmentId}/packing/`, { action: 'reopen' }); await onChange(); }, 'Conferência reaberta')}>Reabrir conferência</Btn></div>}</div>}
    {open && <Editor key={String(info.confirmed_at)} shipmentId={shipmentId} onCancel={info.confirmed_at ? () => setEditing(false) : undefined}
      onDone={async () => { setEditing(false); await onChange(); }} />}
    {(info.confirmed_at || info.costs.canceled_cents > 0) && <CostTable costs={info.costs} />}
  </section>;
}

function CostTable({ costs: c }: { costs: Costs }) {
  const rows: [string, number | null, boolean?][] = [
    ['Frete cobrado do cliente', c.charged_cents, true], ['Frete estimado na compra', c.estimated_cents, true],
    ['Frete recotado na conferência', c.requoted_cents, c.requoted_cents != null], ['Etiqueta', c.label_cents, true],
    ['Ajuste da transportadora', c.adjustments_cents, c.adjustments_cents !== 0], ['Embalagem', c.package_cents, true],
    ['Material de proteção', c.protection_cents, c.protection_cents > 0], ['Etiquetas canceladas', c.canceled_cents, c.canceled_cents > 0],
    ['Reembolso pendente', c.refund_pending_cents, c.refund_pending_cents > 0], ['Reembolso confirmado', c.refund_confirmed_cents, c.refund_confirmed_cents > 0],
    ['Não devolvido pelo Melhor Envio', c.lost_cents, c.lost_cents > 0],
  ];
  return <details><summary>Custo logístico deste envio: <strong>{fmt.money(c.final_cents)}</strong></summary>
    <div className="adm-list">{rows.filter(([, , show]) => show).map(([label, value]) => <div key={label} className="adm-list__item"><span>{label}</span><span className="adm-num">{fmt.money(value)}</span></div>)}</div>
    <p className="adm-muted">Custo final = etiqueta, ajustes, embalagem, proteção e o que não foi devolvido. Etiqueta cancelada com reembolso pendente fica fora.</p></details>;
}

function Editor({ shipmentId, onDone, onCancel }: { shipmentId: number; onDone: () => Promise<void>; onCancel?: () => void }) {
  const { data, error, reload } = useAdminApi<Detail>(`/admin/shipments/${shipmentId}/packing/`);
  if (error) return <ErrorBox error={error} retry={reload} />;
  if (!data) return <Loading />;
  return <VolumesForm shipmentId={shipmentId} data={data} onDone={onDone} onCancel={onCancel} />;
}

function VolumesForm({ shipmentId, data, onDone, onCancel }: { shipmentId: number; data: Detail; onDone: () => Promise<void>; onCancel?: () => void }) {
  const { busy, run } = useAction();
  const start = data.volumes.length ? data.volumes : data.estimate?.volumes ?? data.suggestion.volumes;
  const [volumes, setVolumes] = useState<Volume[]>(start);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [service, setService] = useState<number | null>(data.service_id);
  const [accepted, setAccepted] = useState(false);
  const byId = new Map(data.items.map((i) => [i.sku_id, i]));
  const missing = data.items.filter((i) => i.missing.length);

  const change = (next: Volume[]) => { setVolumes(next); setPreview(null); setAccepted(false); };
  const patch = (index: number, p: Partial<Volume>) => change(volumes.map((v, i) => (i === index ? { ...v, ...p } : v)));
  /** Peso calculado: produtos + embalagem. Fica em branco quando algum produto não tem peso. */
  const weigh = (v: Volume): Volume => {
    const known = v.items.every((x) => byId.get(x.sku_id)?.weight_g);
    const products = v.items.reduce((sum, x) => sum + (byId.get(x.sku_id)?.weight_g ?? 0) * x.quantity, 0);
    return { ...v, products_weight_g: products, gross_weight_g: known && (v.kind !== 'custom' || v.package_weight_g) ? products + v.package_weight_g + v.protection_weight_g : null };
  };
  const pickPackage = (index: number, value: string) => {
    const pkg = data.packages.find((p) => String(p.id) === value);
    const v = volumes[index];
    const next: Volume = pkg
      ? { ...v, kind: 'package', package_id: pkg.id, package_name: pkg.name, package_weight_g: pkg.weight_g, protection_weight_g: pkg.needs_protection ? pkg.protection_weight_g : 0,
        length_cm: Number(pkg.outer_length_cm), width_cm: Number(pkg.outer_width_cm), height_cm: Number(pkg.outer_height_cm) }
      : { ...v, kind: value as 'own' | 'custom', package_id: null, package_name: value === 'own' ? 'Embalagem original do produto' : 'Outra embalagem', package_weight_g: 0, protection_weight_g: 0 };
    change(volumes.map((x, i) => (i === index ? weigh(next) : x)));
  };
  const setQuantity = (index: number, item: Item, quantity: number) => {
    const items = volumes[index].items.filter((x) => x.sku_id !== item.sku_id);
    if (quantity > 0) items.push({ sku_id: item.sku_id, sku_code: item.code, name: item.name, quantity });
    change(volumes.map((v, i) => (i === index ? weigh({ ...v, items }) : v)));
  };
  const placed = (id: number) => volumes.reduce((sum, v) => sum + (v.items.find((x) => x.sku_id === id)?.quantity ?? 0), 0);
  const wrong = data.items.filter((i) => placed(i.sku_id) !== i.quantity);
  const relevant = !!preview && (preview.warnings.length > 0 || preview.changes.some((c) => c.relevant));

  const quote = (serviceId = service) => run(async () => {
    const p = await adminApi.post<Preview>(`/shipments/${shipmentId}/packing/`, { action: 'quote', volumes, service_id: serviceId });
    setPreview(p);
    setService(p.service_id);
    setAccepted(false);
  });
  const confirm = () => run(async () => {
    try {
      await adminApi.post(`/shipments/${shipmentId}/packing/`, { action: 'confirm', volumes, service_id: service, accept_changes: accepted, expected_cents: preview?.freight_cents });
    } catch (e) {
      // O frete ou as diferenças mudaram desde a cotação: mostra os números novos antes de confirmar.
      if (e instanceof ApiError && ['packing_changes', 'freight_changed'].includes(e.code || '')) setPreview(null);
      throw e;
    }
    await onDone();
  }, 'Conferência confirmada');
  const show = (c: Change, v: string | number) => (c.field === 'freight' ? fmt.money(Number(v)) : c.field === 'weight' ? grams(Number(v)) : String(v));

  return <div className="adm-grid">
    {missing.length > 0 && <div className="adm-callout adm-callout--warn">Cadastro incompleto: {missing.map((i) => `${i.name} (${i.missing.join(' e ')})`).join(', ')}. Pese o pacote fechado e complete o cadastro em Produtos.</div>}
    {volumes.map((v, index) => <div key={index} className="adm-sub-card">
      <div className="adm-row"><strong>Volume {index + 1}</strong><span className="adm-spacer" />
        {volumes.length > 1 && <Btn size="sm" variant="ghost" onClick={() => change(volumes.filter((_, i) => i !== index))}>Remover volume</Btn>}</div>
      <div className="adm-form">
        <Field label="Embalagem"><select value={v.kind === 'package' ? String(v.package_id) : v.kind} onChange={(e) => pickPackage(index, e.target.value)}>
          {v.kind === 'package' && !data.packages.some((p) => p.id === v.package_id) && <option value={String(v.package_id)}>{v.package_name} (removida)</option>}
          {data.packages.map((p) => <option key={p.id} value={p.id} disabled={!p.is_active}>{p.name}{p.is_active ? '' : ' (inativa)'}</option>)}
          <option value="own">Embalagem original do produto</option><option value="custom">Outra embalagem</option></select></Field>
        <Field label="Peso real do volume fechado (g)" hint={v.products_weight_g ? `Calculado: ${grams(v.products_weight_g + v.package_weight_g + v.protection_weight_g)}` : undefined}>
          <input type="number" min={1} value={v.gross_weight_g ?? ''} onChange={(e) => patch(index, { gross_weight_g: e.target.value ? Number(e.target.value) : null })} /></Field>
        <Field label="Medidas externas C × L × A (cm)"><div className="adm-row" style={{ flexWrap: 'nowrap' }}>
          {(['length_cm', 'width_cm', 'height_cm'] as const).map((k, i) => <input key={k} inputMode="decimal" aria-label={`${['Comprimento', 'Largura', 'Altura'][i]} do volume ${index + 1}`} value={String(v[k] ?? '')} onChange={(e) => patch(index, { [k]: e.target.value })} />)}</div></Field>
      </div>
      <div className="adm-form">{data.items.map((item) => <Field key={item.sku_id} label={item.name} hint={`${placed(item.sku_id)} de ${item.quantity} nos volumes`}>
        <input type="number" min={0} max={item.quantity} aria-label={`${item.name} no volume ${index + 1}`} value={v.items.find((x) => x.sku_id === item.sku_id)?.quantity ?? 0}
          onChange={(e) => setQuantity(index, item, Math.max(0, Number(e.target.value) || 0))} /></Field>)}</div>
    </div>)}
    <div className="adm-row">
      <Btn size="sm" onClick={() => change([...volumes, { ...volumes[0], items: [], gross_weight_g: null, products_weight_g: 0 }])}>Adicionar volume</Btn>
      <Btn size="sm" variant="ghost" onClick={() => change(data.suggestion.volumes)}>Usar a sugestão do sistema</Btn>
    </div>
    {wrong.length > 0 && <div className="adm-callout adm-callout--warn">Distribua todos os produtos: {wrong.map((i) => `${i.name} (${placed(i.sku_id)} de ${i.quantity})`).join(', ')}.</div>}
    {preview && <div className="adm-sub-card">
      {preview.options.length > 0 && <Field label="Transportadora e modalidade"><select value={service ?? ''} disabled={busy} onChange={(e) => quote(Number(e.target.value))}>
        {preview.options.map((o) => <option key={o.id} value={o.id}>{o.label} · {fmt.money(o.full_price_cents)}{o.eta_days != null ? ` · ${o.eta_days} dias úteis` : ''}</option>)}</select></Field>}
      <div className="adm-list">
        <div className="adm-list__item"><span>Frete agora</span><strong className="adm-num">{fmt.money(preview.freight_cents)}</strong></div>
        <div className="adm-list__item"><span>Cobrado do cliente</span><span className="adm-num">{fmt.money(data.charged_cents)}</span></div>
        {preview.freight_cents != null && <div className="adm-list__item"><span>{preview.freight_cents > data.charged_cents ? 'A PetVila paga a diferença' : 'Sobra do frete cobrado'}</span>
          <span className="adm-num">{fmt.money(Math.abs(preview.freight_cents - data.charged_cents))}</span></div>}
      </div>
      {preview.changes.length > 0 && <div className="adm-table-wrap"><table className="adm-table adm-table--dense"><thead><tr><th>O que mudou</th><th>Na compra</th><th>Agora</th></tr></thead>
        <tbody>{preview.changes.map((c) => <tr key={c.field}><td>{c.label} {c.relevant && <Badge tone="warn">conferir</Badge>}</td><td>{show(c, c.before)}</td><td>{show(c, c.after)}</td></tr>)}</tbody></table></div>}
      {preview.warnings.length > 0 && <div className="adm-callout adm-callout--warn">{preview.warnings.map((w) => <div key={w}>{w}</div>)}</div>}
      {relevant && <label className="adm-check"><input type="checkbox" checked={accepted} onChange={(e) => setAccepted(e.target.checked)} /> Conferi as diferenças e quero seguir com estes dados</label>}
    </div>}
    <div className="adm-row">
      {preview
        ? <Btn variant="primary" busy={busy} disabled={relevant && !accepted} onClick={confirm}>Confirmar conferência</Btn>
        : <Btn variant="primary" busy={busy} disabled={wrong.length > 0} onClick={() => quote()}>Cotar frete com estes dados</Btn>}
      {onCancel && <Btn variant="ghost" onClick={onCancel}>Voltar</Btn>}
    </div>
  </div>;
}
