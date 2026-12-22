import { Link } from 'react-router-dom';
import type { FoodQuote, Plan, Quote } from '../api/types';
import { useAuth } from '../lib/auth';
import { money } from '../lib/format';
import { freqShort } from '../lib/foodFrequency';
import { useApi } from '../lib/useApi';
import { BoxArt } from './Brand';
import { useClubAdvantage } from './ClubCalculator';
import { useMemberPricing } from '../lib/memberPricing';
import './club.css';

const BENEFITS = [
  { title: 'Um kit por mês, para cada cão', copy: 'Montado a partir do perfil e das restrições que você cadastra.' },
  { title: 'Preço de membro na loja', copy: 'Produto a produto, enquanto a assinatura estiver ativa.' },
];
const BENEFITS_NO_MEMBER_PRICE = [
  BENEFITS[0],
  { title: 'Frete grátis no box', copy: 'O box chega em casa todo mês, sem pagar a entrega.' },
];

/** Faixa de benefícios do Club, usada entre as linhas de produtos. */
export function ClubBand() {
  const { user } = useAuth();
  const memberPricing = useMemberPricing();
  const plans = useApi<Plan[]>('/plans/');
  if (user?.is_member) return null;

  return (
    <section className="club-band dark" aria-labelledby="club-band-title">
      <div className="club-band__text">
        <div className="club-band__art" aria-hidden="true"><BoxArt sizes="9rem" /></div>
        <h2 id="club-band-title">{memberPricing ? 'Faça parte do Club e pague preço de membro.' : 'Faça parte do Club e receba um box todo mês.'}</h2>
        <ul className="club-band__list">
          {(memberPricing ? BENEFITS : BENEFITS_NO_MEMBER_PRICE).map((b) => (
            <li key={b.title}><strong>{b.title}</strong><span>{b.copy}</span></li>
          ))}
        </ul>
        <div className="btn-row">
          <Link to="/club" className="btn btn--brand">Conhecer os boxes</Link>
          {memberPricing && <Link to="/club#calculadora" className="ccalc-teaser" style={{ color: 'inherit' }}>Calcular minha economia ↗</Link>}
        </div>
      </div>
      <div className="club-band__plans">
        {plans.data?.map((p) => (
          <Link key={p.code} to="/club" className={`club-plan ${p.highlight ? 'club-plan--core' : ''}`}>
            <span className="club-plan__name">{p.name}</span>
            <span className="club-plan__tag">{p.tagline}</span>
            <span className="club-plan__price">{p.offer ? <><small>a partir de </small>{money(p.offer.from_price_cents)}<small>/mês</small></> : 'Preço em breve'}</span>
          </Link>
        ))}
      </div>
    </section>
  );
}

/** Caixa compacta na página de produto: quanto o membro paga e como virar membro. */
export function ClubNote({ listCents, memberCents, promo = false }: { listCents: number | null; memberCents: number | null; promo?: boolean }) {
  const { user } = useAuth();
  const memberPricing = useMemberPricing();
  const adv = useClubAdvantage();
  const calc = adv?.show_in_product ? <Link to="/club#calculadora">Calcular quanto economizo no mês</Link> : null;
  if (user?.is_member) {
    if (!memberPricing) return null;
    if (promo) return null; // a promoção ficou abaixo do preço de membro: é ela que está valendo
    return memberCents ? <p className="club-note club-note--on">Você é membro: o preço de membro já está aplicado.</p> : null;
  }
  if (!memberPricing) {
    return (
      <div className="club-note">
        <p><strong>No Club</strong>, seu cão recebe todo mês um box montado para ele, com frete grátis{adv?.shipping.per_order_cents ? ' também nas compras da loja' : ''}.</p>
        <Link to="/club">Conhecer o Club</Link>
      </div>
    );
  }
  if (!memberCents || listCents === null || memberCents >= listCents) {
    return (
      <div className="club-note">
        <p><strong>Membros do Club</strong> pagam preço de membro em produtos selecionados da loja{adv?.shipping.per_order_cents ? ' e têm frete grátis' : ''}.</p>
        <Link to="/club">Conhecer o Club</Link>
        {calc}
      </div>
    );
  }
  return (
    <div className="club-note">
      <p className="club-note__price"><b>{money(memberCents)}</b> para membros do Club</p>
      <p className="small">
        Assine um box do Club e pague o preço de membro neste e em outros produtos
        {adv?.shipping.per_order_cents ? ', com frete grátis nas compras da loja' : ''}. Aqui são {money(listCents - memberCents)} a menos.
      </p>
      <Link to="/club">Conhecer o Club</Link>
      {calc}
    </div>
  );
}

