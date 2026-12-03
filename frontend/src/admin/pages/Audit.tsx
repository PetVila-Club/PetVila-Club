import { useState } from 'react';
import { dateTime } from '../../lib/format';
import { useAdminApi } from '../api';
import { Btn, Card, EmptyState, ErrorBox, Loading, PageHeader } from '../ui';

interface Entry { id: number; created_at: string; actor: string; action: string; object_type: string; object_id: string; object_repr: string; reason: string; changes: Record<string, unknown> }

export default function Audit() {
  const [q, setQ] = useState('');
  const [action, setAction] = useState('');
  const [page, setPage] = useState(1);
  const params = new URLSearchParams({ page: String(page) });
  if (q.trim()) params.set('q', q.trim());
  if (action) params.set('action', action);
  const { data, error, loading, reload } = useAdminApi<{ total: number; page: number; pages: number; actions: string[]; entries: Entry[] }>(`/admin/audit/?${params}`);
  return (
    <div>
      <PageHeader title="Auditoria" subtitle="Quem fez o quê e quando: estornos, cancelamentos, preços, estoque, curadoria, configurações. Somente leitura." />
      <div className="adm-row adm-section">
        <input className="adm-search" type="search" placeholder="Buscar pessoa, ação, objeto ou motivo" value={q} onChange={(e) => { setQ(e.target.value); setPage(1); }} />
        <select value={action} onChange={(e) => { setAction(e.target.value); setPage(1); }} aria-label="Ação"><option value="">Todas as ações</option>{data?.actions.map((a) => <option key={a}>{a}</option>)}</select>
      </div>
      <Card className="adm-section" flush>
        {error ? <ErrorBox error={error} retry={reload} /> : !data ? <Loading /> : data.entries.length === 0 ? <EmptyState title="Nenhum registro" /> : (
          <div className="adm-table-wrap" style={{ opacity: loading ? 0.6 : 1 }}><table className="adm-table">
            <thead><tr><th>Quando</th><th>Quem</th><th>Ação</th><th>Objeto</th><th>Motivo e mudanças</th></tr></thead>
            <tbody>{data.entries.map((e) => (
              <tr key={e.id}><td>{dateTime(e.created_at)}</td><td>{e.actor}</td><td>{e.action}</td>
                <td>{e.object_repr || `${e.object_type} ${e.object_id}`}<div className="adm-cell-sub">{e.object_type} #{e.object_id}</div></td>
                <td>{e.reason}{Object.keys(e.changes || {}).length > 0 && <div className="adm-cell-sub" style={{ wordBreak: 'break-word' }}>{JSON.stringify(e.changes)}</div>}</td></tr>))}</tbody>
          </table></div>
        )}
      </Card>
      {data && data.pages > 1 && <div className="adm-row adm-section">
        <Btn size="sm" disabled={page <= 1} onClick={() => setPage(page - 1)}>Anterior</Btn><span>Página {data.page} de {data.pages} · {data.total} registros</span>
        <Btn size="sm" disabled={page >= data.pages} onClick={() => setPage(page + 1)}>Próxima</Btn></div>}
    </div>
  );
}
