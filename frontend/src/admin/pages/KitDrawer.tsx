import { useState } from 'react';
import { adminApi, type KitValue, useAdminApi } from '../api';
import { Badge, Btn, Drawer, ErrorBox, Field, fmt, Loading, statusTone, useAction } from '../ui';
import { DeleteTestDrawer } from './CleanupDrawer';

interface Candidate { id: number; code: string; name: string; cost_cents: number; available: number; price_cents: number }
interface KitLineRow {
  id: number; status: string; status_label: string; category: string; sku_code: string; name: string; quantity: number;
  unit_cost_cents: number; replaces: string | null; justification: string; decided_by: string | null; compat: string;
  candidates: Candidate[]; slot_id: number | null; price_cents: number;
}
interface KitDetail {
  id: number; code: string; status: string; status_label: string; dog: string; customer: string; plan: string;
  cost_cents: number; max_cost_cents: number | null; review_reasons: string[]; lines: KitLineRow[]; can_swap: boolean;
  archived: boolean; can_archive: boolean; can_delete: boolean;
  value: KitValue; can_edit_items: boolean; slots: { id: number; label: string; items: number; options: Candidate[] }[];
}

/** Incluir item no kit montado pelo valor: escolhe o produto (já filtrado pela vaga, pelo cão e pelo estoque). */
function AddItem({ kit, onDone }: { kit: KitDetail; onDone: () => Promise<void> }) {
  const { busy, run } = useAction();
  const [pick, setPick] = useState('');
  const missing = kit.value.missing_cents ?? 0;
  const [slot, sku] = pick.split(':').map(Number);
  return (
    <div className="adm-row" style={{ alignItems: 'flex-end', flexWrap: 'wrap' }}>
      <Field label="Incluir item">
        <select value={pick} onChange={(e) => setPick(e.target.value)}>
          <option value="">Escolha um produto</option>
          {kit.slots.map((s) => <optgroup key={s.id} label={s.label}>
            {s.options.map((o) => <option key={o.id} value={`${s.id}:${o.id}`}>
              {o.name} · {fmt.money(o.price_cents)} na loja · custo {fmt.money(o.cost_cents)}{missing > 0 && o.price_cents >= missing ? ' · completa o valor' : ''}</option>)}
          </optgroup>)}
        </select>
      </Field>
      <Btn busy={busy} disabled={!pick} onClick={() => run(async () => {
        await adminApi.post(`/kits/${kit.id}/items/`, { slot_id: slot, sku_id: sku }); setPick(''); await onDone();
      }, 'Item incluído')}>Incluir</Btn>
    </div>
  );
}

function SwapForm({ line, onDone }: { line: KitLineRow; onDone: () => Promise<void> }) {
  const { busy, run } = useAction();
  const [sku, setSku] = useState('');
  const [why, setWhy] = useState('');
  const chosen = line.candidates.find((c) => String(c.id) === sku);
  return (
    <div className="adm-grid" style={{ padding: '0.75rem', background: 'var(--a-bg-2, rgba(0,0,0,0.03))', borderRadius: 10 }}>
      <div className="adm-form">
        <Field label="Trocar por (mesma vaga, compatível com o cão)" wide>
          <select value={sku} onChange={(e) => setSku(e.target.value)}>
            <option value="">Escolha um produto</option>
            {line.candidates.map((c) => <option key={c.id} value={c.id}>{c.name} · {fmt.money(c.price_cents)} na loja · custo {fmt.money(c.cost_cents)} · {c.available} disponível(is)</option>)}
          </select>
        </Field>
        <Field label="Justificativa (fica no histórico do kit)" wide><input value={why} maxLength={1000} onChange={(e) => setWhy(e.target.value)} placeholder="Ex.: ruptura do original" /></Field>
      </div>
      {chosen && chosen.available < line.quantity && <div className="adm-callout adm-callout--warn">Estoque disponível menor que a quantidade da vaga ({line.quantity}).</div>}
      <div><Btn variant="primary" busy={busy} disabled={!sku || why.trim().length < 3}
        onClick={() => run(async () => { await adminApi.post(`/kit-lines/${line.id}/swap/`, { sku_id: Number(sku), justification: why }); await onDone(); }, 'Item trocado')}>Confirmar troca</Btn></div>
    </div>
  );
}

