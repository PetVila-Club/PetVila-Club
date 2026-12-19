import { useState } from 'react';
import { adminApi, useAdminApi } from '../api';
import {
  Badge, BulkBar, Btn, Card, Drawer, EmptyState, ErrorBox, Field, fmt, Kpi, Loading, PageHeader, SelectAllBox, SelectBox,
  Tabs, useAction, useAdmin, useBulk, useSelection,
} from '../ui';

interface Counts { limit: number; confirmed: number; reserved: number; expired_waiting: number; available: number; exceptions: number }
type State = 'pre_launch' | 'open' | 'waitlist';
interface PlanRow {
  id: number; code: string; name: string; limit: number; sold_out_at: string | null; state: State; accepting: boolean;
  block_reason: string; block_reason_label: string; counts: Counts;
}
interface Config {
  mode: string; mode_label: string; modes: { value: string; label: string }[]; include_preexisting: boolean;
  card_reservation_minutes: number; pix_reservation_hours: number; reason: string;
  updated_at: string; updated_by: string; state: State; accepting: boolean;
  block_reason: string; block_reason_label: string; counts: Counts; plans: PlanRow[];
}
interface Slot {
  id: number; status: string; status_label: string; created_at: string; expires_at: string | null; confirmed_at: string | null;
  released_at: string | null; release_reason: string; preexisting: boolean; extra: boolean;
  subscription: { id: number; number: string; status: string; status_label: string; billing_type: string; plan: string; dog: string };
  customer: { id: number; name: string; email: string };
}
interface HistoryRow { id: number; action_label: string; actor: string; reason: string; changes: Record<string, [unknown, unknown]>; created_at: string }

const STATE_LABEL = { pre_launch: 'Pré-lançamento', open: 'Aberto', waitlist: 'Lista de espera' };
const STATE_TONE = { pre_launch: 'info', open: 'ok', waitlist: 'warn' } as const;
const FIELD_LABEL: Record<string, string> = {
  mode: 'Modo', include_preexisting: 'Contar boxes anteriores', card_reservation_minutes: 'Reserva no cartão (min)',
  pix_reservation_hours: 'Reserva no Pix (h)', plan: 'Box', limit: 'Limite',
};
const SLOT_TABS = [
  { value: 'reserved', label: 'Reservas em pagamento' }, { value: 'exception', label: 'Pagos sem vaga' },
  { value: 'confirmed', label: 'Confirmadas' }, { value: 'released', label: 'Liberadas' },
] as const;

