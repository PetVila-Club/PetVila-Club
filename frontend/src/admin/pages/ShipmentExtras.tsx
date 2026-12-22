/** Ocorrências, reenvio, devolução e documento fiscal de um envio (antes só no /painel/). */
import { useState } from 'react';
import { dateTime } from '../../lib/format';
import { adminApi, downloadAdminFile, useAdminApi } from '../api';
import { Badge, Btn, Field, fmt, Loading, MoneyInput, useAction } from '../ui';
import { SplitPreview } from './SplitPreview';

export interface IncidentRow {
  id: number; kind: string; kind_label: string; source_label: string; status: string; status_label: string;
  description: string; resolution: string; resend: { id: number; number: string } | null; created_by: string;
  created_at: string; shipment: { id: number; number: string };
}

const KINDS = [['delay', 'Atraso'], ['lost', 'Extravio'], ['damaged', 'Avaria'], ['partial', 'Entrega parcial'], ['return', 'Devolução'], ['complaint', 'Reclamação do tutor']];
const SOURCES = [['carrier', 'Transportador'], ['tutor', 'Tutor'], ['operation', 'Operação']];

export function IncidentCard({ incident: i, codes, canResend, canResolve, onChange }: {
  incident: IncidentRow; codes: string[]; canResend: boolean; canResolve: boolean; onChange: () => Promise<void> | void;
}) {
  const { busy, run } = useAction();
  const [mode, setMode] = useState<'' | 'resend' | 'resolve'>('');
  const [qty, setQty] = useState<Record<string, string>>({});
  const [reason, setReason] = useState('');
  const items = Object.fromEntries(Object.entries(qty).filter(([, v]) => Number(v) > 0).map(([k, v]) => [k, Number(v)]));
  return (
    <div className="adm-grid" style={{ border: '1px solid var(--a-line, #e6ddd2)', borderRadius: 10, padding: '0.75rem' }}>
      <div><strong>{i.kind_label}</strong> · {i.source_label} <Badge tone={i.status === 'open' ? 'warn' : 'ok'}>{i.status_label}</Badge>
        <div className="adm-cell-sub">{dateTime(i.created_at)} · {i.created_by}</div></div>
      <p style={{ margin: 0 }}>{i.description}</p>
      {i.resend && <p style={{ margin: 0 }}>Reenvio gerado: <strong>{i.resend.number}</strong> (aparece no quadro de expedição)</p>}
      {i.resolution && <p className="adm-muted" style={{ margin: 0 }}>Solução: {i.resolution}</p>}
      {i.status === 'open' && (
        <div className="adm-row">
          {canResend && !i.resend && <Btn size="sm" onClick={() => setMode(mode === 'resend' ? '' : 'resend')}>Gerar reenvio</Btn>}
          {canResolve && <Btn size="sm" onClick={() => setMode(mode === 'resolve' ? '' : 'resolve')}>Resolver</Btn>}
        </div>
      )}
      {mode === 'resend' && (
        <div className="adm-grid">
          <p className="adm-muted">Quantidade de cada item a reenviar. O estoque é reservado e um novo envio entra na expedição.</p>
          <div className="adm-form">{codes.map((c) => <Field key={c} label={c}><input type="number" min="0" value={qty[c] ?? ''} onChange={(e) => setQty({ ...qty, [c]: e.target.value })} /></Field>)}</div>
          <Field label="Motivo" wide><input value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
          <div><Btn variant="primary" busy={busy} disabled={!Object.keys(items).length || reason.trim().length < 3}
            onClick={() => run(async () => { await adminApi.post(`/incidents/${i.id}/resend/`, { items, reason }); setMode(''); await onChange(); }, 'Reenvio criado')}>Criar reenvio</Btn></div>
        </div>
      )}
      {mode === 'resolve' && (
        <div className="adm-grid">
          <Field label="Como foi resolvido" wide><input value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
          <div><Btn variant="primary" busy={busy} disabled={reason.trim().length < 3}
            onClick={() => run(async () => { await adminApi.post(`/incidents/${i.id}/resolve/`, { note: reason }); setMode(''); await onChange(); }, 'Ocorrência resolvida')}>Marcar como resolvida</Btn></div>
        </div>
      )}
    </div>
  );
}

