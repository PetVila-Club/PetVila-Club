import { useState } from 'react';
import { adminApi, type AgentChangeRequest, useAdminApi } from '../api';
import { Badge, BulkBar, Btn, Card, EmptyState, ErrorBox, Loading, PageHeader, SelectAllBox, SelectBox, useAction, useAdmin, useBulk, useSelection } from '../ui';

const VERB: Record<string, string> = { POST: 'Criar / executar', PUT: 'Substituir', PATCH: 'Alterar', DELETE: 'Apagar' };
const TONE: Record<AgentChangeRequest['status'], 'ok' | 'warn' | 'danger' | ''> = {
  pending: 'warn', applied: 'ok', failed: 'danger', rejected: '',
};
const when = (iso: string | null) => (iso ? new Date(iso).toLocaleString('pt-BR', { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit' }) : '—');
const pretty = (v: unknown) => JSON.stringify(v, null, 2);

/** Fila de aprovação: escritas pedidas pelos agentes (chaves de API) só são aplicadas com o clique do administrador principal. */
export default function AgentApprovals() {
  const { me } = useAdmin();
  const [filter, setFilter] = useState<'pending' | ''>('pending');
  const { data, error, reload } = useAdminApi<{ pending: number; requests: AgentChangeRequest[] }>(
    `/admin/change-requests/${filter ? `?status=${filter}` : ''}`);
  const [notes, setNotes] = useState<Record<number, string>>({});
  const { busy, run } = useAction();
  const sel = useSelection((data?.requests ?? []).filter((cr) => cr.status === 'pending').map((cr) => cr.id));
  const bulk = useBulk();
  const decideMany = async (verb: 'approve' | 'reject') => {
    await bulk.run(sel.selected, async (id) => {
      const r = await adminApi.post<AgentChangeRequest>(`/change-requests/${id}/${verb}/`, { note: notes[id] || '' });
      if (r.status === 'failed') throw new Error(`pedido #${id} aprovado, mas a alteração falhou (código ${r.result_status})`);
    }, verb === 'approve' ? 'Aprovados e aplicados' : 'Recusados');
    sel.clear();
    reload();
  };

  if (!me.can.team_manage) return <EmptyState title="Só o administrador principal aprova pedidos dos agentes" />;

  const decide = (cr: AgentChangeRequest, verb: 'approve' | 'reject') => run(async () => {
    const r = await adminApi.post<AgentChangeRequest>(`/change-requests/${cr.id}/${verb}/`, { note: notes[cr.id] || '' });
    reload();
    if (r.status === 'failed') throw new Error(`Aprovado, mas a alteração falhou (código ${r.result_status}). Veja o resultado no Histórico.`);
  }, verb === 'approve' ? 'Alteração aprovada e aplicada' : 'Pedido recusado');

  return (
    <div>
      <PageHeader title="Aprovações dos agentes"
        subtitle="Tudo o que um agente pede para cadastrar ou alterar no painel espera aqui. Ao aprovar, a alteração é aplicada na hora, com os papéis da chave do agente. Ao recusar, nada muda."
        actions={<div className="adm-row">
          <Btn variant={filter === 'pending' ? 'primary' : 'ghost'} onClick={() => setFilter('pending')}>Pendentes{data && filter === 'pending' ? ` (${data.pending})` : ''}</Btn>
          <Btn variant={filter === '' ? 'primary' : 'ghost'} onClick={() => setFilter('')}>Histórico</Btn>
        </div>} />
      <BulkBar sel={sel}>
        <Btn size="sm" variant="ghost" busy={bulk.busy} onClick={() => decideMany('reject')}>Recusar</Btn>
        <Btn size="sm" variant="primary" busy={bulk.busy} onClick={() => decideMany('approve')}>Aprovar e aplicar</Btn>
      </BulkBar>
      {data && data.requests.some((cr) => cr.status === 'pending') && (
        <label className="adm-row adm-muted" style={{ marginBottom: '.5rem' }}><SelectAllBox sel={sel} /> Selecionar todos os pendentes</label>)}
      {error ? <ErrorBox error={error} retry={reload} /> : !data ? <Loading /> : data.requests.length === 0 ? (
        <EmptyState title={filter ? 'Nenhum pedido aguardando aprovação' : 'Nenhum pedido ainda'} />
      ) : data.requests.map((cr) => (
        <Card key={cr.id} className="adm-section"
          title={<>{cr.status === 'pending' && <><SelectBox sel={sel} id={cr.id} label={`pedido ${cr.id}`} />{' '}</>}{cr.agent} · {VERB[cr.method] ?? cr.method} <code>{cr.path}</code></>}
          subtitle={<>Pedido #{cr.id} em {when(cr.created_at)}{cr.reason ? <> · Motivo: {cr.reason}</> : null}</>}
          actions={<Badge tone={TONE[cr.status]}>{cr.status_label}</Badge>}>
          <pre className="adm-code">{pretty(cr.payload)}</pre>
          {cr.files.length > 0 && (
            <div className="adm-row">{cr.files.map((f) => <a key={f.url} href={f.url} target="_blank" rel="noreferrer">{f.name || f.field}</a>)}</div>
          )}
          {cr.status === 'pending' ? (
            <div className="adm-row">
              <input placeholder="Observação (opcional)" value={notes[cr.id] || ''} onChange={(e) => setNotes({ ...notes, [cr.id]: e.target.value })} />
              <span className="adm-spacer" />
              <Btn variant="ghost" busy={busy} onClick={() => decide(cr, 'reject')}>Recusar</Btn>
              <Btn variant="primary" busy={busy} onClick={() => decide(cr, 'approve')}>Aprovar e aplicar</Btn>
            </div>
          ) : (
            <p className="adm-note">
              {cr.decided_by ? `${cr.status === 'rejected' ? 'Recusado' : 'Aprovado'} por ${cr.decided_by} em ${when(cr.decided_at)}.` : ''}
              {cr.decision_note ? ` ${cr.decision_note}` : ''}
              {cr.result_status ? ` Resultado: código ${cr.result_status}.` : ''}
            </p>
          )}
          {cr.status === 'failed' && <pre className="adm-code">{pretty(cr.result)}</pre>}
        </Card>
      ))}
    </div>
  );
}
