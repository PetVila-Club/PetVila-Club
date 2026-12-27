import { useEffect, useState } from 'react';
import { Link, NavLink, Outlet, useLocation, useMatch, useSearchParams } from 'react-router-dom';
import type { Department, ProductSummary } from '../api/types';
import { useAuth } from '../lib/auth';
import { useCart } from '../lib/cart';
import { findSection, hueFor, inDepartment } from '../lib/departments';
import { money } from '../lib/format';
import { useApi } from '../lib/useApi';
import { useContacts } from '../lib/contacts';
import { DogArt, Logo } from './Brand';
import { CampaignInvite } from './CampaignInvite';
import { CookieNotice, useMarketing } from './MarketingTracker';
import { SearchBox } from './SearchBox';
import { usePromoMenu } from '../lib/promoMenu';
import { usePageMeta } from '../lib/pageMeta';
import { useMemberPricing } from '../lib/memberPricing';
import './layout.css';

/** Painel que abre ao passar o mouse (ou focar) num departamento: subcategorias e alguns produtos. */
function MegaPanel({ department, products, onPick }: { department: Department; products: ProductSummary[]; onPick: () => void }) {
  const picks = products.filter((p) => inDepartment(p, department.slug) && p.sellable).slice(0, 3);
  return (
    <div className="mega" role="region" aria-label={department.name}>
      <div className="wrap mega__in">
        <div className="mega__links">
          <p className="mega__title">{department.name}</p>
          <ul>
            {department.children.map((c) => (
              <li key={c.slug}><Link to={`/loja?section=${c.slug}`} onClick={onPick}>{c.name}</Link></li>
            ))}
          </ul>
          <Link to={`/loja?section=${department.slug}`} className="mega__all" onClick={onPick}>Ver tudo em {department.name}</Link>
        </div>
        {picks.length > 0 && (
          <div className="mega__products">
            {picks.map((p) => (
              <Link key={p.slug} to={`/loja/${p.slug}`} className="mega__product" onClick={onPick}>
                <span className="mega__pic" style={{ ['--hue' as string]: hueFor(department.slug) }} aria-hidden="true">
                  {p.picture ? <img src={p.picture} alt="" /> : <DogArt />}
                </span>
                <span className="mega__name">{p.name}</span>
                <span className="mega__price">{money(p.from_price_cents)}</span>
                {p.from_member_price_cents !== null && p.from_member_price_cents < (p.from_price_cents ?? 0) && (
                  <span className="mega__club">{money(p.from_member_price_cents)} no Club</span>
                )}
              </Link>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}

export function Layout() {
  const memberPricing = useMemberPricing();
  const { user } = useAuth();
  const { count } = useCart();
  const [open, setOpen] = useState(false);
  const [hover, setHover] = useState<string | null>(null);
  const location = useLocation();
  usePageMeta(location.pathname);
  const [params] = useSearchParams();
  const departments = useApi<Department[]>('/catalog/departments/');
  const contacts = useContacts();
  const marketing = useMarketing();
  const products = useApi<ProductSummary[]>('/catalog/products/');
  const section = location.pathname === '/loja' ? params.get('section') || '' : '';
  // Link "Promoções": texto e quando aparece vêm do /admin (Banners da store › Promoções). No modo automático
  // ele só aparece quando há produto com promoção vigente (a vitrine se monta sozinha).
  const promoMenu = usePromoMenu();
  const hasPromo = promoMenu.visibility === 'always'
    || (promoMenu.visibility === 'auto' && Boolean(products.data?.some((p) => p.on_promo)));
  const onPromoPage = location.pathname === '/promocoes';
  const activeDept = findSection(departments.data, section).department?.slug
    ?? null;

  // Filtros e buscas alteram a query sem iniciar uma nova página.
  // As vitrines compartilham a rolagem, assim como as abas da Minha Vila.
  const inVila = useMatch('/minha-vila/*');
  const inStore = useMatch('/loja');
  const inPromotions = useMatch('/promocoes');
  const scrollKey = inVila ? '/minha-vila' : inStore || inPromotions ? '/loja' : location.pathname;

  useEffect(() => {
    setOpen(false);
    setHover(null);
  }, [location.pathname, location.search]);

  useEffect(() => {
    window.scrollTo({ top: 0 });
  }, [scrollKey]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') setHover(null); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  const close = () => { setHover(null); setOpen(false); };
  // Logo e "Store" levam à página inicial. Já nela, a rota não muda: fecha o menu e volta ao topo.
  const goHome = () => { close(); if (location.pathname === '/') window.scrollTo({ top: 0, behavior: 'smooth' }); };

  return (
    <>
      <a href="#conteudo" className="skip-link">Pular para o conteúdo</a>
      <div className="topbar">
        <div className="topbar__track">
          {[false, true].map((duplicate) => (
            <div className="topbar__in" key={String(duplicate)} aria-hidden={duplicate || undefined}>
              {[0, 1, 2, 3].map((repeat) => (
                <p key={repeat} aria-hidden={duplicate || repeat > 0 || undefined}>
                  {user?.is_member ? (
                    memberPricing ? <>Você é membro do Club: o preço de membro já aparece nos produtos.</>
                      : <>Você é membro do Club: todo mês tem box novo para o seu cão, com frete grátis.</>
                  ) : (
                    <>{memberPricing ? <>Membros do Club pagam <strong>preço de membro</strong> em produtos da loja.</>
                      : <>Club PetVila: todo mês, <strong>um box para o seu cão</strong>, com frete grátis.</>} <Link to="/club" tabIndex={duplicate || repeat > 0 ? -1 : undefined}>Conheça o Club</Link></>
                  )}
                </p>
              ))}
            </div>
          ))}
        </div>
      </div>
      <header className={`hdr ${location.pathname === '/' ? 'hdr--home' : ''}`} onMouseLeave={() => setHover(null)}>
        <div className="hdr__in wrap">
          <button type="button" className="hdr__icon hdr__menu" aria-expanded={open} aria-controls="menu-mobile" onClick={() => setOpen((v) => !v)}>
            <span className="visually-hidden">Categorias</span>
            <svg viewBox="0 0 24 24" width="24" height="24" aria-hidden="true"><path d="M3 6h18M3 12h18M3 18h18" stroke="currentColor" strokeWidth="2" strokeLinecap="round" /></svg>
          </button>
          <Link to="/" className="hdr__home" onClick={goHome} aria-label="PetVila Club, início"><Logo height="2.1rem" /></Link>
          <div className="hdr__search"><SearchBox id="busca-topo" /></div>
          <div className="hdr__actions">
            <NavLink to="/club" className="hdr__club">Club</NavLink>
            <NavLink to="/" className="hdr__club hdr__store" onClick={goHome}>Store</NavLink>
            <NavLink to={user ? '/minha-vila' : '/entrar'} className="hdr__icon" aria-label={user ? 'Minha Vila' : 'Entrar'}>
              <svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true"><circle cx="12" cy="8.5" r="3.8" fill="none" stroke="currentColor" strokeWidth="2" /><path d="M4.5 20c1.2-3.6 4-5.4 7.5-5.4s6.3 1.8 7.5 5.4" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" /></svg>
              <span className="hdr__icon-label">{user ? 'Minha Vila' : 'Entrar'}</span>
            </NavLink>
            <NavLink to="/carrinho" className="hdr__icon hdr__cart" aria-label={`Carrinho, ${count} ${count === 1 ? 'item' : 'itens'}`}>
              <svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true"><path d="M4 5h2l2.2 10.2a2 2 0 0 0 2 1.6h6.6a2 2 0 0 0 2-1.5L20 9H7" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" /><circle cx="10" cy="20" r="1.4" fill="currentColor" /><circle cx="17" cy="20" r="1.4" fill="currentColor" /></svg>
              {count > 0 && <span className="hdr__badge" aria-hidden="true">{count}</span>}
            </NavLink>
          </div>
        </div>
        <div className="wrap hdr__search-mobile"><SearchBox id="busca-celular" /></div>

        {/* Desktop: departamentos com painel ao passar o mouse */}
        <nav className="depts" aria-label="Categorias da loja">
          <ul className="wrap depts__in">
            {departments.data?.map((d) => (
              <li key={d.slug} onMouseEnter={() => setHover(d.slug)} onFocus={() => setHover(d.slug)}>
                <Link to={`/loja?section=${d.slug}`} className={`depts__link ${activeDept === d.slug ? 'active' : ''} ${hover === d.slug ? 'is-hover' : ''}`}
                  aria-expanded={d.children.length > 0 ? hover === d.slug : undefined} onClick={close}>
                  {d.name}
                  {d.children.length > 0 && <svg viewBox="0 0 12 12" width="10" height="10" aria-hidden="true"><path d="m2.5 4.5 3.5 3.5 3.5-3.5" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" /></svg>}
                </Link>
                {hover === d.slug && d.children.length > 0 && <MegaPanel department={d} products={products.data || []} onPick={close} />}
              </li>
            ))}
            {hasPromo && (
              <li><Link to="/promocoes" className={`depts__link depts__link--promo ${onPromoPage ? 'active' : ''}`} onClick={close}>{promoMenu.label}</Link></li>
            )}
          </ul>
        </nav>

        {/* Celular: departamentos em acordeão */}
        <nav id="menu-mobile" className={`mmenu ${open ? 'is-open' : ''}`} aria-label="Categorias da loja">
          <div className="wrap">
            {departments.data?.map((d) => d.children.length > 0 ? (
              <details key={d.slug} className="mmenu__group" open={activeDept === d.slug}>
                <summary>{d.name}</summary>
                <ul>
                  {d.children.map((c) => <li key={c.slug}><Link to={`/loja?section=${c.slug}`}>{c.name}</Link></li>)}
                  <li><Link to={`/loja?section=${d.slug}`} className="mmenu__all">Ver tudo em {d.name}</Link></li>
                </ul>
              </details>
            ) : (
              <Link key={d.slug} to={`/loja?section=${d.slug}`} className="mmenu__single">{d.name}</Link>
            ))}
            {hasPromo && <Link to="/promocoes" className="mmenu__single mmenu__promo">{promoMenu.label}</Link>}
            <Link to="/club" className="mmenu__single mmenu__club">Club PetVila</Link>
            <Link to="/" className="mmenu__single" onClick={goHome}>Store PetVila</Link>
            <Link to="/sobre" className="mmenu__single">Sobre a PetVila</Link>
          </div>
        </nav>
      </header>
      <main id="conteudo" tabIndex={-1}>
        <Outlet />
      </main>
      <CampaignInvite />
      <CookieNotice />
      <footer className="ftr dark">
        <div className="wrap ftr__in">
          <div className="ftr__brand">
            <Logo tone="light" height="2.4rem" />
            <p>Cuidado que faz parte da rotina.</p>
          </div>
          <nav aria-label="Loja" className="ftr__col">
            <p className="ftr__title">Loja</p>
            <Link to="/loja">Todos os produtos</Link>
            {departments.data?.map((d) => <Link key={d.slug} to={`/loja?section=${d.slug}`}>{d.name}</Link>)}
            {hasPromo && <Link to="/promocoes">{promoMenu.label}</Link>}
          </nav>
          <nav aria-label="Club" className="ftr__col">
            <p className="ftr__title">Club</p>
            <Link to="/club">Club e planos</Link>
            <Link to="/" onClick={goHome}>Store</Link>
            <Link to="/sobre">Sobre a PetVila</Link>
            <Link to="/minha-vila">Minha Vila</Link>
          </nav>
          <nav aria-label="Ajuda" className="ftr__col">
            <p className="ftr__title">Ajuda</p>
            <Link to="/ajuda">Ajuda e atendimento</Link>
            <Link to="/privacidade">Privacidade</Link>
            {marketing.active && <Link to="/privacidade#cookies">Cookies</Link>}
            <Link to="/termos">Termos de contratação</Link>
          </nav>
          <p className="ftr__legal small">Pet Vila Club LTDA · CNPJ 69.194.320/0001-26 · Atendimento: <a href={`mailto:${contacts.email('atendimento')}`}>{contacts.email('atendimento')}</a> · Contato: <a href={`mailto:${contacts.email('contato')}`}>{contacts.email('contato')}</a></p>
        </div>
        <div className="wrap ftr__signature" aria-hidden="true"><Logo tone="light" height="auto" /></div>
      </footer>
    </>
  );
}
