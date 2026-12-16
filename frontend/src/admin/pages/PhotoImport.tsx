/**
 * Produtos › Importar fotos: envia várias fotos de uma vez, o sistema sugere o produto de cada uma (EAN/SKU no nome
 * do arquivo, código de barras na foto, nome parecido ou rótulo lido pela IA), a equipe confere e publica em lote.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { errorMessage } from '../../lib/useApi';
import {
  adminApi, uploadPhotoImports, useAdminApi,
  type PhotoCatalogItem, type PhotoImportList, type PhotoImportRow, type PhotoPublishResult,
} from '../api';
import { readProductCodes, shrinkPhoto } from '../photoPrep';
import {
  Badge, Btn, BulkBar, Card, EmptyState, ErrorBox, Loading, PageHeader, SelectAllBox, SelectBox,
  fmt, useAdmin, useSelection,
} from '../ui';

type Mode = 'first' | 'last' | 'replace';
type Filter = 'all' | 'safe' | 'check' | 'none';

const MODES: { value: Mode; label: string; hint: string }[] = [
  { value: 'first', label: 'Como foto principal', hint: 'Entram na frente das fotos que o produto já tem.' },
  { value: 'last', label: 'Depois das fotos atuais', hint: 'A foto principal do produto não muda.' },
  { value: 'replace', label: 'Substituindo as atuais', hint: 'As fotos atuais do produto saem e ficam só as novas.' },
];

const norm = (s: string) => s.normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase();

function tone(row: PhotoImportRow, confident: number): 'ok' | 'warn' | 'danger' {
  if (!row.product) return 'danger';
  if (row.source === 'manual' || row.confidence >= confident) return 'ok';
  return 'warn';
}

/** Roda `fn` em cada item com no máximo `limit` ao mesmo tempo. */
async function pool<T>(items: T[], limit: number, fn: (item: T, index: number) => Promise<void>) {
  let next = 0;
  const workers = Array.from({ length: Math.min(limit, items.length) }, async () => {
    while (next < items.length) {
      const i = next++;
      await fn(items[i], i);
    }
  });
  await Promise.all(workers);
}

