import type { QuoteLine } from '../api/types';
import { money } from '../lib/format';
import './promo.css';

const dayMonth = new Intl.DateTimeFormat('pt-BR', { timeZone: 'America/Sao_Paulo', day: '2-digit', month: '2-digit' });

/** Desconto em % arredondado para baixo: nunca anuncia mais do que dá. */
export function offPct(listCents: number | null | undefined, priceCents: number | null | undefined): number {
  if (!listCents || priceCents == null || priceCents >= listCents) return 0;
  return Math.floor(((listCents - priceCents) * 100) / listCents);
}

/** "até 31/12" quando a promoção tem data para acabar. O fim é exclusivo, então mostra o dia anterior à meia-noite. */
export function promoUntil(endsAt: string | null | undefined): string {
  if (!endsAt) return '';
  return `até ${dayMonth.format(new Date(new Date(endsAt).getTime() - 1))}`;
}

/** Selo "-20%" da promoção. */
export function PromoTag({ off, className = '' }: { off: number; className?: string }) {
  if (off <= 0) return null;
  return <span className={`promo-tag ${className}`}>-{off}%</span>;
}

/** Preço de campanha: "de R$ X" riscado, "por R$ Y" em destaque e o selo de desconto. */
export function PromoPrice({ listCents, priceCents, endsAt, size = 'md', tag = true }: {
  listCents: number; priceCents: number; endsAt?: string | null; size?: 'sm' | 'md' | 'lg'; tag?: boolean;
}) {
  const off = offPct(listCents, priceCents);
  const until = promoUntil(endsAt);
  return (
    <div className={`promo-price promo-price--${size}`}>
      <span className="promo-price__from">de <s aria-label={`preço original ${money(listCents)}`}>{money(listCents)}</s></span>
      <span className="promo-price__row">
        <span className="promo-price__by">por</span>
        <strong className="promo-price__now">{money(priceCents)}</strong>
        {tag && <PromoTag off={off} />}
      </span>
      <span className="promo-price__note">Promoção{until ? ` ${until}` : ''} · você economiza {money(listCents - priceCents)}</span>
    </div>
  );
}

/** Separa a economia do pedido entre promoção e preço de membro, para o resumo nomear cada uma certo. */
export function promoSavings(lines: QuoteLine[]): number {
  return lines.filter((l) => l.promo_applied).reduce((sum, l) => sum + (l.list_price_cents - l.unit_price_cents) * l.quantity, 0);
}
