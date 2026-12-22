import { useState } from 'react';
import { dateTime } from '../../lib/format';
import { adminApi, useAdminApi } from '../api';
import { Badge, Btn, Card, ErrorBox, Field, fmt, Loading, MoneyInput, useAction } from '../ui';

/** Configurações › Fiscal: critério do rateio dos boxes na NF-e e referência fiscal de produto sem preço público. */

interface Product {
  sku_id: number; sku_code: string; name: string; purpose_label: string; has_public_price: boolean; reference_cents: number | null;
  waiting_kits: number; note: string; accountant_name: string; approved_on: string | null; created_by: string | null; created_at: string | null;
}
interface Overview {
  criterion: string; options: { value: string; label: string }[]; products: Product[]; can_edit: boolean;
  history: { id: number; from_label: string; to_label: string; justification: string; accountant_name: string; reviewed_on: string; created_by: string | null; created_at: string }[];
  reference_history: { id: number; sku_code: string; name: string; price_cents: number | null; note: string; accountant_name: string; approved_on: string; created_by: string | null; created_at: string }[];
}
interface Review { accountant_name: string; reviewed_on: string; confirmed: boolean }

const HINTS: Record<string, string> = {
  cost: 'Cada produto recebe a parte da mensalidade equivalente ao custo dele no fechamento do kit.',
  reference: 'Cada produto recebe a parte da mensalidade equivalente ao preço público dele na loja no fechamento do kit, sem promoção e sem preço de membro.',
};
const EMPTY: Review = { accountant_name: '', reviewed_on: '', confirmed: false };
/** Data sem hora (AAAA-MM-DD) no formato brasileiro, sem passar por fuso. */
export const day = (iso: string | null) => (iso ? iso.split('-').reverse().join('/') : '—');
const reviewed = (r: Review) => r.accountant_name.trim() !== '' && r.reviewed_on !== '' && r.confirmed;

function ReviewFields({ value, onChange, label }: { value: Review; onChange: (r: Review) => void; label: string }) {
  return <>
    <Field label="Nome da contadora"><input value={value.accountant_name} maxLength={120} onChange={(e) => onChange({ ...value, accountant_name: e.target.value })} /></Field>
    <Field label="Data da revisão"><input type="date" value={value.reviewed_on} onChange={(e) => onChange({ ...value, reviewed_on: e.target.value })} /></Field>
    <label className="adm-check"><input type="checkbox" checked={value.confirmed} onChange={(e) => onChange({ ...value, confirmed: e.target.checked })} /> {label}</label>
  </>;
}

export function BoxSplitCard() {
  const { data, error, reload } = useAdminApi<Overview>('/admin/fiscal-box-split/');
  const { busy, run } = useAction();
  const [choice, setChoice] = useState<string | null>(null);
  const [why, setWhy] = useState('');
  const [review, setReview] = useState<Review>(EMPTY);
  if (error) return <ErrorBox error={error} retry={reload} />;
  if (!data) return <Loading />;
  const selected = choice ?? data.criterion;
  const changing = selected !== data.criterion;
  const pending = data.products.filter((p) => !p.has_public_price && p.reference_cents === null);
  const close = () => { setChoice(null); setWhy(''); setReview(EMPTY); };
  return <>
    <Card title="Rateio fiscal dos boxes" subtitle="Como o valor cobrado na mensalidade é repartido entre os produtos do box na NF-e. O total da nota não muda.">
      <div className="adm-grid">
      <div className="adm-grid" role="radiogroup" aria-label="Critério do rateio">
        {data.options.map((o) => <label key={o.value} className="adm-check" style={{ alignItems: 'flex-start' }}>
          <input type="radio" name="box-split" checked={selected === o.value} disabled={!data.can_edit || busy} onChange={() => setChoice(o.value)} />
          <span><strong>{o.label}</strong> {data.criterion === o.value && <Badge tone="ok">em uso</Badge>}<br /><span className="adm-muted">{HINTS[o.value]}</span></span>
        </label>)}
      </div>
      {!data.can_edit && <p className="adm-muted">Só o gestor muda o critério.</p>}
      {changing && <div className="adm-grid">
        <div className="adm-callout adm-callout--warn">A mudança vale para as próximas notas de box. Notas autorizadas não mudam, e uma nota que já teve tentativa de emissão repete o cálculo dela. É preciso uma revisão nova da contadora.</div>
        {selected === 'reference' && pending.length > 0 && <div className="adm-callout adm-callout--warn">{pending.length} {pending.length === 1 ? 'produto que pode ir no box está' : 'produtos que podem ir no box estão'} sem preço de referência (lista abaixo). A nota de um box com {pending.length === 1 ? 'ele' : 'um deles'} fica parada até o cadastro.</div>}
        <div className="adm-form">
          <Field label="Justificativa" wide><textarea rows={2} value={why} onChange={(e) => setWhy(e.target.value)} /></Field>
          <ReviewFields value={review} onChange={setReview} label="A contadora revisou e aprovou este critério" />
        </div>
        <div className="adm-row">
          <Btn variant="primary" busy={busy} disabled={why.trim().length < 10 || !reviewed(review)} onClick={() => run(async () => {
            await adminApi.post('/fiscal-box-split/', { criterion: selected, justification: why, ...review });
            close(); await reload();
          }, 'Critério do rateio alterado')}>Mudar critério</Btn>
          <Btn variant="ghost" onClick={close}>Cancelar</Btn>
        </div>
      </div>}
      <div><h4>Histórico do critério</h4>
      {data.history.length === 0 ? <p className="adm-muted">Nenhuma mudança registrada. Vale a regra de sempre, por custo.</p>
        : <div className="adm-table-wrap"><table className="adm-table"><thead><tr><th>Quando</th><th>Mudança</th><th>Justificativa</th><th>Revisão</th><th>Responsável</th></tr></thead>
          <tbody>{data.history.map((h) => <tr key={h.id}><td>{dateTime(h.created_at)}</td><td>{h.from_label} → <strong>{h.to_label}</strong></td><td>{h.justification}</td>
            <td>{h.accountant_name}<div className="adm-cell-sub">{day(h.reviewed_on)}</div></td><td>{h.created_by ?? '—'}</td></tr>)}</tbody></table></div>}</div>
      </div>
    </Card>
    <References data={data} reload={reload} />
  </>;
}

