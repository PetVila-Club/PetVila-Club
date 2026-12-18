import { useEffect, useRef, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { api, ApiError, newIdempotencyKey } from '../api/client';
import type { Address, FoodQuote, Order, Quote, Subscription } from '../api/types';
import { CardFields, cardComplete, cardPayload, EMPTY_CARD, useNeedsPhone } from '../components/CardFields';
import { AddressPicker, BillingPicker, CpfGate, GuestIdentity, ShippingOptions } from '../components/CheckoutParts';
import { ClubCartOffer, ClubGain } from '../components/Club';
import { Alert, Empty, Spinner } from '../components/common';
import { freqText, pct, perText } from '../components/Recurring';
import { freqShort } from '../lib/foodFrequency';
import { useAuth } from '../lib/auth';
import { useCart } from '../lib/cart';
import { money } from '../lib/format';
import { PageHero } from '../components/PageHero';
import { offPct, promoSavings, PromoTag } from '../components/PromoPrice';
import { errorMessage } from '../lib/useApi';

export default function Checkout() {
  const cart = useCart();
  const { user, loading: authLoading } = useAuth();
  const navigate = useNavigate();
  const key = useRef(newIdempotencyKey());
  const foodKey = useRef(newIdempotencyKey());
  const [addressId, setAddressId] = useState<number | null>(null);
  const [address, setAddress] = useState<Address | null>(null);
  const hasRecurring = cart.recurring.length > 0;
  const hasOnce = cart.oneTime.length > 0;
  // Ração recorrente e pedido avulso vão no mesmo meio (cartão ou Pix; no Pix, a ração ganha o Pix Automático).
  const [billing, setBilling] = useState(hasRecurring ? 'CREDIT_CARD' : 'PIX');
  const [card, setCard] = useState(EMPTY_CARD);
  const needsPhone = useNeedsPhone();
  const [quote, setQuote] = useState<Quote | null>(null);
  const [food, setFood] = useState<FoodQuote | null>(null);
  const [accept, setAccept] = useState(false);
  const [useCredit, setUseCredit] = useState(true);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [busy, setBusy] = useState(false);
  const [couponInput, setCouponInput] = useState('');
  const [coupon, setCoupon] = useState('');
  const [service, setService] = useState<number | null>(null);

  const items = cart.oneTime.map(({ sku_id, quantity }) => ({ sku_id, quantity }));
  const foodItems = cart.recurring.map(({ sku_id, quantity, frequency_days }) => ({ sku_id, quantity, frequency_days }));

  useEffect(() => {
    if (!address || !items.length) { setQuote(null); return; }
    api<Quote>('/checkout/quote/', { body: { items, cep: address.cep, coupon_code: coupon || undefined, shipping_service_id: service ?? undefined } })
      .then((q) => { setQuote(q); setError(''); })
      .catch((err) => setError(errorMessage(err)));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [address, cart.items, coupon, service]);

  useEffect(() => {
    if (!address || !foodItems.length) { setFood(null); return; }
    api<FoodQuote>('/checkout/food/quote/', { body: { items: foodItems, cep: address.cep } })
      .then((f) => { setFood(f); setError(''); })
      .catch((err) => setError(errorMessage(err)));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [address, cart.items]);

  if (!cart.items.length) return <div className="wrap page"><Empty title="Carrinho vazio"><Link className="btn" to="/loja">Ir para a loja</Link></Empty></div>;

  // Mesma regra do servidor: o que sobra para pagar respeita a cobrança mínima do provedor (R$ 5,00).
  const MIN_CHARGE = 500;
  const balance = quote?.credit_available_cents ?? 0;
  const creditCents = !quote || balance <= 0 ? 0
    : balance >= quote.total_cents ? quote.total_cents
    : Math.min(balance, Math.max(0, quote.total_cents - MIN_CHARGE));
  const appliedCredit = useCredit ? creditCents : 0;
  const toPay = quote ? quote.total_cents - appliedCredit : 0;
  const foodNow = food ? food.total_per_delivery_cents : 0;
  const ready = (!hasOnce || quote) && (!hasRecurring || food);
  const canCheckout = Boolean(ready && (!quote || quote.can_checkout) && (!food || food.can_checkout));
  const payNow = toPay + foodNow;
  // Cartão digitado aqui: cobrado na hora (a ração recorrente também guarda o cartão para as próximas entregas).
  const paysByCard = billing === 'CREDIT_CARD' && payNow > 0;
  const cardBody = paysByCard ? cardPayload(card) : {};

  /** Ração recorrente: vira recorrência (quinzenal, mensal ou 60 dias) no meio escolhido. Devolve os ids ou null se o valor mudou. */
  const contractFood = async (): Promise<number[] | null> => {
    if (!food) return [];
    try {
      const res = await api<{ subscriptions: Subscription[] }>('/checkout/food/', {
        body: { items: foodItems, address_id: addressId, billing_type: billing, expected_total_cents: food.total_per_delivery_cents, accept_terms: accept, ...cardBody },
        headers: { 'Idempotency-Key': foodKey.current },
      });
      return res.subscriptions.map((s) => s.id);
    } catch (err) {
      if (err instanceof ApiError && err.status === 409 && err.data.food_quote) {
        setFood(err.data.food_quote as FoodQuote);
        setAccept(false);
        setNotice(err.message);
        return null;
      }
      throw err;
    }
  };

  const confirm = async () => {
    if (!addressId || !canCheckout) return;
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const subIds = await contractFood();
      if (subIds === null) return;
      if (!quote) {
        cart.clearKind(true);
        navigate(`/assinatura/confirmada?ids=${subIds.join(',')}&pagar=1`, { replace: true });
        return;
      }
      if (subIds.length) {
        // A recorrência já foi criada: o pedido avulso segue à parte; se falhar, o carrinho guarda os itens.
        const next = new URLSearchParams({ ids: subIds.join(','), pagar: '1' });
        cart.clearKind(true);
        try {
          const order = await api<Order>('/checkout/store/', {
            body: { items, address_id: addressId, billing_type: billing, expected_total_cents: quote.total_cents, accept_terms: accept,
              use_credit: useCredit && creditCents > 0, coupon_code: quote.coupon?.valid ? quote.coupon.code : '', shipping_service_id: quote.shipping_service_id ?? undefined,
              ...(toPay > 0 ? cardBody : {}) },
            headers: { 'Idempotency-Key': key.current },
          });
          cart.clearKind(false);
          next.set('pedido', String(order.id));
        } catch {
          next.set('carrinho', 'revisar');
        }
        navigate(`/assinatura/confirmada?${next.toString()}`, { replace: true });
        return;
      }
      const order = await api<Order>('/checkout/store/', {
        body: { items, address_id: addressId, billing_type: billing, expected_total_cents: quote.total_cents, accept_terms: accept,
          use_credit: useCredit && creditCents > 0, coupon_code: quote.coupon?.valid ? quote.coupon.code : '', shipping_service_id: quote.shipping_service_id ?? undefined,
              ...(toPay > 0 ? cardBody : {}) },
        headers: { 'Idempotency-Key': key.current },
      });
      cart.clear();
      navigate(`/pedido/${order.id}?pagar=1`, { replace: true });
    } catch (err) {
      if (err instanceof ApiError && err.status === 409 && err.data.quote) {
        // LOJ-02: valores mudaram (ex.: perdeu elegibilidade de membro). Exige nova ciência.
        setQuote(err.data.quote as Quote);
        setAccept(false);
        setNotice(err.message);
      } else {
        // Cartão recusado: o pedido foi desfeito no servidor; a próxima tentativa é um pedido novo.
        if (err instanceof ApiError && err.code === 'card_refused') key.current = newIdempotencyKey();
        setError(errorMessage(err));
      }
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
    <PageHero tone="chamego" compact art={null} label="Quase lá" title="Finalizar" emphasis="pedido">
      <p>{hasRecurring ? (hasOnce ? 'Ração com recorrência e compra única. Confira cada parte, o frete e o total antes de confirmar.' : 'Ração com recorrência. Confira o valor por entrega, o frete e as condições antes de confirmar.') : 'Compra avulsa da loja. Confira produtos, frete, prazo e total antes de confirmar.'}</p>
    </PageHero>
    <div className="wrap page">
      <div className="grid grid--2" style={{ alignItems: 'start' }}>
        <div className="stack" style={{ ['--stack' as string]: '1.75rem' }}>
          {(quote || food) && <ClubCartOffer quote={quote} food={food} compact />}
          {authLoading ? <Spinner /> : !user ? <GuestIdentity /> : (
            <>
              <CpfGate />
              <AddressPicker value={addressId} onChange={(id, a) => { setAddressId(id); setAddress(a); }} />
            </>
          )}
          <BillingPicker value={billing} onChange={setBilling} recurring={hasRecurring} withStore={hasRecurring && hasOnce} />
          {paysByCard && (
            <fieldset className="stack">
              <legend>Dados do cartão</legend>
              <CardFields value={card} onChange={setCard} />
            </fieldset>
          )}
        </div>
        <aside className="card card--strong stack" aria-labelledby="resumo">
          <h2 id="resumo" style={{ fontSize: 'var(--step-1)' }}>Resumo do pedido</h2>
          {!user && !authLoading && <p className="muted">Comece pelos seus dados. Depois é só o endereço de entrega e o pagamento: sem cadastro completo e sem senha agora.</p>}
          {user && !address && <p className="muted">Preencha e salve o endereço de entrega para calcular frete, prazo e total.</p>}
          {!ready && address && !error && <Spinner />}
          {!ready && error && <Alert tone="error">{error}</Alert>}
          {ready && (
            <>
              {food && (
                <div className="summary">
                  {(food.groups ?? []).map((g) => (
                    <div className="summary" key={g.frequency_days}>
                      <p className="small"><strong>Recorrência {freqText(g.frequency_days)}</strong></p>
                      <ul className="list">
                        {food.lines.filter((l) => g.sku_ids.includes(l.sku_id)).map((l) => (
                          <li className="list__item small" key={l.sku_id}>
                            <span>{l.quantity} × {l.name}</span>
                            <span>{money(l.total_cents)}</span>
                          </li>
                        ))}
                      </ul>
                      <div className="summary__row"><span>Frete{g.zone ? ` (${g.zone})` : ''}</span><span>{g.shipping_cents ? money(g.shipping_cents) : 'Grátis'}</span></div>
                      <div className="summary__row summary__row--total"><span>{perText(g.frequency_days)}</span><span>{money(g.total_per_delivery_cents)}</span></div>
                    </div>
                  ))}
                  {food.discount_cents > 0 && <div className="summary__row"><span>Desconto de recorrência ({pct(food.discount_rate)}) já aplicado</span><span>− {money(food.discount_cents)}</span></div>}
                  <p className="small muted">Cobrança automática a cada entrega ({(food.groups ?? []).map((g) => freqShort(g.frequency_days)).join(' e ') || 'todo mês'}), a primeira agora. Mesma ração e quantidade; pause ou cancele quando quiser pela Minha Vila. Cupons não valem na recorrência.{billing === 'PIX' && (food.groups ?? []).some((g) => g.frequency_days !== 30) ? ' No Pix, entregas quinzenais ou a cada 60 dias não têm débito automático: você recebe um Pix a cada cobrança.' : ''}</p>
                  {food.problems.map((p) => <Alert tone="warn" key={p}>{p}</Alert>)}
                </div>
              )}
              {quote && (<>
              {food && <p className="small"><strong>Compra única</strong></p>}
              <ul className="list">
                {quote.lines.map((l) => (
                  <li className="list__item small" key={l.sku_id}>
                    <span>{l.quantity} × {l.name}{l.promo_applied && <> <PromoTag off={offPct(l.list_price_cents, l.unit_price_cents)} /></>}</span>
                    <span className={l.promo_applied ? 'promo-line' : undefined}>
                      {l.promo_applied && <s>{money(l.list_price_cents * l.quantity)}</s>}
                      {l.promo_applied ? <strong>{money(l.total_cents)}</strong> : money(l.total_cents)}
                    </span>
                  </li>
                ))}
              </ul>
              <div className="summary">
                <div className="summary__row"><span>Produtos</span><span>{money(quote.subtotal_cents)}</span></div>
                {promoSavings(quote.lines) > 0 && <div className="summary__row promo-line"><span>Promoção</span><strong>− {money(promoSavings(quote.lines))}</strong></div>}
                {(quote.member_discount_cents ?? quote.discount_cents) - promoSavings(quote.lines) > 0 && <div className="summary__row"><span>Preço de membro</span><span>− {money((quote.member_discount_cents ?? quote.discount_cents) - promoSavings(quote.lines))}</span></div>}
                {quote.coupon?.valid && (quote.coupon_discount_cents ?? 0) > 0 && <div className="summary__row"><span>Cupom {quote.coupon.code}</span><span>− {money(quote.coupon_discount_cents ?? 0)}</span></div>}
                {(quote.shipping_options?.length ?? 0) > 0 && (
                  <ShippingOptions options={quote.shipping_options!} value={quote.shipping_service_id ?? null}
                    onChange={setService} />
                )}
                <div className="summary__row"><span>Frete{quote.zone ? ` (${quote.zone})` : ''}</span><span>{quote.free_shipping_rule ? <>{(quote.shipping_quoted_cents ?? 0) > 0 && <s className="muted">{money(quote.shipping_quoted_cents ?? 0)}</s>} Grátis</> : quote.coupon?.valid && quote.coupon.shipping_discount_cents > 0 ? 'Grátis (cupom)' : money(quote.shipping_cents)}</span></div>
                <form className="coupon-row" onSubmit={(e) => { e.preventDefault(); setCoupon(couponInput.trim().toUpperCase()); }}>
                  <input aria-label="Cupom de desconto" placeholder="Cupom de desconto" value={couponInput}
                    onChange={(e) => setCouponInput(e.target.value.toUpperCase())} />
                  {coupon && quote.coupon?.valid
                    ? <button type="button" className="btn btn--sm btn--ghost" onClick={() => { setCoupon(''); setCouponInput(''); }}>Remover</button>
                    : <button type="submit" className="btn btn--sm btn--ghost" disabled={!couponInput.trim()}>Aplicar</button>}
                </form>
                {quote.coupon && !quote.coupon.valid && <p className="small" style={{ color: 'var(--danger)' }}>{quote.coupon.error}</p>}
                {quote.coupon?.valid && <p className="small muted">{quote.coupon.description}</p>}
                {quote.eta_days && <div className="summary__row small muted"><span>Prazo estimado</span><span>{quote.eta_days} dias úteis após a confirmação</span></div>}
                <div className="summary__row summary__row--total"><span>Total</span><span>{money(quote.total_cents)}</span></div>
                {creditCents > 0 && (
                  <>
                    <label className="check small">
                      <input type="checkbox" checked={useCredit} onChange={(e) => setUseCredit(e.target.checked)} />
                      <span>Usar meu crédito PetVila (saldo de {money(balance)})</span>
                    </label>
                    {useCredit && <div className="summary__row"><span>Crédito PetVila</span><span>− {money(appliedCredit)}</span></div>}
                    {useCredit && <div className="summary__row summary__row--total"><span>A pagar</span><span>{money(toPay)}</span></div>}
                  </>
                )}
                <p className="small muted">Compra única, sem cobrança recorrente.</p>
              </div>
              <ClubGain quote={quote} />
              {quote.problems.map((p) => <Alert tone="warn" key={p}>{p}</Alert>)}
              </>)}
              {food && quote && <div className="summary__row summary__row--total"><span>Hoje</span><span>{money(payNow)}</span></div>}
              {notice && <Alert tone="warn">{notice}</Alert>}
              <label className="check">
                <input type="checkbox" checked={accept} onChange={(e) => setAccept(e.target.checked)} />
                <span>Li e aceito os <Link to="/termos" target="_blank">termos de compra</Link> e a <Link to="/privacidade" target="_blank">política de privacidade</Link>{food ? <> e autorizo a cobrança automática da ração a cada entrega</> : null}.</span>
              </label>
              {error && <Alert tone="error">{error}</Alert>}
              <button type="button" className="btn btn--brand btn--block" onClick={confirm}
                disabled={busy || !accept || !canCheckout || !user?.cpf || (paysByCard && !cardComplete(card, needsPhone))}>
                {busy ? (paysByCard ? 'Aprovando o cartão…' : 'Gerando cobrança…') : payNow === 0 ? 'Confirmar pedido com crédito' : paysByCard ? `Pagar ${money(payNow)} no cartão` : `Confirmar e pagar ${money(payNow)}`}
              </button>
            </>
          )}
        </aside>
      </div>
    </div>
    </>
  );
}
