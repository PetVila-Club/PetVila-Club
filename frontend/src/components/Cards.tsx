import { Link } from 'react-router-dom';
import type { Plan, ProductSummary } from '../api/types';
import { useAuth } from '../lib/auth';
import { departmentOf, hueFor, productLabel } from '../lib/departments';
import { money } from '../lib/format';
import { recurringFlag } from '../lib/foodFrequency';
import { DogArt } from './Brand';
import { PromoPrice, PromoTag } from './PromoPrice';
import { planCta, useClubStatus } from '../lib/club';
import './cards.css';


export function ProductPicture({ product, large = false }: { product: ProductSummary; large?: boolean }) {
  if (product.picture) {
    return <img className={`pic ${large ? 'pic--lg' : ''}`} src={product.picture} alt="" loading="lazy" />;
  }
  return (
    <div className={`pic pic--art ${large ? 'pic--lg' : ''}`} style={{ ['--hue' as string]: hueFor(departmentOf(product)) }} aria-hidden="true">
      <DogArt />
    </div>
  );
}

/** Preço da vitrine: quem é membro vê o preço de membro aplicado; quem não é vê quanto pagaria no Club. */
export function ProductCard({ product }: { product: ProductSummary }) {
  const { user } = useAuth();
  const promo = product.promo ?? null;
  // Preço de membro valendo (sem promoção, ou com promoção pior que o preço de membro).
  const memberApplied = !promo && product.from_price_cents !== null && product.from_list_price_cents !== null
    && product.from_price_cents < product.from_list_price_cents;
  const shown = promo ? promo.price_cents : product.from_price_cents;
  const memberOffer = !memberApplied && !user?.is_member && product.from_member_price_cents !== null
    && shown !== null && product.from_member_price_cents < shown;
  const boxOnly = product.exclusive === 'box';
  const membersOnly = product.exclusive === 'members';
  const membersLocked = membersOnly && !!product.locked;

  return (
    <article className="pcard">
      <Link to={`/loja/${product.slug}`} className="pcard__link">
        <div className="pcard__media">
          <ProductPicture product={product} />
          <div className="pcard__flags">
            {promo && <span className="flag flag--promo">Promoção</span>}
            {promo && <PromoTag off={promo.off_pct} />}
            {boxOnly && <span className="flag flag--excl">Só no box</span>}
            {membersOnly && <span className="flag flag--excl">Exclusivo para membros</span>}
            {product.is_recurring_food && <span className="flag">{recurringFlag(product.recurring_frequencies)}</span>}
            {!product.sellable && !boxOnly && <span className="flag flag--off">Esgotado</span>}
          </div>
        </div>
        <div className="pcard__body">
          <p className="pcard__cat">{productLabel(product)}</p>
          <h3 className="pcard__name">{product.name}</h3>
          {boxOnly ? (
            <div className="pcard__excl">
              <p>{boxesLabel(product.boxes)}</p>
              <span className="pcard__cta">Assine o Club</span>
            </div>
          ) : membersLocked ? (
            <div className="pcard__excl">
              <div className="pcard__price"><span className="price">{money(product.from_member_price_cents ?? product.from_price_cents)}</span></div>
              <p>Só para membros do Club</p>
              <span className="pcard__cta">Torne-se membro</span>
            </div>
          ) : promo ? (
            <PromoPrice listCents={promo.list_price_cents} priceCents={promo.price_cents} endsAt={promo.ends_at} tag={false} />
          ) : (
            <div className="pcard__price">
              {memberApplied && <span className="price--old">{money(product.from_list_price_cents)}</span>}
              <span className="price">{money(product.from_price_cents)}</span>
            </div>
          )}
          {!boxOnly && !membersLocked && memberApplied && <p className="pcard__club">Seu preço de membro</p>}
          {!boxOnly && !membersLocked && memberOffer && (
            <p className="pcard__club"><b>{money(product.from_member_price_cents)}</b> para membros do Club</p>
          )}
        </div>
      </Link>
    </article>
  );
}

/** "Vem no Vila Care" / "Vem no Vila Happy e no Vila Care" / "Vem nos boxes do Club". */
export function boxesLabel(boxes?: { name: string }[]) {
  const names = (boxes ?? []).map((b) => b.name);
  if (!names.length) return 'Vem nos boxes do Club';
  if (names.length === 1) return `Vem no ${names[0]}`;
  return `Vem no ${names.slice(0, -1).join(', no ')} e no ${names[names.length - 1]}`;
}

/** Linha de produtos com título e link "Ver tudo"; no celular vira carrossel horizontal. */
export function ProductRow({ title, link, products }: { title: string; link?: string; products: ProductSummary[] }) {
  if (!products.length) return null;
  return (
    <section className="prow" aria-label={title}>
      <div className="prow__head">
        <h2>{title}</h2>
        {link && <Link to={link} className="prow__all">Ver tudo</Link>}
      </div>
      <div className="prow__list">{products.map((p) => <ProductCard key={p.slug} product={p} />)}</div>
    </section>
  );
}

/** CTA do plano conforme o estado do Club (pré-lançamento, aberto, lista de espera), vindo do servidor. */
function PlanCta({ plan }: { plan: Plan }) {
  const status = useClubStatus();
  if (!plan.available) return <span className="btn btn--ghost btn--block" aria-disabled="true">Em breve</span>;
  const target = planCta(status, plan);
  return <Link to={target.to} className={`btn btn--block ${status && !status.accepting ? 'btn--ghost' : 'btn--brand'}`}>{target.label}</Link>;
}

export function PlanCard({ plan, cta = true }: { plan: Plan; cta?: boolean }) {
  const items = plan.composition?.items ?? (plan.composition?.categories ?? []).map((name) => ({ name, quantity: 0 }));
  const total = plan.composition?.total_items ?? 0;
  return (
    <article className={`plan plan--${plan.code} ${plan.highlight ? 'plan--core' : ''}`} aria-labelledby={`plan-${plan.code}`}>
      <div className="plan__blob" aria-hidden="true" />
      {plan.highlight && <span className="badge badge--brand plan__flag">Mais completo</span>}
      <h3 id={`plan-${plan.code}`} className="plan__name">{plan.name}</h3>
      <p className="plan__tagline">{plan.tagline}</p>
      {plan.purpose && <p className="plan__purpose">{plan.purpose}</p>}
      <p className="plan__copy">{plan.description}</p>
      {items.length > 0 && (
        <div className="plan__comp">
          <p className="plan__comp-title">
            {total > 0 ? <>Todo mês, <strong>{total} {total === 1 ? 'item' : 'itens'}</strong> surpresa:</> : 'O que vem no box:'}
          </p>
          <ul className="plan__cats" aria-label="O que vem no box">
            {items.map((c) => <li key={c.name}>{c.quantity > 0 && <b className="plan__qty">{c.quantity}</b>} {c.name}</li>)}
          </ul>
          {total > 0 && <p className="plan__comp-note">Os produtos mudam a cada mês e são escolhidos para o perfil do seu cão.</p>}
        </div>
      )}
      <div className="plan__foot">
        {plan.offer ? (
          <p>
            <span className="price__note">a partir de </span>
            <span className="price">{money(plan.offer.from_price_cents)}</span><span className="price__note">/mês</span>
            <br /><span className="plan__ship">Frete grátis em todas as entregas do box</span>
          </p>
        ) : (
          <p className="price__note">Preço em aprovação. Em breve disponível para assinatura.</p>
        )}
        {cta && <PlanCta plan={plan} />}
      </div>
    </article>
  );
}
