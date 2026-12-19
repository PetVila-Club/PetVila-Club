import { Link } from 'react-router-dom';
import type { Plan, ProductSummary } from '../api/types';
import { BoxArt, DogArt } from '../components/Brand';
import { PlanCard, ProductRow } from '../components/Cards';
import { JoinVila } from '../components/JoinVila';
import { PageHero } from '../components/PageHero';
import { Alert, Spinner } from '../components/common';
import { useClubStatus } from '../lib/club';
import { departmentOf } from '../lib/departments';
import { useApi } from '../lib/useApi';
import { HOW_IT_WORKS } from './club-content';
import './home.css';
import './unified.css';

/**
 * Home oficial (PDR pré-lançamento): uma marca, duas formas de se relacionar com ela.
 * Club = assinatura de boxes com curadoria; Store = produtos avulsos. Planos e produtos vêm da API (sem preço fixo
 * no código). O CTA do Club segue o estado real do servidor (pré-lançamento, aberto, lista de espera).
 */
export default function Home() {
  const status = useClubStatus();
  const plans = useApi<Plan[]>('/plans/');
  const products = useApi<ProductSummary[]>('/catalog/products/');
  const highlights = (products.data || []).filter((p) => p.sellable && departmentOf(p)).slice(0, 4);
  const clubLabel = status && !status.accepting ? status.cta : 'Conheça o Club';

  return (
    <div className="vila-home unified-home">
      <PageHero tone="patinha" label="PetVila" title="Cuidado que faz parte" emphasis="da rotina." art="dog">
        <p>A PetVila é uma marca de cuidados para cães. No Club, um box com curadoria chega todo mês para o seu cão. Na Store, você escolhe produtos avulsos selecionados com o mesmo olhar.</p>
        <div className="btn-row">
          <Link to="/club" className="btn btn--brand">Conheça o Club</Link>
          <Link to="/store" className="btn btn--ghost">Explore a Store</Link>
        </div>
      </PageHero>

      <section className="wrap uh-paths" aria-label="Club e Store">
        <article className="uh-path uh-path--club">
          <div className="uh-path__art" aria-hidden="true"><BoxArt sizes="10rem" /></div>
          <p className="vila-label">Club PetVila</p>
          <h2>Assinatura de boxes com curadoria</h2>
          <p>Três boxes, cada um com um propósito. Todo mês chega um box montado a partir do perfil do seu cão, com frete grátis. Membros pagam preço de membro em produtos da Store.</p>
          <Link to="/club" className="btn vila-button">{clubLabel} <span aria-hidden="true">↗</span></Link>
        </article>
        <article className="uh-path uh-path--store">
          <div className="uh-path__art" aria-hidden="true"><DogArt /></div>
          <p className="vila-label">PetVila Store</p>
          <h2>Produtos avulsos selecionados</h2>
          <p>Aberta para todos, assinante ou não, com produtos escolhidos pelo mesmo olhar da curadoria. Você compra só o que precisa, quando precisa.</p>
          <Link to="/store" className="btn vila-button">Explore a Store <span aria-hidden="true">↗</span></Link>
        </article>
      </section>

      <section className="wrap uh-section" aria-labelledby="uh-plans">
        <div className="vila-section-head">
          <div><p className="vila-label">Existe um jeito PetVila de cuidar</p><h2 id="uh-plans">Os boxes do Club</h2></div>
          <Link to="/club" className="vila-text-link">Ver detalhes e valores ↗</Link>
        </div>
        {plans.loading && <Spinner />}
        {plans.error && <Alert tone="error">Não foi possível carregar os planos agora.</Alert>}
        {plans.data && <div className="grid grid--3">{plans.data.map((p) => <PlanCard key={p.code} plan={p} />)}</div>}
        {status?.message && <p className="uh-status small">{status.message}</p>}
      </section>

      <section className="wrap uh-section" aria-labelledby="uh-how">
        <div className="vila-section-head"><div><p className="vila-label">Simples assim</p><h2 id="uh-how">Como funciona o Club</h2></div></div>
        <ol className="uh-steps">
          {HOW_IT_WORKS.map((s, i) => (
            <li key={s.title} className="uh-step"><span className="uh-step__n" aria-hidden="true">{i + 1}</span><h3>{s.title}</h3><p>{s.copy}</p></li>
          ))}
        </ol>
      </section>

      <section className="vila-products" aria-label="Destaques da Store">
        <div className="wrap">
          {products.loading ? <Spinner /> : <ProductRow title="Destaques da Store" link="/store" products={highlights} />}
        </div>
      </section>

      <section className="vila-manifesto" aria-labelledby="uh-brand">
        <div className="wrap vila-manifesto__grid">
          <div className="vila-manifesto__art" aria-hidden="true"><span className="vila-manifesto__halo" /><DogArt /></div>
          <div className="vila-manifesto__copy">
            <p className="vila-label">Menos coisas. Mais coisas certas.</p>
            <h2 id="uh-brand">Cães não são parte da nossa rotina.<br /><span>Eles fazem parte da nossa vida.</span></h2>
            <p>A gente não quer só mandar produtos para a sua casa. Quer escolher o que faz sentido para a rotina de vocês. Tudo que entra na Vila passa por uma curadoria pensada para quem realmente vive com um cão.</p>
            <Link to="/sobre" className="btn vila-button">Conheça a PetVila <span aria-hidden="true">↗</span></Link>
          </div>
        </div>
      </section>

      <div className="wrap uh-section">
        <JoinVila mode="interest" source="home" id="faca-parte" />
      </div>
    </div>
  );
}
