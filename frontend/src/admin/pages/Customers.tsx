import { useState } from 'react';
import { dateTime } from '../../lib/format';
import { adminApi, useAdminApi } from '../api';
import type { PaymentRow } from '../api';
import { Badge, Btn, Card, Drawer, EmptyState, ErrorBox, Field, fmt, Kpi, Loading, MoneyInput, PageHeader, statusTone, Tabs, useAction, useAdmin } from '../ui';
import PaymentDrawer, { paymentTone } from './PaymentDrawer';
import SubscriptionDrawer from './SubscriptionDrawer';
import { TicketDrawer } from './Support';

interface CustomerRow {
  id: number; name: string; email: string; phone: string; date_joined: string; is_active: boolean;
  active_subscriptions: number; orders: number; dogs: number; open_tickets: number; credit_cents: number; marketing_opt_in: boolean;
}
interface Dog {
  id: number; name: string; breed: string; size: string; birth_date: string | null; estimated_age_years: number | null;
  weight_kg: string | null; temperament: string; bite_intensity: string; preferences: string[]; restrictions: string[];
  health_conditions: string[]; notes: string; is_active: boolean; missing: string[]; profile_version: number;
}
interface CustomerDetail {
  id: number; name: string; email: string; phone: string; cpf: string; is_active: boolean; date_joined: string;
  last_login: string | null; marketing_opt_in: boolean; terms_version: string; terms_accepted_at: string | null;
  asaas_customer_id: string;
  addresses: { id: number; label: string; recipient: string; cep: string; street: string; number: string; complement: string;
    district: string; city: string; state: string; is_default: boolean }[];
  dogs: Dog[];
  subscriptions: { id: number; number: string; status: string; status_label: string; dog: string | null; plan: string;
    price_cents: number; next_billing_date: string | null }[];
  orders: { id: number; number: string; status: string; status_label: string; total_cents: number; created_at: string }[];
  payments: PaymentRow[] | null;
  credit_cents: number;
  credit_entries: { id: number; kind_label: string; amount_cents: number; note: string; order: string | null; created_by: string; created_at: string }[];
  tickets: { id: number; protocol: string; subject: string; status: string; status_label: string; created_at: string }[];
  reviews: { id: number; product: string; rating: number; comment: string; is_published: boolean }[];
  can: { edit: boolean; credit: boolean; delete?: boolean };
}
interface DeletePreview {
  customer: { id: number; name: string; email: string };
  groups: { key: string; label: string; count: number; examples: string[] }[];
  blockers: string[]; notes: string[]; confirm_word: string; asaas_env: string;
  can_delete: boolean; can_anonymize: boolean; anonymize_blockers: string[]; suggest_anonymize: boolean;
}

