import { useCallback, useEffect, useRef, useState, type CSSProperties, type ReactNode } from 'react';
import { Link } from 'react-router-dom';
import type { HomeBanner, HomeBannersResponse, StoreSection } from '../api/types';
import { api } from '../api/client';
import { useApi } from '../lib/useApi';
import { BoxArt } from './Brand';
import '../pages/home.css';
import './campaign-carousel.css';

/** Usados só se a API não responder ou não houver nenhum banner no ar: a home nunca fica sem capa. */
export const FALLBACK_BANNERS: HomeBanner[] = [
  { id: -1, title: 'Tudo o que o seu cão', emphasis: 'ama.', intro: 'Escolhido com cuidado.', description: 'Brinquedos, snacks, higiene e alimentação, com o mesmo olhar da curadoria PetVila.', cta_label: 'Explorar a loja', cta_url: '/loja', secondary_label: 'Conheça o Club', secondary_url: '/planos', theme: 'patinha', visual: 'boxes', picture: '', image_alt: '' },
  { id: -2, title: 'Um box por mês.', emphasis: 'Do jeito dele.', intro: 'Conheça o Club PetVila.', description: 'Escolha seu box e cadastre o perfil do seu cão. A curadoria cuida da seleção, e você acompanha tudo na Minha Vila.', cta_label: 'Conhecer os boxes', cta_url: '/planos', secondary_label: '', secondary_url: '', theme: 'terra', visual: 'boxes', picture: '', image_alt: '' },
];

const reducedMotion = () => typeof window !== 'undefined' && window.matchMedia('(prefers-reduced-motion: reduce)').matches;

/** Link interno (/loja…) navega sem recarregar; endereço completo abre normalmente. */
function CtaLink({ href, className, tabIndex, children }: { href: string; className: string; tabIndex?: number; children: ReactNode }) {
  if (href.startsWith('/')) return <Link to={href} className={className} tabIndex={tabIndex}>{children}</Link>;
  return <a href={href} className={className} tabIndex={tabIndex} rel="noopener">{children}</a>;
}

/** Um banner. Também é usado na prévia do /admin. */
export function CampaignSlide({ banner, index, total, active = true, heading = 'h2' }: {
  banner: HomeBanner; index: number; total: number; active?: boolean; heading?: 'h1' | 'h2';
}) {
  const Title = heading;
  const tab = active ? undefined : -1;
  const photo = (banner.visual === 'photo' || banner.visual === 'photo_round') && banner.picture;
  const background = banner.background || banner.background_mobile;
  const c = banner.colors || {};
  const vars = { '--c-bg': c.bg, '--c-text': c.text, '--c-emph': c.emphasis, '--c-btn': c.button, '--c-btn-text': c.button_text } as CSSProperties;
  const custom = [c.bg && 'has-c-bg', c.text && 'has-c-text', c.emphasis && 'has-c-emph', c.button && 'has-c-btn', c.button_text && 'has-c-btn-text'].filter(Boolean).join(' ');
  return (
    <div className={`vila-hero campaign campaign--${banner.theme} campaign--${banner.visual} ${background ? 'campaign--has-bg' : ''} ${custom}`} style={vars} role="group" aria-roledescription="slide"
      aria-label={`${index + 1} de ${total}: ${banner.cta_label}`} aria-hidden={!active || undefined}>
      {background && (
        <>
          <picture className="campaign__bg" aria-hidden="true">
            {banner.background_mobile && <source media="(max-width: 55.99rem)" srcSet={banner.background_mobile} />}
            <img src={banner.background || banner.background_mobile} alt="" loading={index === 0 ? 'eager' : 'lazy'} decoding="async" />
          </picture>
          <div className="campaign__veil" aria-hidden="true" />
        </>
      )}
      <div className="wrap vila-hero__grid">
        <div className="vila-hero__copy">
          <Title className="campaign__title">{banner.title}{banner.emphasis && <> <span>{banner.emphasis}</span></>}</Title>
          {banner.intro && <p className="vila-hero__intro">{banner.intro}</p>}
          {banner.description && <p className="vila-hero__description">{banner.description}</p>}
          <div className="vila-hero__actions">
            <CtaLink href={banner.cta_url} className="btn vila-button" tabIndex={tab}>{banner.cta_label} <span aria-hidden="true">↗</span></CtaLink>
            {banner.secondary_label && banner.secondary_url && <CtaLink href={banner.secondary_url} className="vila-text-link" tabIndex={tab}>{banner.secondary_label}</CtaLink>}
          </div>
        </div>
        {banner.visual !== 'none' && <div className="vila-hero__scene" aria-hidden={photo && banner.image_alt ? undefined : true}>
          {!background && <div className="vila-hero__orbit" aria-hidden="true" />}
          {photo
            ? <div className={banner.visual === 'photo_round' ? 'campaign__product' : 'campaign__photo'}>
                <img src={banner.picture} alt={banner.image_alt || ''} loading={index === 0 ? 'eager' : 'lazy'} decoding="async" />
              </div>
            : <div className="vila-hero__boxes"><BoxArt sizes="(min-width: 56rem) 46vw, 90vw" eager={index === 0} /></div>}
          {index === 0 && !photo && !background && banner.theme === 'patinha' && <div className="vila-sticker" aria-hidden="true">Escolhido<br />com cuidado.<span>Feito para ele.</span></div>}
        </div>}
      </div>
    </div>
  );
}

