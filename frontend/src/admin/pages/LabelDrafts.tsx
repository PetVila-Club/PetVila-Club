/**
 * Produtos › Descrições pelo rótulo: a IA lê as fotos do produto (frente e verso) e escreve marca, resumo, descrição
 * e conservação. A equipe revisa, edita e aplica em lote.
 */
import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { errorMessage } from '../../lib/useApi';
import { adminApi, useAdminApi, type LabelApplyResult, type LabelDraftRow, type LabelProductList, type LabelProductRow, type LabelTexts } from '../api';
import { Badge, Btn, BulkBar, Card, EmptyState, ErrorBox, Loading, PageHeader, SelectAllBox, SelectBox, useAdmin, useSelection } from '../ui';

type Show = 'empty' | 'draft' | 'all';
type Mode = 'replace' | 'empty';

const LABELS: Record<keyof LabelTexts, string> = {
  brand: 'Marca', short_description: 'Resumo', description: 'Descrição', conservation: 'Conservação',
};
const ORDER: (keyof LabelTexts)[] = ['brand', 'short_description', 'description', 'conservation'];

async function pool<T>(items: T[], limit: number, fn: (item: T) => Promise<void>) {
  let next = 0;
  await Promise.all(Array.from({ length: Math.min(limit, items.length) }, async () => {
    while (next < items.length) await fn(items[next++]);
  }));
}

