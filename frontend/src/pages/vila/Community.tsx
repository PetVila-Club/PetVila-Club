import { useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { api } from '../../api/client';
import { Alert, Empty, Spinner } from '../../components/common';
import { AUTO_FRAMING, FramingEditor, framingFields, type Framing } from '../../components/Framing';
import { date } from '../../lib/format';
import { errorMessage, useApi } from '../../lib/useApi';

/* Mural da Vila e Minhas fotos: o assinante envia fotos do pet (e dele com o pet), a equipe aprova no /admin e as
   aprovadas aparecem no mural (só clientes logados) e, se ele autorizou e a equipe escolheu, no carrossel da loja. */

interface MuralItem {
  id: number; kind: 'photo' | 'video'; url: string; poster_url: string; caption: string; credit: string;
  dog_name: string | null; likes: number; liked: boolean; mine: boolean; from_team: boolean; created_at: string;
}
interface MyItem {
  id: number; kind: 'photo' | 'video'; url: string; poster_url: string; caption: string; credit: string;
  dog: number | null; dog_name: string | null; status: 'pending' | 'approved' | 'rejected' | 'archived';
  status_label: string; rejection_reason: string; in_store: boolean; consent_store: boolean; consent_social: boolean;
  consent_accepted_at: string | null; processing: 'ready' | 'processing' | 'failed'; processing_error: string;
  likes: number; created_at: string;
}
interface MyList {
  can_send: boolean; consent_version: string; consent_text: string; dogs: { id: number; name: string }[]; items: MyItem[];
}

const TILT = [-2.2, 1.6, -1.1, 2.4, -1.8, 1.2];

/** Foto com moldura de polaroide e fita, no jeito da Vila. */
function Frame({ item, i, children }: { item: Pick<MuralItem, 'kind' | 'url' | 'poster_url' | 'caption' | 'credit'>; i: number; children?: React.ReactNode }) {
  return (
    <figure className="vila-frame" style={{ ['--tilt' as string]: `${TILT[i % TILT.length]}deg` }}>
      <span className="vila-frame__tape" aria-hidden />
      <div className="vila-frame__pic">
        {item.kind === 'video'
          ? <video src={item.url} poster={item.poster_url || undefined} muted loop playsInline controls preload="none" />
          : <img src={item.url} alt={item.caption || item.credit || 'Foto da comunidade'} loading="lazy" />}
      </div>
      <figcaption>
        {item.credit && <strong>{item.credit}</strong>}
        {item.caption && <span>{item.caption}</span>}
      </figcaption>
      {children}
    </figure>
  );
}

export function Mural() {
  const [items, setItems] = useState<MuralItem[] | null>(null);
  const [hasMore, setHasMore] = useState(false);
  const [error, setError] = useState('');
  const [loadingMore, setLoadingMore] = useState(false);

  const load = async (offset = 0) => {
    try {
      const res = await api<{ items: MuralItem[]; has_more: boolean }>(`/community/mural/?offset=${offset}`);
      setItems((prev) => (offset ? [...(prev || []), ...res.items] : res.items));
      setHasMore(res.has_more);
    } catch (err) {
      setError(errorMessage(err));
    }
  };
  useEffect(() => { load(); }, []);

  const toggle = async (item: MuralItem) => {
    const optimistic = { ...item, liked: !item.liked, likes: item.likes + (item.liked ? -1 : 1) };
    setItems((prev) => prev?.map((m) => (m.id === item.id ? optimistic : m)) ?? null);
    try {
      const res = await api<{ likes: number; liked: boolean }>(`/community/mural/${item.id}/like/`, {
        method: item.liked ? 'DELETE' : 'POST',
      });
      setItems((prev) => prev?.map((m) => (m.id === item.id ? { ...m, ...res } : m)) ?? null);
    } catch (err) {
      setItems((prev) => prev?.map((m) => (m.id === item.id ? item : m)) ?? null);
      setError(errorMessage(err));
    }
  };

  if (!items && !error) return <Spinner />;
  return (
    <>
      <div className="list__item">
        <div>
          <h2 style={{ fontSize: 'var(--step-1)' }}>Mural da Vila</h2>
          <p className="small muted">Os cães da Vila e os seus humanos. Só quem tem conta na PetVila vê este mural.</p>
        </div>
        <Link to="/minha-vila/fotos" className="btn btn--sm">Enviar foto</Link>
      </div>
      {error && <Alert tone="error">{error}</Alert>}
      {items && !items.length && (
        <Empty title="O mural está esperando a primeira foto">
          <p>Assinantes do Club podem enviar fotos do cão. Depois que a equipe aprova, elas aparecem aqui.</p>
        </Empty>
      )}
      <div className="vila-wall">
        {items?.map((item, i) => (
          <Frame item={item} i={i} key={item.id}>
            <div className="vila-frame__foot">
              <button type="button" className={`vila-like${item.liked ? ' is-on' : ''}`} onClick={() => toggle(item)}
                aria-pressed={item.liked} aria-label={item.liked ? 'Tirar curtida' : 'Curtir'}>
                <span aria-hidden>{item.liked ? '♥' : '♡'}</span> {item.likes}
              </button>
              {item.mine && <span className="badge">Sua foto</span>}
              {item.from_team && <span className="badge">Equipe PetVila</span>}
            </div>
          </Frame>
        ))}
      </div>
      {hasMore && (
        <button type="button" className="btn btn--ghost" disabled={loadingMore}
          onClick={async () => { setLoadingMore(true); await load(items?.length || 0); setLoadingMore(false); }}>
          {loadingMore ? 'Carregando…' : 'Ver mais fotos'}
        </button>
      )}
      <CommunityStyles />
    </>
  );
}

export function MyPhotos() {
  const { data, loading, reload } = useApi<MyList>('/me/community/photos/');
  const [error, setError] = useState('');
  const [sent, setSent] = useState(false);

  const setConsent = async (item: MyItem, field: 'consent_store' | 'consent_social', value: boolean) => {
    setError('');
    try {
      await api(`/me/community/photos/${item.id}/`, { method: 'PATCH', body: { [field]: value } });
      reload();
    } catch (err) {
      setError(errorMessage(err));
    }
  };
  const remove = async (item: MyItem) => {
    if (!window.confirm('Apagar esta foto? Ela sai do Mural da Vila e da loja na hora.')) return;
    try {
      await api(`/me/community/photos/${item.id}/`, { method: 'DELETE' });
      reload();
    } catch (err) {
      setError(errorMessage(err));
    }
  };

  if (loading || !data) return <Spinner />;
  return (
    <>
      <div className="list__item">
        <div>
          <h2 style={{ fontSize: 'var(--step-1)' }}>Minhas fotos</h2>
          <p className="small muted">Mande fotos do seu cão, ou de vocês juntos, para o Mural da Vila.</p>
        </div>
        <Link to="/minha-vila/mural" className="btn btn--sm btn--ghost">Ver o mural</Link>
      </div>
      {sent && <Alert tone="ok">Recebemos sua foto! A equipe vai olhar e você recebe um e-mail quando ela entrar no mural.</Alert>}
      {error && <Alert tone="error">{error}</Alert>}
      {data.can_send
        ? <SendForm list={data} onSent={() => { setSent(true); reload(); }} />
        : (
          <div className="card card--dark stack">
            <h3>Envio de fotos é para assinantes do Club</h3>
            <p>Com um box ativo, você manda fotos do seu cão para o Mural da Vila e ele pode aparecer na nossa loja.</p>
            <Link to="/club" className="btn btn--brand">Conhecer os boxes</Link>
          </div>
        )}
      {data.items.length > 0 && <h3 style={{ marginTop: '0.5rem' }}>Enviadas</h3>}
      <div className="vila-mine">
        {data.items.map((item, i) => (
          <div className="card vila-mine__item" key={item.id}>
            <Frame item={item} i={i} />
            <div className="stack" style={{ gap: '0.5rem' }}>
              <p>
                <span className={`badge ${item.status === 'approved' ? 'badge--ok' : item.status === 'rejected' ? 'badge--danger' : 'badge--warn'}`}>
                  {item.processing === 'processing' ? 'Preparando o vídeo' : item.status_label}
                </span>
                {item.in_store && <span className="badge badge--brand" style={{ marginLeft: '0.4rem' }}>Na loja</span>}
              </p>
              {item.status === 'rejected' && item.rejection_reason && <p className="small">Motivo: {item.rejection_reason}</p>}
              {item.processing === 'failed' && <p className="small">{item.processing_error}</p>}
              {item.status === 'approved' && <p className="small muted">♥ {item.likes} curtida(s)</p>}
              <p className="small muted">Enviada em {date(item.created_at)}{item.dog_name ? ` · ${item.dog_name}` : ''}</p>
              <label className="check small">
                <input type="checkbox" checked={item.consent_store} onChange={(e) => setConsent(item, 'consent_store', e.target.checked)} />
                Pode aparecer no site da loja
              </label>
              <label className="check small">
                <input type="checkbox" checked={item.consent_social} onChange={(e) => setConsent(item, 'consent_social', e.target.checked)} />
                Pode aparecer nas redes sociais da PetVila
              </label>
              <button type="button" className="btn--link small" style={{ justifySelf: 'start' }} onClick={() => remove(item)}>Apagar foto</button>
            </div>
          </div>
        ))}
      </div>
      <CommunityStyles />
    </>
  );
}

function SendForm({ list, onSent }: { list: MyList; onSent: () => void }) {
  const input = useRef<HTMLInputElement>(null);
  const [file, setFile] = useState<File | null>(null);
  const [preview, setPreview] = useState('');
  const [dog, setDog] = useState<string>(list.dogs.length === 1 ? String(list.dogs[0].id) : '');
  const [caption, setCaption] = useState('');
  const [store, setStore] = useState(true);
  const [social, setSocial] = useState(false);
  const [terms, setTerms] = useState(false);
  const [showTerms, setShowTerms] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [framing, setFraming] = useState<Framing>(AUTO_FRAMING);

  useEffect(() => {
    setFraming(AUTO_FRAMING);
    if (!file) { setPreview(''); return undefined; }
    const url = URL.createObjectURL(file);
    setPreview(url);
    return () => URL.revokeObjectURL(url);
  }, [file]);

  const isVideo = file?.type.startsWith('video/');
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!file) { setError('Escolha uma foto ou um vídeo.'); return; }
    if (!terms) { setError('Para enviar, aceite a autorização de uso de imagem.'); return; }
    setBusy(true);
    setError('');
    const form = new FormData();
    form.append('file', file);
    if (dog) form.append('dog', dog);
    form.append('caption', caption);
    form.append('consent_store', store ? '1' : '0');
    form.append('consent_social', social ? '1' : '0');
    form.append('accept_terms', '1');
    if (store && !isVideo) Object.entries(framingFields(framing)).forEach(([k, v]) => form.append(k, v));
    try {
      await api('/me/community/photos/', { method: 'POST', body: form });
      setFile(null); setCaption(''); setTerms(false);
      if (input.current) input.current.value = '';
      onSent();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <form className="card vila-send" onSubmit={submit}>
      <button type="button" className="vila-send__pick" onClick={() => input.current?.click()}>
        {preview
          ? (isVideo ? <video src={preview} muted playsInline /> : <img src={preview} alt="Prévia da foto" />)
          : <span><strong>Escolher foto ou vídeo</strong><br /><span className="small muted">JPG, PNG ou vídeo de até 30 s</span></span>}
      </button>
      <input ref={input} type="file" accept="image/*,video/mp4,video/quicktime,video/webm" hidden
        onChange={(e) => setFile(e.target.files?.[0] || null)} />
      <div className="stack" style={{ gap: '0.75rem' }}>
        {list.dogs.length > 0 && (
          <label className="field">
            <span>Quem está na foto</span>
            <select value={dog} onChange={(e) => setDog(e.target.value)}>
              <option value="">Prefiro não dizer</option>
              {list.dogs.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
            </select>
          </label>
        )}
        <label className="field">
          <span>Legenda (opcional)</span>
          <input value={caption} maxLength={120} onChange={(e) => setCaption(e.target.value)} placeholder="Ex.: Primeiro dia com o mordedor novo" />
        </label>
        <fieldset className="stack" style={{ gap: '0.35rem', border: 0, padding: 0, margin: 0 }}>
          <legend className="small" style={{ fontWeight: 700, marginBottom: '0.3rem' }}>Onde a foto pode aparecer</legend>
          <label className="check small"><input type="checkbox" checked disabled /> Mural da Vila (só clientes logados)</label>
          <label className="check small"><input type="checkbox" checked={store} onChange={(e) => setStore(e.target.checked)} /> Site da loja, no carrossel “É sobre viver junto”</label>
          <label className="check small"><input type="checkbox" checked={social} onChange={(e) => setSocial(e.target.checked)} /> Redes sociais da PetVila</label>
        </fieldset>
        {store && preview && !isVideo && (
          <div>
            <p className="small" style={{ fontWeight: 700, marginBottom: '0.5rem' }}>Como a foto fica no carrossel da loja</p>
            <FramingEditor key={preview} src={preview} value={framing} onChange={setFraming} />
          </div>
        )}
        <label className="check small">
          <input type="checkbox" checked={terms} onChange={(e) => setTerms(e.target.checked)} />
          <span>Li e aceito a <button type="button" className="btn--link" onClick={() => setShowTerms((v) => !v)}>autorização de uso de imagem</button>.</span>
        </label>
        {showTerms && <p className="small muted vila-send__terms">{list.consent_text}</p>}
        {error && <Alert tone="error">{error}</Alert>}
        <button type="submit" className="btn btn--brand" disabled={busy}>{busy ? 'Enviando…' : 'Enviar para aprovação'}</button>
        <p className="small muted">A equipe olha cada foto antes de publicar. Você pode apagar a qualquer momento.</p>
      </div>
    </form>
  );
}

function CommunityStyles() {
  return (
    <style>{`
      .vila-wall { columns: 15rem; column-gap: 1.5rem; }
      .vila-wall { padding-top: 0.8rem; }
      .vila-wall .vila-frame { display: inline-block; width: 100%; break-inside: avoid; margin: 0 0 1.75rem; }
      .vila-frame { position: relative; margin: 0; background: #fffdf8; padding: 0.7rem 0.7rem 0.6rem; border-radius: 0.4rem;
        box-shadow: 0 10px 24px -14px rgba(48, 31, 3, 0.45), 0 1px 0 rgba(48, 31, 3, 0.08);
        transform: rotate(var(--tilt, 0deg)); transition: transform 0.35s var(--ease-out); }
      .vila-frame:hover { transform: rotate(0deg) translateY(-3px); }
      .vila-frame__tape { position: absolute; top: -0.65rem; left: 50%; width: 4.5rem; height: 1.3rem; transform: translateX(-50%) rotate(-3deg);
        background: color-mix(in srgb, var(--patinha) 55%, transparent); border-radius: 2px; opacity: 0.85; }
      .vila-frame__pic { overflow: hidden; border-radius: 0.2rem; background: var(--chamego); }
      .vila-frame__pic img, .vila-frame__pic video { display: block; width: 100%; height: auto; }
      .vila-frame figcaption { display: grid; gap: 0.1rem; padding: 0.55rem 0.2rem 0.1rem; font-size: var(--step--1); color: var(--terra); }
      .vila-frame figcaption strong { font-weight: 800; }
      .vila-frame__foot { display: flex; align-items: center; gap: 0.5rem; padding: 0.35rem 0.2rem 0; flex-wrap: wrap; }
      .vila-like { border: 1.5px solid var(--line); background: transparent; border-radius: 999px; padding: 0.2rem 0.75rem;
        font-weight: 700; color: var(--terra); cursor: pointer; font-size: var(--step--1); }
      .vila-like span { color: var(--patinha); font-size: 1.05em; }
      .vila-like.is-on { background: color-mix(in srgb, var(--patinha) 14%, transparent); border-color: var(--patinha); }
      .vila-send { display: grid; gap: 1.25rem; }
      .vila-send__pick { border: 2px dashed color-mix(in srgb, var(--terra) 45%, transparent); border-radius: var(--radius-sm);
        background: var(--paper); min-height: 14rem; display: grid; place-items: center; text-align: center; cursor: pointer;
        padding: 0.6rem; color: var(--terra); overflow: hidden; }
      .vila-send__pick img, .vila-send__pick video { max-width: 100%; max-height: 22rem; border-radius: 0.6rem; }
      .vila-send__terms { background: var(--paper); padding: 0.75rem 0.9rem; border-radius: 0.8rem; }
      .vila-mine { display: grid; gap: 1rem; }
      .vila-mine__item { display: grid; gap: 1.25rem; align-items: start; }
      .vila-mine__item .vila-frame { width: 100%; max-width: 13rem; box-sizing: border-box; }
      @media (min-width: 44rem) {
        .vila-send { grid-template-columns: 16rem 1fr; }
        .vila-mine__item { grid-template-columns: 13rem 1fr; }
      }
    `}</style>
  );
}