/** Carrossel da home. Os banners vêm do /admin (Banners da store > Home); sem nenhum no ar, mostra os padrões. */
export function CampaignCarousel() {
  const { data, error } = useApi<HomeBannersResponse>('/store/banners/?section=home');
  if (!data && !error) return <section className="campaigns campaigns--loading" aria-busy="true" aria-label="Campanhas PetVila" />;
  const banners = data?.banners.length ? data.banners : FALLBACK_BANNERS;
  return <Carousel banners={banners} autoplaySeconds={data?.autoplay_seconds || 0} />;
}

/** Respostas recentes por seção: voltar a uma página já vista não pisca o cabeçalho padrão. */
const cache = new Map<string, { at: number; data: HomeBannersResponse }>();
const CACHE_MS = 60_000;

/**
 * Banners no ar de uma seção da loja (Banners da store no /admin). Na Loja, `department` é o slug do
 * departamento ou da subcategoria aberta; sem banner próprio, valem os da loja toda. `ready` fica falso só
 * na primeira carga, para a página mostrar o cabeçalho padrão enquanto isso.
 */
export function useSectionBanners(section: StoreSection, department = '', enabled = true) {
  const path = `/store/banners/?section=${section}${department ? `&department=${encodeURIComponent(department)}` : ''}`;
  const cached = cache.get(path);
  const [data, setData] = useState<HomeBannersResponse | null>(cached && Date.now() - cached.at < CACHE_MS ? cached.data : null);
  const [ready, setReady] = useState(Boolean(data) || !enabled);
  useEffect(() => {
    if (!enabled) { setData(null); setReady(true); return; }
    let alive = true;
    const hit = cache.get(path);
    if (hit && Date.now() - hit.at < CACHE_MS) { setData(hit.data); setReady(true); return; }
    api<HomeBannersResponse>(path, { auth: false })
      .then((res) => { cache.set(path, { at: Date.now(), data: res }); if (alive) setData(res); })
      .catch(() => { if (alive) setData(null); })
      .finally(() => { if (alive) setReady(true); });
    return () => { alive = false; };
  }, [path, enabled]);
  return { banners: (enabled && data?.banners) || [], autoplaySeconds: data?.autoplay_seconds || 0, ready };
}

/**
 * Banners de uma seção da loja. No topo da página (padrão) ocupam o lugar do cabeçalho; `inline` é a faixa
 * mais baixa no meio da página (produto, carrinho, Minha Vila). Sem banner no ar, mostra `fallback`.
 */
export function SectionBanners({ section, department, inline = false, fallback = null }: {
  section: StoreSection; department?: string; inline?: boolean; fallback?: ReactNode;
}) {
  const { banners, autoplaySeconds, ready } = useSectionBanners(section, department);
  if (!ready || banners.length === 0) return <>{fallback}</>;
  return <Carousel banners={banners} autoplaySeconds={autoplaySeconds} variant={inline ? 'inline' : 'page'} pageTitle={!inline} />;
}

