import { useEffect, useRef, useState } from 'react';
import { dateTime } from '../../lib/format';
import { adminApi, useAdminApi } from '../api';
import { Badge, Btn, Card, ConfirmDelete, Drawer, EmptyState, ErrorBox, Field, fmt, Kpi, Loading, PageHeader, useAction, useAdmin } from '../ui';

interface Overview {
  sending_enabled: boolean; missing: string[]; bot_active: boolean; welcome_active: boolean; notes: string;
  can_config: boolean; waiting: number; total: number; opted_in: number;
}
interface Row {
  id: number; name: string; phone: string; contact_id: number | null; mode: 'bot' | 'human'; mode_label: string;
  waiting_since: string | null; waiting_reason: string; last_message_at: string | null; last_text: string;
}
interface Msg {
  id: number; author: 'customer' | 'bot' | 'team'; author_label: string; sent_by: string; text: string;
  status: string; status_label: string; error: string; created_at: string;
}
interface Detail extends Row { window_open: boolean; can_send: boolean; whatsapp_opt_in: boolean; messages: Msg[] }

const phoneLabel = (p: string) => p.replace(/^(\d{2})(\d{4,5})(\d{4})$/, '($1) $2-$3');

/** Recarrega de tempos em tempos enquanto a aba está visível. */
function usePolling(reload: () => unknown, seconds: number) {
  useEffect(() => {
    const id = window.setInterval(() => { if (!document.hidden) reload(); }, seconds * 1000);
    return () => window.clearInterval(id);
  }, [reload, seconds]);
}

/** Atendimento › WhatsApp: conversas do bot e da equipe. Abre também no navegador do celular. */
export default function WhatsApp() {
  const [show, setShow] = useState('');
  const [q, setQ] = useState('');
  const [open, setOpen] = useState<number | null>(null);
  const [config, setConfig] = useState(false);
  const overview = useAdminApi<Overview>('/admin/whatsapp/');
  const params = new URLSearchParams(Object.entries({ show, q: q.trim() }).filter(([, v]) => v)).toString();
  const list = useAdminApi<{ results: Row[] }>(`/admin/whatsapp/conversations/?${params}`);
  usePolling(list.reload, 15);
  usePolling(overview.reload, 30);
  const o = overview.data;
  const refresh = () => { list.reload(); overview.reload(); };

  return (
    <div>
      <PageHeader title="WhatsApp" subtitle="O bot responde às dúvidas e passa para vocês quando precisa. Abra uma conversa para ler, assumir ou responder."
        actions={o ? <Btn onClick={() => setConfig(true)}>Configurar o bot</Btn> : undefined} />
      {overview.error && <ErrorBox error={overview.error} retry={overview.reload} />}
      {o && !o.sending_enabled && (
        <p className="adm-callout adm-callout--warn">O envio está desligado no servidor. Nenhuma mensagem sai até ele ser ligado.</p>
      )}
      {o && (
        <div className="adm-grid adm-grid--kpi adm-section">
          <Kpi label="Esperando a equipe" value={fmt.num(o.waiting)} tone={o.waiting ? 'danger' : undefined} />
          <Kpi label="Conversas" value={fmt.num(o.total)} />
          <Kpi label="Contatos que aceitam WhatsApp" value={fmt.num(o.opted_in)} />
          <Kpi label="Bot" value={o.bot_active ? 'Ligado' : 'Desligado'} />
        </div>
      )}
      <div className="adm-row adm-section">
        <input className="adm-search" type="search" placeholder="Nome ou número" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Buscar conversa" />
        <select value={show} onChange={(e) => setShow(e.target.value)} aria-label="Quem responde">
          <option value="">Todas</option><option value="waiting">Esperando a equipe</option>
          <option value="bot">Com o bot</option><option value="human">Com a equipe</option>
        </select>
      </div>
      <Card className="adm-section" flush>
        {list.error ? <ErrorBox error={list.error} retry={list.reload} /> : !list.data ? <Loading /> : list.data.results.length === 0
          ? <EmptyState title="Nenhuma conversa aqui" /> : (
            <ul className="adm-wa-list">{list.data.results.map((c) => (
              <li key={c.id}>
                <button type="button" onClick={() => setOpen(c.id)}>
                  <span className="adm-wa-list__top"><strong>{c.name || phoneLabel(c.phone)}</strong>
                    <span className="adm-muted">{c.last_message_at ? dateTime(c.last_message_at) : ''}</span></span>
                  <span className="adm-wa-list__text">{c.last_text || 'Sem mensagens'}</span>
                  <span>{c.waiting_since ? <Badge tone="danger">Esperando a equipe: {c.waiting_reason}</Badge>
                    : <Badge tone={c.mode === 'bot' ? 'info' : 'warn'}>{c.mode_label}</Badge>}</span>
                </button>
              </li>))}</ul>
          )}
      </Card>
      {open !== null && <Chat id={open} onClose={() => { setOpen(null); refresh(); }} onChange={refresh} />}
      {config && o && <Config data={o} onClose={() => setConfig(false)} onSaved={overview.setData} />}
    </div>
  );
}

