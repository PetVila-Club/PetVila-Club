import { useEffect, useState } from 'react';
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom';
import type { FoodInfo, Product, ProductSummary } from '../api/types';
import { boxesLabel, ProductPicture, ProductRow } from '../components/Cards';
import { ClubNote } from '../components/Club';
import { Alert, Spinner } from '../components/common';
import { SectionBanners } from '../components/CampaignCarousel';
import { VilaPerks } from '../components/PageHero';
import { useAuth } from '../lib/auth';
import { freqText, pct, RecurringChoiceDialog } from '../components/Recurring';
import { useCart } from '../lib/cart';
import { trackMarketing } from '../lib/marketing';
import { money, SIZE_LABEL } from '../lib/format';
import { openingSku } from '../lib/openingSku';
import { useApi } from '../lib/useApi';
import { offPct, PromoPrice } from '../components/PromoPrice';
import { useMemberPricing } from '../lib/memberPricing';
import './product.css';

export default function ProductPage() {
  const memberPricing = useMemberPricing();
  const { slug } = useParams();
  const { data: product, loading, error } = useApi<Product>(`/catalog/products/${slug}/`);
  const [params] = useSearchParams();
  // Variante escolhida na página. Vale só para o endereço em que foi escolhida (outro produto ou anúncio recomeça).
  const wanted = Number(params.get('sku')) || null;
  const address = `${slug}?${wanted ?? ''}`;
  const [picked, setPicked] = useState<{ address: string; id: number } | null>(null);
  const [qty, setQty] = useState(1);
  const [added, setAdded] = useState<null | 'once' | number>(null);
  const [choosing, setChoosing] = useState<null | 'cart' | 'buy'>(null);
  const { user } = useAuth();
  const cart = useCart();
  const navigate = useNavigate();
  const sc = product?.store_category;
  const related = useApi<ProductSummary[]>(sc ? `/catalog/products/?section=${sc.parent?.slug ?? sc.slug}` : null);

  // O link do anúncio (?sku=) abre na variante anunciada, mesmo esgotada: preço e aviso são os dela, não os de outra.
  const opening = product ? openingSku(product.skus, wanted) : undefined;
  useEffect(() => {
    // Produto visto: conta uma vez, pela variante que abre selecionada (trocar de variante não é outra visita).
    if (product?.slug === slug && opening) trackMarketing({ name: 'ViewContent', items: [{ sku_id: opening.id, quantity: 1 }] }, `view:${opening.id}`);
  }, [product?.slug, slug, opening?.id]); // eslint-disable-line react-hooks/exhaustive-deps

  if (loading) return <Spinner />;
  if (error || !product) return <div className="wrap page"><Alert tone="error">{error?.message || 'Produto não encontrado.'}</Alert></div>;

  const sku = (picked?.address === address && product.skus.find((s) => s.id === picked.id)) || opening;
  // Promoção vigente e é ela que vale para quem está vendo: "de R$ X por R$ Y", como campanha.
  const promo = !!(sku?.promo_applied && sku.price_cents !== null && sku.list_price_cents !== null && sku.price_cents < sku.list_price_cents);
  const member = !promo && sku && sku.price_cents !== null && sku.list_price_cents !== null && sku.price_cents < sku.list_price_cents;

  // Exclusividades: só no box (não vende avulso) e só membros (quem não é membro vê o convite).
  const boxOnly = sku?.exclusive === 'box';
  const membersOnly = sku?.exclusive === 'members';
  const membersLocked = membersOnly && !!sku?.locked;

  const itemName = `${product.name}${sku?.variant_name ? ' · ' + sku.variant_name : ''}`;
  const rate = product.recurring_discount_rate ?? 0;
  // Ração: antes de ir ao carrinho, pergunta se é para receber com recorrência (nas frequências liberadas no /admin).
  const canRecur = Boolean(product.is_recurring_food && sku?.recurring_price_cents && !membersLocked);
  // "Comprar" leva direto ao checkout; "Adicionar ao carrinho" deixa a pessoa seguir comprando.
  const frequencies = product.recurring_frequencies?.length ? product.recurring_frequencies : [30];
  const put = (frequency: number | null, mode: 'cart' | 'buy' = choosing ?? 'cart') => {
    if (!sku) return;
    const recurring = frequency !== null;
    cart.add({ sku_id: sku.id, quantity: recurring ? Math.min(qty, 10) : qty, name: itemName, recurring, frequency_days: frequency ?? undefined });
    trackMarketing({ name: 'AddToCart', items: [{ sku_id: sku.id, quantity: recurring ? Math.min(qty, 10) : qty }] });
    setChoosing(null);
    if (mode === 'buy') { navigate('/checkout'); return; }
    setAdded(recurring ? frequency : 'once');
  };
  const start = (mode: 'cart' | 'buy') => (canRecur ? setChoosing(mode) : put(null, mode));

  return (
    <>
    <section className="pdp-top">
    <div className="wrap pdp">
      <nav className="small muted pdp__crumbs" aria-label="Trilha">
        <Link to="/">Início</Link> / <Link to="/loja">Loja</Link>
        {sc?.parent && <> / <Link to={`/loja?section=${sc.parent.slug}`}>{sc.parent.name}</Link></>}
        {sc && <> / <Link to={`/loja?section=${sc.slug}`}>{sc.name}</Link></>}
      </nav>
      <div className="pdp__grid">
        <div className="pdp__media"><Gallery product={product} variantImage={sku?.image ?? null} /></div>
        <div className="pdp__info">
          <p className="pdp__cat vila-label">{sc?.name ?? product.category.name}</p>
          <h1 className="pdp__name">{product.name}</h1>
          {(boxOnly || membersOnly) && <p className="pdp__excl-flag">{boxOnly ? 'Só no box' : 'Exclusivo para membros'}</p>}
          {boxOnly && (
            <div className="pdp__excl">
              <p className="pdp__excl-title">{boxesLabel(product.boxes)}</p>
              <p>Este produto não é vendido avulso na loja. Ele chega para quem é membro do Club, dentro do box, junto com outros produtos escolhidos para o seu cão.</p>
              <Link to="/club" className="btn vila-button">Assine o Club</Link>
            </div>
          )}
          {sku && !boxOnly && !membersLocked && promo && (
            <PromoPrice listCents={sku.list_price_cents as number} priceCents={sku.price_cents as number} endsAt={sku.promo_ends_at} size="lg" />
          )}
          {sku && membersLocked && (
            <p className="pdp__price">
              <span className="price">{money(sku.member_price_cents ?? sku.list_price_cents)}</span>
              {memberPricing && <span className="badge badge--brand">Preço de membro</span>}
            </p>
          )}
          {sku && !boxOnly && !membersLocked && !promo && (
            <p className="pdp__price">
              {member && <span className="price--old">{money(sku.list_price_cents)}</span>}
              <span className="price">{money(sku.price_cents)}</span>
              {member && <span className="badge badge--brand">Preço de membro</span>}
            </p>
          )}
          {sku && !boxOnly && !membersLocked && <ClubNote listCents={promo ? sku.price_cents : sku.list_price_cents} memberCents={sku.member_price_cents} promo={promo} />}
          {product.skus.length > 1 && (
            <fieldset>
              <legend>{product.food ? 'Peso' : 'Variante'}</legend>
              <div className="choice-grid">
                {product.skus.map((s) => (
                  <label className="choice" key={s.id}>
                    <input type="radio" name="sku" checked={s.id === sku?.id} onChange={() => setPicked({ address, id: s.id })} disabled={!s.sellable} />
                    <strong>{s.variant_name || s.unit_description}</strong>
                    <span className="small">
                      {s.promo_applied && <><s className="muted">{money(s.list_price_cents)}</s> </>}
                      {money(s.price_cents)}{s.promo_applied ? ` · -${offPct(s.list_price_cents, s.price_cents)}%` : ''}{!s.sellable ? ' · indisponível' : ''}
                    </span>
                  </label>
                ))}
              </div>
            </fieldset>
          )}
          {sku && (
            <p className="small muted">
              Unidade: {sku.unit_description}{sku.variant_name ? ` · ${sku.variant_name}` : ''} · SKU {sku.code}
              {sku.net_weight_g ? ` · ${sku.net_weight_g} g` : ''}
            </p>
          )}
          {membersLocked ? (
            <div className="pdp__excl">
              <p className="pdp__excl-title">Exclusivo para membros do Club</p>
              <p>Só quem é membro do Club leva este produto. Assine um box e ele fica liberado para você{memberPricing ? ', com preço de membro na loja toda' : ''}.</p>
              <div className="btn-row">
                <Link to="/club" className="btn vila-button">Torne-se membro</Link>
                {!user && <Link to={`/entrar?next=${encodeURIComponent(`/loja/${product.slug}`)}`} className="btn btn--ghost">Já sou membro</Link>}
              </div>
            </div>
          ) : boxOnly ? null : sku?.sellable ? (
            <div className="btn-row">
              <div className="qty" aria-label="Quantidade">
                <button type="button" onClick={() => setQty((q) => Math.max(1, q - 1))} aria-label="Diminuir">−</button>
                <span aria-live="polite">{qty}</span>
                <button type="button" onClick={() => setQty((q) => Math.min(sku.max_quantity ?? sku.available, q + 1))} aria-label="Aumentar">+</button>
              </div>
              <button type="button" className="btn vila-button pdp__buy" onClick={() => start('buy')}>Comprar</button>
              <button type="button" className="btn btn--ghost pdp__add" onClick={() => start('cart')}>Adicionar ao carrinho</button>
            </div>
          ) : (
            <Alert tone="warn">Indisponível para venda no momento.</Alert>
          )}
          {canRecur && !added && (
            <p className="rec-note">
              <span aria-hidden="true">↻</span>
              <span>Ao comprar ou adicionar, você pode escolher receber esta ração <strong>{frequencies.map(freqText).join(', ').replace(/, ([^,]*)$/, ' ou $1')}</strong>{rate > 0 ? <> com <strong>{pct(rate)} de desconto</strong></> : null}.</span>
            </p>
          )}
          {added && (
            <Alert tone="ok">
              {typeof added === 'number' ? `Adicionado ao carrinho para receber ${freqText(added)}.` : 'Adicionado ao carrinho.'}{' '}
              <button type="button" className="btn--link" onClick={() => navigate('/carrinho')}>Ver carrinho</button>
            </Alert>
          )}
          {canRecur && sku && sku.price_cents !== null && (
            <RecurringChoiceDialog open={choosing !== null} name={itemName} next={choosing === 'buy' ? 'direto para o checkout' : undefined}
              clubUnitCents={user?.is_member ? null : sku.recurring_member_price_cents} quantity={Math.min(qty, 10)} unitCents={sku.price_cents}
              recurringUnitCents={sku.recurring_price_cents ?? sku.price_cents} rate={rate} frequencies={frequencies}
              onChoose={(f) => put(f)} onClose={() => setChoosing(null)} />
          )}
          <div className="stack pdp__about">
            <h2>Sobre o produto</h2>
            <p style={{ whiteSpace: 'pre-line' }}>{product.description}</p>
            {sku && sku.contains.length > 0 && <p className="small"><strong>Composição/materiais:</strong> {sku.contains.map((t) => t.name).join(', ')}</p>}
            {sku && sku.suitable_sizes.length > 0 && <p className="small"><strong>Indicado para porte:</strong> {sku.suitable_sizes.map((s) => SIZE_LABEL[s] || s).join(', ')}</p>}
            {product.food && <FoodFacts food={product.food} />}
            {product.conservation && <p className="small"><strong>Conservação:</strong> {product.conservation}</p>}
            <p className="small muted">Informações de produto não substituem orientação veterinária.</p>
          </div>
        </div>
      </div>
    </div>
    </section>
    <VilaPerks />
    <SectionBanners section="produto" inline />
    <div className="wrap pdp-bottom">
      <div className="pdp__related">
        <ProductRow title="Você também pode gostar" link={sc ? `/loja?section=${sc.parent?.slug ?? sc.slug}` : '/loja'}
          products={(related.data || []).filter((p) => p.slug !== product.slug).slice(0, 4)} />
      </div>
    </div>
    </>
  );
}

