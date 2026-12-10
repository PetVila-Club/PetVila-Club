import { Link } from 'react-router-dom';
import type { Department, ProductSummary } from '../api/types';
import { BoxArt, DogArt } from '../components/Brand';
import { ProductRow } from '../components/Cards';
import { ClubBand } from '../components/Club';
import { Alert, Spinner } from '../components/common';
import { departmentOf, hueFor } from '../lib/departments';
import { useApi } from '../lib/useApi';
import './home.css';

const QUESTIONS = [
  ['Preciso ser membro para comprar na loja?', 'A loja é para todo mundo. Quem tem uma assinatura ativa do Club também encontra preços de membro nos produtos elegíveis.'],
  ['Como funciona o Club PetVila?', 'Você escolhe seu box e cadastra o perfil do seu cão. A cada ciclo pago, a curadoria monta o kit a partir desse perfil e das restrições cadastradas.'],
  ['Onde acompanho meu pedido?', 'Na Minha Vila você acompanha seus pedidos, entregas e solicitações de atendimento em um só lugar.'],
  ['Como escolho os produtos para o meu cão?', 'Confira as informações de tamanho, composição e indicação na página de cada produto. Se precisar de ajuda, fale com o nosso atendimento.'],
];

function CategoryArt({ slug }: { slug: string }) {
  const paths: Record<string, string> = {
    alimentos: 'M7 28h50l-5 23H12L7 28Zm6-8h38M22 14V7m10 7V4m10 10V7',
    'higiene-e-cuidado': 'M21 22h22v33H21V22Zm5-9h12v9H26v-9Zm6 0V7h15M27 36h10m-5-5v10',
    mordedores: 'M21 18a8 8 0 1 0-12 10c-2 8 8 13 13 7l20 12c-2 8 9 13 14 7 6-6 1-15-6-14L30 26c4-8-4-15-9-8Z',
    brinquedos: 'M32 56a24 24 0 1 0 0-48 24 24 0 0 0 0 48ZM13 17c18 2 32 16 34 32M17 51c2-18 16-32 34-34',
    acessorios: 'M17 13a9 9 0 1 1 18 0v10a9 9 0 0 1-18 0V13Zm9 19v9c0 15 27 15 27 0v-9M49 32h8v-9h-8v9',
  };
  return <svg viewBox="0 0 64 64" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={paths[slug] || paths.brinquedos} /></svg>;
}

