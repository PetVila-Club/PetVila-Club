import { useEffect, useId, useRef, useState, type FormEvent, type KeyboardEvent } from 'react';
import { Link, useLocation, useNavigate, useSearchParams } from 'react-router-dom';
import { api } from '../api/client';
import type { ProductSummary } from '../api/types';
import { money } from '../lib/format';
import { trackMarketing } from '../lib/marketing';
import { DogArt } from './Brand';

interface CategoryHit { slug: string; name: string; department: string | null }
export interface SearchResult {
  q: string;
  /** Categoria que a busca nomeia: o Enter abre direto a categoria. */
  section: CategoryHit | null;
  categories: CategoryHit[];
  products: ProductSummary[];
  total: number;
}

type Option = { kind: 'category'; to: string; hit: CategoryHit } | { kind: 'product'; to: string; product: ProductSummary }
  | { kind: 'all'; to: string };

const MIN_CHARS = 2;

export function searchTarget(q: string, result: SearchResult | null) {
  if (!q) return '/loja';
  if (result?.section) return `/loja?section=${result.section.slug}`;
  return `/loja?q=${encodeURIComponent(q)}`;
}

/**
 * Busca do cabeçalho (18/12/2026): sugere categorias e produtos da loja enquanto o tutor digita e, no Enter,
 * abre direto a categoria quando a busca é o nome de uma ("alimentação", "brinquedo de corda").
 */
