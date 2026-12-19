import { Link } from 'react-router-dom';
import type { CommunityMediaResponse, Department, ProductSummary } from '../api/types';
import { DogArt } from '../components/Brand';
import { CampaignCarousel } from '../components/CampaignCarousel';
import { CategoryArt } from '../components/CategoryArt';
import { ProductRow } from '../components/Cards';
import { ClubBand } from '../components/Club';
import { CommunityCarousel } from '../components/CommunityCarousel';
import { Alert, Spinner } from '../components/common';
import { departmentOf, hueFor, inDepartment } from '../lib/departments';
import { useApi } from '../lib/useApi';
import './home.css';

const QUESTIONS = [
  ['Preciso ser membro para comprar na loja?', 'A loja é para todo mundo. Quem tem uma assinatura ativa do Club também encontra preços de membro nos produtos elegíveis.'],
  ['Como funciona o Club PetVila?', 'Você escolhe seu box e cadastra o perfil do seu cão. A cada ciclo pago, a curadoria monta o kit a partir desse perfil e das restrições cadastradas.'],
  ['Onde acompanho meu pedido?', 'Na Minha Vila você acompanha seus pedidos, entregas e solicitações de atendimento em um só lugar.'],
  ['Como escolho os produtos para o meu cão?', 'Confira as informações de tamanho, composição e indicação na página de cada produto. Se precisar de ajuda, fale com o nosso atendimento.'],
];

export default function StoreHome() {
  const products = useApi<ProductSummary[]>('/catalog/products/');
  const departments = useApi<Department[]>('/catalog/departments/');
  const moments = useApi<CommunityMediaResponse>('/community/media/?placement=home');
  const momentItems = moments.data?.items || [];
  const all = products.data || [];
  const pool = [...all].filter((p) => p.sellable && departmentOf(p))
    .sort((a, b) => Number(b.from_member_price_cents !== null) - Number(a.from_member_price_cents !== null));
  const groups = new Map<string, ProductSummary[]>();
  pool.forEach((p) => { const d = departmentOf(p)!; groups.set(d, [...(groups.get(d) || []), p]); });
  const highlights: ProductSummary[] = [];
  for (let round = 0; highlights.length < 4 && round < 4; round += 1) {
    groups.forEach((items) => { if (items[round] && highlights.length < 4) highlights.push(items[round]); });
  }
  const byDepartment = (slug: string) => all.filter((p) => inDepartment(p, slug) && p.sellable).slice(0, 4);
  const rows = (departments.data || []).filter((d) => byDepartment(d.slug).length >= 4);

  return (
    <div className="vila-home">
      <CampaignCarousel />
      <div className="vila-perks"><div className="wrap"><span>✳ Curadoria com olhar humano</span><span>♡ Preço de membro no Club</span><span>↗ Pedidos na Minha Vila</span></div></div>

      {departments.data && departments.data.length > 0 && (
        <section className="wrap vila-categories" aria-labelledby="categories-title">
          <div className="vila-section-head"><div><p className="vila-label">Cada momento tem seu cuidado</p><h2 id="categories-title">O que vai fazer o dia dele?</h2></div><Link to="/loja" className="vila-text-link">Ver a loja toda ↗</Link></div>
          <nav className="vila-category-grid" aria-label="Compre por categoria">
            {departments.data.map((d) => {
              return <Link key={d.slug} to={`/loja?section=${d.slug}`} className="vila-category" style={{ ['--hue' as string]: hueFor(d.slug) }}>
                <span className="vila-category__image"><CategoryArt slug={d.slug} icon={d.shortcut_icon} /></span>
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
          {momentItems.length > 0
            ? <div className="vila-manifesto__art vila-manifesto__art--moments"><CommunityCarousel items={momentItems} /></div>
            : <div className="vila-manifesto__art" aria-hidden="true"><span className="vila-manifesto__halo" /><DogArt /><span className="vila-manifesto__stamp">Mais carinho<br />na rotina. ♡</span></div>}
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
      <section className="vila-closing"><div className="wrap"><p className="vila-label">PetVila Club</p><h2>Cuidado que faz<br />parte da <span>rotina.</span></h2><Link to="/club" className="btn vila-button">Vem fazer parte da Vila ↗</Link><div aria-hidden="true" className="vila-closing__dog"><DogArt /></div></div></section>
    </div>
  );
}