/** Boxes e preços › Vagas do Club: abrir/pausar novas assinaturas, limite de cada box, reservas, exceções e histórico. */
export default function ClubAdmission() {
  const { me } = useAdmin();
  const canEdit = me.can.plans_edit;
  const cfg = useAdminApi<Config>('/admin/club-admission/');
  const [tab, setTab] = useState<(typeof SLOT_TABS)[number]['value']>('reserved');
  const slots = useAdminApi<{ results: Slot[] }>(`/admin/club-admission/slots/?status=${tab}`);
  const history = useAdminApi<{ results: HistoryRow[] }>('/admin/club-admission/history/');
  const [editing, setEditing] = useState(false);

  if (cfg.error) return <ErrorBox error={cfg.error} retry={cfg.reload} />;
  if (!cfg.data) return <Loading />;
  const c = cfg.data;
  const reloadAll = () => { cfg.reload(); slots.reload(); history.reload(); };

  return (
    <div>
      <PageHeader title="Vagas do Club"
        subtitle="Controla as NOVAS assinaturas de box. Cada box tem o seu limite e cada cão assinado ocupa uma vaga do box dele. Quando um box lota, só ele vai para a lista de espera. Renovação, troca de box, ração e compras da loja não passam por aqui."
        actions={canEdit && <Btn variant="primary" onClick={() => setEditing(true)}>Mudar modo ou limites</Btn>} />

      <div className="adm-callout adm-section">
        Na loja agora: <Badge tone={STATE_TONE[c.state]}>{STATE_LABEL[c.state]}</Badge>{' '}
        {c.block_reason_label && <>· {c.block_reason_label}</>}
        {' '}· Modo: <strong>{c.mode_label}</strong>
        <div className="adm-muted" style={{ marginTop: '.35rem' }}>A loja não mostra números de vagas, só o botão certo (assinar, lista de espera ou cadastro).</div>
      </div>

      <Card title="Vagas por box" subtitle="O limite de cada box é a capacidade de montar aquele box. Para abrir mais vagas num box esgotado, aumente o limite dele." className="adm-section" flush
        actions={canEdit && <Btn size="sm" onClick={() => setEditing(true)}>Editar limites</Btn>}>
        <div className="adm-table-wrap"><table className="adm-table">
          <thead><tr><th>Box</th><th className="r">Limite</th><th className="r">Confirmadas</th><th className="r">Em pagamento</th><th className="r">Disponíveis</th><th>Na loja</th></tr></thead>
          <tbody>{c.plans.map((p) => (
            <tr key={p.id}>
              <td className="adm-cell-title">{p.name}</td>
              <td className="r">{p.limit}</td>
              <td className="r">{p.counts.confirmed}</td>
              <td className="r">{p.counts.reserved}{p.counts.expired_waiting ? <div className="adm-cell-sub">{p.counts.expired_waiting} vencidas</div> : null}</td>
              <td className="r">{p.counts.available}</td>
              <td><Badge tone={STATE_TONE[p.state]}>{p.state === 'waitlist' && p.block_reason === 'sold_out' ? 'Esgotado: lista de espera' : STATE_LABEL[p.state]}</Badge>
                {p.block_reason_label && p.block_reason !== 'sold_out' && <div className="adm-cell-sub">{p.block_reason_label}</div>}
                {p.sold_out_at && p.block_reason === 'sold_out' && <div className="adm-cell-sub">esgotou em {fmt.dateTime(p.sold_out_at)}</div>}</td>
            </tr>))}</tbody>
        </table></div>
      </Card>

      <div className="adm-grid adm-grid--kpi adm-section">
        <Kpi label="Limite somado" value={String(c.counts.limit)} hint="soma dos boxes" />
        <Kpi label="Confirmadas" value={String(c.counts.confirmed)} hint={c.include_preexisting ? 'inclui boxes anteriores ao controle' : 'só depois do controle'} />
        <Kpi label="Em pagamento" value={String(c.counts.reserved)} hint={c.counts.expired_waiting ? `${c.counts.expired_waiting} vencidas aguardando conferência` : 'reservas válidas'} />
        <Kpi label="Disponíveis" value={String(c.counts.available)} tone={c.counts.available ? undefined : 'warn'} />
        <Kpi label="Pagos sem vaga" value={String(c.counts.exceptions)} tone={c.counts.exceptions ? 'danger' : undefined} hint="decidir abaixo" />
      </div>

      <Card title="Vagas" className="adm-section" flush
        actions={<Tabs value={tab} onChange={setTab} items={SLOT_TABS.map((t) => ({ value: t.value, label: t.label }))} />}>
        {slots.error ? <ErrorBox error={slots.error} retry={slots.reload} />
          : !slots.data ? <Loading />
            : <SlotTable rows={slots.data.results} tab={tab} canEdit={canEdit} onChanged={reloadAll} />}
      </Card>

      <Card title="Histórico" subtitle="Quem mudou, quando, por quê e o que mudou." className="adm-section" flush>
        {!history.data ? <Loading /> : history.data.results.length === 0 ? <EmptyState title="Nenhuma mudança ainda" /> : (
          <div className="adm-table-wrap"><table className="adm-table">
            <thead><tr><th>Quando</th><th>O quê</th><th>Quem</th><th>Motivo</th><th>Mudanças</th></tr></thead>
            <tbody>{history.data.results.map((h) => (
              <tr key={h.id}>
                <td>{fmt.dateTime(h.created_at)}</td><td>{h.action_label}</td><td>{h.actor}</td><td>{h.reason}</td>
                <td className="adm-cell-sub">{Object.entries(h.changes || {}).filter(([, v]) => Array.isArray(v))
                  .map(([k, v]) => `${FIELD_LABEL[k] || k}: ${String(v[0] ?? '—')} → ${String(v[1] ?? '—')}`).join(' · ')}</td>
              </tr>))}</tbody>
          </table></div>
        )}
      </Card>

      {editing && <ConfigDrawer cfg={c} onClose={() => setEditing(false)} onSaved={() => { setEditing(false); reloadAll(); }} />}
    </div>
  );
}

