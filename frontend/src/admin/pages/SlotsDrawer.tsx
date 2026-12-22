import { useEffect, useState } from 'react';
import { adminApi, useAdminApi } from '../api';
import { Badge, Btn, Drawer, ErrorBox, Field, Loading, statusTone, useAction } from '../ui';

interface Slot { label: string; quantity: number; counts_toward_total: boolean; categories: number[]; products?: number[] }
interface Composition {
  id: number; plan: string; version: number; status: string; status_label: string; editable: boolean; total: number;
  lines: (Slot & { id: number })[]; errors: string[]; warnings: string[]; kit_categories: { id: number; name: string }[];
}

export default function SlotsDrawer({ id, onClose, onChange }: { id: number; onClose: () => void; onChange: () => void }) {
  const { data, error, reload } = useAdminApi<Composition>(`/admin/composition-slots/${id}/`);
  const [slots, setSlots] = useState<Slot[]>([]);
  const [result, setResult] = useState<Composition | null>(null);
  const { busy, run } = useAction();
  useEffect(() => { if (data) setSlots(data.lines.map(({ label, quantity, counts_toward_total, categories, products }) => ({ label, quantity, counts_toward_total, categories, products }))); }, [data]);
  const comp = result ?? data;
  const upd = (i: number, patch: Partial<Slot>) => setSlots(slots.map((s, j) => (j === i ? { ...s, ...patch } : s)));
  const move = (i: number, d: number) => { const n = [...slots]; const [x] = n.splice(i, 1); n.splice(i + d, 0, x); setSlots(n); };
  const save = () => run(async () => { const res = await adminApi.put<Composition>(`/composition-slots/${id}/`, { lines: slots }); setResult(res); onChange(); }, 'Vagas salvas');
  const valid = slots.length > 0 && slots.every((s) => s.label.trim() && s.quantity > 0 && s.categories.length > 0);
  return (
    <Drawer open wide title={comp ? `${comp.plan} · composição v${comp.version}` : 'Composição'} onClose={onClose}
      footer={comp?.editable ? <Btn variant="primary" busy={busy} disabled={!valid} onClick={save}>Salvar vagas</Btn> : undefined}>
      {error ? <ErrorBox error={error} retry={reload} /> : !comp ? <Loading /> : (
        <div className="adm-grid">
          <p><Badge tone={statusTone(comp.status)}>{comp.status_label}</Badge> · {comp.total} itens de referência</p>
          {!comp.editable && <div className="adm-callout">Esta versão não é rascunho e não pode ser editada. Use “Criar rascunho para editar” no box, edite as vagas e depois envie para revisão e publique.</div>}
          {comp.errors.map((e) => <div key={e} className="adm-callout adm-callout--danger">{e}</div>)}
          {comp.warnings.map((w) => <div key={w} className="adm-callout adm-callout--warn">{w}</div>)}
          {slots.map((s, i) => (
            <div key={i} className="adm-grid" style={{ border: '1px solid var(--a-line, #e6ddd2)', borderRadius: 10, padding: '0.75rem' }}>
              <div className="adm-form">
                <Field label="Nome da vaga" wide><input value={s.label} disabled={!comp.editable} onChange={(e) => upd(i, { label: e.target.value })} placeholder="Ex.: Brinquedo interativo" /></Field>
                <Field label="Quantidade" hint="Só vale com a composição pelo valor desligada (Preço dos boxes › Regra dos boxes)."><input type="number" min="1" value={s.quantity} disabled={!comp.editable} onChange={(e) => upd(i, { quantity: Number(e.target.value) })} /></Field>
                <label className="adm-check"><input type="checkbox" checked={s.counts_toward_total} disabled={!comp.editable} onChange={(e) => upd(i, { counts_toward_total: e.target.checked })} /> Conta no total do box</label>
              </div>
              <div><span className="adm-field__label">Categorias que podem preencher a vaga</span>
                <div className="adm-row" style={{ flexWrap: 'wrap' }}>{comp.kit_categories.map((c) => (
                  <label key={c.id} className="adm-check"><input type="checkbox" disabled={!comp.editable} checked={s.categories.includes(c.id)}
                    onChange={(e) => upd(i, { categories: e.target.checked ? [...s.categories, c.id] : s.categories.filter((x) => x !== c.id) })} /> {c.name}</label>))}</div></div>
              {comp.editable && <div className="adm-row">
                <Btn size="sm" variant="ghost" disabled={i === 0} onClick={() => move(i, -1)}>↑</Btn>
                <Btn size="sm" variant="ghost" disabled={i === slots.length - 1} onClick={() => move(i, 1)}>↓</Btn>
                <Btn size="sm" variant="ghost" onClick={() => setSlots(slots.filter((_, j) => j !== i))}>Remover vaga</Btn></div>}
            </div>
          ))}
          {comp.editable && <div><Btn onClick={() => setSlots([...slots, { label: '', quantity: 1, counts_toward_total: true, categories: [] }])}>Adicionar vaga</Btn></div>}
        </div>
      )}
    </Drawer>
  );
}
