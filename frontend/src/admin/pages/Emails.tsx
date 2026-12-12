import { useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { adminApi, useAdminApi } from '../api';
import type { EmailList, EmailPreview, EmailRow, EmailTemplateRow, EmailTemplates } from '../api';
import EmailBrand from './EmailBrand';
import { Badge, Btn, Card, Drawer, EmptyState, ErrorBox, Field, Kpi, Loading, PageHeader, Tabs, fmt, useAction, useAdmin } from '../ui';

type Tab = 'modelos' | 'visual' | 'enviados';

const PROVIDER: Record<string, string> = { resend: 'Resend', smtp: 'SMTP', log: 'Desligado (só registro no servidor)' };
const STATUS_TONE: Record<string, 'ok' | 'warn' | 'danger'> = { sent: 'ok', pending: 'warn', failed: 'danger' };

const when = (iso: string | null) => (iso ? new Date(iso).toLocaleString('pt-BR', { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit' }) : '—');

export default function Emails() {
  const [tab, setTab] = useState<Tab>('modelos');
  return (
    <div>
      <PageHeader title="E-mails"
        subtitle="Os avisos automáticos que a loja manda aos clientes: o texto de cada um, o visual (logo, cores e rodapé), quando dispara e tudo o que já foi enviado." />
      <Tabs value={tab} onChange={setTab} items={[{ value: 'modelos', label: 'Modelos' }, { value: 'visual', label: 'Visual' }, { value: 'enviados', label: 'Enviados' }]} />
      {tab === 'modelos' ? <Templates /> : tab === 'visual' ? <EmailBrand /> : <History />}
    </div>
  );
}

/* ------------------------------------------------------------------ modelos */

function Templates() {
  const { data, error, reload } = useAdminApi<EmailTemplates>('/admin/emails/templates/');
  const [open, setOpen] = useState<EmailTemplateRow | null>(null);

  if (error) return <ErrorBox error={error} retry={reload} />;
  if (!data) return <Loading />;

  return (
    <>
      <div className="adm-callout adm-section adm-mail-sender">
        <span><strong>Remetente:</strong> {data.from_email}</span>
        <span><strong>Respostas:</strong> por assunto (<Link to="/admin/configuracoes/contatos">mudar em Configurações › E-mails de contato</Link>)</span>
        <span><strong>Envio:</strong> {PROVIDER[data.provider] || data.provider}</span>
      </div>
      <div className="adm-grid adm-grid--3 adm-section adm-mail-grid">
        {data.templates.map((t) => (
          <button key={t.kind} type="button" className={`adm-card adm-mail-card ${t.enabled ? '' : 'is-off'}`} onClick={() => setOpen(t)}>
            <span className="adm-row adm-mail-card__badges">
              {t.enabled ? <Badge tone="ok">Ativo</Badge> : <Badge>Desligado</Badge>}
              {t.customized && <Badge tone="info">Texto próprio</Badge>}
              {t.failed_30d > 0 && <Badge tone="danger">{t.failed_30d} com falha</Badge>}
            </span>
            <strong className="adm-mail-card__title">{t.label}</strong>
            <span className="adm-mail-card__subject">{t.subject}</span>
            <span className="adm-cell-sub">{t.trigger}</span>
            <span className="adm-cell-sub">Respostas para {t.reply_to}</span>
            <span className="adm-cell-sub">{fmt.num(t.sent_30d)} enviados em 30 dias</span>
          </button>
        ))}
      </div>
      {open && <TemplateEditor tpl={open} canEdit={data.can_edit} onClose={() => setOpen(null)} onSaved={() => { setOpen(null); reload(); }} />}
    </>
  );
}

function TemplateEditor({ tpl, canEdit, onClose, onSaved }: { tpl: EmailTemplateRow; canEdit: boolean; onClose: () => void; onSaved: () => void }) {
  const { me } = useAdmin();
  const [subject, setSubject] = useState(tpl.subject);
  const [intro, setIntro] = useState(tpl.intro);
  const [enabled, setEnabled] = useState(tpl.enabled);
  const [preview, setPreview] = useState<EmailPreview | null>(null);
  const [previewError, setPreviewError] = useState('');
  const focused = useRef<'subject' | 'intro'>('intro');
  const introRef = useRef<HTMLTextAreaElement>(null);
  const subjectRef = useRef<HTMLInputElement>(null);
  const { busy, run } = useAction();

  useEffect(() => {
    const t = window.setTimeout(() => {
      adminApi.post<EmailPreview>(`/emails/templates/${tpl.kind}/preview/`, { subject, intro })
        .then((p) => { setPreview(p); setPreviewError(''); })
        .catch((err: Error) => setPreviewError(err.message));
    }, 350);
    return () => window.clearTimeout(t);
  }, [tpl.kind, subject, intro]);

  const insert = (key: string) => {
    const token = `{${key}}`;
    const el = focused.current === 'subject' ? subjectRef.current : introRef.current;
    const value = focused.current === 'subject' ? subject : intro;
    const set = focused.current === 'subject' ? setSubject : setIntro;
    const start = el?.selectionStart ?? value.length;
    const end = el?.selectionEnd ?? value.length;
    set(value.slice(0, start) + token + value.slice(end));
    window.setTimeout(() => { el?.focus(); el?.setSelectionRange(start + token.length, start + token.length); }, 0);
  };

  const dirty = subject !== tpl.subject || intro !== tpl.intro || enabled !== tpl.enabled;
  const save = () => run(async () => {
    await adminApi.patch(`/emails/templates/${tpl.kind}/`, { subject, intro, enabled });
    onSaved();
  }, 'Modelo salvo');
  const sendTest = () => run(() => adminApi.post(`/emails/templates/${tpl.kind}/test/`, { subject, intro }), `Teste enviado para ${me.email}`);
  const restore = () => { setSubject(tpl.default_subject); setIntro(tpl.default_intro); };

  return (
    <Drawer open wide title={tpl.label} onClose={onClose}
      footer={<>
        {canEdit && <Btn variant="ghost" onClick={restore} disabled={subject === tpl.default_subject && intro === tpl.default_intro}>Voltar ao texto padrão</Btn>}
        <span className="adm-spacer" />
        {canEdit && <Btn busy={busy} onClick={sendTest}>Enviar teste para mim</Btn>}
        <Btn onClick={onClose}>{canEdit ? 'Cancelar' : 'Fechar'}</Btn>
        {canEdit && <Btn variant="primary" busy={busy} disabled={!dirty} onClick={save}>Salvar</Btn>}
      </>}>
      <div className="adm-mail-editor">
        <div className="adm-form adm-mail-editor__form">
          <p className="adm-note adm-field--wide"><strong>Quando dispara:</strong> {tpl.trigger}</p>
          <label className="adm-check adm-field--wide">
            <input type="checkbox" checked={enabled} disabled={!canEdit || tpl.required} onChange={(e) => setEnabled(e.target.checked)} />
            {tpl.required ? 'Sempre ativo (o cliente precisa dele para entrar na conta)' : 'Ativo: enviar este aviso aos clientes'}
          </label>
          <Field label="Assunto" wide>
            <input ref={subjectRef} value={subject} disabled={!canEdit} maxLength={200}
              onFocus={() => { focused.current = 'subject'; }} onChange={(e) => setSubject(e.target.value)} />
          </Field>
          <Field label="Texto principal" wide hint="O primeiro parágrafo do e-mail. Valores, itens, rastreio e botões entram automaticamente abaixo dele.">
            <textarea ref={introRef} rows={6} value={intro} disabled={!canEdit} maxLength={2000}
              onFocus={() => { focused.current = 'intro'; }} onChange={(e) => setIntro(e.target.value)} />
          </Field>
          <div className="adm-field--wide">
            <span className="adm-field__label">Variáveis {canEdit && <span className="adm-muted">(clique para inserir onde está o cursor)</span>}</span>
            <div className="adm-row adm-mail-vars">
              {tpl.variables.map((v) => (
                <button key={v.key} type="button" className="adm-mail-var" title={v.label} disabled={!canEdit} onClick={() => insert(v.key)}>
                  {`{${v.key}}`}<small>{v.label}</small>
                </button>
              ))}
            </div>
          </div>
          {tpl.updated_by && <p className="adm-note adm-field--wide">Última alteração por {tpl.updated_by} em {when(tpl.updated_at)}.</p>}
        </div>
        <div className="adm-mail-preview">
          <span className="adm-field__label">Prévia com dados de exemplo</span>
          {previewError ? <div className="adm-callout adm-callout--danger">{previewError}</div> : !preview ? <Loading /> : (
            <>
              <div className="adm-mail-preview__subject"><span className="adm-muted">Assunto:</span> {preview.subject}</div>
              <iframe title="Prévia do e-mail" className="adm-mail-frame" sandbox="" srcDoc={preview.html} />
            </>
          )}
        </div>
      </div>
    </Drawer>
  );
}

/* ------------------------------------------------------------------ enviados */

function History() {
  const [status, setStatus] = useState('');
  const [kind, setKind] = useState('');
  const [q, setQ] = useState('');
  const [search, setSearch] = useState('');
  const [page, setPage] = useState(1);
  const [open, setOpen] = useState<number | null>(null);
  const { data: tpls } = useAdminApi<EmailTemplates>('/admin/emails/templates/');

  useEffect(() => { const t = window.setTimeout(() => { setSearch(q); setPage(1); }, 300); return () => window.clearTimeout(t); }, [q]);
  const params = new URLSearchParams({ page: String(page) });
  if (status) params.set('status', status);
  if (kind) params.set('kind', kind);
  if (search.trim()) params.set('q', search.trim());
  const { data, error, loading, reload } = useAdminApi<EmailList>(`/admin/emails/?${params}`);

  return (
    <>
      {data && (
        <div className="adm-grid adm-grid--kpi adm-section">
          <Kpi label="Enviados em 30 dias" value={fmt.num(data.summary.sent_30d)} />
          <Kpi label="Com falha em 30 dias" value={fmt.num(data.summary.failed_30d)} tone={data.summary.failed_30d ? 'danger' : undefined} />
          <Kpi label="Na fila agora" value={fmt.num(data.summary.pending)} hint="a loja tenta de novo a cada hora" tone={data.summary.pending ? 'warn' : undefined} />
        </div>
      )}
      <div className="adm-row adm-section">
        <input className="adm-search" type="search" placeholder="Buscar cliente, e-mail ou assunto" value={q} onChange={(e) => setQ(e.target.value)} />
        <select value={kind} onChange={(e) => { setKind(e.target.value); setPage(1); }} aria-label="Aviso">
          <option value="">Todos os avisos</option>
          {tpls?.templates.map((t) => <option key={t.kind} value={t.kind}>{t.label}</option>)}
        </select>
        <select value={status} onChange={(e) => { setStatus(e.target.value); setPage(1); }} aria-label="Situação">
          <option value="">Todas as situações</option><option value="sent">Enviados</option><option value="pending">Na fila</option><option value="failed">Com falha</option>
        </select>
      </div>
      <Card className="adm-section" flush>
        {error ? <ErrorBox error={error} retry={reload} /> : !data ? <Loading /> : data.results.length === 0 ? <EmptyState title="Nenhum e-mail neste filtro" /> : (
          <div className="adm-table-wrap" style={{ opacity: loading ? 0.6 : 1 }}>
            <table className="adm-table">
              <thead><tr><th>Quando</th><th>Cliente</th><th>Aviso</th><th>Assunto</th><th>Situação</th></tr></thead>
              <tbody>
                {data.results.map((e) => (
                  <tr key={e.id} className="is-click" onClick={() => setOpen(e.id)}>
                    <td>{when(e.created_at)}</td>
                    <td><div className="adm-cell-title">{e.customer}</div><div className="adm-cell-sub">{e.to_email}</div></td>
                    <td>{e.kind_label}</td>
                    <td>{e.subject}</td>
                    <td><Badge tone={STATUS_TONE[e.status]}>{e.status_label}</Badge>{e.attempts > 1 && <div className="adm-cell-sub">{e.attempts} tentativas</div>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
      {data && data.pages > 1 && (
        <div className="adm-row adm-section">
          <Btn size="sm" disabled={page <= 1} onClick={() => setPage(page - 1)}>Anterior</Btn>
          <span className="adm-muted">Página {data.page} de {data.pages} · {fmt.num(data.total)} e-mails</span>
          <Btn size="sm" disabled={page >= data.pages} onClick={() => setPage(page + 1)}>Próxima</Btn>
        </div>
      )}
      {open !== null && <EmailDetail id={open} canResend={!!data?.can_resend} onClose={() => setOpen(null)} onChanged={reload} />}
    </>
  );
}

function EmailDetail({ id, canResend, onClose, onChanged }: { id: number; canResend: boolean; onClose: () => void; onChanged: () => void }) {
  const { data, error, reload } = useAdminApi<EmailRow & { html: string }>(`/admin/emails/${id}/`);
  const { busy, run } = useAction();
  const resend = () => run(async () => {
    await adminApi.post(`/emails/${id}/resend/`);
    reload();
    onChanged();
  }, 'E-mail enviado de novo');

  return (
    <Drawer open wide title={data ? data.subject : 'E-mail'} onClose={onClose}
      footer={<>
        <span className="adm-spacer" />
        <Btn onClick={onClose}>Fechar</Btn>
        {canResend && data?.retryable && <Btn variant="primary" busy={busy} onClick={resend}>{data.status === 'sent' ? 'Enviar de novo' : 'Tentar enviar agora'}</Btn>}
      </>}>
      {error ? <ErrorBox error={error} retry={reload} /> : !data ? <Loading /> : (
        <>
          <div className="adm-mail-meta">
            <span><strong>Para:</strong> {data.customer} &lt;{data.to_email}&gt;</span>
            <span><strong>Aviso:</strong> {data.kind_label}</span>
            <span><strong>Criado:</strong> {when(data.created_at)}</span>
            <span><strong>Enviado:</strong> {when(data.sent_at)}</span>
            <span><Badge tone={STATUS_TONE[data.status]}>{data.status_label}</Badge> {data.attempts} tentativa(s)</span>
          </div>
          {data.error && <div className="adm-callout adm-callout--danger">Último erro: {data.error}</div>}
          {!data.retryable && <p className="adm-note">Este e-mail tem link de uso único (troca de senha). O link não fica salvo, por isso ele não pode ser reenviado: o cliente pede um novo na loja.</p>}
          <iframe title="E-mail enviado" className="adm-mail-frame adm-mail-frame--tall" sandbox="" srcDoc={data.html} />
        </>
      )}
    </Drawer>
  );
}
