import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { api } from '../api/client';
import type { FoodQuote, Quote } from '../api/types';
import { ClubCartOffer, ClubGain } from '../components/Club';
import { Alert, Spinner } from '../components/common';
import { freqText, pct, perText, RecurringToggle } from '../components/Recurring';
import { RECURRING_MAX_QTY, useCart } from '../lib/cart';
import { money } from '../lib/format';
import { errorMessage } from '../lib/useApi';
import { SectionBanners } from '../components/CampaignCarousel';
import { PageHero } from '../components/PageHero';
import { offPct, promoSavings, PromoTag } from '../components/PromoPrice';
import '../components/recurring.css';

export default function Cart() {
  const cart = useCart();
  const [quote, setQuote] = useState<Quote | null>(null);
  const [food, setFood] = useState<FoodQuote | null>(null);
  const [error, setError] = useState('');

  useEffect(() => {
    const once = cart.oneTime.map(({ sku_id, quantity }) => ({ sku_id, quantity }));
    const monthly = cart.recurring.map(({ sku_id, quantity, frequency_days }) => ({ sku_id, quantity, frequency_days }));
    Promise.all([
      once.length ? api<Quote>('/checkout/quote/', { body: { items: once } }) : Promise.resolve(null),
      monthly.length ? api<FoodQuote>('/checkout/food/quote/', { body: { items: monthly } }) : Promise.resolve(null),
    ])
      .then(([q, f]) => { setQuote(q); setFood(f); setError(''); })
      .catch((err) => setError(errorMessage(err)));
  }, [cart.items]); // eslint-disable-line react-hooks/exhaustive-deps

  if (!cart.items.length) {
    return (
      <>
      <PageHero tone="patinha" art="dog" label="Sua sacola da Vila" title="Seu carrinho" emphasis="está vazio.">
        <p>Brinquedos, snacks, higiene e alimentação esperando por ele.</p>
        <Link to="/loja" className="btn vila-button">Explorar a loja ↗</Link>
      </PageHero>
      <SectionBanners section="carrinho" inline />
      </>
    );
  }

  const ready = (!cart.oneTime.length || quote) && (!cart.recurring.length || food);
  const rate = food?.discount_rate ?? quote?.recurring_discount_rate ?? 0;
  const problems = [...(quote?.problems || []), ...(food?.problems || [])];

  return (
    <>
    <PageHero tone="chamego" compact art="dog" label="Sua sacola da Vila" title="Seu" emphasis="carrinho">
      <p>Ração pode vir só desta vez ou com recorrência{rate > 0 ? `, com ${pct(rate)} de desconto` : ''}. Os boxes do Club têm contratação própria.</p>
    </PageHero>
    <div className="wrap page">
      {error && <Alert tone="error">{error}</Alert>}
      {!ready && !error && <Spinner />}
      {ready && (
        <div className="grid grid--2" style={{ alignItems: 'start' }}>
          <ul className="list card">
            {cart.items.map((item) => {
              const line = item.recurring ? undefined : quote?.lines.find((l) => l.sku_id === item.sku_id);
              const fline = item.recurring ? food?.lines.find((l) => l.sku_id === item.sku_id) : undefined;
              const eligible = item.recurring || (line?.recurring_unit_price_cents ?? null) !== null;
              const max = item.recurring ? RECURRING_MAX_QTY : 50;
              return (
                <li className="list__item" key={item.sku_id}>
                  <div>
                    <strong>{line?.name || fline?.name || item.name}</strong>
                    <p className="small muted">
                      {fline ? <>{money(fline.unit_price_cents)} cada entrega, {freqText(fline.frequency_days ?? 30)}{fline.discount_cents > 0 ? ` · economia de ${money(fline.discount_cents)} por entrega` : ''}</>
                        : line ? (line.promo_applied && line.unit_price_cents < line.list_price_cents
                          ? <span className="promo-line"><s>{money(line.list_price_cents)}</s> <strong>{money(line.unit_price_cents)}</strong> cada <PromoTag off={offPct(line.list_price_cents, line.unit_price_cents)} /></span>
                          : <>{money(line.unit_price_cents)} cada{line.unit_price_cents < line.list_price_cents ? ' · preço de membro' : ''}</>)
                          : 'Indisponível'}
                    </p>
                    {eligible && (
                      <div className="rec-line__meta">
                        <RecurringToggle value={item.recurring ? (fline?.frequency_days ?? item.frequency_days ?? 30) : null}
                          frequencies={item.recurring ? fline?.frequencies : line?.recurring_frequencies} rate={rate} label={item.name}
                          onChange={(v) => cart.setRecurring(item.sku_id, v)} />
                        {!item.recurring && line?.recurring_unit_price_cents != null && line.recurring_unit_price_cents < line.unit_price_cents && (
                          <span className="small muted">com recorrência por {money(line.recurring_unit_price_cents)}{rate > 0 && (line.recurring_frequencies?.length ?? 0) > 1 ? ` (−${pct(rate)})` : ''}</span>
                        )}
                      </div>
                    )}
                  </div>
                  <div className="btn-row">
                    <div className="qty" aria-label={`Quantidade de ${item.name}`}>
                      <button type="button" aria-label="Diminuir" onClick={() => cart.setQuantity(item.sku_id, item.quantity - 1)}>−</button>
                      <span>{item.quantity}</span>
                      <button type="button" aria-label="Aumentar" disabled={item.quantity >= max} onClick={() => cart.setQuantity(item.sku_id, item.quantity + 1)}>+</button>
                    </div>
                    <button type="button" className="btn--link small" onClick={() => cart.remove(item.sku_id)}>Remover</button>
                  </div>
                </li>
              );
            })}
          </ul>
          <div className="stack">
          <aside className="card card--strong stack">
            <h2 style={{ fontSize: 'var(--step-1)' }}>Resumo</h2>
            {quote && (
              <div className="summary">
                {food && <p className="small"><strong>Compra única</strong></p>}
                <div className="summary__row"><span>Subtotal</span><span>{money(quote.subtotal_cents)}</span></div>
                {promoSavings(quote.lines) > 0 && <div className="summary__row promo-line"><span>Promoção</span><strong>− {money(promoSavings(quote.lines))}</strong></div>}
                {quote.discount_cents - promoSavings(quote.lines) > 0 && <div className="summary__row"><span>Preço de membro</span><span>− {money(quote.discount_cents - promoSavings(quote.lines))}</span></div>}
                <div className="summary__row"><span>Frete</span><span className="muted">calculado no checkout</span></div>
              </div>
            )}
            {food && (
              <div className="summary">
                <p className="small"><strong>Recorrência</strong></p>
                <div className="summary__row"><span>Ração por entrega</span><span>{money(food.merchandise_cents + food.discount_cents)}</span></div>
                {food.discount_cents > 0 && <div className="summary__row"><span>Desconto de recorrência ({pct(food.discount_rate)})</span><span>− {money(food.discount_cents)}</span></div>}
                {(food.groups ?? []).map((g) => (
                  <div className="summary__row summary__row--total" key={g.frequency_days}>
                    <span>{perText(g.frequency_days)}</span>
                    <span>{money(g.merchandise_cents)} + frete</span>
                  </div>
                ))}
                <p className="small muted">Cobrança automática a cada entrega. Pause ou cancele quando quiser.</p>
              </div>
            )}
            <ClubGain quote={quote} />
            {problems.map((p) => <Alert tone="warn" key={p}>{p}</Alert>)}
            <Link to="/checkout" className="btn btn--brand btn--block" aria-disabled={problems.length > 0}
              onClick={(e) => { if (problems.length) e.preventDefault(); }}>Continuar para o checkout</Link>
          </aside>
          <ClubCartOffer quote={quote} food={food} />
          </div>
        </div>
      )}
    </div>
    <SectionBanners section="carrinho" inline />
    </>
  );
}