export function Carousel({ banners, autoplaySeconds = 0, variant = 'home', pageTitle = true }: {
  banners: HomeBanner[]; autoplaySeconds?: number;
  /** home: o grande da página inicial; page: topo das páginas internas, mais baixo; inline: faixa no meio da página. */
  variant?: 'home' | 'page' | 'inline';
  /** O título do primeiro banner é o título da página (h1). Falso quando a página já tem o seu. */
  pageTitle?: boolean;
}) {
  const track = useRef<HTMLDivElement>(null);
  const [active, setActive] = useState(0);
  const activeRef = useRef(active);
  activeRef.current = active;
  const [paused, setPaused] = useState(false); // pelo botão: fica até a pessoa retomar
  const [hold, setHold] = useState(false); // mouse em cima ou foco dentro: pausa enquanto durar
  const total = banners.length;
  const canAutoplay = autoplaySeconds > 0 && total > 1 && !reducedMotion();

  useEffect(() => {
    const element = track.current;
    if (!element) return;
    const observer = new ResizeObserver(() => {
      element.scrollTo({ left: activeRef.current * element.clientWidth, behavior: 'instant' });
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, []);

  const goTo = useCallback((index: number) => {
    const element = track.current;
    if (!element || total === 0) return;
    const next = (index + total) % total;
    activeRef.current = next;
    setActive(next);
    element.scrollTo({ left: next * element.clientWidth, behavior: reducedMotion() ? 'instant' : 'smooth' });
  }, [total]);

  useEffect(() => {
    if (!canAutoplay || paused || hold) return;
    const timer = window.setInterval(() => {
      if (!document.hidden) goTo(activeRef.current + 1);
    }, autoplaySeconds * 1000);
    return () => window.clearInterval(timer);
  }, [canAutoplay, paused, hold, autoplaySeconds, goTo]);

  return (
    <section className={`campaigns campaigns--${variant}`} aria-label="Campanhas PetVila" aria-roledescription="carrossel"
      onMouseEnter={() => setHold(true)} onMouseLeave={() => setHold(false)}
      onFocus={() => setHold(true)}
      onBlur={(event) => { if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setHold(false); }}>
      <div className="campaigns__track" ref={track} tabIndex={0}
        aria-label="Banners de campanhas. Use as setas para navegar."
        onKeyDown={(event) => {
          if (event.target !== event.currentTarget) return;
          if (event.key === 'ArrowRight' || event.key === 'ArrowLeft') {
            event.preventDefault(); goTo(active + (event.key === 'ArrowRight' ? 1 : -1));
          }
        }}
        onScroll={() => {
          const element = track.current;
          if (element) setActive(Math.min(total - 1, Math.max(0, Math.round(element.scrollLeft / element.clientWidth))));
        }}>
        {banners.map((banner, index) => (
          <CampaignSlide key={banner.id} banner={banner} index={index} total={total} active={active === index} heading={index === 0 && pageTitle ? 'h1' : 'h2'} />
        ))}
      </div>
      {total > 1 && (
        <div className="campaigns__controls">
          <button type="button" onClick={() => goTo(active - 1)} aria-label="Banner anterior">←</button>
          <div className="campaigns__dots" aria-label="Escolher campanha">
            {banners.map((banner, index) => <button key={banner.id} type="button" onClick={() => goTo(index)} aria-label={`Ver campanha: ${banner.cta_label}`} aria-current={index === active ? 'true' : undefined}><span /></button>)}
          </div>
          <button type="button" onClick={() => goTo(active + 1)} aria-label="Próximo banner">→</button>
          {canAutoplay && (
            <button type="button" className="campaigns__pause" onClick={() => setPaused(!paused)}
              aria-label={paused ? 'Retomar a passagem automática' : 'Pausar a passagem automática'}>
              {paused ? '▶' : '❚❚'}
            </button>
          )}
          <span className="visually-hidden" aria-live={canAutoplay && !paused && !hold ? 'off' : 'polite'} aria-atomic="true">Campanha {active + 1} de {total}: {banners[active]?.cta_label}</span>
        </div>
      )}
    </section>
  );
}