function DeleteCustomerDrawer({ id, onClose, onDone }: { id: number; onClose: () => void; onDone: (deleted: boolean) => void }) {
  const { toast } = useAdmin();
  const { data, error, reload } = useAdminApi<DeletePreview>(`/admin/customers/${id}/delete-preview/`);
  const { busy, run } = useAction();
  const [word, setWord] = useState('');
  const typed = !!data && word.trim().toUpperCase() === data.confirm_word;
  const remove = () => run(async () => {
    const r = await adminApi.post<{ message: string }>(`/customers/${id}/delete/`, { confirm: word });
    toast(r.message); onDone(true);
  });
  const anonymize = () => run(async () => {
    const r = await adminApi.post<{ message: string }>(`/customers/${id}/anonymize/`, { confirm: word });
    toast(r.message); onDone(false);
  });
  return (
    <Drawer open wide title="Excluir cadastro do cliente" onClose={onClose}
      footer={<>
        <span className="adm-spacer" />
        <Btn onClick={onClose}>Cancelar</Btn>
        {data && data.can_anonymize && data.suggest_anonymize && <Btn variant="danger" busy={busy} disabled={!typed} onClick={anonymize}>Anonimizar cadastro</Btn>}
        {data && data.can_delete && <Btn variant="danger" busy={busy} disabled={!typed} onClick={remove}>Excluir de vez</Btn>}
      </>}>
      {error ? <ErrorBox error={error} retry={reload} /> : !data ? <Loading /> : <>
        <div className="adm-callout adm-callout--warn">
          Apaga o cadastro de <strong>{data.customer.name}</strong> ({data.customer.email}) e tudo o que só existe por causa
          dele: endereços, cães, assinaturas, pedidos, cobranças, créditos, envios, atendimentos e e-mails. Assinaturas e
          cobranças em aberto são canceladas no Asaas antes. Produtos, boxes do Club, cupons e estoque ficam. Uma cópia do
          que foi apagado fica guardada e a ação vai para a auditoria. Não dá para desfazer pelo painel.
        </div>
        {data.blockers.map((b) => <div key={b} className="adm-callout adm-callout--danger adm-section">{b}</div>)}
        {data.notes.map((n) => <p key={n} className="adm-muted">{n}</p>)}
        <div className="adm-section">
          <h3 style={{ margin: '0 0 0.5rem' }}>O que vai ser apagado</h3>
          <table className="adm-table"><tbody>
            {data.groups.map((g) => (
              <tr key={g.key}>
                <td>{g.label}{g.examples.length > 0 && <div className="adm-cell-sub">{g.examples.join(' · ')}{g.count > g.examples.length ? ' …' : ''}</div>}</td>
                <td className="r"><strong>{g.count}</strong></td>
              </tr>
            ))}
          </tbody></table>
        </div>
        {data.suggest_anonymize && (
          <div className="adm-callout adm-section">
            <strong>Anonimizar</strong> apaga nome, e-mail, celular, CPF, endereços, nome dos cães e e-mails enviados, e bloqueia
            o login. Pedidos e cobranças continuam no histórico de vendas, sem identificar a pessoa.
            {data.anonymize_blockers.map((b) => <div key={b}><strong>{b}</strong></div>)}
          </div>
        )}
        {(data.can_delete || (data.can_anonymize && data.suggest_anonymize)) && (
          <div className="adm-section">
            <Field label={`Para confirmar, digite ${data.confirm_word}`} wide>
              <input value={word} onChange={(e) => setWord(e.target.value)} placeholder={data.confirm_word} autoComplete="off" />
            </Field>
          </div>
        )}
      </>}
    </Drawer>
  );
}

type Tab = 'resumo' | 'caes' | 'compras' | 'creditos' | 'atendimento';