function SlotTable({ rows, tab, canEdit, onChanged }: { rows: Slot[]; tab: string; canEdit: boolean; onChanged: () => void }) {
  const actionable = canEdit && (tab === 'reserved' || tab === 'exception');
  const sel = useSelection(actionable ? rows.map((r) => r.id) : []);
  const bulk = useBulk();
  const [acting, setActing] = useState<{ ids: number[]; verb: 'grant' | 'release' } | null>(null);
  if (!rows.length) return <EmptyState title="Nada por aqui" />;
  return (
    <>
      {actionable && (
        <BulkBar sel={sel}>
          {tab === 'exception'
            ? <Btn size="sm" onClick={() => setActing({ ids: sel.selected, verb: 'grant' })}>Liberar vaga extra</Btn>
            : <Btn size="sm" onClick={() => setActing({ ids: sel.selected, verb: 'release' })}>Liberar reserva</Btn>}
        </BulkBar>
      )}
      <div className="adm-table-wrap"><table className="adm-table">
        <thead><tr>
          {actionable && <th style={{ width: '2rem' }}><SelectAllBox sel={sel} /></th>}
          <th>Assinatura</th><th>Cliente</th><th>Box · cão</th><th>Pagamento</th><th>Situação</th><th>Datas</th>{actionable && <th />}
        </tr></thead>
        <tbody>{rows.map((r) => (
          <tr key={r.id}>
            {actionable && <td><SelectBox sel={sel} id={r.id} label={r.subscription.number} /></td>}
            <td className="adm-cell-title">{r.subscription.number}<div className="adm-cell-sub">{r.subscription.status_label}</div></td>
            <td>{r.customer.name}<div className="adm-cell-sub">{r.customer.email}</div></td>
            <td>{r.subscription.plan}{r.subscription.dog && ` · ${r.subscription.dog}`}</td>
            <td>{r.subscription.billing_type === 'CREDIT_CARD' ? 'Cartão' : r.subscription.billing_type === 'PIX' ? 'Pix' : r.subscription.billing_type}</td>
            <td><Badge tone={r.status === 'confirmed' ? 'ok' : r.status === 'exception' ? 'danger' : r.status === 'reserved' ? 'info' : ''}>{r.status_label}</Badge>
              {r.preexisting && <> <Badge>anterior ao controle</Badge></>}{r.extra && <> <Badge tone="warn">vaga extra</Badge></>}</td>
            <td className="adm-cell-sub">
              Criada {fmt.dateTime(r.created_at)}
              {r.expires_at && r.status === 'reserved' && <><br />Vale até {fmt.dateTime(r.expires_at)}</>}
              {r.confirmed_at && <><br />Confirmada {fmt.dateTime(r.confirmed_at)}</>}
              {r.released_at && <><br />Liberada {fmt.dateTime(r.released_at)}{r.release_reason && `: ${r.release_reason}`}</>}
            </td>
            {actionable && <td className="r">{tab === 'exception'
              ? <Btn size="sm" onClick={() => setActing({ ids: [r.id], verb: 'grant' })}>Liberar vaga extra</Btn>
              : <Btn size="sm" variant="ghost" onClick={() => setActing({ ids: [r.id], verb: 'release' })}>Liberar reserva</Btn>}</td>}
          </tr>))}</tbody>
      </table></div>
      {acting && (
        <ReasonDrawer
          title={acting.verb === 'grant' ? 'Liberar vaga extra' : 'Liberar reserva'}
          help={acting.verb === 'grant'
            ? 'O pagamento já entrou. A vaga extra fica acima do limite e o box é ativado e vai para a curadoria. Se a decisão for estornar, faça pela tela Vendas e cobranças e não libere a vaga.'
            : 'A reserva volta a ficar livre para outro cliente. Se o cliente pagar depois, o pagamento só ativa o box se houver vaga; senão aparece em "Pagos sem vaga".'}
          busy={bulk.busy}
          onClose={() => setActing(null)}
          onConfirm={async (reason) => {
            await bulk.run(acting.ids, (id) => adminApi.post(`/club-admission/slots/${id}/${acting.verb}/`, { reason }),
              acting.verb === 'grant' ? 'Vagas extras liberadas' : 'Reservas liberadas');
            setActing(null); sel.clear(); onChanged();
          }} />
      )}
    </>
  );
}