export default function PhotoImport() {
  const { me, toast } = useAdmin();
  const canEdit = !!me.can.catalog_edit;
  const [tab, setTab] = useState<'pending' | 'published'>('pending');
  const list = useAdminApi<PhotoImportList>(`/admin/photo-imports/?status=${tab}`);
  const catalog = useAdminApi<{ results: PhotoCatalogItem[] }>('/admin/photo-imports/catalog/');
  const [rows, setRows] = useState<PhotoImportRow[]>([]);
  const [filter, setFilter] = useState<Filter>('all');
  const [mode, setMode] = useState<Mode>('first');
  const [errors, setErrors] = useState<Record<number, string>>({});
  const [progress, setProgress] = useState<string>('');
  const [reading, setReading] = useState<Set<number>>(new Set());
  const [busy, setBusy] = useState(false);
  const [drag, setDrag] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const confident = list.data?.confident ?? 90;

  useEffect(() => { if (list.data) setRows(list.data.results); }, [list.data]);

  const shown = useMemo(() => rows.filter((r) => {
    if (filter === 'safe') return tone(r, confident) === 'ok';
    if (filter === 'check') return tone(r, confident) === 'warn';
    if (filter === 'none') return !r.product;
    return true;
  }), [rows, filter, confident]);
  const sel = useSelection(canEdit && tab === 'pending' ? shown.map((r) => r.id) : []);
  const perProduct = useMemo(() => {
    const m: Record<number, number> = {};
    rows.forEach((r) => { if (r.product) m[r.product.id] = (m[r.product.id] || 0) + 1; });
    return m;
  }, [rows]);
  const count = (f: Filter) => rows.filter((r) => (f === 'safe' ? tone(r, confident) === 'ok' : f === 'check' ? tone(r, confident) === 'warn' : f === 'none' ? !r.product : true)).length;

  const replaceRow = useCallback((row: PhotoImportRow) => setRows((cur) => cur.map((r) => (r.id === row.id ? row : r))), []);

  /** Lê o rótulo pela IA das fotos sem sugestão segura (3 por vez). */
  const identify = useCallback(async (targets: PhotoImportRow[]) => {
    if (!targets.length) return;
    setReading((s) => new Set([...s, ...targets.map((t) => t.id)]));
    let done = 0;
    setProgress(`Lendo os rótulos: 0 de ${targets.length}`);
    await pool(targets, 3, async (t) => {
      try {
        replaceRow(await adminApi.post<PhotoImportRow>(`/photo-imports/${t.id}/identify/`));
      } catch (err) {
        setErrors((e) => ({ ...e, [t.id]: errorMessage(err) }));
      } finally {
        done += 1;
        setProgress(`Lendo os rótulos: ${done} de ${targets.length}`);
        setReading((s) => { const n = new Set(s); n.delete(t.id); return n; });
      }
    });
    setProgress('');
  }, [replaceRow]);

  const send = async (files: File[]) => {
    const images = files.filter((f) => f.type.startsWith('image/') || /\.(jpe?g|png|webp)$/i.test(f.name));
    if (!images.length) { toast('Escolha arquivos de imagem (JPG, PNG ou WebP).', 'error'); return; }
    if (images.length < files.length) toast(`${files.length - images.length} arquivo(s) não são imagens e ficaram de fora.`, 'error');
    setTab('pending');
    setBusy(true);
    const created: number[] = [];
    const skipped: string[] = [];
    let done = 0;
    try {
      await pool(images, 2, async (file) => {
        try {
          const codes = await readProductCodes(file);
          const small = await shrinkPhoto(file);
          const res = await uploadPhotoImports([small], codes.length ? { 0: codes } : {});
          created.push(...res.created);
          skipped.push(...res.skipped.map((s) => `${file.name}: ${s.reason}`));
        } catch (err) {
          skipped.push(`${file.name}: ${errorMessage(err)}`);
        } finally {
          done += 1;
          setProgress(`Enviando e procurando o produto: ${done} de ${images.length}`);
        }
      });
    } finally {
      setBusy(false);
      setProgress('');
    }
    if (created.length) toast(`${created.length} foto${created.length > 1 ? 's' : ''} na lista para revisar`);
    if (skipped.length) toast(`${skipped.length} ficaram de fora. ${skipped.slice(0, 3).join(' · ')}`, 'error');
    const fresh = await adminApi.get<PhotoImportList>('/photo-imports/?status=pending').catch(() => null);
    if (!fresh) { list.reload(); return; }
    list.setData(fresh);
    if (fresh.vision_enabled) {
      await identify(fresh.results.filter((r) => created.includes(r.id) && r.confidence < fresh.confident && !r.vision_status));
    }
  };

  const choose = async (row: PhotoImportRow, productId: number | null) => {
    try {
      replaceRow(await adminApi.patch<PhotoImportRow>(`/photo-imports/${row.id}/`, { product: productId }));
      setErrors((e) => { const n = { ...e }; delete n[row.id]; return n; });
    } catch (err) {
      toast(errorMessage(err), 'error');
    }
  };

  const publish = async (ids: number[]) => {
    setBusy(true);
    try {
      const out = await adminApi.post<PhotoPublishResult>('/photo-imports/publish/', { ids, mode });
      const errs: Record<number, string> = {};
      out.results.forEach((r) => { if (!r.ok && r.error) errs[r.id] = r.error; });
      setErrors(errs);
      if (out.failed) {
        toast(`Publicadas: ${out.published} de ${ids.length}. ${out.failed} não foram (veja o aviso em cada foto).`, 'error');
      } else {
        toast(`Publicadas: ${out.published}. Já aparecem na loja. Para escrever a descrição pelo rótulo, vá em Descrições pelo rótulo.`);
      }
      sel.clear();
      list.reload();
      catalog.reload();
    } catch (err) {
      toast(errorMessage(err), 'error');
    } finally {
      setBusy(false);
    }
  };

  const discard = async (ids: number[]) => {
    setBusy(true);
    try {
      const out = await adminApi.post<{ discarded: number }>('/photo-imports/discard/', { ids });
      toast(`Descartadas: ${out.discarded}`);
      sel.clear();
      list.reload();
    } catch (err) {
      toast(errorMessage(err), 'error');
    } finally {
      setBusy(false);
    }
  };

  const selectedRows = rows.filter((r) => sel.has(r.id));
  const readyCount = selectedRows.filter((r) => r.product).length;
  const visionTargets = selectedRows.filter((r) => !reading.has(r.id));

  return (
    <div>
      <PageHeader title="Importar fotos"
        subtitle="Envie as fotos dos produtos de uma vez. O sistema procura o produto de cada foto; você confere, corrige o que precisar, marca várias e publica." />

      {canEdit && (
        <Card className="adm-section">
          <div className={`adm-dropzone ${drag ? 'is-over' : ''}`} role="button" tabIndex={0}
            onClick={() => !busy && input.current?.click()}
            onKeyDown={(e) => { if ((e.key === 'Enter' || e.key === ' ') && !busy) input.current?.click(); }}
            onDragOver={(e) => { e.preventDefault(); setDrag(true); }} onDragLeave={() => setDrag(false)}
            onDrop={(e) => { e.preventDefault(); setDrag(false); if (!busy) send(Array.from(e.dataTransfer.files)); }}>
            <strong>{busy ? 'Enviando…' : 'Arraste as fotos aqui ou clique para escolher'}</strong>
            <span>JPG, PNG ou WebP, até 60 por vez. Foto grande de celular é reduzida antes de enviar.</span>
            <input ref={input} type="file" accept="image/jpeg,image/png,image/webp" multiple hidden
              onChange={(e) => { const f = Array.from(e.target.files || []); e.target.value = ''; if (f.length) send(f); }} />
          </div>
          <ul className="adm-tips">
            <li><b>Acerta na hora:</b> nome do arquivo com o SKU ou o EAN (ex.: <code>PV-012.jpg</code>, <code>7891234567895-frente.jpg</code>) ou o código de barras à mostra na foto.</li>
            <li><b>Também ajuda:</b> nome do arquivo com o nome do produto (ex.: <code>biscoito-de-frango.jpg</code>).</li>
            <li>{list.data?.vision_enabled
              ? <><b>Leitura do rótulo pela IA ligada:</b> fotos com nome de câmera (IMG_1234) são lidas pela embalagem.</>
              : <><b>Leitura do rótulo pela IA desligada.</b> Fotos com nome de câmera (IMG_1234) ficam sem sugestão e você escolhe o produto. Para ligar, veja docs/importador-fotos.md.</>}</li>
          </ul>
          {progress && <p className="adm-row adm-muted" aria-live="polite"><span className="adm-spin" /> {progress}</p>}
        </Card>
      )}

      <div className="adm-row" style={{ gap: '.4rem', margin: '1rem 0 .6rem' }}>
        <Btn size="sm" variant={tab === 'pending' ? 'primary' : 'ghost'} onClick={() => { setTab('pending'); sel.clear(); }}>
          Para revisar{list.data ? ` (${list.data.counts.pending})` : ''}
        </Btn>
        <Btn size="sm" variant={tab === 'published' ? 'primary' : 'ghost'} onClick={() => { setTab('published'); sel.clear(); }}>
          Publicadas{list.data ? ` (${list.data.counts.published})` : ''}
        </Btn>
        {tab === 'pending' && rows.length > 0 && <>
          <span className="adm-spacer" />
          <select value={filter} aria-label="Mostrar" onChange={(e) => { setFilter(e.target.value as Filter); sel.clear(); }}>
            <option value="all">Todas ({count('all')})</option>
            <option value="safe">Prontas para publicar ({count('safe')})</option>
            <option value="check">Para conferir ({count('check')})</option>
            <option value="none">Sem produto ({count('none')})</option>
          </select>
        </>}
      </div>

      {list.error ? <ErrorBox error={list.error} retry={list.reload} /> : !list.data ? <Loading /> : rows.length === 0 ? (
        <Card className="adm-section"><EmptyState title={tab === 'pending' ? 'Nenhuma foto para revisar' : 'Nenhuma foto publicada por aqui ainda'}>
          {tab === 'pending' ? 'Envie fotos acima e elas aparecem aqui com o produto sugerido.' : 'As fotos publicadas pelo importador aparecem aqui.'}
        </EmptyState></Card>
      ) : (
        <>
          {tab === 'pending' && canEdit && (
            <>
              <BulkBar sel={sel}>
                <label className="adm-row adm-cell-sub" title={MODES.find((m) => m.value === mode)?.hint}>
                  Entram
                  <select value={mode} aria-label="Como as fotos entram na galeria" onChange={(e) => setMode(e.target.value as Mode)}>
                    {MODES.map((m) => <option key={m.value} value={m.value}>{m.label.toLowerCase()}</option>)}
                  </select>
                </label>
                <Btn size="sm" variant="primary" busy={busy} disabled={!readyCount}
                  onClick={() => publish(selectedRows.filter((r) => r.product).map((r) => r.id))}>
                  Publicar {readyCount} foto{readyCount === 1 ? '' : 's'}
                </Btn>
                {list.data.vision_enabled && <Btn size="sm" disabled={busy || !visionTargets.length} onClick={() => identify(visionTargets)}>Ler rótulo com IA</Btn>}
                <Btn size="sm" variant="danger" disabled={busy} onClick={() => discard(sel.selected)}>Descartar</Btn>
              </BulkBar>
              {mode === 'replace' && sel.selected.length > 0 && (
                <p className="adm-warnline">Substituir apaga as fotos que esses produtos têm hoje e deixa só as novas.</p>
              )}
              <div className="adm-row" style={{ marginBottom: '.6rem' }}>
                <label className="adm-row adm-muted"><SelectAllBox sel={sel} /> Selecionar todas ({shown.length})</label>
                <Btn size="sm" variant="ghost" onClick={() => sel.setMany(shown.filter((r) => tone(r, confident) === 'ok').map((r) => r.id), true)}>
                  Marcar as prontas para publicar
                </Btn>
              </div>
            </>
          )}
          <div className="adm-photo-grid">
            {shown.map((r) => (
              <PhotoCard key={r.id} row={r} tab={tab} canEdit={canEdit} sel={sel} confident={confident}
                maxPerProduct={list.data!.max_per_product} sameProduct={r.product ? perProduct[r.product.id] : 0}
                reading={reading.has(r.id)} error={errors[r.id]} catalog={catalog.data?.results || []}
                onChoose={(id) => choose(r, id)} onPublish={() => publish([r.id])} busy={busy} />
            ))}
          </div>
        </>
      )}
    </div>
  );
}