function CustomerDrawer({ id, onClose, onChange }: { id: number; onClose: () => void; onChange: () => void }) {
  const [deleting, setDeleting] = useState(false);
  const { data, error, loading, reload } = useAdminApi<CustomerDetail>(`/admin/customers/${id}/`);
  const { busy, run } = useAction();
  const [tab, setTab] = useState<Tab>('resumo');
  const [edit, setEdit] = useState<{ full_name: string; phone: string; cpf: string } | null>(null);
  const [credit, setCredit] = useState<number | null>(null);
  const [creditSign, setCreditSign] = useState<1 | -1>(1);
  const [creditNote, setCreditNote] = useState('');
  const [sub, setSub] = useState<number | null>(null);
  const [payment, setPayment] = useState<number | null>(null);
  const [ticket, setTicket] = useState<number | null>(null);

  const refresh = async () => { await reload(); onChange(); };
  const save = () => edit && run(async () => { await adminApi.patch(`/customers/${id}/`, edit); setEdit(null); await refresh(); }, 'Cadastro atualizado');
  const giveCredit = () => credit && run(async () => {
    await adminApi.post(`/customers/${id}/credit/`, { amount_cents: credit * creditSign, note: creditNote });
    setCredit(null); setCreditNote(''); await refresh();
  }, 'Créditos ajustados');

  return (
    <Drawer open wide title={data ? data.name || data.email : 'Cliente'} onClose={onClose} footer={<Btn onClick={refresh} busy={loading}>Atualizar</Btn>}>
      {error ? <ErrorBox error={error} retry={reload} /> : !data ? <Loading /> : (
        <div className="adm-grid">
          <Tabs value={tab} onChange={setTab} items={[
            { value: 'resumo', label: 'Cadastro' }, { value: 'caes', label: `Cães (${data.dogs.length})` },
            { value: 'compras', label: 'Assinaturas e pedidos' }, { value: 'creditos', label: `Créditos ${fmt.money(data.credit_cents)}` },
            { value: 'atendimento', label: `Atendimento (${data.tickets.length})` },
          ]} />

          {tab === 'resumo' && <>
            {!edit ? (
              <section className="adm-grid adm-grid--2">
                <div>
                  <h3>{data.name}</h3><p>{data.email}</p><p>{data.phone || 'sem celular'}</p><p>CPF {data.cpf || '—'}</p>
                  <div className="adm-row">
                    {data.can.edit && <Btn size="sm" onClick={() => setEdit({ full_name: data.name, phone: data.phone, cpf: data.cpf })}>Editar dados</Btn>}
                    {data.can.delete && <Btn size="sm" variant="danger" onClick={() => setDeleting(true)}>Excluir cadastro…</Btn>}
                  </div>
                </div>
                <div className="adm-muted">
                  <p>Cliente desde {fmt.date(data.date_joined)} · último acesso {data.last_login ? dateTime(data.last_login) : '—'}</p>
                  <p>Marketing: {data.marketing_opt_in ? 'aceita' : 'não aceita'} · Termos {data.terms_version || '—'} {data.terms_accepted_at && `em ${fmt.date(data.terms_accepted_at)}`}</p>
                  {data.asaas_customer_id && <p>Cliente no Asaas: {data.asaas_customer_id}</p>}
                  {!data.is_active && <Badge tone="danger">Conta desativada</Badge>}
                </div>
              </section>
            ) : (
              <section className="adm-grid">
                <div className="adm-form">
                  <Field label="Nome completo" wide><input value={edit.full_name} onChange={(e) => setEdit({ ...edit, full_name: e.target.value })} /></Field>
                  <Field label="Celular"><input value={edit.phone} onChange={(e) => setEdit({ ...edit, phone: e.target.value })} /></Field>
                  <Field label="CPF"><input value={edit.cpf} onChange={(e) => setEdit({ ...edit, cpf: e.target.value })} /></Field>
                </div>
                <div className="adm-row"><Btn variant="primary" busy={busy} onClick={save}>Salvar</Btn><Btn variant="ghost" onClick={() => setEdit(null)}>Cancelar</Btn></div>
                <p className="adm-muted">O e-mail é o login do cliente e só ele altera, na Minha Vila.</p>
              </section>
            )}
            <section>
              <h3>Endereços</h3>
              {data.addresses.length === 0 ? <p className="adm-muted">Nenhum endereço.</p> : <ul>{data.addresses.map((a) => (
                <li key={a.id}><strong>{a.label}</strong>{a.is_default && ' (principal)'} · {a.recipient} · {a.street}, {a.number}{a.complement && ` ${a.complement}`} · {a.district} · {a.city}/{a.state} · CEP {a.cep}</li>
              ))}</ul>}
            </section>
            {data.reviews.length > 0 && <section><h3>Avaliações</h3><ul>{data.reviews.map((r) => (
              <li key={r.id}>{'★'.repeat(r.rating)} {r.product}{r.comment && ` · “${r.comment}”`}{r.is_published && ' · publicada'}</li>))}</ul></section>}
          </>}

          {tab === 'caes' && (data.dogs.length === 0 ? <p className="adm-muted">Nenhum cão cadastrado.</p> : data.dogs.map((d) => (
            <Card key={d.id} title={<>{d.name} {!d.is_active && <Badge>inativo</Badge>}</>} subtitle={[d.breed, d.size, d.weight_kg && `${d.weight_kg} kg`].filter(Boolean).join(' · ')}>
              <p>{d.birth_date ? `Nasceu em ${fmt.date(d.birth_date)}` : d.estimated_age_years ? `Cerca de ${d.estimated_age_years} anos` : 'Idade não informada'}
                {d.temperament && ` · ${d.temperament}`}{d.bite_intensity && ` · mordida ${d.bite_intensity.toLowerCase()}`}</p>
              {d.preferences.length > 0 && <p>Gosta de: {d.preferences.join(', ')}</p>}
              {d.restrictions.length > 0 && <p><strong>Restrições:</strong> {d.restrictions.join(', ')}</p>}
              {d.health_conditions.length > 0 && <p><strong>Saúde:</strong> {d.health_conditions.join(', ')} (kit sempre passa por revisão)</p>}
              {d.notes && <p className="adm-muted">“{d.notes}”</p>}
              {d.missing.length > 0 && <div className="adm-callout adm-callout--warn">Perfil incompleto: {d.missing.join(', ')}</div>}
              <p className="adm-muted">Versão {d.profile_version} do perfil. Só o tutor altera o perfil, na Minha Vila.</p>
            </Card>
          )))}

          {tab === 'compras' && <>
            <section><h3>Assinaturas</h3>
              {data.subscriptions.length === 0 ? <p className="adm-muted">Nenhuma assinatura.</p> : (
                <div className="adm-table-wrap"><table className="adm-table"><thead><tr><th>Assinatura</th><th>Box</th><th className="r">Valor</th><th>Próxima</th><th>Situação</th></tr></thead>
                  <tbody>{data.subscriptions.map((s) => (
                    <tr key={s.id} className="is-click" onClick={() => setSub(s.id)}><td className="adm-cell-title">{s.number}</td><td>{s.plan}{s.dog && ` · ${s.dog}`}</td>
                      <td className="r">{fmt.money(s.price_cents)}</td><td>{fmt.date(s.next_billing_date)}</td><td><Badge tone={statusTone(s.status)}>{s.status_label}</Badge></td></tr>
                  ))}</tbody></table></div>)}
            </section>
            <section><h3>Pedidos da loja</h3>
              {data.orders.length === 0 ? <p className="adm-muted">Nenhum pedido.</p> : (
                <div className="adm-table-wrap"><table className="adm-table"><thead><tr><th>Pedido</th><th>Data</th><th className="r">Total</th><th>Situação</th></tr></thead>
                  <tbody>{data.orders.map((o) => (
                    <tr key={o.id}><td className="adm-cell-title">{o.number}</td><td>{fmt.date(o.created_at)}</td><td className="r">{fmt.money(o.total_cents)}</td>
                      <td><Badge tone={statusTone(o.status)}>{o.status_label}</Badge></td></tr>
                  ))}</tbody></table></div>)}
            </section>
            {data.payments && <section><h3>Cobranças</h3>
              {data.payments.length === 0 ? <p className="adm-muted">Nenhuma cobrança.</p> : (
                <div className="adm-table-wrap"><table className="adm-table"><thead><tr><th>Criada</th><th>Referência</th><th className="r">Valor</th><th>Situação</th></tr></thead>
                  <tbody>{data.payments.map((p) => (
                    <tr key={p.id} className="is-click" onClick={() => setPayment(p.id)}><td>{fmt.date(p.created_at)}</td><td>{p.reference}</td>
                      <td className="r">{fmt.money(p.value_cents)}</td><td><Badge tone={paymentTone(p)}>{p.status_label}</Badge></td></tr>
                  ))}</tbody></table></div>)}
            </section>}
          </>}

          {tab === 'creditos' && <>
            <Kpi label="Saldo de créditos PetVila" value={fmt.money(data.credit_cents)} hint="usado automaticamente nos pedidos da loja" />
            {data.can.credit && (
              <section className="adm-grid">
                <h3>Ajuste manual</h3>
                <div className="adm-form">
                  <Field label="Tipo"><select value={creditSign} onChange={(e) => setCreditSign(Number(e.target.value) as 1 | -1)}>
                    <option value={1}>Conceder crédito</option><option value={-1}>Retirar crédito</option></select></Field>
                  <Field label="Valor"><MoneyInput value={credit} onChange={setCredit} /></Field>
                  <Field label="Motivo (fica no extrato)" wide><input value={creditNote} maxLength={255} onChange={(e) => setCreditNote(e.target.value)} placeholder="Ex.: cortesia pelo atraso na entrega" /></Field>
                </div>
                <div><Btn variant="primary" busy={busy} disabled={!credit || credit <= 0 || creditNote.trim().length < 3} onClick={giveCredit}>
                  {creditSign > 0 ? 'Conceder' : 'Retirar'} {credit ? fmt.money(credit) : ''}</Btn></div>
              </section>
            )}
            <section><h3>Extrato</h3>
              {data.credit_entries.length === 0 ? <p className="adm-muted">Sem lançamentos.</p> : (
                <div className="adm-table-wrap"><table className="adm-table"><thead><tr><th>Quando</th><th>Tipo</th><th className="r">Valor</th><th>Observação</th><th>Por</th></tr></thead>
                  <tbody>{data.credit_entries.map((e) => (
                    <tr key={e.id}><td>{dateTime(e.created_at)}</td><td>{e.kind_label}{e.order && ` · ${e.order}`}</td>
                      <td className="r">{e.amount_cents > 0 ? '+' : ''}{fmt.money(e.amount_cents)}</td><td>{e.note}</td><td>{e.created_by}</td></tr>
                  ))}</tbody></table></div>)}
            </section>
          </>}

          {tab === 'atendimento' && (data.tickets.length === 0 ? <p className="adm-muted">Nenhuma solicitação.</p> : (
            <div className="adm-table-wrap"><table className="adm-table"><thead><tr><th>Protocolo</th><th>Assunto</th><th>Aberta</th><th>Situação</th></tr></thead>
              <tbody>{data.tickets.map((t) => (
                <tr key={t.id} className="is-click" onClick={() => setTicket(t.id)}><td className="adm-cell-title">{t.protocol}</td><td>{t.subject}</td>
                  <td>{fmt.date(t.created_at)}</td><td><Badge tone={t.status === 'resolved' || t.status === 'closed' ? 'ok' : 'warn'}>{t.status_label}</Badge></td></tr>
              ))}</tbody></table></div>
          ))}
        </div>
      )}
      {sub !== null && <SubscriptionDrawer id={sub} onClose={() => setSub(null)} onChange={refresh} />}
      {payment !== null && <PaymentDrawer id={payment} onClose={() => setPayment(null)} onChange={refresh} />}
      {ticket !== null && <TicketDrawer id={ticket} onClose={() => setTicket(null)} onChange={refresh} />}
      {deleting && <DeleteCustomerDrawer id={id} onClose={() => setDeleting(false)}
        onDone={(deleted) => { setDeleting(false); onChange(); if (deleted) onClose(); else reload(); }} />}
    </Drawer>
  );
}

