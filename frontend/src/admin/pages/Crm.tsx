import { useState } from 'react';
import { adminApi, downloadAdminFile, useAdminApi } from '../api';
import { HEARD_FROM, HEARD_FROM_LABEL } from '../../lib/heardFrom';
import {
  Badge, BulkBar, Btn, Card, Drawer, EmptyState, ErrorBox, Field, fmt, Kpi, Loading, PageHeader, SelectAllBox, SelectBox,
  useAction, useAdmin, useBulk, useSelection,
} from '../ui';

interface Row {
  id: number; name: string; email: string; phone: string; interests: string[]; preferred_plan: string;
  first_seen_at: string | null; first_source: string;
  heard_from: string; heard_from_label: string; heard_from_detail: string; campaign: string; last_seen_at: string | null;
  email_opt_in: boolean; whatsapp_opt_in: boolean; unsubscribed_at: string | null; on_waitlist: boolean; customer_id: number | null;
}
interface Entry { id: number; status: string; status_label: string; preferred_plan: string; source: string; joined_at: string; invited_at: string | null; converted_at: string | null; removed_at: string | null; subscription: string }
interface Detail extends Row {
  first_page: string; first_utm: Record<string, string>; notes: string; privacy_version: string; privacy_accepted_at: string | null;
  email_opt_in_at: string | null; whatsapp_opt_in_at: string | null;
  customer: { id: number; name: string } | null;
  subscriptions: { number: string; kind: string; status_label: string; plan: string }[];
  waitlist: Entry[];
  events: { id: number; kind_label: string; source: string; page: string; campaign: string; data: Record<string, unknown>; actor: string; created_at: string }[];
}
interface Summary {
  contacts: number; contacts_club: number; contacts_email_opt_in: number; contacts_whatsapp_opt_in: number;
  waitlist_active: number; waitlist_invited: number; waitlist_converted: number; converted_contacts: number; admissions_confirmed: number;
}
interface WaitRow extends Entry { position: number; contact: { id: number; name: string; email: string; phone: string; email_opt_in: boolean; whatsapp_opt_in: boolean; unsubscribed: boolean } }

const INTEREST: Record<string, string> = { club: 'Club', store: 'Store', news: 'Novidades' };
const PLAN: Record<string, string> = { happy: 'Vila Happy', essential: 'Vila Essential', care: 'Vila Care', undecided: 'Ainda não sei' };

