import { useEffect, useMemo, useState } from 'react';
import { adminApi, type AdminCommunityList, type AdminCommunityMedia, uploadCommunityMedia, useAdminApi } from '../api';
import { AUTO_FRAMING, FramedImage, FramingEditor, framingFields, type Framing } from '../../components/Framing';
import { Badge, BulkBar, Btn, Card, Drawer, EmptyState, ErrorBox, Field, fmt, Loading, PageHeader, SelectAllBox, SelectBox, useAction, useAdmin, useBulk, useSelection } from '../ui';

const LIST = '/admin/community-media/';

/** Miniatura em polaroid, igual ao carrossel da loja. */
function Thumb({ m }: { m: AdminCommunityMedia }) {
  const src = m.kind === 'video' ? m.poster_url : m.url;
  return (
    <div className="adm-moment__thumb">
      {m.processing === 'processing' ? <span className="adm-moment__wait"><span className="adm-spin" /> Comprimindo o vídeo…</span>
        : m.processing === 'failed' ? <span className="adm-moment__wait">Vídeo com problema</span>
          : m.kind === 'video' && !src ? <video src={m.url} muted playsInline preload="metadata" />
            : <div className="adm-moment__pic"><FramedImage media={m} src={src} alt="" loading="lazy" /></div>}
      {m.kind === 'video' && <span className="adm-moment__kind">▶ vídeo{m.duration_seconds ? ` · ${Math.round(Number(m.duration_seconds))} s` : ''}</span>}
    </div>
  );
}

function who(m: AdminCommunityMedia) {
  return m.credit || m.dog_name || m.customer_name || 'Sem assinatura';
}

function useCommunity() {
  const list = useAdminApi<AdminCommunityList>(LIST);
  const processing = list.data?.items.some((m) => m.processing === 'processing');
  useEffect(() => {
    if (!processing) return;
    const t = window.setInterval(() => list.reload(), 5000);
    return () => window.clearInterval(t);
  }, [processing, list.reload]); // eslint-disable-line react-hooks/exhaustive-deps
  return list;
}