export default function Customers() {
  const [q, setQ] = useState('');
  const [filter, setFilter] = useState('');
  const [open, setOpen] = useState<number | null>(null);
  const params = new URLSearchParams();
  if (q.trim()) params.set('q', q.trim());
  if (filter) params.set('filter', filter);
  const { data, error, loading, reload } = useAdminApi<CustomerRow[]>(`/admin/customers/?${params}`);
  const rows = data || [];
  return (
    <div>
      <PageHeader title="Clientes" subtitle="Ficha de cada tutor: cadastro, endereços, cães, assinaturas, pedidos, cobranças, créditos e atendimento." />
      <div className="adm-grid adm-grid--kpi">
        <Kpi label="Clientes na lista" value={fmt.num(rows.length)} />
        <Kpi label="Com assinatura ativa" value={fmt.num(rows.filter((r) => r.active_subscriptions > 0).length)} />
        <Kpi label="Créditos em aberto" value={fmt.money(rows.reduce((a, r) => a + r.credit_cents, 0))} />
      </div>
      <div className="adm-row adm-section">
        <input className="adm-search" type="search" placeholder="Nome, e-mail, celular, CPF ou nome do cão" value={q} onChange={(e) => setQ(e.target.value)} />
        <select value={filter} onChange={(e) => setFilter(e.target.value)} aria-label="Filtro">
          <option value="">Todos</option><option value="subscribers">Assinantes</option><option value="tickets">Com atendimento aberto</option>
        </select>
      </div>
      <Card className="adm-section" flush>
        {error ? <ErrorBox error={error} retry={reload} /> : !data ? <Loading /> : rows.length === 0 ? <EmptyState title="Nenhum cliente encontrado" /> : (
          <div className="adm-table-wrap" style={{ opacity: loading ? 0.6 : 1 }}>
            <table className="adm-table">
              <thead><tr><th>Cliente</th><th>Celular</th><th>Desde</th><th className="r">Cães</th><th className="r">Assinaturas</th><th className="r">Pedidos</th><th className="r">Créditos</th><th>Atendimento</th></tr></thead>
              <tbody>{rows.map((c) => (
                <tr key={c.id} className="is-click" onClick={() => setOpen(c.id)}>
                  <td className="adm-cell-title">{c.name}<div className="adm-cell-sub">{c.email}</div></td>
                  <td>{c.phone || '—'}</td><td>{fmt.date(c.date_joined)}</td><td className="r">{c.dogs}</td>
                  <td className="r">{c.active_subscriptions || '—'}</td><td className="r">{c.orders || '—'}</td>
                  <td className="r">{c.credit_cents ? fmt.money(c.credit_cents) : '—'}</td>
                  <td>{c.open_tickets > 0 ? <Badge tone="warn">{c.open_tickets} aberto(s)</Badge> : '—'}</td>
                </tr>
              ))}</tbody>
            </table>
          </div>
        )}
      </Card>
      {open !== null && <CustomerDrawer id={open} onClose={() => setOpen(null)} onChange={reload} />}
    </div>
  );
}