function PhotoCard({ row, tab, canEdit, sel, confident, maxPerProduct, sameProduct, reading, error, catalog, onChoose, onPublish, busy }: {
  row: PhotoImportRow; tab: 'pending' | 'published'; canEdit: boolean; sel: ReturnType<typeof useSelection>; confident: number;
  maxPerProduct: number; sameProduct: number; reading: boolean; error?: string; catalog: PhotoCatalogItem[];
  onChoose: (id: number | null) => void; onPublish: () => void; busy: boolean;
}) {
  const [picking, setPicking] = useState(false);
  const t = tone(row, confident);
  const pending = tab === 'pending';
  return (
    <article className={`adm-photo-card adm-photo-card--${pending ? t : 'ok'} ${sel.has(row.id) ? 'is-selected' : ''}`}>
      <div className="adm-photo-card__img">
        <img src={row.url} alt={row.file} loading="lazy" />
        {pending && canEdit && <span className="adm-photo-card__check"><SelectBox sel={sel} id={row.id} label={row.file} /></span>}
        {reading && <span className="adm-photo-card__reading"><span className="adm-spin" /> lendo o rótulo…</span>}
      </div>
      <div className="adm-photo-card__body">
        <p className="adm-cell-sub adm-photo-card__file" title={row.file}>{row.file}</p>
        {row.product ? (
          <div className="adm-photo-card__product">
            {row.product.picture ? <img src={row.product.picture} alt="" /> : <span className="adm-photo-card__noimg">sem foto</span>}
            <div>
              <strong>{row.product.name}</strong>
              <p className="adm-cell-sub">
                {row.product.brand ? `${row.product.brand} · ` : ''}tem {row.product.photos} de {maxPerProduct} fotos
                {!row.product.is_active && ' · arquivado'}
              </p>
            </div>
          </div>
        ) : (
          <p className="adm-photo-card__none">{reading ? 'Procurando o produto…' : 'Sem produto. Escolha abaixo.'}</p>
        )}
        <div className="adm-row" style={{ gap: '.3rem' }}>
          {pending ? (
            <Badge tone={t}>{!row.product ? 'Sem sugestão' : row.source === 'manual' ? 'Escolhido por você' : `${row.source_label} · ${row.confidence}%`}</Badge>
          ) : <Badge tone="ok">Publicada {row.published_at ? fmt.date(row.published_at) : ''}</Badge>}
          {pending && sameProduct > 1 && <Badge tone="info">{sameProduct} fotos deste produto</Badge>}
          {row.codes.length > 0 && <Badge>EAN {row.codes[0]}</Badge>}
        </div>
        {row.note && row.source !== 'manual' && <p className="adm-cell-sub">{row.note}</p>}
        {row.vision_status === 'failed' && pending && <p className="adm-cell-sub">A leitura do rótulo não respondeu. Dá para tentar de novo marcando a foto.</p>}
        {error && <p className="adm-photo-card__error" role="alert">{error}</p>}
        {pending && canEdit && !picking && row.alternatives.filter((a) => a.id !== row.product?.id).length > 0 && (
          <div className="adm-photo-card__alts">
            <span className="adm-cell-sub">Pode ser:</span>
            {row.alternatives.filter((a) => a.id !== row.product?.id).slice(0, 3).map((a) => (
              <button key={a.id} type="button" className="adm-linkbtn" onClick={() => onChoose(a.id)}>{a.name}</button>
            ))}
          </div>
        )}
        {pending && canEdit && (picking ? (
          <ProductSearch catalog={catalog} onPick={(id) => { setPicking(false); onChoose(id); }} onCancel={() => setPicking(false)} />
        ) : (
          <div className="adm-row" style={{ gap: '.3rem' }}>
            <Btn size="sm" variant="ghost" onClick={() => setPicking(true)}>{row.product ? 'Trocar produto' : 'Escolher produto'}</Btn>
            {row.product && <Btn size="sm" variant="ghost" onClick={() => onChoose(null)}>Tirar</Btn>}
            <span className="adm-spacer" />
            {row.product && <Btn size="sm" disabled={busy} onClick={onPublish}>Publicar</Btn>}
          </div>
        ))}
      </div>
    </article>
  );
}