/** Chamada ligada ao que está no carrinho, por departamento. Não promete composição do kit. */
const HOOK: Record<string, string> = {
  alimentos: 'Quem cuida do que o cão come merece preço de membro.',
  'higiene-e-cuidado': 'Cuidado com o seu cão, todo mês, com preço de membro.',
  mordedores: 'Para o cão que vive mordendo alguma coisa.',
  brinquedos: 'Brincadeira nova todo mês e preço de membro na loja.',
  acessorios: 'Passeio, rotina e um kit do Club todo mês.',
};
/** As mesmas chamadas com o preço de membro desligado no /admin: só o box, sem prometer desconto. */
const HOOK_NO_MEMBER_PRICE: Record<string, string> = {
  ...HOOK,
  alimentos: 'Quem cuida do que o cão come vai gostar do box do Club.',
  'higiene-e-cuidado': 'Cuidado com o seu cão, todo mês, no box do Club.',
  brinquedos: 'Brincadeira nova todo mês, no box do Club.',
};

/**
 * Oferta do Club no carrinho e no checkout para quem ainda não é assinante: escolhe o plano pelo que está
 * no carrinho e mostra quanto este mesmo pedido custa com preço de membro.
 *
 * Funil da ração: levar a ração todo mês já dá o desconto de recorrência; no Club, a mesma ração sai por
 * preço de membro com o desconto de recorrência por cima. A oferta aparece mesmo com a recorrência escolhida.
 */
