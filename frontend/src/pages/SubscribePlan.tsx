import { useEffect, useRef, useState } from 'react';
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom';
import { api, ApiError, newIdempotencyKey } from '../api/client';
import type { Address, Dog, Order, Plan, Product, ProductSummary, Quote, SKU, Subscription, SubscriptionShipping } from '../api/types';
import { AddressPicker, BillingPicker, CpfGate, FreightRows, GuestIdentity } from '../components/CheckoutParts';
import { Alert, Spinner } from '../components/common';
import { DogForm } from '../components/Forms';
import { currentCampaign } from '../lib/attribution';
import { useAuth } from '../lib/auth';
import { useCart } from '../lib/cart';
import { commitmentLabel, money, SIZE_LABEL } from '../lib/format';
import { errorMessage, useApi } from '../lib/useApi';
import { PageHero } from '../components/PageHero';
import { DeliveryDayPicker } from '../components/DeliveryDay';
import { JoinVila } from '../components/JoinVila';
import { CLUB_CLOSED_CODES, fetchClubStatus, statusFor, useClubStatus, type ClubStatus } from '../lib/club';
import { useMemberPricing } from '../lib/memberPricing';
import './subscribe.css';

interface FoodOption { product: Product; sku: SKU; list: number; member: number }
interface ClubCoupon { code: string; valid: boolean; error: string | null; description?: string; months?: number | null; discount_cents: number; full_price_cents?: number; price_cents?: number }

/** Preço de assinante da ração todo mês: preço de membro com o desconto de recorrência (o servidor confere). */
function foodOptions(products: Product[]): FoodOption[] {
  return products.flatMap((product) => product.skus.filter((s) => s.sellable && s.list_price_cents !== null).map((sku) => {
    const list = sku.list_price_cents as number;
    const member = sku.recurring_member_price_cents
      ?? (sku.member_price_cents && sku.member_price_cents < list ? sku.member_price_cents : list);
    return { product, sku, list, member };
  }));
}