function ReasonDrawer({ title, help, busy, onClose, onConfirm }: {
  title: string; help: string; busy: boolean; onClose: () => void; onConfirm: (reason: string) => void;
}) {
  const [reason, setReason] = useState('');
  return (
    <Drawer open title={title} onClose={onClose}
      footer={<><Btn variant="ghost" onClick={onClose}>Cancelar</Btn><Btn variant="primary" busy={busy} disabled={!reason.trim()} onClick={() => onConfirm(reason)}>Confirmar</Btn></>}>
      <p>{help}</p>
      <Field label="Motivo (fica no histórico)"><textarea rows={3} value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
    </Drawer>
  );
}

function ConfigDrawer({ cfg, onClose, onSaved }: { cfg: Config; onClose: () => void; onSaved: () => void }) {
  const [limits, setLimits] = useState<Record<string, string>>(Object.fromEntries(cfg.plans.map((p) => [p.code, String(p.limit)])));
  const [form, setForm] = useState({
    mode: cfg.mode, include_preexisting: cfg.include_preexisting,
    card_reservation_minutes: String(cfg.card_reservation_minutes), pix_reservation_hours: String(cfg.pix_reservation_hours), reason: '',
  });
  const { busy, run } = useAction();
  const set = (k: keyof typeof form, v: string | boolean) => setForm((f) => ({ ...f, [k]: v }));
  const below = cfg.plans.filter((p) => Number(limits[p.code]) < p.counts.confirmed);
  const save = () => run(async () => {
    await adminApi.patch('/club-admission/', {
      ...form, limits: Object.fromEntries(Object.entries(limits).map(([k, v]) => [k, Number(v)])), card_reservation_minutes: Number(form.card_reservation_minutes), pix_reservation_hours: Number(form.pix_reservation_hours),
    });
    onSaved();
  }, 'Vagas do Club atualizadas');
  return (
    <Drawer open title="Modo e limites das vagas" onClose={onClose}
      footer={<><Btn variant="ghost" onClick={onClose}>Cancelar</Btn><Btn variant="primary" busy={busy} disabled={!form.reason.trim()} onClick={save}>Salvar</Btn></>}>
      <Field label="Modo">
        <select value={form.mode} onChange={(e) => set('mode', e.target.value)}>
          {cfg.modes.map((m) => <option key={m.value} value={m.value}>{m.label}</option>)}
        </select>
      </Field>
      {form.mode === 'pre_launch' && <p className="adm-muted">Pré-lançamento: ninguém consegue assinar; a loja mostra "Quero ser um dos primeiros membros" e o cadastro de interesse.</p>}
      {form.mode === 'off' && <p className="adm-muted">Sem controle: a loja vende assinatura livremente, como antes. As vagas continuam sendo registradas.</p>}
      {cfg.plans.map((p) => (
        <Field key={p.code} label={`Limite do ${p.name}`} hint={`${p.counts.confirmed} confirmadas · ${p.counts.reserved} em pagamento. Cada cão é uma vaga.`}>
          <input type="number" min={0} value={limits[p.code] ?? ''} onChange={(e) => setLimits((l) => ({ ...l, [p.code]: e.target.value }))} />
        </Field>
      ))}
      {below.length > 0 && <p className="adm-muted"><Badge tone="warn">atenção</Badge> {below.map((p) => p.name).join(', ')}: o limite fica abaixo das vagas já confirmadas. Nenhuma assinatura é cancelada; só as novas daquele box ficam bloqueadas.</p>}
      <Field label="Contar boxes anteriores ao controle">
        <label><input type="checkbox" checked={form.include_preexisting} onChange={(e) => set('include_preexisting', e.target.checked)} /> Sim, os boxes que já existiam ocupam vagas</label>
      </Field>
      <Field label="Reserva no cartão (minutos)" hint="Tempo que a vaga fica segura enquanto o cliente paga na página do Asaas.">
        <input type="number" min={1} value={form.card_reservation_minutes} onChange={(e) => set('card_reservation_minutes', e.target.value)} />
      </Field>
      <Field label="Reserva no Pix (horas)">
        <input type="number" min={1} value={form.pix_reservation_hours} onChange={(e) => set('pix_reservation_hours', e.target.value)} />
      </Field>
      <Field label="Motivo da mudança (obrigatório, fica no histórico)">
        <textarea rows={3} value={form.reason} onChange={(e) => set('reason', e.target.value)} />
      </Field>
    </Drawer>
  );
}