function References({ data, reload }: { data: Overview; reload: () => Promise<void> | void }) {
  const [open, setOpen] = useState<string | null>(null);
  return <Card title="Referência fiscal dos produtos" subtitle="Só para produto do box sem preço público na loja. O valor é o aprovado pela contadora; o sistema não sugere nem completa sozinho.">
    {data.products.length === 0 ? <p className="adm-muted">Todos os produtos que podem ir no box têm preço público na loja.</p>
      : <div className="adm-table-wrap"><table className="adm-table"><thead><tr><th>Produto</th><th className="r">Referência</th><th>Aprovação</th><th /></tr></thead>
        <tbody>{data.products.map((p) => <ReferenceRow key={p.sku_id} p={p} canEdit={data.can_edit} open={open === p.sku_code}
          onOpen={(on) => setOpen(on ? p.sku_code : null)} onSaved={async () => { setOpen(null); await reload(); }} />)}</tbody></table></div>}
    {data.reference_history.length > 0 && <details className="adm-section"><summary>Histórico das referências ({data.reference_history.length})</summary>
      <div className="adm-table-wrap"><table className="adm-table"><thead><tr><th>Quando</th><th>Produto</th><th className="r">Valor</th><th>Base do valor</th><th>Aprovação</th><th>Responsável</th></tr></thead>
        <tbody>{data.reference_history.map((h) => <tr key={h.id}><td>{dateTime(h.created_at)}</td><td>{h.name}<div className="adm-cell-sub">{h.sku_code}</div></td>
          <td className="r">{h.price_cents === null ? 'encerrada' : fmt.money(h.price_cents)}</td><td>{h.note}</td><td>{h.accountant_name}<div className="adm-cell-sub">{day(h.approved_on)}</div></td><td>{h.created_by ?? '—'}</td></tr>)}</tbody></table></div></details>}
  </Card>;
}

function ReferenceRow({ p, canEdit, open, onOpen, onSaved }: { p: Product; canEdit: boolean; open: boolean; onOpen: (on: boolean) => void; onSaved: () => Promise<void> }) {
  const { busy, run } = useAction();
  const [cents, setCents] = useState<number | null>(p.reference_cents);
  const [note, setNote] = useState('');
  const [review, setReview] = useState<Review>(EMPTY);
  const ready = note.trim().length >= 10 && reviewed(review);
  const save = (price_cents: number | null, message: string) => run(async () => {
    const res = await adminApi.post<{ filled_kits: number }>('/fiscal-references/', { sku_code: p.sku_code, price_cents, note, ...review });
    if (res.filled_kits > 0) window.alert(`Referência gravada também em ${res.filled_kits} kit(s) já fechado(s) que estava(m) sem valor e sem nota.`);
    setNote(''); setReview(EMPTY);
    await onSaved();
  }, message);
  return <>
    <tr>
      <td className="adm-cell-title">{p.name}<div className="adm-cell-sub">{p.sku_code} · {p.purpose_label}</div>
        {p.waiting_kits > 0 && <Badge tone="danger">{p.waiting_kits} kit(s) fechado(s) sem referência</Badge>}</td>
      <td className="r">{p.reference_cents !== null ? fmt.money(p.reference_cents) : p.has_public_price ? <span className="adm-muted">usa o preço da loja</span> : <Badge tone="warn">falta cadastrar</Badge>}</td>
      <td>{p.approved_on ? <>{p.accountant_name}<div className="adm-cell-sub">{day(p.approved_on)} · {p.note}</div></> : '—'}</td>
      <td className="r">{canEdit && <Btn size="sm" onClick={() => onOpen(!open)}>{open ? 'Fechar' : p.reference_cents !== null ? 'Alterar' : 'Cadastrar'}</Btn>}</td>
    </tr>
    {open && <tr><td colSpan={4}><div className="adm-grid">
      <div className="adm-form">
        <Field label="Preço de referência (unidade)"><MoneyInput value={cents} onChange={setCents} /></Field>
        <Field label="Base do valor" hint="Ex.: preço de venda de produto similar, tabela do fornecedor."><input value={note} onChange={(e) => setNote(e.target.value)} /></Field>
        <ReviewFields value={review} onChange={setReview} label="A contadora aprovou este valor" />
      </div>
      <p className="adm-muted" style={{ margin: 0 }}>O valor vale para os próximos kits e para kits fechados que ainda estão sem referência e sem nota. Kit que já tem valor guardado não muda.</p>
      <div className="adm-row"><Btn variant="primary" busy={busy} disabled={!cents || !ready} onClick={() => save(cents, 'Referência fiscal salva')}>Salvar referência</Btn>
        {p.reference_cents !== null && <Btn variant="ghost" busy={busy} disabled={!ready} onClick={() => save(null, 'Referência fiscal encerrada')}>Encerrar referência</Btn>}</div>
    </div></td></tr>}
  </>;
}
