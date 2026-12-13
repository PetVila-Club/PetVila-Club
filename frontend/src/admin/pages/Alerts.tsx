import { useState } from 'react';
import { dateTime } from '../../lib/format';
import { adminApi, useAdminApi } from '../api';
import type { Option } from '../api';
import { Badge, BulkBar, Btn, Card, EmptyState, ErrorBox, Field, Loading, PageHeader, SelectAllBox, SelectBox, useAction, useBulk, useSelection } from '../ui';
import type { Selection } from '../ui';

interface AlertRow {
  id: number; kind: string; kind_label: string; status: string; status_label: string; title: string; detail: string;
  object_type: string; object_id: string; assigned_to: number | null; assigned_name: string | null; due_at: string | null;
  resolution: string; created_at: string; updated_at: string;
}

function AlertCard({ a, team, onChange, sel }: { a: AlertRow; team: { id: number; name: string }[]; onChange: () => void; sel: Selection }) {
  const { busy, run } = useAction();
  const [resolving, setResolving] = useState(false);
  const [text, setText] = useState(a.resolution);
  const patch = (body: Record<string, unknown>, msg: string) => run(async () => { await adminApi.patch(`/alerts/${a.id}/`, body); onChange(); }, msg);
  return (
    <div className="adm-grid" style={{ border: '1px solid var(--a-line, #e6ddd2)', borderRadius: 10, padding: '0.85rem' }}>
      <div className="adm-row" style={{ justifyContent: 'space-between' }}>
        <div>{a.status !== 'resolved' && <><SelectBox sel={sel} id={a.id} label={a.title} />{' '}</>}<strong>{a.title}</strong> <Badge tone={a.status === 'resolved' ? 'ok' : a.status === 'in_progress' ? 'info' : 'warn'}>{a.status_label}</Badge>
          <div className="adm-cell-sub">{a.kind_label} · {dateTime(a.created_at)}{a.object_type && ` · ${a.object_type} ${a.object_id}`}</div></div>
        <select value={a.assigned_to ?? ''} disabled={busy} aria-label="Responsável" onChange={(e) => patch({ assigned_to: e.target.value ? Number(e.target.value) : null }, 'Responsável atualizado')}>
          <option value="">Sem responsável</option>{team.map((u) => <option key={u.id} value={u.id}>{u.name}</option>)}</select>
      </div>
      {a.detail && <p style={{ margin: 0, whiteSpace: 'pre-wrap' }}>{a.detail}</p>}
      {a.resolution && a.status === 'resolved' && <p className="adm-muted" style={{ margin: 0 }}>Solução: {a.resolution}</p>}
      {a.status !== 'resolved' && (!resolving ? (
        <div className="adm-row">
          {a.status === 'open' && <Btn size="sm" busy={busy} onClick={() => patch({ status: 'in_progress' }, 'Alerta em tratamento')}>Assumir</Btn>}
          <Btn size="sm" variant="primary" onClick={() => setResolving(true)}>Resolver</Btn>
        </div>
      ) : (
        <div className="adm-grid">
          <Field label="O que foi feito" wide><input value={text} onChange={(e) => setText(e.target.value)} autoFocus /></Field>
          <div className="adm-row"><Btn variant="primary" busy={busy} disabled={text.trim().length < 3} onClick={() => patch({ status: 'resolved', resolution: text }, 'Alerta resolvido')}>Marcar como resolvido</Btn>
            <Btn variant="ghost" onClick={() => setResolving(false)}>Cancelar</Btn></div>
        </div>
      ))}
    </div>
  );
}

export default function Alerts() {
  const [status, setStatus] = useState('open');
  const [kind, setKind] = useState('');
  const params = new URLSearchParams({ status });
  if (kind) params.set('kind', kind);
  const { data, error, loading, reload } = useAdminApi<{ alerts: AlertRow[]; kinds: Option[]; statuses: Option[]; team: { id: number; name: string }[] }>(`/admin/alerts/manage/?${params}`);
  const sel = useSelection((data?.alerts ?? []).filter((a) => a.status !== 'resolved').map((a) => a.id));
  const bulk = useBulk();
  const [resolution, setResolution] = useState('');
  const bulkPatch = async (body: Record<string, unknown>, done: string) => {
    await bulk.run(sel.selected, (id) => adminApi.patch(`/alerts/${id}/`, body), done);
    sel.clear();
    setResolution('');
    reload();
  };
  return (
    <div>
      <PageHeader title="Alertas da operação" subtitle="Avisos automáticos do sistema: ruptura de estoque, falha de pagamento ou integração, perfil do cão alterado após o fechamento, nota fiscal, feedback negativo." />
      <div className="adm-row adm-section">
        <select value={status} onChange={(e) => setStatus(e.target.value)} aria-label="Situação">
          <option value="open">Abertos e em tratamento</option>{data?.statuses.map((s) => <option key={s.value} value={s.value}>{s.label}</option>)}<option value="all">Todos</option></select>
        <select value={kind} onChange={(e) => setKind(e.target.value)} aria-label="Tipo"><option value="">Todos os tipos</option>{data?.kinds.map((k) => <option key={k.value} value={k.value}>{k.label}</option>)}</select>
      </div>
      <BulkBar sel={sel}>
        <Btn size="sm" busy={bulk.busy} onClick={() => bulkPatch({ status: 'in_progress' }, 'Alertas assumidos')}>Assumir</Btn>
        <input placeholder="O que foi feito (vale para todos)" value={resolution} onChange={(e) => setResolution(e.target.value)} style={{ minWidth: 240 }} />
        <Btn size="sm" variant="primary" busy={bulk.busy} disabled={resolution.trim().length < 3}
          onClick={() => bulkPatch({ status: 'resolved', resolution }, 'Alertas resolvidos')}>Resolver</Btn>
      </BulkBar>
      <Card className="adm-section">
        {error ? <ErrorBox error={error} retry={reload} /> : !data ? <Loading /> : data.alerts.length === 0 ? <EmptyState title="Nenhum alerta neste filtro" /> : (
          <div className="adm-grid" style={{ opacity: loading ? 0.6 : 1 }}>
            {sel.selected.length > 0 || data.alerts.some((a) => a.status !== 'resolved')
              ? <label className="adm-row adm-muted"><SelectAllBox sel={sel} /> Selecionar todos os abertos</label> : null}
            {data.alerts.map((a) => <AlertCard key={a.id} a={a} team={data.team} onChange={reload} sel={sel} />)}</div>
        )}
      </Card>
    </div>
  );
}