/** Aba "Carrossel da loja": o que aparece na faixa "É sobre viver junto" da home. */
export function CommunityCarouselAdmin() {
  const { me } = useAdmin();
  const canEdit = me.can.marketing_edit;
  const list = useCommunity();
  const { busy, run } = useAction();
  const [sending, setSending] = useState(false);
  const [editing, setEditing] = useState<AdminCommunityMedia | null>(null);
  const items = useMemo(() => list.data?.items || [], [list.data]);
  const inStore = items.filter((m) => m.status === 'approved' && m.show_in_store).sort((a, b) => a.position - b.position);
  const outside = items.filter((m) => m.status === 'approved' && !m.show_in_store);

  const move = (from: number, to: number) => {
    const ids = inStore.map((m) => m.id);
    const [moved] = ids.splice(from, 1);
    ids.splice(to, 0, moved);
    run(async () => list.setData(await adminApi.post<AdminCommunityList>('/community-media/order/', { ids })), 'Ordem atualizada');
  };
  const patch = (m: AdminCommunityMedia, body: Partial<AdminCommunityMedia>, msg: string) =>
    run(async () => { await adminApi.patch(`/community-media/${m.id}/`, body); await list.reload(); }, msg);
  const remove = (m: AdminCommunityMedia) => {
    if (!window.confirm(`Excluir de vez ${m.kind === 'video' ? 'este vídeo' : 'esta foto'} de ${who(m)}?`)) return;
    run(async () => { await adminApi.del(`/community-media/${m.id}/`); await list.reload(); }, 'Excluído');
  };
  const retry = (m: AdminCommunityMedia) => run(async () => { await adminApi.post(`/community-media/${m.id}/retry/`); await list.reload(); }, 'Comprimindo de novo');

  const card = (m: AdminCommunityMedia, i: number | null) => (
    <div key={m.id} className={`adm-moment ${m.in_store || i === null ? '' : 'is-off'}`}>
      <Thumb m={m} />
      <div className="adm-moment__info">
        <div className="adm-row" style={{ gap: '.4rem' }}>
          {i !== null && <span className="adm-banner-card__pos">{i + 1}</span>}
          <strong>{who(m)}</strong>
        </div>
        {m.caption && <p className="adm-cell-sub">{m.caption}</p>}
        <p className="adm-cell-sub">{m.source_label}{m.consent_social ? ' · pode usar nas redes' : ''} · {fmt.date(m.created_at)}</p>
        {i !== null && !m.in_store && m.processing === 'ready' && <Badge tone="warn">Não aparece</Badge>}
        {m.processing === 'processing' && <Badge tone="info">Comprimindo</Badge>}
        {m.processing === 'failed' && <p className="adm-cell-sub" style={{ color: 'var(--a-danger)' }}>{m.processing_error}</p>}
        {canEdit && (
          <div className="adm-row adm-moment__actions">
            {i !== null ? (
              <>
                <Btn size="sm" variant="ghost" disabled={busy || i === 0} onClick={() => move(i, i - 1)} aria-label="Mostrar antes" title="Mostrar antes">↑</Btn>
                <Btn size="sm" variant="ghost" disabled={busy || i === inStore.length - 1} onClick={() => move(i, i + 1)} aria-label="Mostrar depois" title="Mostrar depois">↓</Btn>
                <Btn size="sm" onClick={() => patch(m, { show_in_store: false }, 'Saiu do carrossel')} disabled={busy}>Tirar da loja</Btn>
              </>
            ) : (
              <Btn size="sm" onClick={() => patch(m, { show_in_store: true }, 'Entrou no carrossel')} disabled={busy || !m.consent_store}
                title={m.consent_store ? undefined : 'Sem autorização de uso na loja'}>Pôr na loja</Btn>
            )}
            <Btn size="sm" onClick={() => setEditing(m)}>Editar</Btn>
            {m.processing === 'failed' && <Btn size="sm" onClick={() => retry(m)} disabled={busy}>Tentar de novo</Btn>}
            <Btn size="sm" variant="danger" onClick={() => remove(m)} disabled={busy}>Excluir</Btn>
          </div>
        )}
      </div>
    </div>
  );

  return (
    <div>
      <PageHeader title="Fotos da Vila na loja"
        subtitle="Fotos e vídeos de assinantes com seus cães, na faixa “É sobre viver junto” da home, em moldura de polaroid. Sem nenhuma no carrossel, a faixa mostra a arte do cãozinho."
        actions={canEdit && <Btn variant="primary" onClick={() => setSending(true)}>Enviar foto ou vídeo</Btn>} />
      {list.error ? <ErrorBox error={list.error} retry={list.reload} /> : !list.data ? <Loading /> : (
        <>
          <Card className="adm-section" title={`No carrossel (${inStore.length})`}
            subtitle={`Aparecem nesta ordem, até ${list.data.limits.store_limit}. A loja passa sozinha a cada 5 segundos; vídeo toca sem som, só quando está na tela, e pausa para quem prefere menos movimento ou economiza dados.`}>
            {inStore.length === 0 ? <EmptyState title="Nenhuma foto no carrossel">Envie a primeira foto ou aprove um envio de assinante.</EmptyState>
              : <div className="adm-moments">{inStore.map((m, i) => card(m, i))}</div>}
          </Card>
          {outside.length > 0 && (
            <Card className="adm-section" title={`Aprovadas fora do carrossel (${outside.length})`} subtitle="Ficam guardadas. Ponha na loja quando quiser.">
              <div className="adm-moments">{outside.map((m) => card(m, null))}</div>
            </Card>
          )}
        </>
      )}
      {sending && list.data && <SendDrawer limits={list.data.limits} onClose={() => setSending(false)} onSent={() => { setSending(false); list.reload(); }} />}
      {editing && <EditDrawer media={editing} onClose={() => setEditing(null)} onSaved={() => { setEditing(null); list.reload(); }} />}
    </div>
  );
}