function ProductSearch({ catalog, onPick, onCancel }: { catalog: PhotoCatalogItem[]; onPick: (id: number) => void; onCancel: () => void }) {
  const [q, setQ] = useState('');
  const found = useMemo(() => {
    const words = norm(q).split(/\s+/).filter(Boolean);
    if (!words.length) return catalog.slice(0, 8);
    return catalog.filter((p) => {
      const hay = norm([p.name, p.brand, ...p.codes, ...p.gtins, ...p.variants].join(' '));
      return words.every((w) => hay.includes(w));
    }).slice(0, 8);
  }, [q, catalog]);
  return (
    <div className="adm-photo-search">
      <input autoFocus value={q} placeholder="Nome, marca, SKU ou EAN" aria-label="Buscar produto"
        onChange={(e) => setQ(e.target.value)} onKeyDown={(e) => { if (e.key === 'Escape') onCancel(); if (e.key === 'Enter' && found[0]) onPick(found[0].id); }} />
      <ul>
        {found.map((p) => (
          <li key={p.id}>
            <button type="button" onClick={() => onPick(p.id)}>
              {p.picture ? <img src={p.picture} alt="" /> : <span className="adm-photo-card__noimg" />}
              <span><strong>{p.name}</strong><small>{[p.brand, p.codes.join(', '), p.is_active ? '' : 'arquivado'].filter(Boolean).join(' · ')}</small></span>
            </button>
          </li>
        ))}
        {!found.length && <li className="adm-cell-sub" style={{ padding: '.4rem' }}>Nenhum produto com esse nome ou código.</li>}
      </ul>
      <Btn size="sm" variant="ghost" onClick={onCancel}>Cancelar</Btn>
    </div>
  );
}
