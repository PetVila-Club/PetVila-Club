import { useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { BoxArt } from './Brand';
import './campaign-carousel.css';

// Campanhas da home: textos, destino e direção visual ficam reunidos aqui.
const CAMPAIGNS = [
  { id: 'loja', title: 'Tudo o que o seu cão', emphasis: 'ama.', intro: 'Escolhido com cuidado.', copy: 'Brinquedos, snacks, higiene e alimentação, com o mesmo olhar da curadoria PetVila.', cta: 'Explorar a loja', href: '/loja', theme: 'store' },
  { id: 'club', title: 'Um box por mês.', emphasis: 'Do jeito dele.', intro: 'Conheça o Club PetVila.', copy: 'Escolha seu box e cadastre o perfil do seu cão. A curadoria cuida da seleção, e você acompanha tudo na Minha Vila.', cta: 'Conhecer os boxes', href: '/planos', theme: 'club' },
  { id: 'mordedores', title: 'Para quem gosta de', emphasis: 'roer.', intro: 'Mordedores na PetVila.', copy: 'Confira os modelos, tamanhos e materiais disponíveis e escolha o próximo mordedor do seu cão.', cta: 'Ver mordedores', href: '/loja?section=mordedores', theme: 'chews' },
] as const;

export function CampaignCarousel({ chewPicture }: { chewPicture?: string }) {
  const track = useRef<HTMLDivElement>(null);
  const [active, setActive] = useState(0);
  const activeRef = useRef(active);
  activeRef.current = active;
  useEffect(() => {
    const element = track.current;
    if (!element) return;
    const observer = new ResizeObserver(() => {
      element.scrollTo({ left: activeRef.current * element.clientWidth, behavior: 'instant' });
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, []);
  const campaigns = CAMPAIGNS.filter((campaign) => campaign.theme !== 'chews' || chewPicture);

  const goTo = (index: number) => {
    const element = track.current;
    if (!element) return;
    const next = (index + campaigns.length) % campaigns.length;
    activeRef.current = next;
    setActive(next);
    element.scrollTo({ left: next * element.clientWidth, behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth' });
  };

  return (
    <section className="campaigns" aria-label="Campanhas PetVila" aria-roledescription="carrossel">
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
          if (element) setActive(Math.min(campaigns.length - 1, Math.max(0, Math.round(element.scrollLeft / element.clientWidth))));
        }}>
        {campaigns.map((campaign, index) => (
          <div className={`vila-hero campaign campaign--${campaign.theme}`} key={campaign.id} role="group" aria-roledescription="slide" aria-label={`${index + 1} de ${campaigns.length}: ${campaign.cta}`} aria-hidden={active !== index || undefined}>
            <div className="wrap vila-hero__grid">
              <div className="vila-hero__copy">
                {index === 0 ? <h1>{campaign.title} <span>{campaign.emphasis}</span></h1> : <h2 className="campaign__title">{campaign.title} <span>{campaign.emphasis}</span></h2>}
                <p className="vila-hero__intro">{campaign.intro}</p>
                <p className="vila-hero__description">{campaign.copy}</p>
                <div className="vila-hero__actions">
                  <Link to={campaign.href} className="btn vila-button" tabIndex={active === index ? undefined : -1}>{campaign.cta} <span aria-hidden="true">↗</span></Link>
                  {index === 0 && <Link to="/planos" className="vila-text-link" tabIndex={active === index ? undefined : -1}>Conheça o Club</Link>}
                </div>
              </div>
              <div className="vila-hero__scene" aria-hidden="true">
                <div className="vila-hero__orbit" />
                {campaign.theme === 'chews'
                  ? <div className="campaign__product"><img src={chewPicture} alt="" loading="lazy" /></div>
                  : <div className="vila-hero__boxes"><BoxArt sizes="(min-width: 56rem) 46vw, 90vw" eager={index === 0} /></div>}
                {index === 0 && <div className="vila-sticker">Escolhido<br />com cuidado.<span>Feito para ele.</span></div>}
              </div>
            </div>
          </div>
        ))}
      </div>
      <div className="campaigns__controls">
        <button type="button" onClick={() => goTo(active - 1)} aria-label="Banner anterior">←</button>
        <div className="campaigns__dots" aria-label="Escolher campanha">
          {campaigns.map((campaign, index) => <button key={campaign.id} type="button" onClick={() => goTo(index)} aria-label={`Ver campanha: ${campaign.cta}`} aria-current={index === active ? 'true' : undefined}><span /></button>)}
        </div>
        <button type="button" onClick={() => goTo(active + 1)} aria-label="Próximo banner">→</button>
        <span className="visually-hidden" aria-live="polite" aria-atomic="true">Campanha {active + 1} de {campaigns.length}: {campaigns[active]?.cta}</span>
      </div>
    </section>
  );
}