export default function LabelDrafts() {
  const { me, toast } = useAdmin();
  const canEdit = !!me.can.catalog_edit;
  const [show, setShow] = useState<Show>('empty');
  const list = useAdminApi<LabelProductList>(`/admin/label-drafts/?show=${show}`);
  const [rows, setRows] = useState<LabelProductRow[]>([]);
  const [reading, setReading] = useState<Set<number>>(new Set());
  const [errors, setErrors] = useState<Record<number, string>>({});
  const [progress, setProgress] = useState('');
  const [mode, setMode] = useState<Mode>('replace');
  const [busy, setBusy] = useState(false);

  useEffect(() => { if (list.data) setRows(list.data.results); }, [list.data]);
  const sel = useSelection(canEdit ? rows.map((r) => r.id) : []);
  const vision = !!list.data?.vision_enabled;
  const replaceRow = useCallback((row: LabelProductRow) => setRows((cur) => cur.map((r) => (r.id === row.id ? row : r))), []);

  const generate = async (targets: LabelProductRow[]) => {
    if (!targets.length) return;
    setReading((s) => new Set([...s, ...targets.map((t) => t.id)]));
    let done = 0;
    let ok = 0;
    setProgress(`Lendo os rótulos: 0 de ${targets.length}`);
    await pool(targets, 3, async (t) => {
      try {
        replaceRow(await adminApi.post<LabelProductRow>('/label-drafts/generate/', { product: t.id }));
        setErrors((e) => { const n = { ...e }; delete n[t.id]; return n; });
        ok += 1;
      } catch (err) {
        setErrors((e) => ({ ...e, [t.id]: errorMessage(err) }));
      } finally {
        done += 1;
        setProgress(`Lendo os rótulos: ${done} de ${targets.length}`);
        setReading((s) => { const n = new Set(s); n.delete(t.id); return n; });
      }
    });
    setProgress('');
    toast(ok === targets.length ? `Textos sugeridos: ${ok}. Revise e aplique.` : `Textos sugeridos: ${ok} de ${targets.length}. Veja o aviso nos outros.`, ok === targets.length ? 'ok' : 'error');
  };

  const apply = async (drafts: number[]) => {
    setBusy(true);
    try {
      const out = await adminApi.post<LabelApplyResult>('/label-drafts/apply/', { ids: drafts, mode });
      toast(out.failed ? `Aplicados: ${out.applied}. ${out.failed} não foram.` : `Aplicados: ${out.applied}. O texto já está na loja.`, out.failed ? 'error' : 'ok');
      sel.clear();
      list.reload();
    } catch (err) {
      toast(errorMessage(err), 'error');
    } finally {
      setBusy(false);
    }
  };

  const discard = async (drafts: number[]) => {
    setBusy(true);
    try {
      const out = await adminApi.post<{ discarded: number }>('/label-drafts/discard/', { ids: drafts });
      toast(`Sugestões descartadas: ${out.discarded}`);
      sel.clear();
      list.reload();
    } catch (err) {
      toast(errorMessage(err), 'error');
    } finally {
      setBusy(false);
    }
  };

  const selected = rows.filter((r) => sel.has(r.id));
  const withDraft = selected.filter((r) => r.draft).map((r) => r.draft!.id);
  const toRead = selected.filter((r) => !reading.has(r.id));

  return (
    <div>
      <PageHeader title="Descrições pelo rótulo"
        subtitle={<>A IA lê as fotos de cada produto (frente e verso da embalagem) e escreve marca, resumo, descrição com ingredientes e modo de usar, e conservação. Você revisa, ajusta e aplica vários de uma vez. As fotos entram pelo <Link to="/admin/produtos/fotos">Importar fotos</Link>.</>} />

      {list.data && !vision && (
        <Card className="adm-section">
          <EmptyState title="Leitura pela IA desligada">
            Para ligar, coloque a chave ANTHROPIC_API_KEY no servidor (passo a passo em docs/importador-fotos.md). Enquanto isso, dá para ver aqui quais produtos estão sem descrição.
          </EmptyState>
        </Card>
      )}

      <div className="adm-row" style={{ gap: '.4rem', margin: '0 0 .6rem' }}>
        {(['empty', 'draft', 'all'] as Show[]).map((s) => (
          <Btn key={s} size="sm" variant={show === s ? 'primary' : 'ghost'} onClick={() => { setShow(s); sel.clear(); }}>
            {s === 'empty' ? 'Sem descrição' : s === 'draft' ? 'Sugestões para revisar' : 'Todos com foto'}{list.data ? ` (${list.data.counts[s]})` : ''}
          </Btn>
        ))}
        {progress && <span className="adm-row adm-muted" aria-live="polite"><span className="adm-spin" /> {progress}</span>}
      </div>

      {list.error ? <ErrorBox error={list.error} retry={list.reload} /> : !list.data ? <Loading /> : rows.length === 0 ? (
        <Card className="adm-section"><EmptyState title={show === 'draft' ? 'Nenhuma sugestão esperando revisão' : show === 'empty' ? 'Todos os produtos com foto já têm descrição' : 'Nenhum produto com foto'}>
          Produtos sem foto não aparecem aqui: publique as fotos do rótulo pelo Importar fotos.
        </EmptyState></Card>
      ) : (
        <>
          {canEdit && (
            <>
              <BulkBar sel={sel}>
                {vision && <Btn size="sm" disabled={!toRead.length} onClick={() => generate(toRead)}>Ler rótulo de {toRead.length}</Btn>}
                <label className="adm-row adm-cell-sub">
                  Aplicar
                  <select value={mode} aria-label="Como aplicar" onChange={(e) => setMode(e.target.value as Mode)}>
                    <option value="replace">trocando o texto atual</option>
                    <option value="empty">só nos campos vazios</option>
                  </select>
                </label>
                <Btn size="sm" variant="primary" busy={busy} disabled={!withDraft.length} onClick={() => apply(withDraft)}>
                  Aplicar {withDraft.length} texto{withDraft.length === 1 ? '' : 's'}
                </Btn>
                <Btn size="sm" variant="danger" disabled={busy || !withDraft.length} onClick={() => discard(withDraft)}>Descartar sugestões</Btn>
              </BulkBar>
              <label className="adm-row adm-muted" style={{ marginBottom: '.6rem' }}><SelectAllBox sel={sel} /> Selecionar todos ({rows.length})</label>
            </>
          )}
          <div className="adm-label-list">
            {rows.map((r) => (
              <LabelRow key={r.id} row={r} sel={sel} canEdit={canEdit} vision={vision} reading={reading.has(r.id)} error={errors[r.id]}
                onGenerate={() => generate([r])} onApply={() => r.draft && apply([r.draft.id])}
                onDraft={(d) => replaceRow({ ...r, draft: d })} busy={busy} />
            ))}
          </div>
        </>
      )}
    </div>
  );
}

