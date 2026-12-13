import { useEffect, useState } from 'react';
import { dateTime } from '../../lib/format';
import { adminApi, useAdminApi } from '../api';
import type { Option } from '../api';
import { Badge, BulkBar, Btn, Card, Drawer, EmptyState, ErrorBox, Field, fmt, Kpi, Loading, PageHeader, SelectAllBox, SelectBox, useAction, useAdmin, useBulk, useSelection } from '../ui';

interface TicketRow {
  id: number; protocol: string; kind: string; kind_label: string; status: string; status_label: string; subject: string;
  reference: string; customer: { id: number; name: string; email: string }; assigned_to: number | null; assigned_name: string | null;
  due_at: string | null; overdue: boolean; created_at: string; updated_at: string; resolved_at: string | null;
}
interface TicketDetail extends TicketRow {
  description: string; resolution: string; can_edit: boolean;
  messages: { id: number; body: string; internal: boolean; author: string; from_team: boolean; created_at: string }[];
}
interface TicketList { counts: { open: number; overdue: number; waiting_team: number }; tickets: TicketRow[]; kinds: Option[]; statuses: Option[]; team: { id: number; name: string }[] }

export function ticketTone(t: { status: string; overdue?: boolean }): 'ok' | 'warn' | 'danger' | 'info' | '' {
  if (t.overdue) return 'danger';
  if (t.status === 'resolved' || t.status === 'closed') return 'ok';
  if (t.status === 'waiting_customer') return 'info';
  return 'warn';
}