const STAGE: Record<string, string> = { filhote: 'Filhote', adulto: 'Adulto', senior: 'Sênior' };
const FOOD_SIZE: Record<string, string> = { mini: 'Mini', pequeno: 'Pequeno', medio: 'Médio', grande: 'Grande', gigante: 'Gigante', todos: 'Todos os portes' };

/** Ficha da ração: o que o fabricante informa. Campo vazio não aparece. */
function FoodFacts({ food }: { food: FoodInfo }) {
  const facts: [string, string][] = [
    ['Marca', food.brand], ['Linha', food.line], ['Sabor', food.flavor],
    ['Fase da vida', food.life_stages.map((s) => STAGE[s] || s).join(', ')], ['Porte', food.sizes.map((s) => FOOD_SIZE[s] || s).join(', ')],
    ['Raça', food.breed], ['Características', food.features.join(', ')],
  ].filter(([, v]) => v) as [string, string][];
  return (
    <>
      {facts.length > 0 && <p className="small">{facts.map(([k, v], i) => <span key={k}>{i > 0 && ' · '}<strong>{k}:</strong> {v}</span>)}</p>}
      {food.composition && <p className="small" style={{ whiteSpace: 'pre-line' }}><strong>Composição:</strong> {food.composition}</p>}
      {food.nutrition && <p className="small" style={{ whiteSpace: 'pre-line' }}><strong>Níveis de garantia:</strong> {food.nutrition}</p>}
      {food.feeding_guide && <p className="small" style={{ whiteSpace: 'pre-line' }}><strong>Quanto servir:</strong> {food.feeding_guide}</p>}
    </>
  );
}

/** Foto principal + miniaturas (até 5). Sem fotos, a arte padrão. */
function Gallery({ product, variantImage }: { product: Product; variantImage: string | null }) {
  const base = product.images?.length ? product.images : product.picture ? [product.picture] : [];
  // Ração: a foto da embalagem do peso escolhido (se houver) vem na frente.
  const images = variantImage ? [variantImage, ...base.filter((u) => u !== variantImage)] : base;
  const [active, setActive] = useState(0);
  useEffect(() => { setActive(0); }, [variantImage]);
  if (images.length === 0) return <ProductPicture product={product} large />;
  const current = images[Math.min(active, images.length - 1)];
  return (
    <div className="pdp-gallery">
      <img className="pic pic--lg" src={current} alt={product.name} />
      {images.length > 1 && (
        <div className="pdp-gallery__thumbs" role="list" aria-label="Fotos do produto">
          {images.map((src, i) => (
            <button key={src} type="button" role="listitem" className={`pdp-gallery__thumb ${i === active ? 'is-active' : ''}`}
              onClick={() => setActive(i)} aria-label={`Foto ${i + 1} de ${images.length}`} aria-current={i === active}>
              <img src={src} alt="" loading="lazy" />
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
