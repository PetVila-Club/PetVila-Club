import { useEffect, useRef } from 'react';
import { useLocation } from 'react-router-dom';
import { useAuth } from '../lib/auth';
import { useCart } from '../lib/cart';
import { countsAsPage, flushOnLeave, purchaseFromUrl, track } from '../lib/siteMetrics';

/** Observa a loja (página, carrinho, conta e compra fechada) sem participar dela. Não mostra nada na tela. */
export function SiteMetrics() {
  const { pathname, search } = useLocation();
  const { items } = useCart();
  const { user } = useAuth();
  const admin = pathname === '/admin' || pathname.startsWith('/admin/');
  const lastPath = useRef('');
  const hadItems = useRef(false);

  useEffect(flushOnLeave, []);

  useEffect(() => {
    if (!countsAsPage(pathname)) return;
    const purchase = purchaseFromUrl(pathname, search);
    if (lastPath.current !== pathname) {
      lastPath.current = pathname;
      track({ type: 'page', path: pathname });
    }
    if (purchase) track({ type: 'purchase', ...purchase }, true);
  }, [pathname, search]);

  useEffect(() => {
    if (admin || (!items.length && !hadItems.current)) return;
    hadItems.current = items.length > 0;
    track({ type: 'cart', items: items.map((i) => ({ sku_id: i.sku_id, quantity: i.quantity, recurring: !!i.recurring })) });
  }, [items, admin]);

  useEffect(() => {
    if (user && !admin) track({ type: 'identify' });
  }, [user?.id, admin]); // eslint-disable-line react-hooks/exhaustive-deps

  return null;
}