export function ClubCartOffer({ quote, food, compact = false }: { quote?: Quote | null; food?: FoodQuote | null; compact?: boolean }) {
  const { user } = useAuth();
  const memberPricing = useMemberPricing();
  const offer = quote?.club_offer ?? food?.club_offer ?? null;
  if (user?.is_member || quote?.member_pricing || quote?.subscriber || food?.subscriber || food?.member_pricing || !offer) return null;
  const now = quote ? quote.subtotal_cents - quote.discount_cents : 0;
  const savings = quote?.club_savings_cents ?? 0;
  const foodSavings = food?.club_savings_cents ?? 0;
  const cheaper = (quote?.lines || []).filter((l) => l.member_unit_price_cents < l.unit_price_cents);
  const foodCheaper = (food?.lines || []).filter((l) => (l.member_unit_price_cents ?? l.unit_price_cents) < l.unit_price_cents);
  const hooks = memberPricing ? HOOK : HOOK_NO_MEMBER_PRICE;
  const hook = foodSavings > 0
    ? 'Com o Club, a sua ração todo mês sai ainda mais barata.'
    : (offer.department_slug && hooks[offer.department_slug])
      || (memberPricing ? 'Faça parte do Club e pague preço de membro.' : 'Faça parte do Club e receba um box todo mês.');
  const rate = Math.round((food?.discount_rate ?? 0) * 100);
  const freight = quote?.club_advantage?.shipping_cents ?? 0;

  return (
    <section className={`club-offer ${compact ? 'club-offer--compact' : ''}`} aria-labelledby="club-offer-title">
      <div className="club-offer__art" aria-hidden="true"><BoxArt sizes="6.5rem" /></div>
      <h2 id="club-offer-title">{hook}</h2>
      <p>
        {food && foodSavings > 0
          ? <>Só a recorrência já dá {rate}% de desconto. Assinando o <strong>{offer.plan_name}</strong>, seu cão recebe um kit por mês montado
            pelo perfil dele e a ração passa a sair com <strong>preço de membro e o desconto de recorrência por cima</strong>.</>
          : <>Você está levando <strong>{offer.top_item}</strong>. Assinando o <strong>{offer.plan_name}</strong>, seu cão recebe um kit
            por mês montado pelo perfil dele{memberPricing ? ' e você paga preço de membro na loja, a partir deste pedido' : ', com frete grátis'}.</>}
      </p>
      {food && foodSavings > 0 && (
        <div className="club-offer__deal club-offer__funnel">
          <span>Ração com recorrência</span>
          <span className="club-offer__funnel-row"><span>Só a recorrência ({rate}% off)</span><span>{money(food.merchandise_cents)}/entrega</span></span>
          <span className="club-offer__funnel-row club-offer__funnel-row--club"><span>No Club</span><b>{money(food.member_merchandise_cents)}/entrega</b></span>
          <span className="club-offer__save">Mais {money(foodSavings)} de economia por entrega na ração</span>
        </div>
      )}
      {(savings > 0 || freight > 0) && (
        <div className="club-offer__deal">
          <span>{food ? 'Compra única no Club' : 'Este pedido no Club'}</span>
          {savings > 0 && <span className="club-offer__prices"><s>{money(now)}</s> <b>{money(quote?.member_merchandise_cents)}</b></span>}
          {freight > 0 && (
            <span className="club-offer__funnel-row"><span>Frete grátis do Club</span><span><s>{money(freight)}</s> <b>Grátis</b></span></span>
          )}
          <span className="club-offer__save">Você economiza {money(savings + freight)} já nesta compra</span>
        </div>
      )}
      {!compact && (cheaper.length > 0 || foodCheaper.length > 0) && (
        <ul className="club-offer__items">
          {foodCheaper.slice(0, 3).map((l) => (
            <li key={`f${l.sku_id}`}><span>{l.name} <small>({freqShort(l.frequency_days ?? 30)})</small></span><span><s>{money(l.unit_price_cents)}</s> {money(l.member_unit_price_cents)}</span></li>
          ))}
          {cheaper.slice(0, 3).map((l) => (
            <li key={l.sku_id}><span>{l.name}</span><span><s>{money(l.unit_price_cents)}</s> {money(l.member_unit_price_cents)}</span></li>
          ))}
        </ul>
      )}
      <div className="club-offer__cta">
        <Link to={`/assinar/${offer.plan_code}?carrinho=1`} className="btn btn--brand">
          {food ? 'Assinar o Club e levar a ração' : savings > 0 ? `Assinar e levar por ${money(quote?.member_merchandise_cents)}` : `Assinar o ${offer.plan_name}`}
        </Link>
        <span className="small">{offer.plan_name}: a partir de {money(offer.from_price_cents)} por mês, por cão, com frete grátis. <Link to="/club">Comparar planos</Link>{memberPricing && <> · <Link to="/club#calculadora">Calcular a economia no mês</Link></>}</span>
      </div>
    </section>
  );
}

/**
 * Vantagem de ser da Vila neste pedido, para quem já é membro: preço de membro e frete grátis do Club somados.
 * Reforça, na hora de pagar, por que vale continuar no Club. Some quando não há economia.
 */
export function ClubGain({ quote }: { quote?: Quote | null }) {
  const adv = quote?.club_advantage;
  const config = useClubAdvantage();
  if (!adv || !adv.member || adv.total_cents <= 0 || (config && !config.show_in_cart)) return null;
  return (
    <div className="club-gain club-gain--on" role="note">
      <span className="club-gain__title"><span>Sendo da Vila, você economiza</span><b>{money(adv.total_cents)}</b></span>
      {adv.price_cents > 0 && <span className="club-gain__row"><span>Preço de membro</span><span>− {money(adv.price_cents)}</span></span>}
      {adv.shipping_cents > 0 && <span className="club-gain__row"><span>Frete grátis do Club</span><span>− {money(adv.shipping_cents)}</span></span>}
    </div>
  );
}