export default function SubscribePlan() {
  const memberPricing = useMemberPricing();
  const { code } = useParams();
  const [params] = useSearchParams();
  const { user, loading: authLoading } = useAuth();
  const cart = useCart();
  const navigate = useNavigate();
  const plan = useApi<Plan>(`/plans/${code}/`);
  const dogs = useApi<Dog[]>(user ? '/me/dogs/' : null);
  const foods = useApi<ProductSummary[]>('/catalog/products/?food=1');
  // Desconto de campanha (QR Code) na mensalidade do box: o servidor decide e aplica; aqui só mostramos.
  const promo = useApi<{ promo: { percent_bp: number; months: number; campaign: string; label: string } | null }>(
    currentCampaign() ? `/marketing/subscription-promo/?u=${user?.id ?? 0}` : null);
  const key = useRef(newIdempotencyKey());
  const orderKey = useRef(newIdempotencyKey());
  const [selected, setSelected] = useState<number[]>([]);
  const [commitment, setCommitment] = useState<number | null>(null);
  const [addressId, setAddressId] = useState<number | null>(null);
  const [address, setAddress] = useState<Address | null>(null);
  const [billing, setBilling] = useState('CREDIT_CARD');
  const [deliveryDay, setDeliveryDay] = useState<number | null>(null);
  // Cupom na assinatura (marcado "vale no Club" no /admin). O servidor confere de novo ao fechar.
  const [couponInput, setCouponInput] = useState(params.get('cupom') ?? '');
  const [coupon, setCoupon] = useState<ClubCoupon | null>(null);
  const [couponBusy, setCouponBusy] = useState(false);
  const [accept, setAccept] = useState(false);
  const [addingDog, setAddingDog] = useState(false);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [foodDetails, setFoodDetails] = useState<Product[]>([]);
  // Ração marcada "todo mês" no carrinho já vem escolhida aqui, com preço de assinante.
  const [foodSku, setFoodSku] = useState<number | null>(cart.recurring[0]?.sku_id ?? null);
  const [foodQty, setFoodQty] = useState(cart.recurring[0]?.quantity ?? 1);
  // Box + item avulso no mesmo fluxo: os itens do carrinho já vão junto com preço de assinante (regra de 11/12/2026).
  const [takeCart, setTakeCart] = useState(params.get('carrinho') !== '0');
  const [cartQuote, setCartQuote] = useState<Quote | null>(null);
  const [shipping, setShipping] = useState<SubscriptionShipping | null>(null);
  const loadedStatus = useClubStatus();
  // O Club pode fechar no meio do checkout: o servidor responde club_full/club_prelaunch e mostramos a lista.
  const [closedNow, setClosedNow] = useState<ClubStatus | null>(null);
  // Cada box esgota sozinho: vale o estado do box que está sendo assinado.
  const clubStatus = statusFor(closedNow ?? loadedStatus, plan.data?.code ?? code);

  const cartItems = cart.oneTime.map(({ sku_id, quantity }) => ({ sku_id, quantity }));

  useEffect(() => {
    const list = (foods.data || []).filter((p) => p.sellable);
    if (!list.length) return;
    Promise.all(list.map((p) => api<Product>(`/catalog/products/${p.slug}/`)))
      .then(setFoodDetails)
      .catch(() => setFoodDetails([]));
  }, [foods.data]);

  useEffect(() => {
    if (!cartItems.length || !address) { setCartQuote(null); return; }
    api<Quote>('/checkout/quote/', { body: { items: cartItems, cep: address.cep } })
      .then(setCartQuote)
      .catch(() => setCartQuote(null));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [address, cart.items]);

  // Frete do box (grátis, mostrado riscado) e da ração (cobrado), cotados para o CEP escolhido.
  useEffect(() => {
    setShipping(null);
    if (!address || !code) return;
    let alive = true;
    api<SubscriptionShipping>('/checkout/subscription/shipping/', {
      body: { plan: code, cep: address.cep, food: foodSku ? { sku_id: foodSku, quantity: foodQty } : undefined },
    })
      .then((s) => { if (alive) setShipping(s); })
      .catch(() => { if (alive) setShipping(null); });
    return () => { alive = false; };
  }, [address, code, foodSku, foodQty]);

  // A modalidade muda o valor da mensalidade: o desconto do cupom é recalculado no servidor.
  useEffect(() => {
    if (coupon?.valid) applyCoupon(coupon.code);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [commitment]);

  async function applyCoupon(code: string) {
    const offer = plan.data?.offer;
    if (!code.trim() || !offer) { setCoupon(null); return; }
    setCouponBusy(true);
    try {
      const months = commitment ?? offer.commitment_options[0] ?? null;
      const res = await api<{ coupon: ClubCoupon | null }>('/checkout/subscription/coupon/', { body: { plan: plan.data?.code, commitment_months: months, code } });
      setCoupon(res.coupon);
    } catch (err) {
      setCoupon({ code, valid: false, error: errorMessage(err), discount_cents: 0 });
    } finally {
      setCouponBusy(false);
    }
  }

  if (plan.loading || authLoading || (dogs.loading && !dogs.data) || !clubStatus) return <Spinner />;
  const p = plan.data;
  if (!p) return <div className="wrap page"><Alert tone="error">Plano não encontrado.</Alert></div>;
  if (!clubStatus.accepting) return <ClubClosed status={clubStatus} plan={p} />;
  if (!p.available || !p.offer) {
    return (
      <div className="wrap page stack">
        <h1>{p.name}</h1>
        <Alert tone="info">Este plano ainda não está disponível para contratação: o preço está em aprovação. Avisaremos quando abrir.</Alert>
        <Link to="/club" className="btn btn--ghost">Ver planos</Link>
      </div>
    );
  }
  const offer = p.offer;
  const activeDogs = (dogs.data || []).filter((d) => d.is_active);
  const commitmentValue = commitment ?? offer.commitment_options[0] ?? null;
  const priceFor = (m: number | null) => offer.prices.find((x) => x.commitment_months === m)?.price_cents ?? offer.price_cents;
  const camp = promo.data?.promo ?? null;
  const withPromo = (cents: number) => (camp ? cents - Math.round((cents * camp.percent_bp) / 10000) : cents);
  const fullBoxPrice = priceFor(commitmentValue);
  const club = coupon?.valid && !camp ? coupon : null;
  const boxPrice = club ? fullBoxPrice - club.discount_cents : withPromo(fullBoxPrice);
  // Por quantas mensalidades vale o desconto (0 = todas), venha da campanha ou do cupom.
  const discountMonths = club ? (club.months ?? 0) : camp ? camp.months : 0;
  const hasDiscount = Boolean(camp || club);
  const perDog = boxPrice + offer.shipping_cents;
  const toggle = (id: number) => setSelected((s) => (s.includes(id) ? s.filter((x) => x !== id) : [...s, id]));

  const options = foodOptions(foodDetails);
  const food = options.find((o) => o.sku.id === foodSku) || null;
  const foodTotal = food ? food.member * foodQty : 0;

  // Itens do carrinho levados junto, já com preço de membro (o servidor confere na hora de fechar).
  const cartReady = Boolean(cartQuote && cartQuote.can_checkout && !cartQuote.member_pricing);
  const withCart = takeCart && cartReady && cartQuote !== null;
  const cartTotal = cartQuote ? cartQuote.member_merchandise_cents + cartQuote.shipping_cents : 0;
  // O frete da ração é cobrado junto da ração: entra no total assim que o CEP é conhecido.
  const foodFreight = food && shipping?.food && !shipping.food.problem ? shipping.food : null;
  const foodMonthly = foodTotal + (foodFreight?.shipping_cents ?? 0);
  const monthly = perDog * selected.length + foodMonthly;

  const submit = async () => {
    setBusy(true);
    setError('');
    try {
      const res = await api<{ subscriptions: Subscription[] }>('/checkout/subscription/', {
        body: {
          plan: p.code, dog_ids: selected, address_id: addressId, billing_type: billing, commitment_months: commitmentValue,
          offer_id: offer.id, accept_terms: accept, delivery_day: deliveryDay, coupon_code: club ? club.code : '',
          food: food ? { sku_id: food.sku.id, quantity: foodQty, expected_price_cents: foodTotal } : null,
        },
        headers: { 'Idempotency-Key': key.current },
      });
      const next = new URLSearchParams({ ids: res.subscriptions.map((s) => s.id).join(','), pagar: '1' });
      if (food) cart.remove(food.sku.id);
      if (withCart) {
        try {
          const body = { items: cartItems, cep: address?.cep, subscription_key: key.current };
          const q = await api<Quote>('/checkout/quote/', { body });
          // Preço de membro confirmado pelo servidor; nunca cobra mais do que o mostrado (frete pode cair).
          if (q.member_pricing && q.total_cents <= cartTotal) {
            const order = await api<Order>('/checkout/store/', {
              body: { items: cartItems, address_id: addressId, billing_type: billing, expected_total_cents: q.total_cents, accept_terms: accept, subscription_key: key.current },
              headers: { 'Idempotency-Key': orderKey.current },
            });
            cart.clearKind(false);
            next.set('pedido', String(order.id));
          } else {
            next.set('carrinho', 'revisar');
          }
        } catch {
          next.set('carrinho', 'revisar');
        }
      }
      navigate(`/assinatura/confirmada?${next.toString()}`, { replace: true });
    } catch (err) {
      if (err instanceof ApiError && err.code && CLUB_CLOSED_CODES.includes(err.code)) {
        const fresh = await fetchClubStatus(true);  // nada foi cobrado: mostra a lista de espera do box
        const own = statusFor(fresh, p?.code);
        // O servidor recusou: mesmo que a consulta ainda diga "aberto" (corrida), mostra a lista de espera.
        setClosedNow(own && !own.accepting ? fresh : { ...fresh, plans: { ...fresh.plans, ...(p ? { [p.code]: { state: 'waitlist', accepting: false, cta: 'Entrar na lista de espera', message: '' } } : {}) } });
        return;
      }
      setError(errorMessage(err));
      plan.reload();
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
    <PageHero tone="terra" compact art="boxes" label="Assinar o Club" title={p.name}>
      <p>{p.tagline} Um kit por mês para cada cão, com curadoria humana a partir do perfil dele.</p>
      {p.composition && p.composition.categories.length > 0 && (
        <p className="subscribe-comp">
          <strong>Todo mês:</strong> {listJoin(p.composition.categories)}. Os produtos são surpresa.
        </p>
      )}
    </PageHero>
    <div className="wrap page">
      <div className="grid grid--2" style={{ alignItems: 'start' }}>
        <div className="stack" style={{ ['--stack' as string]: '1.75rem' }}>
          {camp && <Alert tone="ok">Você chegou pela {camp.campaign}: <strong>{camp.label}</strong>{camp.months === 0 ? ' enquanto a assinatura durar.' : camp.months === 1 ? '. Do segundo mês em diante, a mensalidade volta ao valor normal.' : `. Depois disso, a mensalidade volta ao valor normal.`}</Alert>}
          {!user && <GuestIdentity />}
          {user && <fieldset className="stack">
            <legend>Para quais cães?</legend>
            <p className="field__hint">Você pode contratar quantas assinaturas quiser, inclusive do mesmo plano para o mesmo cão. Cada assinatura tem seu próprio kit e cobrança. Não dividimos um kit entre cães.</p>
            {activeDogs.length > 0 && (
              <div className="choice-grid">
                {activeDogs.map((d) => (
                  <label className="choice" key={d.id}>
                    <input type="checkbox" checked={selected.includes(d.id)} onChange={() => toggle(d.id)} />
                    <strong>{d.name}</strong>
                    <span className="small">{SIZE_LABEL[d.size] || 'Porte não informado'}{d.weight_kg ? ` · ${d.weight_kg} kg` : ''}</span>
                    {d.restrictions_detail.length > 0 && <span className="small muted">Restrições: {d.restrictions_detail.map((t) => t.name).join(', ')}</span>}
                    {d.missing_fields.length > 0 && <span className="small field__error">Complete: {d.missing_fields.join(', ')}</span>}
                  </label>
                ))}
              </div>
            )}
            {addingDog || activeDogs.length === 0 ? (
              <div className="card">
                <h3 style={{ marginBottom: '1rem' }}>Cadastrar cão</h3>
                <DogForm onSaved={async (d) => { setAddingDog(false); await dogs.reload(); setSelected((s) => [...s, d.id]); }}
                  onCancel={activeDogs.length ? () => setAddingDog(false) : undefined} />
              </div>
            ) : (
              <button type="button" className="btn btn--ghost btn--sm" onClick={() => setAddingDog(true)}>Cadastrar outro cão</button>
            )}
          </fieldset>}

          {offer.commitment_options.length > 0 && (
            <fieldset>
              <legend>Modalidade</legend>
              <p className="field__hint" style={{ marginBottom: '0.6rem' }}>
                O box chega todo mês em qualquer modalidade. Quanto maior o período, menor a mensalidade.
              </p>
              <div className="choice-grid">
                {offer.commitment_options.map((m) => (
                  <label className="choice" key={m}>
                    <input type="radio" name="commitment" checked={commitmentValue === m} onChange={() => setCommitment(m)} />
                    <strong>{commitmentLabel(m)}: {camp && <s className="muted">{money(priceFor(m))}</s>} {money(withPromo(priceFor(m)))}/mês</strong>
                    <span className="small muted">{m === 1 ? 'Sem fidelidade, cancele quando quiser' : `Fidelidade de ${m} meses`}</span>
                  </label>
                ))}
              </div>
            </fieldset>
          )}

          {options.length > 0 && (
            <fieldset className="sub-food">
              <legend>Quer incluir ração na assinatura?</legend>
              <p className="field__hint">
                A ração chega todo mês junto com o Club, com <strong>{memberPricing ? 'preço de assinante e desconto de recorrência' : 'desconto de recorrência'}</strong>. Mantemos marca, fórmula e
                quantidade escolhidas; nunca trocamos sem falar com você. Dá para pausar a ração sem mexer no kit.
              </p>
              <div className="choice-grid">
                <label className="choice">
                  <input type="radio" name="food" checked={foodSku === null} onChange={() => setFoodSku(null)} />
                  <strong>Sem ração por enquanto</strong>
                  <span className="small muted">Você pode incluir depois em Minha Vila.</span>
                </label>
                {options.map((o) => (
                  <label className="choice" key={o.sku.id}>
                    <input type="radio" name="food" checked={foodSku === o.sku.id} onChange={() => setFoodSku(o.sku.id)} />
                    <strong>{o.product.name}{o.sku.variant_name && !o.product.name.includes(o.sku.variant_name) ? ` · ${o.sku.variant_name}` : ''}</strong>
                    <span className="sub-food__price">
                      {o.member < o.list && <s>{money(o.list)}</s>} <b>{money(o.member)}</b> <span className="small">por mês para assinantes</span>
                    </span>
                  </label>
                ))}
              </div>
              {food && (
                <div className="btn-row">
                  <span><strong>Pacotes por mês</strong></span>
                  <div className="qty">
                    <button type="button" aria-label="Diminuir" onClick={() => setFoodQty((q) => Math.max(1, q - 1))}>−</button>
                    <span>{foodQty}</span>
                    <button type="button" aria-label="Aumentar" onClick={() => setFoodQty((q) => Math.min(10, q + 1))}>+</button>
                  </div>
                </div>
              )}
            </fieldset>
          )}

          {cart.oneTime.length > 0 && cartQuote && !cartQuote.member_pricing && (
            <fieldset className="sub-cart">
              <legend>Itens do seu carrinho</legend>
              <label className="check">
                <input type="checkbox" checked={takeCart} disabled={!cartReady} onChange={(e) => setTakeCart(e.target.checked)} />
                <span>Levar junto{memberPricing ? ', já com preço de membro' : ''}{cartQuote.club_savings_cents > 0 ? ` (economia de ${money(cartQuote.club_savings_cents)})` : ''}</span>
              </label>
              <ul className="list">
                {cartQuote.lines.map((l) => (
                  <li className="list__item small" key={l.sku_id}>
                    <span>{l.quantity} × {l.name}</span>
                    <span>
                      {l.member_unit_price_cents < l.unit_price_cents && <s className="muted">{money(l.total_cents)}</s>}{' '}
                      <strong>{money(l.member_unit_price_cents * l.quantity)}</strong>
                    </span>
                  </li>
                ))}
              </ul>
              {cartQuote.problems.map((msg) => <Alert tone="warn" key={msg}>{msg}</Alert>)}
              <p className="field__hint">Compra única no cartão, com cobrança própria. Entrega no mesmo endereço, {cartQuote.shipping_cents ? `frete de ${money(cartQuote.shipping_cents)}` : 'frete grátis'}.</p>
            </fieldset>
          )}

          {user && <CpfGate />}
          {user && <AddressPicker value={addressId} onChange={(id, a) => { setAddressId(id); setAddress(a); }} />}
          <DeliveryDayPicker kind="kit" plan={p.code} cep={address?.cep} value={deliveryDay} onChange={setDeliveryDay}
            title={food ? 'Quando você quer receber o box e a ração?' : 'Quando você quer receber o box?'} />
          <BillingPicker value={billing} onChange={setBilling} recurring />
        </div>

        <aside className="card card--strong stack" aria-labelledby="resumo-assinatura">
          <h2 id="resumo-assinatura" style={{ fontSize: 'var(--step-1)' }}>Resumo da contratação</h2>
          <div className="summary">
            <div className="summary__row"><span>{p.name}, {commitmentLabel(commitmentValue)} (por cão)</span><span>{hasDiscount && <s className="muted">{money(fullBoxPrice)}</s>} {money(boxPrice)}/mês</span></div>
            {camp && <div className="summary__row small"><span>Desconto da campanha ({camp.label})</span><span>−{money(fullBoxPrice - boxPrice)}</span></div>}
            {club && <div className="summary__row small"><span>Cupom {club.code} ({club.description})</span><span>−{money(club.discount_cents)}</span></div>}
            <FreightRows label="Frete do box" service={shipping?.box.service} priceCents={offer.shipping_cents}
              quotedCents={shipping?.box.quoted_cents} etaDays={shipping?.box.eta_days} etaLabel="Prazo do 1º box" />
            <div className="summary__row"><span>Cães selecionados</span><span>{selected.length}</span></div>
            {deliveryDay && <div className="summary__row"><span>Dia de receber</span><span>todo dia {deliveryDay}</span></div>}
            {food && <div className="summary__row"><span>Ração: {foodQty} × {food.product.name}{memberPricing && <span className="muted"> (preço de assinante)</span>}</span><span>{money(foodTotal)}/mês</span></div>}
            {foodFreight && <FreightRows label="Frete da ração" service={foodFreight.service} priceCents={foodFreight.shipping_cents}
              quotedCents={foodFreight.quoted_cents} etaDays={foodFreight.eta_days} etaLabel="Prazo da 1ª ração" />}
            {food && !foodFreight && <p className="small muted">{shipping?.food?.problem || 'O frete da ração é calculado para o seu CEP e entra no total.'}</p>}
            <div className="summary__row summary__row--total"><span>{hasDiscount && discountMonths > 0 ? (discountMonths === 1 ? 'Primeira mensalidade' : `Mensalidade nos ${discountMonths} primeiros meses`) : 'Total mensal'}</span><span>{money(monthly)}</span></div>
            {hasDiscount && discountMonths > 0 && <div className="summary__row small"><span>Depois</span><span>{money((fullBoxPrice + offer.shipping_cents) * selected.length + foodMonthly)}/mês</span></div>}
            {withCart && cartQuote && (
              <>
                <div className="summary__row"><span>Itens do carrinho{memberPricing ? ' com preço de membro' : ''}</span><span>{money(cartQuote.member_merchandise_cents)}</span></div>
                <FreightRows label="Frete da compra" service={cartQuote.zone} priceCents={cartQuote.shipping_cents}
                  quotedCents={cartQuote.shipping_quoted_cents} etaDays={cartQuote.eta_days} />
                <div className="summary__row"><strong>Compra avulsa, paga uma vez</strong><strong>{money(cartTotal)}</strong></div>
              </>
            )}
          </div>
          <p className="small">
            <strong>{billing === 'CREDIT_CARD' ? 'Cobrança automática no cartão de crédito' : 'Mensalidade por Pix'}</strong> todo mês, uma por cão{food ? ' e uma da ração' : ''}.
            {commitmentValue && commitmentValue > 1
              ? ` Fidelidade de ${commitmentValue} meses: se pedir o cancelamento antes, a assinatura segue ativa e cobrada até o fim do período. Você tem 7 dias após a contratação para desistir sem custo.`
              : ' Sem fidelidade: o cancelamento vale a partir do próximo ciclo.'}
            {' '}A cada 3 meses você pode trocar de box sem recomeçar o contrato. A primeira cobrança é gerada agora; a curadoria começa após a confirmação do pagamento.
            {withCart ? ' Os itens do carrinho são uma cobrança única no cartão, à parte.' : ''}
          </p>
          {offer.terms && <p className="small muted">{offer.terms}</p>}
          {!camp && (
            <div>
              <form className="coupon-row" onSubmit={(e) => { e.preventDefault(); applyCoupon(couponInput); }}>
                <input aria-label="Cupom de desconto" placeholder="Tem um cupom?" value={couponInput} autoComplete="off"
                  onChange={(e) => { setCouponInput(e.target.value.toUpperCase().replace(/\s/g, '')); if (coupon && !coupon.valid) setCoupon(null); }} />
                {club
                  ? <button type="button" className="btn btn--sm btn--ghost" onClick={() => { setCoupon(null); setCouponInput(''); }}>Remover</button>
                  : <button type="submit" className="btn btn--sm btn--ghost" disabled={couponBusy || !couponInput.trim()}>{couponBusy ? 'Conferindo…' : 'Aplicar'}</button>}
              </form>
              {coupon && !coupon.valid && <p className="small" style={{ color: 'var(--danger)' }}>{coupon.error}</p>}
              {club && <p className="small muted">Cupom aplicado: {club.description}.{(club.months ?? 0) > 0 ? ' Depois, a mensalidade volta ao valor normal.' : ''}</p>}
            </div>
          )}
          <label className="check">
            <input type="checkbox" checked={accept} onChange={(e) => setAccept(e.target.checked)} />
            <span>
              Li e aceito as <Link to="/termos" target="_blank">condições da assinatura</Link> (versão {offer.version} da oferta)
              {food ? ', a recorrência da ração' : ''}{withCart ? ' e os termos de compra da loja' : ''} e autorizo a cobrança recorrente.
            </span>
          </label>
          {error && <Alert tone="error">{error}</Alert>}
          <button type="button" className="btn btn--brand btn--block" onClick={submit}
            disabled={busy || !accept || selected.length === 0 || !addressId || !user?.cpf}>
            {busy ? 'Gerando cobrança…' : 'Confirmar e ir para o pagamento'}
          </button>
        </aside>
      </div>
    </div>
    </>
  );
}


/** Club sem novas adesões (pré-lançamento ou lista de espera): o plano continua visível, sem cobrança. */
function ClubClosed({ status, plan }: { status: ClubStatus; plan: Plan }) {
  const prelaunch = status.state === 'pre_launch';
  return (
    <>
      <PageHero tone="terra" compact art="boxes" label="Club PetVila" title={plan.name}>
        <p>{plan.tagline} {status.message}</p>
      </PageHero>
      <div className="wrap page stack">
        <JoinVila mode={prelaunch ? 'interest' : 'waitlist'} source={prelaunch ? 'assinar-pre-lancamento' : 'assinar-lista-de-espera'}
          defaultPlan={plan.code} id={prelaunch ? 'faca-parte' : 'lista-de-espera'}
          title={prelaunch ? 'Quero ser um dos primeiros membros' : undefined}
          intro={prelaunch ? 'O Club ainda não abriu. Deixe seu contato e avisamos quando as assinaturas começarem. Nada é cobrado agora.' : undefined} />
        <Link to="/club" className="btn btn--ghost">Ver os planos do Club</Link>
      </div>
    </>
  );
}

/** "A, B e C" */
function listJoin(names: string[]) {
  return names.length <= 1 ? names.join('') : `${names.slice(0, -1).join(', ')} e ${names[names.length - 1]}`;
}