export function TicketDrawer({ id, onClose, onChange }: { id: number; onClose: () => void; onChange: () => void }) {
  const { data, error, loading, reload } = useAdminApi<TicketDetail>(`/admin/tickets/${id}/`);
  const meta = useAdminApi<TicketList>('/admin/tickets/?status=none');
  const { busy, run } = useAction();
  const [body, setBody] = useState('');
  const [internal, setInternal] = useState(false);
  const [resolution, setResolution] = useState('');
  useEffect(() => { if (data) setResolution(data.resolution); }, [data]);

  const refresh = async () => { await reload(); onChange(); };
  const reply = () => run(async () => { await adminApi.post(`/tickets/${id}/reply/`, { body, internal }); setBody(''); await refresh(); },
    internal ? 'Nota interna registrada' : 'Resposta enviada ao tutor (aparece na Minha Vila)');
  const patch = (payload: Record<string, unknown>, msg: string) => run(async () => { await adminApi.patch(`/tickets/${id}/`, payload); await refresh(); }, msg);

  return (
    <Drawer open wide title={data ? `${data.protocol} · ${data.subject}` : 'Solicitação'} onClose={onClose} footer={<Btn onClick={refresh} busy={loading}>Atualizar</Btn>}>
      {error ? <ErrorBox error={error} retry={reload} /> : !data ? <Loading /> : (
        <div className="adm-grid">
          <section className="adm-grid adm-grid--2">
            <div>
              <h3>{data.kind_label} <Badge tone={ticketTone(data)}>{data.overdue ? 'Prazo vencido' : data.status_label}</Badge></h3>
              <p><strong>{data.customer.name}</strong> · {data.customer.email}</p>
              {data.reference && <p>Relacionada a {data.reference}</p>}
              <p className="adm-muted">Aberta em {dateTime(data.created_at)} · retorno até {data.due_at ? dateTime(data.due_at) : '—'}</p>
            </div>
            {data.can_edit && meta.data && (
              <div className="adm-form">
                <Field label="Situação"><select value={data.status} disabled={busy}
                  onChange={(e) => patch({ status: e.target.value, resolution }, 'Situação atualizada')}>
                  {meta.data.statuses.map((s) => <option key={s.value} value={s.value}>{s.label}</option>)}</select></Field>
                <Field label="Responsável"><select value={data.assigned_to ?? ''} disabled={busy}
                  onChange={(e) => patch({ assigned_to: e.target.value ? Number(e.target.value) : null }, 'Responsável atualizado')}>
                  <option value="">Ninguém</option>{meta.data.team.map((u) => <option key={u.id} value={u.id}>{u.name}</option>)}</select></Field>
              </div>
            )}
          </section>
          <section><h3>Pedido do tutor</h3><p style={{ whiteSpace: 'pre-wrap' }}>{data.description}</p></section>
          <section>
            <h3>Conversa</h3>
            {data.messages.length === 0 ? <p className="adm-muted">Nenhuma mensagem ainda.</p> : (
              <ul className="adm-grid" style={{ listStyle: 'none', padding: 0 }}>{data.messages.map((m) => (
                <li key={m.id} className={m.internal ? 'adm-callout adm-callout--warn' : m.from_team ? 'adm-callout' : ''}
                  style={!m.internal && !m.from_team ? { padding: '0.75rem 0.9rem', border: '1px solid var(--a-line, #ddd)', borderRadius: 10 } : undefined}>
                  <div className="adm-cell-sub">{m.author} · {dateTime(m.created_at)}{m.internal && ' · nota interna, o tutor não vê'}</div>
                  <div style={{ whiteSpace: 'pre-wrap' }}>{m.body}</div>
                </li>
              ))}</ul>
            )}
          </section>
          {data.can_edit && data.status !== 'closed' && (
            <section className="adm-grid">
              <Field label={internal ? 'Nota interna (só a equipe vê)' : 'Responder ao tutor (aparece na Minha Vila)'} wide>
                <textarea rows={4} value={body} onChange={(e) => setBody(e.target.value)} disabled={busy} />
              </Field>
              <label className="adm-check"><input type="checkbox" checked={internal} onChange={(e) => setInternal(e.target.checked)} /> Nota interna</label>
              <div><Btn variant="primary" busy={busy} disabled={!body.trim()} onClick={reply}>{internal ? 'Registrar nota' : 'Enviar resposta'}</Btn></div>
            </section>
          )}
          {data.can_edit && (
            <section className="adm-grid">
              <Field label="Resposta final (o tutor vê ao concluir)" wide><textarea rows={3} value={resolution} onChange={(e) => setResolution(e.target.value)} /></Field>
              <div className="adm-row">
                <Btn busy={busy} disabled={resolution === data.resolution} onClick={() => patch({ resolution }, 'Resposta final salva')}>Salvar resposta final</Btn>
                {data.status !== 'resolved' && data.status !== 'closed' &&
                  <Btn variant="primary" busy={busy} disabled={!resolution.trim()} onClick={() => patch({ status: 'resolved', resolution }, 'Solicitação concluída')}>Concluir solicitação</Btn>}
              </div>
            </section>
          )}
        </div>
      )}
    </Drawer>
  );
}