function SendDrawer({ limits, onClose, onSent }: { limits: AdminCommunityList['limits']; onClose: () => void; onSent: () => void }) {
  const { toast } = useAdmin();
  const [file, setFile] = useState<File | null>(null);
  const [preview, setPreview] = useState('');
  const [credit, setCredit] = useState('');
  const [caption, setCaption] = useState('');
  const [consentStore, setConsentStore] = useState(false);
  const [consentSocial, setConsentSocial] = useState(false);
  const [note, setNote] = useState('');
  const [show, setShow] = useState(true);
  const [progress, setProgress] = useState<number | null>(null);
  const [framing, setFraming] = useState<Framing>(AUTO_FRAMING);
  useEffect(() => {
    setFraming(AUTO_FRAMING);
    if (!file) { setPreview(''); return; }
    const url = URL.createObjectURL(file);
    setPreview(url);
    return () => URL.revokeObjectURL(url);
  }, [file]);
  const isVideo = !!file && (file.type.startsWith('video/') || /\.(mp4|mov|m4v|webm)$/i.test(file.name));
  const tooBig = !!file && file.size > (isVideo ? limits.video_mb : limits.photo_mb) * 1024 * 1024;
  const submit = async () => {
    if (!file) return;
    setProgress(0);
    try {
      await uploadCommunityMedia({ credit, caption, consent_store: consentStore ? '1' : '0', consent_social: consentSocial ? '1' : '0',
        consent_note: note, show_in_store: show ? '1' : '0', ...(isVideo ? {} : framingFields(framing)) }, file, setProgress);
      toast(isVideo ? 'Vídeo enviado. A compressão leva cerca de um minuto.' : 'Foto enviada');
      onSent();
    } catch (err) {
      toast(err instanceof Error ? err.message : 'Não foi possível enviar.', 'error');
      setProgress(null);
    }
  };
  return (
    <Drawer open title="Enviar foto ou vídeo" onClose={onClose}
      footer={<>
        <Btn onClick={onClose} disabled={progress !== null}>Cancelar</Btn>
        <Btn variant="primary" onClick={submit} disabled={!file || !consentStore || tooBig} busy={progress !== null}>
          {progress !== null ? `Enviando… ${progress}%` : 'Enviar'}
        </Btn>
      </>}>
      <div className="adm-form">
        <Field label="Foto ou vídeo" wide
          hint={`Foto até ${limits.photo_mb} MB (reduzimos e tiramos a localização do celular). Vídeo até ${limits.video_mb} MB; usamos os primeiros ${limits.video_seconds} segundos, sem som.`}>
          <input type="file" accept="image/jpeg,image/png,image/webp,video/mp4,video/quicktime,video/webm,.mov,.m4v" onChange={(e) => setFile(e.target.files?.[0] || null)} />
        </Field>
        {preview && (
          <div className="adm-field--wide adm-moment-preview">
            {isVideo ? <video src={preview} muted playsInline controls /> : <FramingEditor key={preview} src={preview} value={framing} onChange={setFraming} />}
            {tooBig && <p className="adm-cell-sub" style={{ color: "var(--a-danger)" }}>Arquivo maior que o limite.</p>}
          </div>
        )}
        <Field label="Assinatura na moldura" hint="Ex.: Thor e Ana. Use só o primeiro nome."><input value={credit} maxLength={60} onChange={(e) => setCredit(e.target.value)} /></Field>
        <Field label="Legenda" hint="Opcional. Ex.: Primeiro passeio na praia."><input value={caption} maxLength={120} onChange={(e) => setCaption(e.target.value)} /></Field>
        <div className="adm-field--wide adm-consent">
          <strong>Autorização de uso de imagem</strong>
          <label className="adm-check"><input type="checkbox" checked={consentStore} onChange={(e) => setConsentStore(e.target.checked)} /> O tutor autorizou usar esta imagem na loja (obrigatório)</label>
          <label className="adm-check"><input type="checkbox" checked={consentSocial} onChange={(e) => setConsentSocial(e.target.checked)} /> Também autorizou usar nas redes sociais</label>
          <Field label="Como a autorização foi dada" hint="Ex.: por WhatsApp em 12/12. Fica registrado para consulta."><input value={note} maxLength={200} onChange={(e) => setNote(e.target.value)} /></Field>
        </div>
        <label className="adm-check adm-field--wide"><input type="checkbox" checked={show} onChange={(e) => setShow(e.target.checked)} /> Já colocar no carrossel da loja</label>
      </div>
    </Drawer>
  );
}

