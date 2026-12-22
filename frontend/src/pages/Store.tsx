import { useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import type { Department, ProductSummary } from '../api/types';
import { ProductCard } from '../components/Cards';
import { Alert, Empty, Spinner } from '../components/common';
import { Carousel, useSectionBanners } from '../components/CampaignCarousel';
import { PageHero } from '../components/PageHero';
import type { SearchResult } from '../components/SearchBox';
import { useAuth } from '../lib/auth';
import { findSection } from '../lib/departments';
import { useApi } from '../lib/useApi';
import { EMPTY_FOOD, FoodFilters, matchesFood, type FoodFilter } from '../components/FoodFilters';
import { useMemberPricing } from '../lib/memberPricing';
import './store.css';

type Sort = 'relevance' | 'price-asc' | 'price-desc' | 'member';

export default function Store() {
  const [params, setParams] = useSearchParams();
  // Links antigos de "Ração recorrente" (?food=1) caem em Alimentos: a recorrência agora é escolhida no carrinho.
  const section = params.get('section') || (params.get('food') === '1' ? 'alimentos' : '');
  const q = params.get('q') || '';
  const { user } = useAuth();
  const memberPricing = useMemberPricing();
  const [chosenSort, setSort] = useState<Sort>('relevance');
  const [memberFilter, setOnlyMember] = useState(false);
  // Preço de membro desligado no /admin: o filtro e a ordem por ele somem e deixam de valer.
  const onlyMember = memberPricing && memberFilter;
  const sort = !memberPricing && chosenSort === 'member' ? 'relevance' : chosenSort;
  const query = new URLSearchParams();
  if (section) query.set('section', section);
  if (q) query.set('q', q);
  const products = useApi<ProductSummary[]>(`/catalog/products/?${query.toString()}`);
  const departments = useApi<Department[]>('/catalog/departments/');
  // Na busca: categorias que combinam com o que foi digitado viram atalhos ("ração" → Ração seca, Ração úmida).
  const search = useApi<SearchResult>(q ? `/catalog/search/?q=${encodeURIComponent(q)}` : null);
  const related = q ? search.data?.categories ?? [] : [];
  const { department, sub } = findSection(departments.data, section);

  const hasMember = (p: ProductSummary) => p.from_member_price_cents !== null
    || (p.from_price_cents !== null && p.from_list_price_cents !== null && p.from_price_cents < p.from_list_price_cents);
  const [food, setFood] = useState<FoodFilter>(EMPTY_FOOD);
  const foodProducts = (products.data || []).filter((p) => p.food);
  // Filtros de ração aparecem quando a vitrine tem ração (Alimentos, Ração seca ou uma busca por ração).
  const showFood = foodProducts.length > 0;
  const list = (products.data || []).filter((p) => (!onlyMember || hasMember(p)) && (!showFood || matchesFood(p, food)));
  const price = (p: ProductSummary) => p.from_price_cents ?? Number.MAX_SAFE_INTEGER;
  const sorted = sort === 'relevance' ? list : [...list].sort((a, b) => {
    if (sort === 'price-asc') return price(a) - price(b);
    if (sort === 'price-desc') return price(b) - price(a);
    return Number(hasMember(b)) - Number(hasMember(a));
  });

  const title = sub?.name || department?.name || 'Todos os produtos';
  const go = (next: Record<string, string>) => setParams(next, { replace: true });
  const openDept = department?.slug ?? null;
  // Banners da store > Loja: do departamento aberto ou, sem eles, os da loja toda. Na busca, não aparecem.
  const banners = useSectionBanners('loja', section, !q);
  const crumbs = <>
    <Link to="/">Início</Link> / <Link to="/loja">Loja</Link>
    {department && <> / {sub ? <Link to={`/loja?section=${department.slug}`}>{department.name}</Link> : <span>{department.name}</span>}</>}
    {sub && <> / <span>{sub.name}</span></>}
  </>;
  const subs = related.length > 0 ? (
    <div className="shop__subs" role="group" aria-label="Categorias relacionadas à busca">
      {related.map((c) => (
        <button key={c.slug} type="button" onClick={() => go({ section: c.slug })}>{c.name}</button>
      ))}
    </div>
  ) : department && !sub && department.children.length > 0 && (
    <div className="shop__subs" role="group" aria-label={`Subcategorias de ${department.name}`}>
      {department.children.map((c) => (
        <button key={c.slug} type="button" onClick={() => go({ section: c.slug })}>{c.name}</button>
      ))}
    </div>
  );

  return (
    <>
      {banners.ready && banners.banners.length > 0 ? (
        <>
          <Carousel banners={banners.banners} autoplaySeconds={banners.autoplaySeconds} variant="page" pageTitle={false} />
          <div className="wrap shop-head">
            <nav className="shop-head__crumbs" aria-label="Trilha">{crumbs}</nav>
            <h1>{title}</h1>
            {subs}
          </div>
        </>
      ) : (
      <PageHero
        tone={department ? 'chamego' : 'patinha'}
        label={q ? 'Busca na loja' : department ? 'A loja da sua Vila' : 'Cada momento tem seu cuidado'}
        title={q ? <>Resultados para “{q}”</> : title}
        emphasis={!q && !department ? 'da Vila.' : undefined}
        art={department ? { category: department.slug, icon: department.shortcut_icon } : 'boxes'}
        compact={Boolean(q || sub)}
        crumbs={crumbs}
      >
        {!q && !department && <p>Brinquedos, snacks, higiene e alimentação, com o mesmo olhar da curadoria PetVila.</p>}
        {subs}
      </PageHero>
      )}
    <div className="wrap shop">
      {!user?.is_member && (
        <Link to="/club" className="shop__club">
          {memberPricing
            ? <span><strong>Preço de membro:</strong> quem assina o Club paga menos nos produtos marcados.</span>
            : <span><strong>Club PetVila:</strong> todo mês, um box montado para o seu cão, com frete grátis.</span>}
          <span className="shop__club-cta">Conhecer o Club</span>
        </Link>
      )}

      <div className="shop__layout">
        <aside className="shop__side" aria-label="Filtros">
          <p className="shop__side-title">Categorias</p>
          <ul className="shop__tree">
            <li><button type="button" className={!section ? 'is-on' : ''} onClick={() => go(q ? { q } : {})}>Todos os produtos</button></li>
            {departments.data?.map((d) => (
              <li key={d.slug}>
                <button type="button" className={`shop__dept ${section === d.slug ? 'is-on' : ''}`} onClick={() => go({ section: d.slug })}>{d.name}</button>
                {openDept === d.slug && d.children.length > 0 && (
                  <ul className="shop__subtree">
                    {d.children.map((c) => (
                      <li key={c.slug}><button type="button" className={section === c.slug ? 'is-on' : ''} onClick={() => go({ section: c.slug })}>{c.name}</button></li>
                    ))}
                  </ul>
                )}
              </li>
            ))}
          </ul>
          {memberPricing && (
            <label className="check shop__member">
              <input type="checkbox" checked={onlyMember} onChange={(e) => setOnlyMember(e.target.checked)} />
              Só produtos com preço de membro
            </label>
          )}
          {showFood && <FoodFilters products={foodProducts} value={food} onChange={setFood} />}
        </aside>

        <section className="shop__results" aria-label="Produtos">
          <div className="shop__bar">
            <p className="small muted" aria-live="polite">{products.data ? `${sorted.length} ${sorted.length === 1 ? 'produto' : 'produtos'}` : ''}</p>
            <label className="shop__sort small">
              <span>Ordenar por</span>
              <select value={sort} onChange={(e) => setSort(e.target.value as Sort)}>
                <option value="relevance">Destaques</option>
                {memberPricing && <option value="member">Preço de membro primeiro</option>}
                <option value="price-asc">Menor preço</option>
                <option value="price-desc">Maior preço</option>
              </select>
            </label>
          </div>
          {products.loading && <Spinner />}
          {products.error && <Alert tone="error">{products.error.message}</Alert>}
          {products.data && sorted.length === 0 && (q
            ? <Empty title="Não achamos esse produto">Tente outra palavra, como ração, mordedor, brinquedo ou banho, ou navegue pelas categorias.</Empty>
            : <Empty title="Nada por aqui ainda">Estamos escolhendo os produtos desta categoria. Volte em breve.</Empty>)}
          {sorted.length > 0 && <div className="shop__grid">{sorted.map((p) => <ProductCard key={p.slug} product={p} />)}</div>}
        </section>
      </div>
    </div>
    </>
  );
}