export default function Support() {
  const [status, setStatus] = useState('open');
  const [kind, setKind] = useState('');
  const [q, setQ] = useState('');
  const [open, setOpen] = useState<number | null>(null);
  const params = new URLSearchParams({ status });
  if (kind) params.set('kind', kind);
  if (q.trim()) params.set('q', q.trim());
  const { data, error, loading, reload } = useAdminApi<TicketList>(`/admin/tickets/?${params}`);
  const { me } = useAdmin();
  const sel = useSelection((data?.tickets ?? []).filter((t) => t.status !== 'closed' && t.status !== 'resolved').map((t) => t.id));
  const bulk = useBulk();
  const [assignee, setAssignee] = useState('');
  const [resolution, setResolution] = useState('');
  const bulkPatch = async (payload: Record<string, unknown>, done: string) => {
    await bulk.run(sel.selected, (id) => adminApi.patch(`/tickets/${id}/`, payload), done);
    sel.clear();
    setResolution('');
    reload();
  };

  return (
    <div>
      <PageHeader title="Atendimento" subtitle="Solicitações abertas pelos tutores na Minha Vila: trocas, entregas, pagamentos, LGPD e outros assuntos. Responda aqui e o tutor vê na Minha Vila." />
      <div className="adm-grid adm-grid--kpi">
        <Kpi label="Abertas" value={fmt.num(data?.counts.open)} />
        <Kpi label="Aguardando a equipe" value={fmt.num(data?.counts.waiting_team)} />
        <Kpi label="Com prazo vencido" value={fmt.num(data?.counts.overdue)} tone={data?.counts.overdue ? 'danger' : undefined} />
      </div>
      <div className="adm-row adm-section">
        <input className="adm-search" type="search" placeholder="Protocolo, cliente, assunto ou pedido" value={q} onChange={(e) => setQ(e.target.value)} />
        <select value={status} onChange={(e) => setStatus(e.target.value)} aria-label="Situação">
          <option value="open">Abertas</option><option value="mine">Minhas abertas</option>
          {data?.statuses.map((s) => <option key={s.value} value={s.value}>{s.label}</option>)}<option value="all">Todas</option>
        </select>
        <select value={kind} onChange={(e) => setKind(e.target.value)} aria-label="Assunto">
          <option value="">Todos os assuntos</option>{data?.kinds.map((k) => <option key={k.value} value={k.value}>{k.label}</option>)}
        </select>
      </div>
      <BulkBar sel={sel}>
        <select value={assignee} onChange={(e) => setAssignee(e.target.value)} aria-label="Responsável">
          <option value="">Responsável…</option><option value={String(me.id)}>Eu</option>
          {data?.team.filter((u) => u.id !== me.id).map((u) => <option key={u.id} value={u.id}>{u.name}</option>)}
        </select>
        <Btn size="sm" busy={bulk.busy} disabled={!assignee} onClick={() => bulkPatch({ assigned_to: Number(assignee) }, 'Responsável definido')}>Atribuir</Btn>
        <input placeholder="Solução (vale para todas)" value={resolution} onChange={(e) => setResolution(e.target.value)} style={{ minWidth: 220 }} />
        <Btn size="sm" variant="primary" busy={bulk.busy} disabled={!resolution.trim()}
          onClick={() => bulkPatch({ status: 'resolved', resolution }, 'Solicitações concluídas')}>Concluir</Btn>
      </BulkBar>
      <Card className="adm-section" flush>
        {error ? <ErrorBox error={error} retry={reload} /> : !data ? <Loading /> : data.tickets.length === 0 ? <EmptyState title="Nenhuma solicitação neste filtro" /> : (
          <div className="adm-table-wrap" style={{ opacity: loading ? 0.6 : 1 }}>
            <table className="adm-table">
              <thead><tr><th className="adm-check"><SelectAllBox sel={sel} /></th><th>Protocolo</th><th>Assunto</th><th>Cliente</th><th>Responsável</th><th>Prazo</th><th>Situação</th></tr></thead>
              <tbody>{data.tickets.map((t) => (
                <tr key={t.id} className="is-click" onClick={() => setOpen(t.id)}>
                  <td className="adm-check">{t.status !== 'closed' && t.status !== 'resolved' && <SelectBox sel={sel} id={t.id} label={t.protocol} />}</td>
                  <td className="adm-cell-title">{t.protocol}<div className="adm-cell-sub">{fmt.date(t.created_at)}</div></td>
                  <td>{t.subject}<div className="adm-cell-sub">{t.kind_label}{t.reference && ` · ${t.reference}`}</div></td>
                  <td>{t.customer.name}<div className="adm-cell-sub">{t.customer.email}</div></td>
                  <td>{t.assigned_name || '—'}</td><td>{t.due_at ? dateTime(t.due_at) : '—'}</td>
                  <td><Badge tone={ticketTone(t)}>{t.overdue ? 'Prazo vencido' : t.status_label}</Badge></td>
                </tr>
              ))}</tbody>
            </table>
          </div>
        )}
      </Card>
      {open !== null && <TicketDrawer id={open} onClose={() => setOpen(null)} onChange={reload} />}
    </div>
  );
}
