import { useState } from 'react';
import { adminApi, useAdminApi } from '../api';
import { Badge, BulkBar, Btn, Card, EmptyState, ErrorBox, fmt, Kpi, Loading, PageHeader, SelectAllBox, SelectBox, Tabs, useAction, useBulk, useSelection } from '../ui';

interface ReviewRow {
  id: number; product: string; sku: string; customer: string; customer_id: number; dog: string | null; rating: number;
  comment: string; dog_reaction: string; dog_reaction_label: string; allow_public: boolean; is_published: boolean;
  flagged_for_curation: boolean; edits: number; updated_at: string;
}
interface ReviewList { summary: { n: number; pending: number; flagged: number; average: number | null }; reviews: ReviewRow[] }
type Filter = 'pending' | 'published' | 'flagged' | 'low' | 'all';

export default function Reviews() {
  const [filter, setFilter] = useState<Filter>('pending');
  const [q, setQ] = useState('');
  const params = new URLSearchParams({ filter });
  if (q.trim()) params.set('q', q.trim());
  const { data, error, loading, reload } = useAdminApi<ReviewList>(`/admin/reviews/?${params}`);
  const { busy, run } = useAction();
  const patch = (id: number, body: Record<string, boolean>, msg: string) => run(async () => { await adminApi.patch(`/reviews/${id}/`, body); await reload(); }, msg);
  const sel = useSelection((data?.reviews ?? []).map((r) => r.id));
  const bulk = useBulk();
  const bulkPatch = async (body: Record<string, boolean>, done: string) => {
    const ids = body.is_published ? sel.selected.filter((id) => data?.reviews.find((r) => r.id === id)?.allow_public) : sel.selected;
    await bulk.run(ids, (id) => adminApi.patch(`/reviews/${id}/`, body), done);
    sel.clear();
    reload();
  };

  return (
    <div>
      <PageHeader title="Avaliações" subtitle="O que os tutores acharam de cada item entregue. Só publique na loja quando o tutor autorizou; sinalize para a curadoria o que precisa de atenção." />
      <div className="adm-grid adm-grid--kpi">
        <Kpi label="Avaliações" value={fmt.num(data?.summary.n)} />
        <Kpi label="Nota média" value={data?.summary.average ? data.summary.average.toFixed(1).replace('.', ',') : '—'} />
        <Kpi label="Aguardando moderação" value={fmt.num(data?.summary.pending)} />
      </div>
      <div className="adm-row adm-section">
        <Tabs value={filter} onChange={setFilter} items={[
          { value: 'pending', label: 'Para publicar' }, { value: 'published', label: 'Publicadas' },
          { value: 'flagged', label: 'Sinalizadas' }, { value: 'low', label: 'Notas 1 e 2' }, { value: 'all', label: 'Todas' },
        ]} />
        <input className="adm-search" type="search" placeholder="Produto, comentário, tutor ou cão" value={q} onChange={(e) => setQ(e.target.value)} />
      </div>
      <BulkBar sel={sel}>
        <Btn size="sm" variant="primary" busy={bulk.busy} onClick={() => bulkPatch({ is_published: true }, 'Publicadas na loja')}
          title="Só as que o tutor autorizou">Publicar</Btn>
        <Btn size="sm" busy={bulk.busy} onClick={() => bulkPatch({ is_published: false }, 'Retiradas da loja')}>Despublicar</Btn>
        <Btn size="sm" variant="ghost" busy={bulk.busy} onClick={() => bulkPatch({ flagged_for_curation: true }, 'Sinalizadas')}>Sinalizar</Btn>
        <Btn size="sm" variant="ghost" busy={bulk.busy} onClick={() => bulkPatch({ flagged_for_curation: false }, 'Sinal retirado')}>Tirar sinal</Btn>
      </BulkBar>
      <Card className="adm-section" flush>
        {error ? <ErrorBox error={error} retry={reload} /> : !data ? <Loading /> : data.reviews.length === 0 ? <EmptyState title="Nenhuma avaliação neste filtro" /> : (
          <div className="adm-table-wrap" style={{ opacity: loading ? 0.6 : 1 }}>
            <table className="adm-table">
              <thead><tr><th className="adm-check"><SelectAllBox sel={sel} /></th><th>Produto</th><th>Nota</th><th>Comentário</th><th>Tutor</th><th>Situação</th><th /></tr></thead>
              <tbody>{data.reviews.map((r) => (
                <tr key={r.id}>
                  <td className="adm-check"><SelectBox sel={sel} id={r.id} label={r.product} /></td>
                  <td className="adm-cell-title">{r.product}<div className="adm-cell-sub">{r.sku} · {fmt.date(r.updated_at)}</div></td>
                  <td>{'★'.repeat(r.rating)}<span className="adm-muted">{'★'.repeat(5 - r.rating)}</span>{r.dog_reaction_label && <div className="adm-cell-sub">{r.dog && `${r.dog}: `}{r.dog_reaction_label}</div>}</td>
                  <td style={{ maxWidth: 360 }}>{r.comment || <span className="adm-muted">sem comentário</span>}{r.edits > 0 && <div className="adm-cell-sub">editada {r.edits}×</div>}</td>
                  <td>{r.customer}</td>
                  <td>{r.is_published ? <Badge tone="ok">Publicada</Badge> : r.allow_public ? <Badge tone="warn">Autorizada</Badge> : <Badge>Privada</Badge>}
                    {r.flagged_for_curation && <div><Badge tone="danger">Curadoria</Badge></div>}</td>
                  <td className="r"><div className="adm-row" style={{ justifyContent: 'flex-end' }}>
                    {r.allow_public && <Btn size="sm" busy={busy} variant={r.is_published ? 'ghost' : 'primary'}
                      onClick={() => patch(r.id, { is_published: !r.is_published }, r.is_published ? 'Avaliação retirada da loja' : 'Avaliação publicada na loja')}>
                      {r.is_published ? 'Despublicar' : 'Publicar'}</Btn>}
                    <Btn size="sm" busy={busy} variant="ghost" onClick={() => patch(r.id, { flagged_for_curation: !r.flagged_for_curation }, 'Sinalização atualizada')}>
                      {r.flagged_for_curation ? 'Tirar sinal' : 'Sinalizar'}</Btn>
                  </div></td>
                </tr>
              ))}</tbody>
            </table>
          </div>
        )}
      </Card>
    </div>
  );
}