export default function KitDrawer({ id, onClose, onChange }: { id: number; onClose: () => void; onChange: () => void }) {
  const { data, error, loading, reload } = useAdminApi<KitDetail>(`/admin/kits/${id}/`);
  const [open, setOpen] = useState<number | null>(null);
  const [deleting, setDeleting] = useState(false);
  const { busy, run } = useAction();
  const refresh = async () => { setOpen(null); await reload(); onChange(); };
  const archive = (verb: 'archive' | 'unarchive') => run(async () => { await adminApi.post(`/kits/${id}/${verb}/`); await refresh(); },
    verb === 'archive' ? 'Tirado do board (fica em Arquivados)' : 'De volta ao board');
  const removeItem = (line: KitLineRow) => run(async () => { await adminApi.post(`/kit-lines/${line.id}/remove/`); await refresh(); }, 'Item tirado do kit');
  const active = data?.lines.filter((l) => l.status === 'active') || [];
  const history = data?.lines.filter((l) => l.status !== 'active') || [];
  return (
    <Drawer open wide title={data ? `Kit ${data.code} · ${data.dog}` : 'Kit'} onClose={onClose} footer={<>
      <Btn onClick={refresh} busy={loading}>Atualizar</Btn>
      <span className="adm-spacer" />
      {data?.archived && <Btn variant="ghost" busy={busy} onClick={() => archive('unarchive')}>Voltar ao board</Btn>}
      {data?.can_archive && <Btn variant="ghost" busy={busy} onClick={() => archive('archive')}>Tirar do board</Btn>}
      {data?.can_delete && <Btn variant="danger" onClick={() => setDeleting(true)}>Excluir kit de teste…</Btn>}
    </>}>
      {deleting && <DeleteTestDrawer kind="kits" id={id} onClose={() => setDeleting(false)}
        onDone={() => { setDeleting(false); onChange(); onClose(); }} />}
      {error ? <ErrorBox error={error} retry={reload} /> : !data ? <Loading /> : (
        <div className="adm-grid">
          <section>
            <h3>{data.plan} <Badge tone={statusTone(data.status)}>{data.status_label}</Badge></h3>
            <p>{data.customer} · custo do kit {fmt.money(data.cost_cents)}{data.max_cost_cents ? ` de até ${fmt.money(data.max_cost_cents)}` : ''}</p>
            {data.value.target_cents !== null
              ? <p><Badge tone={data.value.missing_cents ? 'danger' : 'ok'}>{data.value.missing_cents ? `Faltam ${fmt.money(data.value.missing_cents)}` : 'Vale o preço do box'}</Badge>
                {' '}Itens na loja: <strong>{fmt.money(data.value.value_cents)}</strong> · mínimo {fmt.money(data.value.target_cents)} (preço do Mensal)</p>
              : <p className="adm-cell-sub">Itens na loja: {fmt.money(data.value.value_cents)}</p>}
            {data.review_reasons.length > 0 && <div className="adm-callout adm-callout--warn"><strong>Revisão</strong>{data.review_reasons.map((r) => <div key={r}>{r}</div>)}</div>}
            {!data.can_swap && <p className="adm-muted">Kit já expedido: para mudar o conteúdo, registre uma ocorrência com reenvio na expedição.</p>}
          </section>
          <section className="adm-grid">
            <h3>Itens</h3>
            {active.map((l) => (
              <div key={l.id} className="adm-grid" style={{ borderBottom: '1px solid var(--a-line, #e6ddd2)', paddingBottom: '0.75rem' }}>
                <div className="adm-row" style={{ justifyContent: 'space-between' }}>
                  <div><strong>{l.name}</strong> × {l.quantity}<div className="adm-cell-sub">{l.category} · {l.sku_code} · {l.price_cents ? `${fmt.money(l.price_cents)} na loja` : 'sem preço na loja (não soma)'} · custo {fmt.money(l.unit_cost_cents)}
                    {l.replaces && ` · substituiu ${l.replaces}`}</div>
                    {l.compat !== 'ok' && <Badge tone="danger">{l.compat}</Badge>}</div>
                  <div className="adm-row">
                  {data.can_edit_items && (data.slots.find((s) => s.id === l.slot_id)?.items ?? 0) > 1
                    && <Btn size="sm" variant="ghost" busy={busy} onClick={() => removeItem(l)}>Tirar</Btn>}
                  {data.can_swap && (l.candidates.length > 0
                    ? <Btn size="sm" onClick={() => setOpen(open === l.id ? null : l.id)}>{open === l.id ? 'Fechar' : 'Trocar item'}</Btn>
                    : <span className="adm-muted">sem alternativa compatível</span>)}
                  </div>
                </div>
                {open === l.id && <SwapForm line={l} onDone={refresh} />}
              </div>
            ))}
            {data.can_edit_items && <AddItem kit={data} onDone={refresh} />}
          </section>
          {history.length > 0 && <section><h3>Itens que saíram</h3><ul>{history.map((l) => (
            <li key={l.id}>{l.name} × {l.quantity} · {l.status_label}</li>))}</ul>
            <ul>{active.filter((l) => l.replaces).map((l) => <li key={l.id}>{l.replaces} → {l.sku_code}: {l.justification} ({l.decided_by})</li>)}</ul></section>}
        </div>
      )}
    </Drawer>
  );
}
