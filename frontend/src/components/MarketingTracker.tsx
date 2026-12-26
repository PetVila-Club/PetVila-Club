import { useEffect, useRef, useSyncExternalStore } from 'react';
import { Link, useLocation } from 'react-router-dom';
import { useCart } from '../lib/cart';
import {
  CONVERSION_EVENT, enterPage, isConfirmationPath, isPrivatePath, marketingState, setConsent, startMarketing, subscribe, syncConversions, trackMarketing,
} from '../lib/marketing';
import { countsAsPage } from '../lib/siteMetrics';
import './cookie-notice.css';

export const useMarketing = () => useSyncExternalStore(subscribe, marketingState, marketingState);
const POLL_MS = 15_000;
const POLL_TIMES = 80; // 20 minutos: tempo de sobra para pagar o Pix com a página aberta

/** Observa a loja para a medição de anúncios. Não mostra nada e não participa da compra. */
export function MarketingTracker() {
  const { pathname, search } = useLocation();
  const { items } = useCart();
  const { active, consent } = useMarketing();
  const checkoutSent = useRef(false);

  useEffect(() => { void startMarketing(); }, []);

  useEffect(() => {
    if (!countsAsPage(pathname)) return;
    enterPage(pathname);
    checkoutSent.current = false;
    if (pathname === '/club') trackMarketing({ name: 'ViewContent', plan: '*' }, 'view:club');
    const plan = pathname.match(/^\/assinar\/([a-z0-9-]+)\/?$/)?.[1];
    if (plan) trackMarketing({ name: 'InitiateCheckout', plan }, `checkout:plan:${plan}`);
  }, [pathname]);

  useEffect(() => {
    const q = pathname === '/loja' ? (new URLSearchParams(search).get('q') || '').trim().toLowerCase() : '';
    if (q) trackMarketing({ name: 'Search', search: q }, `search:${q}`);
  }, [pathname, search]);

  useEffect(() => {
    if (pathname !== '/checkout' || !items.length || checkoutSent.current) return;
    checkoutSent.current = true;
    const list = items.map((i) => ({ sku_id: i.sku_id, quantity: i.quantity }));
    trackMarketing({ name: 'InitiateCheckout', items: list }, `checkout:${list.map((i) => `${i.sku_id}x${i.quantity}`).join(',')}`);
  }, [pathname, items]);

  // Pix pago com a página aberta, volta do cartão, contato e cadastro: o servidor confirma e o Pixel acompanha.
  useEffect(() => {
    if (!active || consent !== 'granted') return;
    const sync = () => { if (document.visibilityState === 'visible') void syncConversions(); };
    window.addEventListener(CONVERSION_EVENT, sync);
    let left = POLL_TIMES;
    const timer = isConfirmationPath(pathname) ? window.setInterval(() => { if (left-- > 0) sync(); }, POLL_MS) : undefined;
    return () => { window.removeEventListener(CONVERSION_EVENT, sync); window.clearInterval(timer); };
  }, [active, consent, pathname]);

  return null;
}

/** Aviso de cookies. Só existe com a integração ligada; aceitar e recusar têm o mesmo peso. */
export function CookieNotice() {
  const { active, consent } = useMarketing();
  const { pathname } = useLocation();
  // Fora do caminho de quem está pagando.
  if (!active || consent || isPrivatePath(pathname) || isConfirmationPath(pathname) || pathname === '/checkout') return null;
  return (
    <section className="cookies" aria-label="Cookies de marketing">
      <p><strong>Podemos usar cookies de marketing?</strong> Eles mostram à Meta (Facebook e Instagram) quais anúncios trouxeram você e o que funcionou. A loja funciona igual se você recusar. <Link to="/privacidade#cookies">Saiba mais</Link></p>
      <div className="cookies__actions">
        <button type="button" className="btn btn--sm" onClick={() => setConsent('denied')}>Recusar</button>
        <button type="button" className="btn btn--sm" onClick={() => setConsent('granted')}>Aceitar</button>
      </div>
    </section>
  );
}

/** Mudar de ideia, na Política de privacidade. */
export function CookieChoice() {
  const { active, consent } = useMarketing();
  if (!active) return <p className="small muted">No momento, a loja não usa cookies de marketing.</p>;
  return (
    <p>
      <button type="button" className="btn btn--ghost btn--sm" onClick={() => setConsent(consent === 'granted' ? 'denied' : 'granted')}>
        {consent === 'granted' ? 'Recusar cookies de marketing' : 'Aceitar cookies de marketing'}
      </button>{' '}
      <span className="small muted" role="status">
        {consent === 'granted' ? 'Você aceitou neste navegador.' : consent === 'denied' ? 'Você recusou neste navegador.' : 'Você ainda não escolheu.'}
      </span>
    </p>
  );
}