function Chat({ id, onClose, onChange }: { id: number; onClose: () => void; onChange: () => void }) {
  const base = `/whatsapp/conversations/${id}/`;
  const { data, error, reload, setData } = useAdminApi<Detail>(`/admin${base}`);
  const { me } = useAdmin();
  const { busy, run } = useAction();
  const [text, setText] = useState('');
  const end = useRef<HTMLDivElement>(null);
  usePolling(reload, 6);
  const last = data?.messages.at(-1)?.id;
  useEffect(() => { end.current?.scrollIntoView({ block: 'end' }); }, [last]);

  const act = (verb: string, body: unknown, msg: string) => run(async () => {
    setData(await adminApi.post<Detail>(`${base}${verb}/`, body)); onChange();
  }, msg);
  const reply = async () => { if (await act('reply', { text }, 'Mensagem enviada')) setText(''); else reload(); };
  const canDelete = me.is_superuser || me.roles.includes('gestor');

  return (
    <Drawer open wide title={data ? data.name || phoneLabel(data.phone) : 'Conversa'} onClose={onClose}>
      {!data ? (error ? <ErrorBox error={error} retry={reload} /> : <Loading />) : (
        <div className="adm-stack">
          <div className="adm-row">
            <span>{phoneLabel(data.phone)}</span>
            <Badge tone={data.mode === 'bot' ? 'info' : 'warn'}>{data.mode === 'bot' ? 'Bot respondendo' : 'Equipe respondendo'}</Badge>
            <span className="adm-spacer" />
            {data.mode === 'bot'
              ? <Btn size="sm" busy={busy} onClick={() => act('take', {}, 'Você assumiu a conversa')}>Assumir conversa</Btn>
              : <Btn size="sm" busy={busy} onClick={() => act('release', {}, 'O bot responde a próxima mensagem')}>Devolver para o bot</Btn>}
          </div>
          {data.waiting_since && <p className="adm-callout adm-callout--warn">Esperando a equipe: {data.waiting_reason}</p>}
          <div className="adm-wa-chat">
            {data.messages.map((m) => (
              <div key={m.id} className={`adm-wa-msg adm-wa-msg--${m.author}`}>
                <div className="adm-wa-msg__text">{m.text}</div>
                <div className="adm-wa-msg__meta">{m.author === 'team' ? m.sent_by || 'Equipe' : m.author_label} · {dateTime(m.created_at)}
                  {m.author !== 'customer' && ` · ${m.status_label}`}</div>
                {m.error && <div className="adm-wa-msg__error">{m.error}</div>}
              </div>))}
            <div ref={end} />
          </div>
          {!data.can_send ? <p className="adm-callout adm-callout--warn">O envio ainda não está ligado no servidor.</p>
            : !data.window_open ? <p className="adm-callout adm-callout--warn">Passaram 24 horas da última mensagem do cliente. Dá para responder assim que ele escrever de novo.</p>
              : (
                <>
                  <Field label="Sua resposta" hint={data.mode === 'bot' ? 'Ao enviar, você assume a conversa e o bot para de responder.' : undefined} wide>
                    <textarea rows={3} maxLength={4000} value={text} onChange={(e) => setText(e.target.value)} disabled={busy} />
                  </Field>
                  <div><Btn variant="primary" busy={busy} disabled={!text.trim()} onClick={reply}>Enviar</Btn></div>
                </>
              )}
          {canDelete && <ConfirmDelete label="Excluir conversa" busy={busy}
            onConfirm={() => run(async () => { await adminApi.del(base); onClose(); }, 'Conversa excluída')} />}
        </div>
      )}
    </Drawer>
  );
}

function Config({ data, onClose, onSaved }: { data: Overview; onClose: () => void; onSaved: (o: Overview) => void }) {
  const [bot, setBot] = useState(data.bot_active);
  const [welcome, setWelcome] = useState(data.welcome_active);
  const [notes, setNotes] = useState(data.notes);
  const { busy, run } = useAction();
  const save = () => run(async () => {
    onSaved(await adminApi.patch<Overview>('/whatsapp/', { bot_active: bot, welcome_active: welcome, notes })); onClose();
  }, 'Configuração salva');
  return (
    <Drawer open title="Configurar o bot" onClose={onClose}
      footer={data.can_config ? <Btn variant="primary" busy={busy} onClick={save}>Salvar</Btn> : undefined}>
      <div className="adm-stack">
        {data.missing.length > 0 && <p className="adm-callout adm-callout--warn">Falta configurar no servidor: {data.missing.join(', ')}</p>}
        <label className="adm-check"><input type="checkbox" checked={bot} disabled={!data.can_config} onChange={(e) => setBot(e.target.checked)} /> O bot responde sozinho</label>
        <label className="adm-check"><input type="checkbox" checked={welcome} disabled={!data.can_config} onChange={(e) => setWelcome(e.target.checked)} /> Mandar boas-vindas a cada cadastro novo que aceitar WhatsApp</label>
        <Field label="Informações para o bot" hint="O bot já sabe os boxes, preços, vagas e formas de pagamento do site. Escreva aqui o que mais ele pode dizer." wide>
          <textarea rows={10} maxLength={6000} value={notes} disabled={!data.can_config} onChange={(e) => setNotes(e.target.value)} />
        </Field>
      </div>
    </Drawer>
  );
}