function EditDrawer({ media, onClose, onSaved }: { media: AdminCommunityMedia; onClose: () => void; onSaved: () => void }) {
  const [credit, setCredit] = useState(media.credit);
  const [caption, setCaption] = useState(media.caption);
  const [consentSocial, setConsentSocial] = useState(media.consent_social);
  const [consentStore, setConsentStore] = useState(media.consent_store);
  const [framing, setFraming] = useState<Framing>({ fit: media.fit, focus_x: media.focus_x, focus_y: media.focus_y });
  const frameSrc = media.processing === 'ready' ? (media.kind === 'video' ? media.poster_url : media.url) : '';
  const { busy, run } = useAction();
  const subscriber = media.source === 'subscriber';
  const save = () => run(async () => {
    await adminApi.patch(`/community-media/${media.id}/`, { credit, caption, consent_social: consentSocial, consent_store: consentStore,
      ...framing, ...(consentStore ? {} : { show_in_store: false }) });
    onSaved();
  }, 'Salvo');
  return (
    <Drawer open title="Editar" onClose={onClose}
      footer={<><Btn onClick={onClose}>Cancelar</Btn><Btn variant="primary" onClick={save} busy={busy}>Salvar</Btn></>}>
      <div className="adm-form">
        <div className="adm-field--wide">{frameSrc ? <FramingEditor src={frameSrc} value={framing} onChange={setFraming} /> : <Thumb m={media} />}</div>
        <Field label="Assinatura na moldura"><input value={credit} maxLength={60} onChange={(e) => setCredit(e.target.value)} /></Field>
        <Field label="Legenda"><input value={caption} maxLength={120} onChange={(e) => setCaption(e.target.value)} /></Field>
        <div className="adm-field--wide adm-consent">
          <strong>Autorização de uso de imagem</strong>
          <p className="adm-cell-sub">
            {media.consent_accepted_at ? `Registrada em ${fmt.date(media.consent_accepted_at)} (termo ${media.consent_version || '—'}).` : 'Sem registro de aceite.'}
            {media.consent_note ? ` ${media.consent_note}` : ''}
            {subscriber ? ' Enviada pelo assinante: a equipe pode retirar a autorização a pedido dele, mas não pode dar no lugar dele.' : ''}
          </p>
          <label className="adm-check"><input type="checkbox" checked={consentStore} disabled={subscriber && !media.consent_store} onChange={(e) => setConsentStore(e.target.checked)} /> Pode usar na loja</label>
          <label className="adm-check"><input type="checkbox" checked={consentSocial} disabled={subscriber && !media.consent_social} onChange={(e) => setConsentSocial(e.target.checked)} /> Pode usar nas redes sociais</label>
        </div>
      </div>
    </Drawer>
  );
}

const REASONS = [
  'A foto ficou escura ou desfocada.',
  'O cão não aparece bem na foto.',
  'A foto mostra dados pessoais (endereço, documento ou placa).',
  'A foto mostra crianças sem autorização do responsável.',
  'A foto não segue as regras da comunidade.',
];

type ReviewTab = 'pending' | 'approved' | 'rejected' | 'archived';
const REVIEW_TABS: { id: ReviewTab; label: string }[] = [
  { id: 'pending', label: 'Para aprovar' },
  { id: 'approved', label: 'No Mural da Vila' },
  { id: 'rejected', label: 'Recusadas' },
  { id: 'archived', label: 'Tiradas do mural' },
];