export function IncidentsPanel({ shipment: s, onChange }: {
  shipment: { id: number; incidents: IncidentRow[]; can_incident: boolean; can_resend: boolean; lines: { sku_code: string }[]; status: string };
  onChange: () => Promise<void>;
}) {
  const { busy, run } = useAction();
  const [open, setOpen] = useState(false);
  const [kind, setKind] = useState('delay');
  const [source, setSource] = useState('carrier');
  const [description, setDescription] = useState('');
  const codes = [...new Set(s.lines.map((l) => l.sku_code))];
  if (!s.incidents.length && !s.can_incident) return null;
  return (
    <section className="adm-grid">
      <h4>Ocorrências</h4>
      {s.incidents.length === 0 && <p className="adm-muted">Nenhuma ocorrência.</p>}
      {s.incidents.map((i) => <IncidentCard key={i.id} incident={i} codes={codes} canResend={s.can_resend} canResolve={s.can_incident} onChange={onChange} />)}
      {s.can_incident && (!open ? <div><Btn size="sm" onClick={() => setOpen(true)}>Registrar ocorrência</Btn></div> : (
        <div className="adm-grid">
          <div className="adm-form">
            <Field label="Tipo"><select value={kind} onChange={(e) => setKind(e.target.value)}>{KINDS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></Field>
            <Field label="Informada por"><select value={source} onChange={(e) => setSource(e.target.value)}>{SOURCES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></Field>
            <Field label="Descrição" wide><textarea rows={2} value={description} onChange={(e) => setDescription(e.target.value)} /></Field>
          </div>
          <p className="adm-muted">Atraso, extravio ou avaria informados pelo transportador colocam o envio em “Ocorrência”.</p>
          <div className="adm-row"><Btn variant="primary" busy={busy} disabled={description.trim().length < 3}
            onClick={() => run(async () => { await adminApi.post(`/shipments/${s.id}/incident/`, { kind, source, description }); setOpen(false); setDescription(''); await onChange(); }, 'Ocorrência registrada')}>Registrar</Btn>
            <Btn variant="ghost" onClick={() => setOpen(false)}>Cancelar</Btn></div>
        </div>
      ))}
    </section>
  );
}

export function ReturnForm({ shipmentId, codes, onChange }: { shipmentId: number; codes: string[]; onChange: () => Promise<void> }) {
  const { busy, run } = useAction();
  const [open, setOpen] = useState(false);
  const [code, setCode] = useState(codes[0] || '');
  const [qty, setQty] = useState('1');
  const [reason, setReason] = useState('');
  return (
    <section className="adm-grid">
      <h4>Devolução</h4>
      {!open ? <div><Btn size="sm" onClick={() => setOpen(true)}>Registrar item devolvido</Btn></div> : (
        <div className="adm-grid">
          <div className="adm-form">
            <Field label="Item"><select value={code} onChange={(e) => setCode(e.target.value)}>{codes.map((c) => <option key={c}>{c}</option>)}</select></Field>
            <Field label="Quantidade"><input type="number" min="1" value={qty} onChange={(e) => setQty(e.target.value)} /></Field>
            <Field label="Motivo" wide><input value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
          </div>
          <p className="adm-muted">O item vai para inspeção (Estoque › Saldos) e só volta a vendável depois de aprovado.</p>
          <div className="adm-row"><Btn variant="primary" busy={busy} disabled={!code || Number(qty) < 1 || reason.trim().length < 3}
            onClick={() => run(async () => { await adminApi.post(`/shipments/${shipmentId}/return/`, { sku_code: code, quantity: Number(qty), reason }); setOpen(false); setReason(''); await onChange(); }, 'Devolução registrada e enviada para inspeção')}>Registrar devolução</Btn>
            <Btn variant="ghost" onClick={() => setOpen(false)}>Cancelar</Btn></div>
        </div>
      )}
    </section>
  );
}

interface FiscalDoc {
  id: number; status: string; status_label: string; procedure_label: string; document_type: string; number: string;
  series: string; access_key: string; file_url: string; amount_cents: number; rejection_reason: string; decision_note: string;
  updated_by: string | null; updated_at: string; can_edit: boolean; statuses: { value: string; label: string }[];
}

interface FiscalPayment {
  form: string; label: string; source: string; problem: string; can_override: boolean; note: string;
  options: { value: string; label: string }[];
}

export interface FiscalRow {
  id: number; type: string; number: string; series: string; status: string; status_label: string; rejection_reason: string;
  access_key: string; file_url: string; xml_url: string; amount_cents: number; procedure: string; is_test: boolean;
  has_danfe_label: boolean;
  danfe_print: { status: string; status_label: string; error: string; printed_at: string | null } | null;
  provider_ref: string; provider_environment: string; provider_message: string; issued_at: string | null;
  payment: FiscalPayment | null;
  emitter: { configured: boolean; environment: string }; can_issue: boolean; problems: string[]; notices?: string[];
}

const STATUS_TONE: Record<string, 'ok' | 'warn' | 'danger' | 'info' | undefined> = {
  authorized: 'ok', processing: 'info', rejected: 'danger', pending: 'warn', canceled: undefined, not_required: 'ok',
};

/** Documento fiscal da expedição: emitir NF-e pela Focus NFe, acompanhar, baixar DANFE/XML, cancelar ou registrar à mão. */
export function FiscalEditor({ doc, isBox, canEdit, canIssue, canPrint, onChange }: {
  doc: FiscalRow; isBox: boolean; canEdit: boolean; canIssue: boolean; canPrint: boolean; onChange: () => Promise<void>;
}) {
  const [open, setOpen] = useState(false);
  const [split, setSplit] = useState(false);
  const { busy, run } = useAction();
  const act = (verb: string, body: unknown, message: string) => run(async () => {
    await adminApi.post(`/fiscal/${doc.id}/${verb}/`, body);
    await onChange();
  }, message);
  const production = doc.emitter.environment === 'producao';
  return (
    <div className="adm-grid">
      <p style={{ margin: 0 }}>{doc.type} {doc.number ? `nº ${doc.number}${doc.series ? ` série ${doc.series}` : ''}` : '(sem número)'}{' '}
        <Badge tone={STATUS_TONE[doc.status]}>{doc.status_label}</Badge>
        {doc.is_test && <> <Badge tone="warn">Teste (homologação)</Badge></>}
        {doc.amount_cents > 0 && <span className="adm-muted"> · {fmt.money(doc.amount_cents)}</span>}</p>
      {doc.access_key && <p className="adm-muted" style={{ margin: 0, wordBreak: 'break-all' }}>Chave: {doc.access_key}</p>}
      {doc.rejection_reason && <div className="adm-callout adm-callout--warn">SEFAZ recusou: {doc.rejection_reason}</div>}
      {doc.is_test && doc.status === 'authorized' && <p className="adm-muted" style={{ margin: 0 }}>Nota de teste, sem valor fiscal: não libera etiqueta nem envio.{production && ' Emita de novo para gerar a nota real.'}</p>}
      {canIssue && doc.can_issue && (doc.notices?.length ?? 0) > 0 && <div className="adm-callout">Antes de emitir, confira: <ul>{doc.notices!.map((p) => <li key={p}>{p}</li>)}</ul></div>}
      {canIssue && doc.can_issue && doc.problems.length > 0 && <div className="adm-callout adm-callout--warn">Para emitir a NF-e, falta: <ul>{doc.problems.map((p) => <li key={p}>{p}</li>)}</ul></div>}
      {canIssue && !doc.emitter.configured && doc.status === 'pending' && <p className="adm-muted" style={{ margin: 0 }}>Emissão automática ainda não configurada (Configurações › Fiscal). Por enquanto, registre a nota à mão.</p>}
      {doc.payment && <CyclePaymentInfo doc={doc} payment={doc.payment} canEdit={canEdit} onChange={onChange} />}
      {doc.danfe_print && <p style={{ margin: 0 }}>DANFE simplificada: <Badge tone={doc.danfe_print.status === 'printed' ? 'ok' : doc.danfe_print.status === 'failed' ? 'danger' : 'warn'}>{doc.danfe_print.status_label}</Badge>
        {doc.danfe_print.printed_at && <span className="adm-muted"> · {dateTime(doc.danfe_print.printed_at)}</span>}
        {doc.danfe_print.error && <span className="adm-muted"> · {doc.danfe_print.error}</span>}</p>}
      <div className="adm-row">
        {canIssue && doc.can_issue && <Btn variant="primary" busy={busy} disabled={doc.problems.length > 0} onClick={() =>
          window.confirm(production ? 'Emitir a NF-e real desta expedição? Ela vai para a SEFAZ e tem valor fiscal.' : 'Emitir NF-e de teste (homologação, sem valor fiscal)?')
          && act('issue', {}, 'NF-e enviada para a SEFAZ')}>{doc.status === 'rejected' ? 'Corrigi, emitir de novo' : production ? 'Emitir NF-e' : 'Emitir NF-e de teste'}</Btn>}
        {doc.provider_ref && ['processing', 'authorized', 'rejected'].includes(doc.status) && <Btn busy={busy} onClick={() => act('sync', {}, 'Situação atualizada')}>Atualizar</Btn>}
        {doc.file_url && <a className="adm-btn" href={doc.file_url} target="_blank" rel="noreferrer">DANFE (PDF) ↗</a>}
        {doc.has_danfe_label && <Btn busy={busy} onClick={() => run(() => downloadAdminFile(`/fiscal/${doc.id}/danfe-simplificada/`, 'danfe-simplificada.pdf'))}>Baixar DANFE simplificada</Btn>}
        {doc.has_danfe_label && canPrint && <Btn busy={busy} onClick={() => run(async () => {
          await adminApi.post(`/fiscal/${doc.id}/print_danfe/`, {});
          window.dispatchEvent(new Event('pv:print-queue'));
          await onChange();
        }, 'DANFE simplificada enviada para a fila da impressora')}>{doc.danfe_print?.status === 'printed' ? 'Reimprimir DANFE na térmica' : 'Imprimir DANFE na térmica'}</Btn>}
        {doc.xml_url && <a className="adm-btn adm-btn--ghost" href={doc.xml_url} target="_blank" rel="noreferrer">XML ↗</a>}
        {canEdit && doc.provider_ref && doc.status === 'authorized' && <Btn variant="danger" busy={busy} onClick={() => {
          const reason = window.prompt('Motivo do cancelamento da NF-e (15 a 255 caracteres; vai para a SEFAZ)');
          if (reason?.trim()) act('cancel', { reason }, 'NF-e cancelada');
        }}>Cancelar NF-e</Btn>}
        {canEdit && <button type="button" className="adm-link" onClick={() => setOpen(!open)}>{open ? 'Fechar registro manual' : 'Registrar à mão'}</button>}
      </div>
      {isBox && <button type="button" className="adm-link" style={{ justifySelf: 'start' }} aria-expanded={split} onClick={() => setSplit(!split)}>{split ? 'Fechar rateio do box' : ['pending', 'rejected'].includes(doc.status) ? 'Ver prévia do rateio do box' : 'Ver rateio do box'}</button>}
      {isBox && split && <SplitPreview key={`${doc.status}-${doc.provider_ref}`} docId={doc.id} />}
      {open && <FiscalForm id={doc.id} onSaved={async () => { setOpen(false); await onChange(); }} />}
    </div>
  );
}

/** Meio de pagamento da nota de box ou ração recorrente: vem da cobrança confirmada do ciclo. Sem certeza, a equipe registra. */
function CyclePaymentInfo({ doc, payment, canEdit, onChange }: {
  doc: FiscalRow; payment: FiscalPayment; canEdit: boolean; onChange: () => Promise<void>;
}) {
  const { busy, run } = useAction();
  const [form, setForm] = useState('');
  const [note, setNote] = useState('');
  if (!payment.problem) {
    return <p className="adm-muted" style={{ margin: 0 }}>Pagamento na nota: {payment.label}
      {payment.source === 'manual' ? ` (conferido pela equipe: ${payment.note})` : ' (cobrança confirmada deste ciclo)'}</p>;
  }
  if (!canEdit || !payment.can_override) return null;
  return (
    <div className="adm-form">
      <Field label="Meio de pagamento conferido"><select value={form} onChange={(e) => setForm(e.target.value)}>
        <option value="">Escolha…</option>{payment.options.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}</select></Field>
      <Field label="Como foi conferido" hint="Ex.: comprovante no Asaas, cobrança pay_123."><input value={note} maxLength={255} onChange={(e) => setNote(e.target.value)} /></Field>
      <div><Btn busy={busy} disabled={!form || note.trim().length < 10} onClick={() => run(async () => {
        await adminApi.post(`/fiscal/${doc.id}/payment_form/`, { form, note });
        await onChange();
      }, 'Meio de pagamento registrado na nota')}>Registrar meio</Btn></div>
    </div>
  );
}

function FiscalForm({ id, onSaved }: { id: number; onSaved: () => Promise<void> }) {
  const { data } = useAdminApi<FiscalDoc>(`/admin/fiscal/${id}/`);
  const { busy, run } = useAction();
  const [form, setForm] = useState<Partial<FiscalDoc> | null>(null);
  if (!data) return <Loading />;
  const f = form ?? data;
  const set = (patch: Partial<FiscalDoc>) => setForm({ ...f, ...patch });
  return (
    <div className="adm-grid" style={{ padding: '0.75rem', background: 'var(--a-bg-2, rgba(0,0,0,0.03))', borderRadius: 10 }}>
      <div className="adm-form">
        <Field label="Situação"><select value={f.status} onChange={(e) => set({ status: e.target.value })}>{data.statuses.map((s) => <option key={s.value} value={s.value}>{s.label}</option>)}</select></Field>
        <Field label="Documento"><input value={f.document_type} onChange={(e) => set({ document_type: e.target.value })} /></Field>
        <Field label="Número"><input value={f.number} onChange={(e) => set({ number: e.target.value })} /></Field>
        <Field label="Série"><input value={f.series} onChange={(e) => set({ series: e.target.value })} /></Field>
        <Field label="Chave de acesso" wide><input value={f.access_key} onChange={(e) => set({ access_key: e.target.value })} /></Field>
        <Field label="Link do PDF ou XML" wide><input type="url" value={f.file_url} placeholder="https://" onChange={(e) => set({ file_url: e.target.value })} /></Field>
        <Field label="Valor da nota"><MoneyInput value={f.amount_cents} onChange={(v) => set({ amount_cents: v ?? 0 })} /></Field>
        {f.status === 'rejected' && <Field label="Motivo da rejeição" wide><input value={f.rejection_reason} onChange={(e) => set({ rejection_reason: e.target.value })} /></Field>}
        {f.status === 'not_required' && <Field label="Decisão fiscal que dispensa a nota" wide><input value={f.decision_note} onChange={(e) => set({ decision_note: e.target.value })} /></Field>}
      </div>
      {data.updated_by && <p className="adm-muted">Última alteração: {data.updated_by} em {dateTime(data.updated_at)} · valor atual {fmt.money(data.amount_cents)}</p>}
      <div><Btn variant="primary" busy={busy} onClick={() => run(async () => {
        const { status, document_type, number, series, access_key, file_url, amount_cents, rejection_reason, decision_note } = f;
        await adminApi.patch(`/fiscal/${id}/`, { status, document_type, number, series, access_key, file_url, amount_cents, rejection_reason, decision_note });
        await onSaved();
      }, 'Documento fiscal atualizado')}>Salvar</Btn></div>
    </div>
  );
}