/** Campanhas › CRM: contatos únicos (pessoas), interesses, origem e histórico. Substitui o /crm da landing. */
export default function Crm() {
  const { me } = useAdmin();
  const [filters, setFilters] = useState({ q: '', interest: '', plan: '', heard_from: '', waitlist: '', opt_in: '', from: '', to: '' });
  const [page, setPage] = useState(1);
  const qs = new URLSearchParams(Object.entries({ ...filters, page: String(page) }).filter(([, v]) => v)).toString();
  const list = useAdminApi<{ count: number; page_size: number; results: Row[] }>(`/admin/crm/contacts/?${qs}`);
  const summary = useAdminApi<Summary>('/admin/crm/summary/');
  const [open, setOpen] = useState<number | null>(null);
  const set = (k: keyof typeof filters, v: string) => { setFilters((f) => ({ ...f, [k]: v })); setPage(1); };
  const exportQs = new URLSearchParams(Object.entries(filters).filter(([, v]) => v)).toString();
  const s = summary.data;

  return (
    <div>
      <PageHeader title="CRM"
        subtitle="Uma linha por pessoa (e-mail). Junta cadastros da home, do Club, da lista de espera, das campanhas de QR e da base antiga da landing."
        actions={me.is_superuser || me.roles.includes('gestor')
          ? <Btn onClick={() => downloadAdminFile(`/crm/export/?${exportQs}`, 'crm-petvila.csv')}>Exportar CSV</Btn> : undefined} />
      {s && (
        <div className="adm-grid adm-grid--kpi adm-section">
          <Kpi label="Contatos únicos" value={fmt.num(s.contacts)} hint={`${fmt.num(s.contacts_club)} com interesse no Club`} />
          <Kpi label="Aceitam e-mail / WhatsApp" value={`${fmt.num(s.contacts_email_opt_in)} / ${fmt.num(s.contacts_whatsapp_opt_in)}`} />
          <Kpi label="Lista de espera ativa" value={fmt.num(s.waitlist_active)} hint={`${fmt.num(s.waitlist_invited)} convidados`} />
          <Kpi label="Viraram assinantes" value={fmt.num(s.converted_contacts)} hint={`${fmt.num(s.waitlist_converted)} vieram da lista`} />
          <Kpi label="Vagas confirmadas no Club" value={fmt.num(s.admissions_confirmed)} />
        </div>
      )}
      <Card className="adm-section" flush>
        <div className="adm-filters">
          <input type="search" placeholder="Nome, e-mail ou WhatsApp" value={filters.q} onChange={(e) => set('q', e.target.value)} aria-label="Buscar" />
          <select value={filters.interest} onChange={(e) => set('interest', e.target.value)} aria-label="Interesse">
            <option value="">Todos os interesses</option>{Object.entries(INTEREST).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select>
          <select value={filters.plan} onChange={(e) => set('plan', e.target.value)} aria-label="Plano">
            <option value="">Todos os planos</option>{Object.entries(PLAN).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select>
          <select value={filters.heard_from} onChange={(e) => set('heard_from', e.target.value)} aria-label="Como conheceu">
            <option value="">Conheceu por: todos</option>{HEARD_FROM.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
          </select>
          <select value={filters.waitlist} onChange={(e) => set('waitlist', e.target.value)} aria-label="Lista de espera">
            <option value="">Lista de espera: todos</option><option value="waiting">Inscritos</option><option value="invited">Convidados</option>
            <option value="converted">Viraram assinantes</option><option value="removed">Saíram</option>
          </select>
          <select value={filters.opt_in} onChange={(e) => set('opt_in', e.target.value)} aria-label="Comunicação">
            <option value="">Comunicação: todos</option><option value="email">Aceitam e-mail</option><option value="whatsapp">Aceitam WhatsApp</option>
          </select>
          <input type="date" value={filters.from} onChange={(e) => set('from', e.target.value)} aria-label="Desde" />
          <input type="date" value={filters.to} onChange={(e) => set('to', e.target.value)} aria-label="Até" />
        </div>
        {list.error ? <ErrorBox error={list.error} retry={list.reload} /> : !list.data ? <Loading /> : list.data.results.length === 0
          ? <EmptyState title="Nenhum contato com esses filtros" /> : (
            <>
              <div className="adm-table-wrap"><table className="adm-table adm-table--click">
                <thead><tr><th>Contato</th><th>Interesses</th><th>Plano</th><th>Conheceu por</th><th>Origem</th><th>Primeiro cadastro</th><th>Comunicação</th><th /></tr></thead>
                <tbody>{list.data.results.map((r) => (
                  <tr key={r.id} onClick={() => setOpen(r.id)}>
                    <td className="adm-cell-title">{r.name || '—'}<div className="adm-cell-sub">{r.email}{r.phone && ` · ${r.phone}`}</div></td>
                    <td>{r.interests.map((i) => INTEREST[i] || i).join(', ')}</td>
                    <td>{PLAN[r.preferred_plan] || '—'}</td>
                    <td>{r.heard_from_label || '—'}{r.heard_from_detail && <div className="adm-cell-sub">{r.heard_from_detail}</div>}</td>
                    <td>{r.first_source || '—'}{r.campaign && <div className="adm-cell-sub">{r.campaign}</div>}</td>
                    <td>{r.first_seen_at ? fmt.date(r.first_seen_at) : <span className="adm-muted">desconhecida</span>}</td>
                    <td>{r.unsubscribed_at ? <Badge>descadastrado</Badge> : <>{r.email_opt_in && <Badge tone="ok">e-mail</Badge>} {r.whatsapp_opt_in && <Badge tone="ok">WhatsApp</Badge>}</>}</td>
                    <td className="r">{r.on_waitlist && <Badge tone="warn">na espera</Badge>} {r.customer_id && <Badge tone="info">cliente</Badge>}</td>
                  </tr>))}</tbody>
              </table></div>
              <div className="adm-row" style={{ padding: '.75rem 1rem' }}>
                <span className="adm-muted">{fmt.num(list.data.count)} contatos</span>
                <span className="adm-spacer" />
                <Btn size="sm" variant="ghost" disabled={page <= 1} onClick={() => setPage(page - 1)}>Anterior</Btn>
                <Btn size="sm" variant="ghost" disabled={page * list.data.page_size >= list.data.count} onClick={() => setPage(page + 1)}>Próxima</Btn>
              </div>
            </>
          )}
      </Card>
      {open !== null && <ContactDrawer id={open} onClose={() => setOpen(null)} onChanged={() => { list.reload(); summary.reload(); }} />}
    </div>
  );
}

function ContactDrawer({ id, onClose, onChanged }: { id: number; onClose: () => void; onChanged: () => void }) {
  const { data, error, reload, setData } = useAdminApi<Detail>(`/admin/crm/contacts/${id}/`);
  const { me } = useAdmin();
  const [notes, setNotes] = useState<string | null>(null);
  const { busy, run } = useAction();
  const patch = (body: Record<string, unknown>, msg: string) => run(async () => {
    setData(await adminApi.patch<Detail>(`/crm/contacts/${id}/`, body)); onChanged();
  }, msg);
  const act = (entry: Entry, verb: 'invite' | 'remove') => run(async () => {
    await adminApi.post(`/crm/waitlist/${entry.id}/${verb}/`, {}); reload(); onChanged();
  }, verb === 'invite' ? 'Marcado como convidado' : 'Removido da lista de espera');
  return (
    <Drawer open wide title={data ? data.name || data.email : 'Contato'} onClose={onClose}>
      {error ? <ErrorBox error={error} retry={reload} /> : !data ? <Loading /> : (
        <div className="adm-stack">
          <dl className="adm-dl">
            <dt>E-mail</dt><dd>{data.email}</dd>
            <dt>WhatsApp</dt><dd>{data.phone || '—'}</dd>
            <dt>Interesses</dt><dd>{data.interests.map((i) => INTEREST[i] || i).join(', ') || '—'}</dd>
            <dt>Plano de interesse</dt><dd>{PLAN[data.preferred_plan] || '—'}</dd>
            <dt>Conheceu por</dt><dd>{data.heard_from_label || '—'}{data.heard_from_detail && ` · ${data.heard_from_detail}`}</dd>
            <dt>Origem</dt><dd>{data.first_source || '—'}{data.first_page && ` · ${data.first_page}`}{data.campaign && ` · ${data.campaign}`}
              {Object.keys(data.first_utm || {}).length > 0 && <div className="adm-cell-sub">{Object.entries(data.first_utm).map(([k, v]) => `${k}=${v}`).join(' · ')}</div>}</dd>
            <dt>Primeiro cadastro</dt><dd>{data.first_seen_at ? fmt.dateTime(data.first_seen_at) : 'Data original desconhecida'}</dd>
            <dt>Comunicação</dt><dd>
              E-mail: {data.email_opt_in ? `sim (desde ${fmt.date(data.email_opt_in_at)})` : 'não'} · WhatsApp: {data.whatsapp_opt_in ? `sim (desde ${fmt.date(data.whatsapp_opt_in_at)})` : 'não'}
              {data.unsubscribed_at && <> · <Badge>descadastrado em {fmt.date(data.unsubscribed_at)}</Badge></>}
            </dd>
            <dt>Aviso de privacidade</dt><dd>{data.privacy_accepted_at ? `versão ${data.privacy_version || '—'}, aceito em ${fmt.date(data.privacy_accepted_at)}` : '—'}</dd>
            <dt>Conta na loja</dt><dd>{data.customer ? data.customer.name : 'Sem conta ligada'}</dd>
          </dl>
          {(data.email_opt_in || data.whatsapp_opt_in) && (
            <div className="adm-row">
              <Btn size="sm" variant="ghost" busy={busy} onClick={() => patch({ opt_out: 'all', reason: 'pedido do contato' }, 'Comunicações desligadas')}>Descadastrar de comunicações</Btn>
              <span className="adm-muted">Não tira da lista de espera.</span>
            </div>
          )}
          {data.whatsapp_opt_in && data.phone && me.can.whatsapp_view && (
            <div className="adm-row">
              <Btn size="sm" busy={busy} onClick={() => run(() => adminApi.post(`/whatsapp/welcome/${id}/`), 'Boas-vindas enviadas')}>Mandar boas-vindas no WhatsApp</Btn>
              <span className="adm-muted">Uma vez por número. A conversa segue em Atendimento › WhatsApp.</span>
            </div>
          )}
          {data.subscriptions.length > 0 && (
            <Card title="Assinaturas" flush>
              <ul className="adm-list">{data.subscriptions.map((s) => <li key={s.number}>{s.number} · {s.plan || (s.kind === 'food' ? 'Ração' : '')} · {s.status_label}</li>)}</ul>
            </Card>
          )}
          <Card title="Lista de espera" flush>
            {data.waitlist.length === 0 ? <p className="adm-muted" style={{ padding: '0 1rem' }}>Nunca entrou na lista.</p> : (
              <ul className="adm-list">{data.waitlist.map((e) => (
                <li key={e.id}>
                  <Badge tone={e.status === 'waiting' ? 'warn' : e.status === 'converted' ? 'ok' : e.status === 'invited' ? 'info' : ''}>{e.status_label}</Badge>{' '}
                  entrou {fmt.dateTime(e.joined_at)}{e.preferred_plan && ` · ${PLAN[e.preferred_plan] || e.preferred_plan}`}
                  {e.subscription && ` · ${e.subscription}`}
                  {e.status === 'waiting' && <> <Btn size="sm" busy={busy} onClick={() => act(e, 'invite')}>Marcar convidado</Btn></>}
                  {(e.status === 'waiting' || e.status === 'invited') && <> <Btn size="sm" variant="ghost" busy={busy} onClick={() => act(e, 'remove')}>Tirar da lista</Btn></>}
                </li>))}</ul>
            )}
          </Card>
          <Field label="Observações">
            <textarea rows={3} value={notes ?? data.notes} onChange={(e) => setNotes(e.target.value)} />
          </Field>
          <div><Btn size="sm" busy={busy} disabled={notes === null || notes === data.notes} onClick={() => patch({ notes }, 'Observações salvas')}>Salvar observações</Btn></div>
          <Card title="Histórico" flush>
            <ul className="adm-list">{data.events.map((ev) => (
              <li key={ev.id}><strong>{ev.kind_label}</strong> · {fmt.dateTime(ev.created_at)}{ev.source && ` · ${ev.source}`}{ev.campaign && ` · ${ev.campaign}`}{ev.actor && ` · por ${ev.actor}`}
                {eventNote(ev.data) && <div className="adm-cell-sub">{eventNote(ev.data)}</div>}</li>))}</ul>
          </Card>
        </div>
      )}
    </Drawer>
  );
}

function eventNote(data: Record<string, unknown>): string {
  const parts: string[] = [];
  const dog = data.dog_profile as Record<string, unknown> | undefined;
  if (dog && Object.keys(dog).length) parts.push(`Cão na landing: ${Object.entries(dog).map(([k, v]) => `${k}: ${Array.isArray(v) ? v.join(', ') : String(v)}`).join(' · ')}`);
  if (data.crm_status) parts.push(`Situação no CRM antigo: ${String(data.crm_status)}`);
  if (data.crm_note) parts.push(`Nota antiga: ${String(data.crm_note)}`);
  if (data.original_date_known === false) parts.push('Data original desconhecida');
  if (data.heard_from) parts.push(`Conheceu por: ${HEARD_FROM_LABEL[String(data.heard_from)] || String(data.heard_from)}${data.heard_from_detail ? ` (${String(data.heard_from_detail)})` : ''}`);
  if (data.plan) parts.push(`Plano: ${PLAN[String(data.plan)] || String(data.plan)}`);
  if (data.subscription) parts.push(`Assinatura ${String(data.subscription)}`);
  if (data.reason) parts.push(`Motivo: ${String(data.reason)}`);
  if (data.note) parts.push(String(data.note));
  return parts.join(' · ');
}

/** Campanhas › Lista de espera: fila na ordem de entrada, com convite registrado e saída. Sem disparo automático. */
export function Waitlist() {
  const [status, setStatus] = useState('active');
  const list = useAdminApi<{ results: WaitRow[] }>(`/admin/crm/waitlist/?status=${status}`);
  const rows = list.data?.results || [];
  const sel = useSelection(rows.filter((r) => r.status === 'waiting' || r.status === 'invited').map((r) => r.id));
  const bulk = useBulk();
  const act = async (ids: number[], verb: 'invite' | 'remove', done: string) => {
    const valid = verb === 'invite' ? ids.filter((id) => rows.find((r) => r.id === id)?.status === 'waiting') : ids;
    await bulk.run(valid, (id) => adminApi.post(`/crm/waitlist/${id}/${verb}/`, {}), done);
    sel.clear(); list.reload();
  };
  return (
    <div>
      <PageHeader title="Lista de espera do Club"
        subtitle="Ordem de entrada. Marcar como convidado só registra o convite: o envio (e-mail ou WhatsApp) é feito por vocês, respeitando quem aceitou cada canal. Ninguém recebe mensagem automática daqui." />
      <div className="adm-row adm-section">
        <select value={status} onChange={(e) => setStatus(e.target.value)} aria-label="Situação">
          <option value="active">Ativos (inscritos e convidados)</option><option value="waiting">Inscritos</option><option value="invited">Convidados</option>
          <option value="converted">Viraram assinantes</option><option value="removed">Saíram</option>
        </select>
      </div>
      <Card className="adm-section" flush>
        <BulkBar sel={sel}>
          <Btn size="sm" busy={bulk.busy} onClick={() => act(sel.selected, 'invite', 'Marcados como convidados')}>Marcar convidados</Btn>
          <Btn size="sm" variant="ghost" busy={bulk.busy} onClick={() => act(sel.selected, 'remove', 'Removidos da lista')}>Tirar da lista</Btn>
        </BulkBar>
        {list.error ? <ErrorBox error={list.error} retry={list.reload} /> : !list.data ? <Loading /> : rows.length === 0 ? <EmptyState title="Ninguém aqui" /> : (
          <div className="adm-table-wrap"><table className="adm-table">
            <thead><tr><th style={{ width: '2rem' }}><SelectAllBox sel={sel} /></th><th>#</th><th>Contato</th><th>Plano</th><th>Entrou</th><th>Situação</th><th>Pode receber</th></tr></thead>
            <tbody>{rows.map((r) => (
              <tr key={r.id}>
                <td>{(r.status === 'waiting' || r.status === 'invited') && <SelectBox sel={sel} id={r.id} label={r.contact.name} />}</td>
                <td>{r.position}</td>
                <td className="adm-cell-title">{r.contact.name}<div className="adm-cell-sub">{r.contact.email}{r.contact.phone && ` · ${r.contact.phone}`}</div></td>
                <td>{PLAN[r.preferred_plan] || '—'}</td>
                <td>{fmt.dateTime(r.joined_at)}</td>
                <td><Badge tone={r.status === 'waiting' ? 'warn' : r.status === 'invited' ? 'info' : r.status === 'converted' ? 'ok' : ''}>{r.status_label}</Badge>
                  {r.invited_at && <div className="adm-cell-sub">convidado {fmt.dateTime(r.invited_at)}</div>}</td>
                <td>{r.contact.unsubscribed ? <Badge>descadastrado</Badge> : <>{r.contact.email_opt_in && <Badge tone="ok">e-mail</Badge>} {r.contact.whatsapp_opt_in && <Badge tone="ok">WhatsApp</Badge>}
                  {!r.contact.email_opt_in && !r.contact.whatsapp_opt_in && <span className="adm-muted">só aviso de vaga</span>}</>}</td>
              </tr>))}</tbody>
          </table></div>
        )}
      </Card>
    </div>
  );
}
