import { Link } from 'react-router-dom';
import { CommunityBand } from '../components/CommunityCarousel';
import { PageHero } from '../components/PageHero';
import { CURADORIA, ROTINA } from './club-content';
import './home.css';
import './unified.css';

/** /sobre: história, propósito e posicionamento. Texto da landing (Manifesto, Rotina e Curadoria), sem números inventados. */
export default function About() {
  return (
    <>
      <PageHero tone="chamego" label="Sobre a PetVila" title="Cães não são parte da nossa rotina." emphasis="Eles fazem parte da nossa vida." art="dog">
        <p>Por isso criamos uma Vila inteira pensando neles.</p>
      </PageHero>
      <section className="wrap uh-section" aria-labelledby="about-rotina">
        <div className="uh-prose">
          <p className="vila-label">A rotina é onde o cuidado acontece</p>
          <h2 id="about-rotina">A PetVila não começa quando uma caixa chega.</h2>
          <p>Ela está nos pequenos momentos entre você e seu cão.</p>
        </div>
        <ul className="uh-moments">
          {ROTINA.map((m) => <li key={m.label}><strong>{m.label}</strong>{m.copy}</li>)}
        </ul>
      </section>
      <CommunityBand id="about-vila" title={<>Pra brincar.<br />Pra cuidar.<br /><span>Pra fazer parte.</span></>}
        text="Quem já vive a Vila mostra como é: o box chegando, o brinquedo favorito, o cochilo depois do passeio." />
      <section className="wrap uh-section uh-prose" aria-labelledby="about-curadoria">
        <p className="vila-label">Curadoria</p>
        <h2 id="about-curadoria">{CURADORIA.title[0]} {CURADORIA.title[1]}</h2>
        <p>{CURADORIA.intro}</p>
        <p>{CURADORIA.support}</p>
        <p>No Club, um box com curadoria chega todo mês, montado a partir do perfil do seu cão. Na Store, você encontra produtos avulsos escolhidos com o mesmo olhar, para todo mundo, assinante ou não.</p>
        <div className="btn-row">
          <Link to="/club" className="btn btn--brand">Conheça o Club</Link>
          <Link to="/store" className="btn btn--ghost">Explore a Store</Link>
        </div>
      </section>
    </>
  );
}
