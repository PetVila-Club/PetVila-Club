import { useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import type { ProductSummary } from '../api/types';
import { ProductCard } from '../components/Cards';
import { Alert, Empty, Spinner } from '../components/common';
import { Carousel, useSectionBanners } from '../components/CampaignCarousel';
import { PageHero } from '../components/PageHero';
import { usePromoMenu } from '../lib/promoMenu';
import { useApi } from '../lib/useApi';
import './store.css';

type Sort = 'off' | 'price-asc' | 'price-desc' | 'ending';

/** Departamento do produto (a categoria de cima da árvore), para os filtros da vitrine. */
const deptOf = (p: ProductSummary) => p.store_category?.parent ?? (p.store_category ? { slug: p.store_category.slug, name: p.store_category.name } : null);

/**
 * Vitrine de Promoções (/promocoes): junta sozinha todos os produtos da loja com preço promocional vigente
 * (o preço promocional e o período são cadastrados no produto, no /admin). Quando a promoção acaba, o produto sai.
 * No topo, os banners da aba Promoções em Banners da store; sem banner no ar, o cabeçalho padrão.
 */
export default function Promotions() {
  const [params, setParams] = useSearchParams();
  const dept = params.get('section') || '';
  const [sort, setSort] = useState<Sort>('off');
  const products = useApi<ProductSummary[]>('/catalog/products/?promo=1');
  const banners = useSectionBanners('promocoes');
  const head = usePromoMenu();

  const all = products.data || [];
  const departments = [...new Map(all.map(deptOf).filter(Boolean).map((d) => [d!.slug, d!])).values()]
    .sort((a, b) => a.name.localeCompare(b.name, 'pt-BR'));
  const list = all.filter((p) => !dept || deptOf(p)?.slug === dept);
  const off = (p: ProductSummary) => p.promo?.off_pct ?? 0;
  const price = (p: ProductSummary) => p.promo?.price_cents ?? p.from_price_cents ?? Number.MAX_SAFE_INTEGER;
  const ends = (p: ProductSummary) => (p.promo?.ends_at ? Date.parse(p.promo.ends_at) : Number.MAX_SAFE_INTEGER);
  const sorted = [...list].sort((a, b) => {
    if (sort === 'price-asc') return price(a) - price(b);
    if (sort === 'price-desc') return price(b) - price(a);
    if (sort === 'ending') return ends(a) - ends(b);
    return off(b) - off(a);
  });

  const crumbs = <><Link to="/">Início</Link> / <Link to="/loja">Loja</Link> / <span>{head.label}</span></>;
  const filters = departments.length > 1 && (
    <div className="shop__subs" role="group" aria-label="Filtrar promoções por departamento">
      <button type="button" className={!dept ? 'is-on' : ''} aria-pressed={!dept} onClick={() => setParams({}, { replace: true })}>Todas</button>
      {departments.map((d) => (
        <button key={d.slug} type="button" className={dept === d.slug ? 'is-on' : ''} aria-pressed={dept === d.slug}
          onClick={() => setParams({ section: d.slug }, { replace: true })}>{d.name}</button>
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
            <h1>{head.title}</h1>
            {filters}
          </div>
        </>
      ) : (
        <PageHero tone="patinha" label={head.intro} title={head.title} emphasis={head.emphasis} art="boxes" crumbs={crumbs}>
          {head.description && <p>{head.description}</p>}
          {filters}
        </PageHero>
      )}
      <div className="wrap shop shop--promo">
        <section className="shop__results" aria-label="Produtos em promoção">
          <div className="shop__bar">
            <p className="small muted" aria-live="polite">{products.data ? `${sorted.length} ${sorted.length === 1 ? 'produto em promoção' : 'produtos em promoção'}` : ''}</p>
            <label className="shop__sort small">
              <span>Ordenar por</span>
              <select value={sort} onChange={(e) => setSort(e.target.value as Sort)}>
                <option value="off">Maior desconto</option>
                <option value="ending">Acabando primeiro</option>
                <option value="price-asc">Menor preço</option>
                <option value="price-desc">Maior preço</option>
              </select>
            </label>
          </div>
          {products.loading && <Spinner />}
          {products.error && <Alert tone="error">{products.error.message}</Alert>}
          {products.data && sorted.length === 0 && (
            <Empty title="Nenhuma promoção no ar agora">
              As próximas aparecem aqui assim que começarem. Enquanto isso, <Link to="/loja">veja todos os produtos</Link>.
            </Empty>
          )}
          {sorted.length > 0 && <div className="shop__grid">{sorted.map((p) => <ProductCard key={p.slug} product={p} />)}</div>}
        </section>
      </div>
    </>
  );
}
