import type { ReactNode } from 'react';
import { BoxArt, DogArt } from './Brand';
import { useMemberPricing } from '../lib/memberPricing';
import { CategoryArt } from './CategoryArt';

type Tone = 'patinha' | 'terra' | 'chamego';
type Art = 'dog' | 'boxes' | { category: string; icon?: string | null } | null;

/**
 * Cabeçalho das páginas internas no mesmo visual da home: faixa de cor da paleta que passa por baixo do
 * menu flutuante, título grande com a palavra de destaque sublinhada e, à direita, a arte dentro do círculo.
 * `aside` substitui a arte (ex.: formulário de login). `compact` é para carrinho, checkout e documentos.
 */
export function PageHero({
  tone = 'patinha', label, title, emphasis, crumbs, art = 'dog', aside, compact = false, children,
}: {
  tone?: Tone;
  label?: string;
  title: ReactNode;
  emphasis?: string;
  crumbs?: ReactNode;
  art?: Art;
  aside?: ReactNode;
  compact?: boolean;
  children?: ReactNode;
}) {
  const side = aside ?? (art ? <HeroArt art={art} /> : null);
  return (
    <section className={`vhero vhero--${tone} ${compact ? 'vhero--compact' : ''} ${side ? '' : 'vhero--solo'} ${aside ? 'vhero--aside' : ''}`}>
      <div className="wrap vhero__grid">
        <div className="vhero__copy">
          {crumbs && <nav className="vhero__crumbs" aria-label="Trilha">{crumbs}</nav>}
          {label && <p className="vila-label">{label}</p>}
          <h1 className="vhero__title">{title}{emphasis && <> <span>{emphasis}</span></>}</h1>
          {children && <div className="vhero__body">{children}</div>}
        </div>
        {side && <div className="vhero__side">{side}</div>}
      </div>
    </section>
  );
}

function HeroArt({ art }: { art: Exclude<Art, null> }) {
  return (
    <div className="vhero__scene" aria-hidden="true">
      <span className="vhero__orbit" />
      {art === 'boxes' ? <div className="vhero__boxes"><BoxArt sizes="(min-width: 56rem) 30vw, 70vw" eager /></div>
        : art === 'dog' ? <div className="vhero__dog"><DogArt /></div>
          : <div className="vhero__icon"><CategoryArt slug={art.category} icon={art.icon} /></div>}
    </div>
  );
}

/** Faixa terra com os três benefícios, a mesma que fica abaixo do banner da home. */
export function VilaPerks() {
  const memberPricing = useMemberPricing();
  return <div className="vila-perks"><div className="wrap"><span>✳ Curadoria com olhar humano</span><span>♡ {memberPricing ? 'Preço de membro no Club' : 'Um box por mês no Club'}</span><span>↗ Pedidos na Minha Vila</span></div></div>;
}