export function SearchBox({ id }: { id: string }) {
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const location = useLocation();
  const current = location.pathname === '/loja' ? params.get('q') || '' : '';
  const [value, setValue] = useState(current);
  const [result, setResult] = useState<SearchResult | null>(null);
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(-1);
  const listId = useId();
  const seq = useRef(0);
  const boxRef = useRef<HTMLFormElement>(null);

  useEffect(() => setValue(current), [current]);
  // Fecha ao trocar de página.
  useEffect(() => { setOpen(false); setActive(-1); }, [location.pathname, location.search]);

  const q = value.trim();
  useEffect(() => {
    if (q.length < MIN_CHARS) { setResult(null); return; }
    const mine = ++seq.current;
    const timer = window.setTimeout(async () => {
      try {
        const data = await api<SearchResult>(`/catalog/search/?q=${encodeURIComponent(q)}`);
        if (mine === seq.current) { setResult(data); setActive(-1); }
      } catch {
        if (mine === seq.current) setResult(null);
      }
    }, 180);
    return () => window.clearTimeout(timer);
  }, [q]);

  // Fecha ao clicar fora.
  useEffect(() => {
    const onDown = (e: MouseEvent) => { if (!boxRef.current?.contains(e.target as Node)) setOpen(false); };
    document.addEventListener('mousedown', onDown);
    return () => document.removeEventListener('mousedown', onDown);
  }, []);

  const fresh = result && result.q === q ? result : null;
  const options: Option[] = fresh ? [
    ...fresh.categories.map((hit): Option => ({ kind: 'category', to: `/loja?section=${hit.slug}`, hit })),
    ...fresh.products.map((product): Option => ({ kind: 'product', to: `/loja/${product.slug}`, product })),
    ...(fresh.total > 0 ? [{ kind: 'all', to: `/loja?q=${encodeURIComponent(q)}` } as Option] : []),
  ] : [];
  const showList = open && q.length >= MIN_CHARS && fresh !== null;

  const go = (to: string) => {
    setOpen(false);
    setActive(-1);
    navigate(to);
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (showList && active >= 0 && options[active]) return go(options[active].to);
    if (!q) return go('/loja');
    let res = fresh;
    if (!res) {
      try { res = await api<SearchResult>(`/catalog/search/?q=${encodeURIComponent(q)}`); } catch { res = null; }
    }
    // Busca que abre direto a categoria não passa por /loja?q=, onde as outras são contadas.
    if (res?.section) trackMarketing({ name: 'Search', search: q }, `search:${q.toLowerCase()}`);
    go(searchTarget(q, res));
  };

  const onKey = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key === 'Escape') { setOpen(false); setActive(-1); return; }
    if (!showList || options.length === 0) return;
    if (e.key === 'ArrowDown') { e.preventDefault(); setActive((i) => (i + 1) % options.length); }
    if (e.key === 'ArrowUp') { e.preventDefault(); setActive((i) => (i <= 0 ? options.length - 1 : i - 1)); }
  };

  const optId = (i: number) => `${listId}-opt-${i}`;
  const cats = options.filter((o) => o.kind === 'category');
  const prods = options.filter((o) => o.kind === 'product');
  const index = (o: Option) => options.indexOf(o);

  return (
    <form className="search" role="search" onSubmit={submit} ref={boxRef}>
      <label htmlFor={id} className="visually-hidden">Buscar produtos</label>
      <input
        id={id} type="search" value={value} autoComplete="off" placeholder="O que o seu cão precisa hoje?"
        role="combobox" aria-expanded={showList} aria-controls={listId} aria-autocomplete="list"
        aria-activedescendant={showList && active >= 0 ? optId(active) : undefined}
        onChange={(e) => { setValue(e.target.value); setOpen(true); }}
        onFocus={() => setOpen(true)} onKeyDown={onKey}
      />
      <button type="submit" aria-label="Buscar">
        <svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true"><circle cx="11" cy="11" r="6.5" fill="none" stroke="currentColor" strokeWidth="2" /><path d="m16 16 4.5 4.5" stroke="currentColor" strokeWidth="2" strokeLinecap="round" /></svg>
      </button>
      {showList && (
        <div className="suggest" id={listId} role="listbox" aria-label="Sugestões da loja">
          {options.length === 0 && (
            <p className="suggest__empty">Nada na loja com “{q}”. Tente outra palavra, como ração, mordedor ou banho.</p>
          )}
          {cats.length > 0 && (
            <div className="suggest__group" role="group" aria-label="Categorias">
              <p className="suggest__title">Categorias</p>
              {cats.map((o) => o.kind === 'category' && (
                <Link key={o.hit.slug} id={optId(index(o))} role="option" aria-selected={active === index(o)} to={o.to}
                  className={`suggest__cat ${active === index(o) ? 'is-on' : ''}`} onClick={() => setOpen(false)}
                  onMouseEnter={() => setActive(index(o))}>
                  <span>{o.hit.name}</span>
                  {o.hit.department && <small>em {o.hit.department}</small>}
                </Link>
              ))}
            </div>
          )}
          {prods.length > 0 && (
            <div className="suggest__group" role="group" aria-label="Produtos">
              <p className="suggest__title">Produtos</p>
              {prods.map((o) => o.kind === 'product' && (
                <Link key={o.product.slug} id={optId(index(o))} role="option" aria-selected={active === index(o)} to={o.to}
                  className={`suggest__product ${active === index(o) ? 'is-on' : ''}`} onClick={() => setOpen(false)}
                  onMouseEnter={() => setActive(index(o))}>
                  <span className="suggest__pic" aria-hidden="true">{o.product.picture ? <img src={o.product.picture} alt="" /> : <DogArt />}</span>
                  <span className="suggest__name">{o.product.name}</span>
                  {(o.product.promo?.price_cents ?? o.product.from_price_cents) !== null && (
                    <span className="suggest__price">{money(o.product.promo?.price_cents ?? o.product.from_price_cents)}</span>
                  )}
                </Link>
              ))}
            </div>
          )}
          {fresh && fresh.total > 0 && (() => {
            const all = options[options.length - 1];
            return (
              <Link id={optId(options.length - 1)} role="option" aria-selected={active === options.length - 1} to={all.to}
                className={`suggest__all ${active === options.length - 1 ? 'is-on' : ''}`} onClick={() => setOpen(false)}
                onMouseEnter={() => setActive(options.length - 1)}>
                Ver {fresh.total === 1 ? 'o resultado' : `os ${fresh.total} resultados`} para “{q}”
              </Link>
            );
          })()}
        </div>
      )}
    </form>
  );
}
