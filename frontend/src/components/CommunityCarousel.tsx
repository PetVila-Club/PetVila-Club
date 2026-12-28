import { useCallback, useEffect, useRef, useState, type CSSProperties, type ReactNode } from 'react';
import { Link } from 'react-router-dom';
import type { CommunityMediaItem, CommunityMediaResponse } from '../api/types';
import { useApi } from '../lib/useApi';
import { FramedImage, framedStyle, isWhole } from './Framing';
import './community-carousel.css';

const PHOTO_SECONDS = 5;
const VIDEO_MAX_SECONDS = 16;
/** Inclinação de cada foto da pilha: parece um monte de fotos soltas, sempre igual para a mesma foto. */
const TILTS = [-3, 2.5, -1.5, 3.5, -4, 1.5];

const reducedMotion = () => typeof window !== 'undefined' && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
const saveData = () => typeof navigator !== 'undefined' && Boolean((navigator as Navigator & { connection?: { saveData?: boolean } }).connection?.saveData);

function label(item: CommunityMediaItem) {
  const who = item.credit || 'Assinante PetVila';
  return item.caption ? `${who}: ${item.caption}` : who;
}

/** Uma foto em moldura de polaroid, com fita e legenda. O vídeo só existe na foto da frente. */
function Polaroid({ item, depth, total, index, playing, onEnded, onUserPlay }: {
  item: CommunityMediaItem; depth: number; total: number; index: number; playing: boolean;
  onEnded: () => void; onUserPlay: () => void;
}) {
  const front = depth === 0;
  const video = useRef<HTMLVideoElement>(null);
  const [blocked, setBlocked] = useState(false);
  useEffect(() => {
    const v = video.current;
    if (!v) return;
    if (playing) {
      v.play().then(() => setBlocked(false)).catch(() => setBlocked(true));
    } else {
      v.pause();
    }
  }, [playing, item.id]);
  const tilt = TILTS[item.id % TILTS.length];
  const style = { '--tilt': `${front ? tilt : tilt + (depth === 1 ? 6 : -7)}deg`, '--depth': depth } as CSSProperties;
  return (
    <figure className={`vila-moments__card ${front ? 'is-front' : ''}`} style={style} aria-hidden={!front || undefined}
      role="group" aria-roledescription="slide" aria-label={`${index + 1} de ${total}: ${label(item)}`}>
      <span className="vila-moments__tape" aria-hidden="true" />
      <div className="vila-moments__frame">
        {item.kind === 'video' ? (
          front ? (
            <>
              {isWhole(item) && item.poster && <img className="framed-bg" src={item.poster} alt="" aria-hidden="true" />}
              <video ref={video} style={framedStyle(item)} src={item.url} poster={item.poster || undefined} muted playsInline preload="metadata"
                onEnded={onEnded} aria-label={label(item)} disablePictureInPicture />
              {(!playing || blocked) && (
                <button type="button" className="vila-moments__play" onClick={() => { setBlocked(false); onUserPlay(); video.current?.play().catch(() => setBlocked(true)); }}
                  aria-label={`Assistir o vídeo de ${item.credit || 'assinante'}`}>▶</button>
              )}
            </>
          ) : <FramedImage media={item} src={item.poster} alt="" loading="lazy" />
        ) : (
          <FramedImage media={item} src={item.url} alt={front ? label(item) : ''} loading={front ? 'eager' : 'lazy'} />
        )}
      </div>
      <figcaption>
        {item.caption && <span className="vila-moments__caption">{item.caption}</span>}
        <span className="vila-moments__credit">{item.credit ? `${item.credit} ♡` : 'Da Vila ♡'}</span>
      </figcaption>
    </figure>
  );
}