/** Aba "Para aprovar": fila de moderação dos envios dos assinantes pela Minha Vila. */
export function CommunityReview() {
  const { me } = useAdmin();
  const canEdit = me.can.marketing_edit;
  const list = useCommunity();
  const { busy, run } = useAction();
  const [tab, setTab] = useState<ReviewTab>('pending');
  const [rejecting, setRejecting] = useState<number | null>(null);
  const [reason, setReason] = useState(REASONS[0]);
  const [editing, setEditing] = useState<AdminCommunityMedia | null>(null);
  const subs = (list.data?.items || []).filter((m) => m.source === 'subscriber');
  const count = (t: ReviewTab) => subs.filter((m) => m.status === t).length;
  const shown = subs.filter((m) => m.status === tab)
    .sort((a, b) => (tab === 'pending' ? a.created_at.localeCompare(b.created_at) : (b.reviewed_at || '').localeCompare(a.reviewed_at || '')));

  const act = (m: AdminCommunityMedia, path: string, body: object, msg: string) =>
    run(async () => { await adminApi.post(`/community-media/${m.id}/${path}/`, body); setRejecting(null); await list.reload(); }, msg);
  const sel = useSelection(canEdit ? shown.filter((m) => tab === 'approved' || m.processing === 'ready').map((m) => m.id) : []);
  const bulk = useBulk();
  const bulkAct = async (path: string, body: (m: AdminCommunityMedia) => object, done: string, only?: (m: AdminCommunityMedia) => boolean) => {
    const ids = sel.selected.filter((id) => { const m = shown.find((x) => x.id === id); return m && (!only || only(m)); });
    await bulk.run(ids, (id) => adminApi.post(`/community-media/${id}/${path}/`, body(shown.find((x) => x.id === id)!)), done);
    sel.clear();
    await list.reload();
  };

  return (
    <div>
      <PageHeader title="Fotos dos assinantes"
        subtitle="O que os assinantes enviam pela Minha Vila. Aprovada, a foto entra no Mural da Vila (visto só por clientes logados); com a autorização dele, você também pode pôr no carrossel da loja. O assinante recebe e-mail quando você aprova ou recusa." />
      <div className="adm-row" style={{ gap: '.4rem', marginBottom: '1rem', flexWrap: 'wrap' }}>
        {REVIEW_TABS.map((t) => (
          <Btn key={t.id} size="sm" variant={tab === t.id ? 'primary' : 'ghost'} onClick={() => { setTab(t.id); setRejecting(null); }}>
            {t.label}{list.data ? ` (${count(t.id)})` : ''}
          </Btn>
        ))}
      </div>
      {list.error ? <ErrorBox error={list.error} retry={list.reload} /> : !list.data ? <Loading /> : shown.length === 0 ? (
        <Card className="adm-section"><EmptyState title={tab === 'pending' ? 'Nada esperando aprovação' : 'Nada por aqui'}>
          {tab === 'pending' ? 'Quando um assinante enviar uma foto pela Minha Vila, ela aparece aqui.' : 'Nenhum envio nesta situação.'}
        </EmptyState></Card>
      ) : (
        <>
        <BulkBar sel={sel}>
          {tab === 'pending' && <>
            <Btn size="sm" variant="primary" busy={bulk.busy} onClick={() => bulkAct('approve', (m) => ({ show_in_store: m.consent_store }), 'Aprovadas (na loja as que autorizaram)')}>Aprovar (loja quando autorizou)</Btn>
            <Btn size="sm" busy={bulk.busy} onClick={() => bulkAct('approve', () => ({ show_in_store: false }), 'Aprovadas para o mural')}>Aprovar só para o mural</Btn>
          </>}
          {tab === 'approved' && <Btn size="sm" busy={bulk.busy} onClick={() => bulkAct('archive', () => ({}), 'Saíram do mural')}>Tirar do mural</Btn>}
          {(tab === 'archived' || tab === 'rejected') && <Btn size="sm" busy={bulk.busy} onClick={() => bulkAct('approve', () => ({ show_in_store: false }), 'Voltaram para o mural')}>Pôr no mural</Btn>}
        </BulkBar>
        {canEdit && <label className="adm-row adm-muted" style={{ marginBottom: '.5rem' }}><SelectAllBox sel={sel} /> Selecionar todas desta aba</label>}
        <Card className="adm-section"><div className="adm-moments">
          {shown.map((m) => (
            <div key={m.id} className="adm-moment">
              <Thumb m={m} />
              <div className="adm-moment__info">
                <strong>{canEdit && (tab === 'approved' || m.processing === 'ready') && <><SelectBox sel={sel} id={m.id} label={who(m)} />{' '}</>}{who(m)}</strong>
                {m.caption && <p className="adm-cell-sub">“{m.caption}”</p>}
                <p className="adm-cell-sub">{m.customer_name || 'Assinante'}{m.customer_email ? ` · ${m.customer_email}` : ''}</p>
                <p className="adm-cell-sub">Enviada em {fmt.date(m.created_at)}{m.reviewed_at && tab !== 'pending' ? ` · revisada em ${fmt.date(m.reviewed_at)}${m.reviewed_by_name ? ` por ${m.reviewed_by_name}` : ''}` : ''}</p>
                <div className="adm-row" style={{ gap: '.3rem', flexWrap: 'wrap' }}>
                  <Badge tone={m.consent_store ? 'ok' : ''}>{m.consent_store ? 'Autorizou na loja' : 'Só mural'}</Badge>
                  {m.consent_social && <Badge tone="ok">Autorizou nas redes</Badge>}
                  {m.in_store && <Badge tone="info">No carrossel</Badge>}
                  {tab === 'approved' && <Badge>♥ {m.likes ?? 0}</Badge>}
                </div>
                {tab === 'rejected' && m.rejection_reason && <p className="adm-cell-sub">Motivo: {m.rejection_reason}</p>}
                {m.processing === 'failed' && <p className="adm-cell-sub" style={{ color: 'var(--a-danger)' }}>{m.processing_error}</p>}
                {canEdit && rejecting === m.id && (
                  <div className="adm-consent">
                    <strong>Motivo da recusa (vai no e-mail para o assinante)</strong>
                    {REASONS.map((r) => (
                      <label key={r} className="adm-check"><input type="radio" name={`r${m.id}`} checked={reason === r} onChange={() => setReason(r)} /> {r}</label>
                    ))}
                    <input value={reason} maxLength={240} onChange={(e) => setReason(e.target.value)} aria-label="Motivo" />
                    <div className="adm-row" style={{ gap: '.4rem' }}>
                      <Btn size="sm" variant="danger" disabled={busy || !reason.trim()} onClick={() => act(m, 'reject', { reason }, 'Recusada e avisada')}>Recusar e avisar</Btn>
                      <Btn size="sm" variant="ghost" onClick={() => setRejecting(null)}>Cancelar</Btn>
                    </div>
                  </div>
                )}
                {canEdit && rejecting !== m.id && (
                  <div className="adm-row adm-moment__actions">
                    {tab === 'pending' && <>
                      {m.consent_store && <Btn size="sm" variant="primary" disabled={busy || m.processing !== 'ready'} onClick={() => act(m, 'approve', { show_in_store: true }, 'Aprovada, no mural e no carrossel')}>Aprovar e pôr na loja</Btn>}
                      <Btn size="sm" variant={m.consent_store ? undefined : 'primary'} disabled={busy || m.processing !== 'ready'} onClick={() => act(m, 'approve', { show_in_store: false }, 'Aprovada, no mural')}>Aprovar para o mural</Btn>
                      <Btn size="sm" variant="danger" disabled={busy} onClick={() => { setReason(REASONS[0]); setRejecting(m.id); }}>Recusar</Btn>
                    </>}
                    {(tab === 'pending' || tab === 'approved') && m.consent_store && m.processing === 'ready' && <Btn size="sm" disabled={busy} onClick={() => setEditing(m)}>Enquadrar</Btn>}
                    {tab === 'approved' && <Btn size="sm" disabled={busy} onClick={() => act(m, 'archive', {}, 'Saiu do mural')}>Tirar do mural</Btn>}
                    {(tab === 'archived' || tab === 'rejected') && <Btn size="sm" disabled={busy || m.processing !== 'ready'} onClick={() => act(m, 'approve', { show_in_store: false }, 'Voltou para o mural')}>Pôr no mural</Btn>}
                  </div>
                )}
              </div>
            </div>
          ))}
        </div></Card>
        </>
      )}
      {editing && <EditDrawer media={editing} onClose={() => setEditing(null)} onSaved={() => { setEditing(null); list.reload(); }} />}
    </div>
  );
}