export default function Home() {
  const products = useApi<ProductSummary[]>('/catalog/products/');
  const departments = useApi<Department[]>('/catalog/departments/');
  const all = products.data || [];
  const pool = [...all].filter((p) => p.sellable && departmentOf(p))
    .sort((a, b) => Number(b.from_member_price_cents !== null) - Number(a.from_member_price_cents !== null));
  const groups = new Map<string, ProductSummary[]>();
  pool.forEach((p) => { const d = departmentOf(p)!; groups.set(d, [...(groups.get(d) || []), p]); });
  const highlights: ProductSummary[] = [];
  for (let round = 0; highlights.length < 4 && round < 4; round += 1) {
    groups.forEach((items) => { if (items[round] && highlights.length < 4) highlights.push(items[round]); });
  }
  const byDepartment = (slug: string) => all.filter((p) => departmentOf(p) === slug && p.sellable).slice(0, 4);
  const rows = (departments.data || []).filter((d) => byDepartment(d.slug).length >= 4);

  return (
    <div className="vila-home">
      <section className="vila-hero" aria-labelledby="hero-title">
        <div className="wrap vila-hero__grid">
          <div className="vila-hero__copy">
            <p className="vila-label">A loja da sua Vila</p>
            <h1 id="hero-title">Tudo o que<br />o seu cão <span>ama.</span></h1>
            <p className="vila-hero__intro">Escolhido com cuidado.</p>
            <p className="vila-hero__description">Brinquedos, snacks, higiene e alimentação, com o mesmo olhar da curadoria PetVila.</p>
            <div className="vila-hero__actions"><Link to="/loja" className="btn vila-button">Explorar a loja <span aria-hidden="true">↗</span></Link><Link to="/planos" className="vila-text-link">Conheça o Club</Link></div>
          </div>
          <div className="vila-hero__scene" aria-hidden="true">
            <div className="vila-hero__orbit" />
            <span className="vila-hero__spark">✳</span>
            <div className="vila-hero__mascot"><DogArt /></div>
            <div className="vila-hero__boxes"><BoxArt sizes="(min-width: 56rem) 46vw, 90vw" eager /></div>
            <div className="vila-sticker">Escolhido<br />com cuidado.<span>Feito para ele.</span></div>
            <span className="vila-hero__note">Um mundo de cuidado.<br />Uma Vila para chamar de sua.</span>
          </div>
        </div>
      </section>
      <div className="vila-perks"><div className="wrap"><span>✳ Curadoria com olhar humano</span><span>♡ Preço de membro no Club</span><span>↗ Pedidos na Minha Vila</span></div></div>

      {departments.data && departments.data.length > 0 && (
        <section className="wrap vila-categories" aria-labelledby="categories-title">
          <div className="vila-section-head"><div><p className="vila-label">Cada momento tem seu cuidado</p><h2 id="categories-title">O que vai fazer o dia dele?</h2></div><Link to="/loja" className="vila-text-link">Ver a loja toda ↗</Link></div>
          <nav className="vila-category-grid" aria-label="Compre por categoria">
            {departments.data.map((d, i) => {
              return <Link key={d.slug} to={`/loja?section=${d.slug}`} className="vila-category" style={{ ['--hue' as string]: hueFor(d.slug) }}>
                <span className="vila-category__number">0{i + 1}</span>
                <span className="vila-category__image"><CategoryArt slug={d.slug} /></span>
                <span className="vila-category__name">{d.name}<span aria-hidden="true">↗</span></span>
              </Link>;
            })}
          </nav>
        </section>
      )}

      <div className="wrap vila-products">
        <p className="vila-label">Uma seleção cheia de intenção</p>
        {products.loading ? <Spinner /> : products.error ? <Alert>Não foi possível carregar os produtos. <Link to="/loja">Tentar na loja</Link></Alert> : <ProductRow title="Destaques da Vila" link="/loja" products={highlights} />}
      </div>

      <section className="vila-manifesto" aria-labelledby="manifesto-title">
        <div className="wrap vila-manifesto__grid">
          <div className="vila-manifesto__art" aria-hidden="true"><span className="vila-manifesto__halo" /><DogArt /><span className="vila-manifesto__stamp">Mais carinho<br />na rotina. ♡</span></div>
          <div className="vila-manifesto__copy"><p className="vila-label">É sobre viver junto</p><h2 id="manifesto-title">Pra brincar.<br />Pra cuidar.<br /><span>Pra fazer parte.</span></h2><p>Tem cuidado nos pequenos detalhes. No brinquedo favorito, no snack depois do passeio e em cada escolha que faz bem à rotina.</p><Link to="/loja" className="btn vila-button">Encontre o próximo favorito <span aria-hidden="true">↗</span></Link></div>
        </div>
      </section>

      <div className="wrap vila-products vila-products--departments">
        {rows.map((d) => <ProductRow key={d.slug} title={d.name} link={`/loja?section=${d.slug}`} products={byDepartment(d.slug)} />)}
      </div>
      <div className="wrap vila-club"><ClubBand /></div>

      <section className="wrap vila-faq" aria-labelledby="faq-title">
        <div><p className="vila-label">Pode chegar, a gente ajuda</p><h2 id="faq-title">Ficou com<br />alguma dúvida?</h2><p>Da primeira escolha ao pedido na sua casa, tem uma Vila por aqui.</p><Link to="/ajuda" className="btn vila-button">Falar com a PetVila ↗</Link></div>
        <div className="vila-faq__list">{QUESTIONS.map(([question, answer]) => <details key={question}><summary>{question}<span aria-hidden="true">+</span></summary><p>{answer}</p></details>)}</div>
      </section>
      <section className="vila-closing"><div className="wrap"><p className="vila-label">PetVila Club</p><h2>Cuidado que faz<br />parte da <span>rotina.</span></h2><Link to="/planos" className="btn vila-button">Vem fazer parte da Vila ↗</Link><div aria-hidden="true" className="vila-closing__dog"><DogArt /></div></div></section>
    </div>
  );
}