/** Carrossel "É sobre viver junto": fotos e vídeos de assinantes com seus cães, em pilha de polaroids. */
export function CommunityCarousel({ items }: { items: CommunityMediaItem[] }) {
  const total = items.length;
  const [index, setIndex] = useState(0);
  const [paused, setPaused] = useState(() => reducedMotion());
  const [hover, setHover] = useState(false);
  const [visible, setVisible] = useState(false);
  const [videoOk] = useState(() => !reducedMotion() && !saveData());
  const root = useRef<HTMLDivElement>(null);
  const swipe = useRef<number | null>(null);
  const current = items[index % total];

  const go = useCallback((delta: number) => setIndex((i) => (i + delta + total) % total), [total]);

  useEffect(() => {
    const el = root.current;
    if (!el || typeof IntersectionObserver === 'undefined') { setVisible(true); return; }
    const io = new IntersectionObserver(([entry]) => setVisible(entry.isIntersecting), { threshold: 0.35 });
    io.observe(el);
    return () => io.disconnect();
  }, []);

  const running = !paused && !hover && visible && total > 1;
  useEffect(() => {
    if (!running || !current) return;
    const seconds = current.kind === 'video' ? VIDEO_MAX_SECONDS : PHOTO_SECONDS;
    const t = window.setTimeout(() => go(1), seconds * 1000);
    return () => window.clearTimeout(t);
  }, [running, current, go, index]);

  if (!total) return null;
  const stack = items.length === 1 ? [0] : items.length === 2 ? [1, 0] : [2, 1, 0];
  const playing = current.kind === 'video' && visible && videoOk && !paused;

  return (
    <div className="vila-moments" ref={root} role="region" aria-roledescription="carrossel" aria-label="Fotos e vídeos de quem vive a Vila"
      onMouseEnter={() => setHover(true)} onMouseLeave={() => setHover(false)}
      onFocus={() => setHover(true)} onBlur={(e) => { if (!e.currentTarget.contains(e.relatedTarget as Node)) setHover(false); }}
      onKeyDown={(e) => { if (e.key === 'ArrowRight') go(1); if (e.key === 'ArrowLeft') go(-1); }}>
      <div className="vila-moments__stack"
        onPointerDown={(e) => { swipe.current = e.clientX; }}
        onPointerUp={(e) => {
          if (swipe.current === null) return;
          const dx = e.clientX - swipe.current;
          swipe.current = null;
          if (Math.abs(dx) > 40) go(dx < 0 ? 1 : -1);
        }}
        onPointerCancel={() => { swipe.current = null; }}>
        {stack.map((depth) => {
          const i = (index + depth) % total;
          const item = items[i];
          return <Polaroid key={item.id} item={item} depth={depth} index={i} total={total}
            playing={depth === 0 && playing} onEnded={() => total > 1 && !paused && go(1)} onUserPlay={() => setPaused(false)} />;
        })}
        <span className="vila-moments__stamp" aria-hidden="true">Gente da<br />Vila ♡</span>
      </div>
      {total > 1 && (
        <div className="vila-moments__controls">
          <button type="button" onClick={() => go(-1)} aria-label="Foto anterior">←</button>
          <span className="vila-moments__count" aria-live={paused || hover ? 'polite' : 'off'}>{index + 1} / {total}</span>
          <button type="button" onClick={() => go(1)} aria-label="Próxima foto">→</button>
          <button type="button" className="vila-moments__pause" onClick={() => setPaused((p) => !p)}
            aria-label={paused ? 'Passar as fotos sozinho' : 'Pausar as fotos'} aria-pressed={paused}>{paused ? '▶' : '❚❚'}</button>
        </div>
      )}
    </div>
  );
}

/** Fotos e vídeos aprovados dos assinantes (mesma lista em todas as páginas do site). */
export function useCommunityMoments(): CommunityMediaItem[] {
  const moments = useApi<CommunityMediaResponse>('/community/media/?placement=home');
  return moments.data?.items || [];
}

/**
 * Arte da faixa "manifesto": as fotos dos assinantes quando houver alguma no ar; sem fotos, a arte padrão da página.
 * Use no lugar da ilustração do cão em qualquer página (home, /store, /sobre, /club...).
 */
export function CommunityArt({ fallback }: { fallback: ReactNode }) {
  const items = useCommunityMoments();
  if (!items.length) return <>{fallback}</>;
  return <div className="vila-manifesto__art vila-manifesto__art--moments"><CommunityCarousel items={items} /></div>;
}

/** Faixa "É sobre viver junto" para páginas que não têm a faixa manifesto. Sem fotos no ar, não aparece. */
export function CommunityBand({ id, label = 'É sobre viver junto', title, text, cta }: {
  id: string; label?: string; title: ReactNode; text: ReactNode; cta?: { to: string; label: string };
}) {
  const items = useCommunityMoments();
  if (!items.length) return null;
  return (
    <section className="vila-manifesto vila-manifesto--band" aria-labelledby={id}>
      <div className="wrap vila-manifesto__grid">
        <div className="vila-manifesto__art vila-manifesto__art--moments"><CommunityCarousel items={items} /></div>
        <div className="vila-manifesto__copy">
          <p className="vila-label">{label}</p>
          <h2 id={id}>{title}</h2>
          <p>{text}</p>
          {cta && <Link to={cta.to} className="btn vila-button">{cta.label} <span aria-hidden="true">↗</span></Link>}
        </div>
      </div>
    </section>
  );
}