function LabelRow({ row, sel, canEdit, vision, reading, error, onGenerate, onApply, onDraft, busy }: {
  row: LabelProductRow; sel: ReturnType<typeof useSelection>; canEdit: boolean; vision: boolean; reading: boolean; error?: string;
  onGenerate: () => void; onApply: () => void; onDraft: (d: LabelDraftRow) => void; busy: boolean;
}) {
  const { toast } = useAdmin();
  const d = row.draft;
  const save = async (field: keyof LabelTexts, value: string) => {
    if (!d || d[field] === value) return;
    try {
      onDraft(await adminApi.patch<LabelDraftRow>(`/label-drafts/${d.id}/`, { [field]: value }));
    } catch (err) {
      toast(errorMessage(err), 'error');
    }
  };
  return (
    <Card className={`adm-label-row ${sel.has(row.id) ? 'is-selected' : ''}`}>
      <div className="adm-label-row__head">
        {canEdit && <SelectBox sel={sel} id={row.id} label={row.name} />}
        <div>
          <strong>{row.name}</strong>
          <p className="adm-cell-sub">{[row.category, row.codes.join(', '), row.is_active ? '' : 'arquivado'].filter(Boolean).join(' · ')}</p>
        </div>
        <span className="adm-spacer" />
        {d ? <Badge tone="warn">Sugestão para revisar</Badge> : !row.current.description ? <Badge tone="danger">Sem descrição</Badge> : <Badge tone="ok">Com descrição</Badge>}
        {canEdit && vision && <Btn size="sm" busy={reading} onClick={onGenerate}>{d ? 'Ler de novo' : 'Ler rótulo'}</Btn>}
        {canEdit && d && <Btn size="sm" variant="primary" disabled={busy} onClick={onApply}>Aplicar</Btn>}
      </div>
      <div className="adm-label-row__photos">
        {row.photos.map((u) => <a key={u} href={u} target="_blank" rel="noreferrer"><img src={u} alt="" loading="lazy" /></a>)}
      </div>
      {error && <p className="adm-photo-card__error" role="alert">{error}</p>}
      {d?.missing && <p className="adm-warnline">Faltou ler: {d.missing}</p>}
      <div className={`adm-label-row__cols ${d ? '' : 'is-single'}`}>
        <div>
          <h3>Hoje no cadastro</h3>
          {ORDER.map((f) => (
            <div key={f} className="adm-label-field">
              <span>{LABELS[f]}</span>
              {row.current[f] ? <p>{row.current[f]}</p> : <p className="adm-muted">vazio</p>}
            </div>
          ))}
        </div>
        {d && (
          <div>
            <h3>Lido no rótulo <small className="adm-cell-sub">({d.photos_used} foto{d.photos_used === 1 ? '' : 's'}, edite se precisar)</small></h3>
            {ORDER.map((f) => (
              <label key={`${d.id}-${f}`} className="adm-label-field">
                <span>{LABELS[f]}</span>
                {f === 'description' || f === 'conservation'
                  ? <textarea defaultValue={d[f]} rows={f === 'description' ? 8 : 2} disabled={!canEdit} onBlur={(e) => save(f, e.target.value)} />
                  : <input defaultValue={d[f]} maxLength={f === 'brand' ? 80 : 200} disabled={!canEdit} onBlur={(e) => save(f, e.target.value)} />}
              </label>
            ))}
          </div>
        )}
      </div>
    </Card>
  );
}
