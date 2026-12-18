import { useEffect, useMemo, useState } from 'react';
import { Link, useLocation } from 'react-router-dom';
import { useAuth } from '../lib/auth';
import { type AdvantageInput, type ClubAdvantageData, computeAdvantage, defaultInput } from '../lib/clubAdvantage';
import { COMMITMENT_LABEL, money } from '../lib/format';
import { useApi } from '../lib/useApi';
import { BoxArt } from './Brand';
import './club-calc.css';

const pctLabel = (v: number) => `${Math.round(v * 100)}%`;

/** Dados da calculadora (um pedido por página; o servidor guarda em cache por 5 min). */
export function useClubAdvantage() {
  const res = useApi<ClubAdvantageData>('/club/advantage/');
  return res.data?.enabled ? res.data : null;
}

/**
 * Calculadora "quanto você economiza sendo da Vila": o cliente conta quanto gasta por mês em cada departamento,
 * quantos pedidos faz e qual box quer; a conta usa o desconto de membro real de cada departamento, o frete grátis
 * do Club (se houver regra só para membros) e o valor na loja dos produtos do box.
 */
export function ClubCalculator({ data, id = 'calculadora' }: { data: ClubAdvantageData; id?: string }) {
  const { user } = useAuth();
  const [input, setInput] = useState<AdvantageInput>(() => defaultInput(data));
  useEffect(() => setInput(defaultInput(data)), [data]);
  const { hash } = useLocation();
  useEffect(() => {
    if (hash === `#${id}`) document.getElementById(id)?.scrollIntoView({ behavior: 'smooth', block: 'start' });
  }, [hash, id]);
  const result = useMemo(() => computeAdvantage(data, input), [data, input]);
  const plan = data.plans.find((p) => p.code === input.plan);
  const step = 1000;
  const max = data.spend_max_cents;
  const setSpend = (slug: string, cents: number) => setInput((s) => ({ ...s, spend: { ...s.spend, [slug]: cents } }));
  const setPlan = (code: string) => {
    const p = data.plans.find((x) => x.code === code);
    const months = p?.prices.some((x) => x.months === input.months) ? input.months
      : [...(p?.prices || [])].sort((a, b) => a.price_cents - b.price_cents)[0]?.months ?? 1;
    setInput((s) => ({ ...s, plan: code, months }));
  };

  return (
    <section className="ccalc" id={id} aria-labelledby={`${id}-title`}>
      <div className="ccalc__head">
        <p className="vila-label">Calculadora da Vila</p>
        <h2 id={`${id}-title`}>{data.title}</h2>
        <p>{data.subtitle}</p>
      </div>

      <div className="ccalc__grid">
        <div className="ccalc__inputs">
          <fieldset className="ccalc__group">
            <legend>Quanto você gasta por mês com o seu cão</legend>
            {data.departments.map((d) => {
              const value = input.spend[d.slug] || 0;
              return (
                <label key={d.slug} className="ccalc__range">
                  <span className="ccalc__range-top">
                    <span>{d.name}{d.discount_pct > 0 && <small> · {pctLabel(d.discount_pct)} a menos no Club</small>}</span>
                    <b>{money(value)}</b>
                  </span>
                  <input type="range" min={0} max={max} step={step} value={Math.min(value, max)}
                    onChange={(e) => setSpend(d.slug, Number(e.target.value))}
                    style={{ '--fill': `${(Math.min(value, max) / max) * 100}%` } as React.CSSProperties}
                    aria-valuetext={money(value)} />
                </label>
              );
            })}
          </fieldset>

          <div className="ccalc__row">
            <Stepper label="Pedidos na loja por mês" value={input.orders} min={1} max={8}
              onChange={(v) => setInput((s) => ({ ...s, orders: v }))} />
            {data.plans.length > 0 && (
              <Stepper label="Cães em casa" value={input.dogs} min={1} max={4} hint="um box por cão"
                onChange={(v) => setInput((s) => ({ ...s, dogs: v }))} />
            )}
          </div>

          {data.plans.length > 0 && (
            <fieldset className="ccalc__group">
              <legend>Box do Club</legend>
              <div className="ccalc__chips" role="radiogroup">
                {data.plans.map((p) => (
                  <button key={p.code} type="button" role="radio" aria-checked={p.code === input.plan}
                    className={`ccalc__chip ${p.code === input.plan ? 'is-on' : ''}`} onClick={() => setPlan(p.code)}>
                    <b>{p.name}</b><small>{p.tagline}</small>
                  </button>
                ))}
              </div>
              {plan && plan.prices.length > 1 && (
                <div className="ccalc__chips ccalc__chips--sm" role="radiogroup" aria-label="Modalidade">
                  {[...plan.prices].sort((a, b) => a.months - b.months).map((p) => (
                    <button key={p.months} type="button" role="radio" aria-checked={p.months === input.months}
                      className={`ccalc__chip ${p.months === input.months ? 'is-on' : ''}`}
                      onClick={() => setInput((s) => ({ ...s, months: p.months }))}>
                      {COMMITMENT_LABEL[p.months] ?? `${p.months} meses`} · {money(p.price_cents)}
                    </button>
                  ))}
                </div>
              )}
            </fieldset>
          )}
          <a href={`#${id}-result`} className="ccalc__sticky" aria-hidden="true" tabIndex={-1}>
            <span>Você economiza</span><b>{money(result.monthly)}/mês</b>
          </a>
        </div>

        <div className="ccalc__result" id={`${id}-result`} aria-live="polite">
          <div className="ccalc__art" aria-hidden="true"><BoxArt sizes="8rem" /></div>
          <p className="vila-label">Sendo da Vila, você economiza</p>
          <p className="ccalc__big">{money(result.monthly)}<small>/mês</small></p>
          <p className="ccalc__year">{money(result.yearly)} em 12 meses</p>
          <dl className="ccalc__lines">
            <div><dt>Preço de membro na loja</dt><dd>{money(result.storeSavings)}</dd></div>
            {data.shipping.per_order_cents > 0 && (
              <div><dt>Frete grátis{input.orders > 1 ? ` (${input.orders} pedidos)` : ''}</dt><dd>{money(result.shippingSavings)}</dd></div>
            )}
            {result.boxExtra > 0 && (
              <div><dt>Produtos a mais no box<small>{money(result.boxValue)} na loja por {money(result.boxPrice)}</small></dt><dd>{money(result.boxExtra)}</dd></div>
            )}
          </dl>
          {result.storeSpend > 0 && (
            <p className="ccalc__compare">Nas compras da loja: <s>{money(result.withoutClub)}</s> <b>{money(result.withClub)}</b> por mês</p>
          )}
          {!user?.is_member && plan && (
            <Link to={`/assinar/${plan.code}`} className="btn btn--brand btn--block">Quero fazer parte com o {plan.name}</Link>
          )}
          {user?.is_member && <p className="ccalc__member">Você já é da Vila: essa economia já vale nas suas compras.</p>}
          <p className="ccalc__fine">
            Estimativa com os preços de hoje da loja. O preço de membro vale enquanto a assinatura estiver ativa.
            {data.shipping.per_order_cents > 0 && data.shipping.conditions.length > 0 && <> Frete grátis do Club: {data.shipping.conditions[0]}.</>}
            {' '}O valor final aparece no carrinho.
          </p>
        </div>
      </div>

      {data.highlights.length > 0 && <MissedSavings data={data} />}
    </section>
  );
}

function Stepper({ label, value, min, max, hint, onChange }: {
  label: string; value: number; min: number; max: number; hint?: string; onChange: (v: number) => void;
}) {
  return (
    <div className="ccalc__stepper">
      <span>{label}{hint && <small>{hint}</small>}</span>
      <div className="qty">
        <button type="button" aria-label={`Diminuir ${label}`} disabled={value <= min} onClick={() => onChange(value - 1)}>−</button>
        <span aria-live="polite">{value}</span>
        <button type="button" aria-label={`Aumentar ${label}`} disabled={value >= max} onClick={() => onChange(value + 1)}>+</button>
      </div>
    </div>
  );
}

/** "O que fica na mesa sem o Club": os produtos à venda com a maior diferença para o preço de membro. */
function MissedSavings({ data }: { data: ClubAdvantageData }) {
  const total = data.highlights.reduce((s, h) => s + h.saving_cents, 0);
  return (
    <div className="ccalc__missed">
      <div className="ccalc__missed-head">
        <h3>Sem o Club, só nestes produtos ficam {money(total)} na mesa.</h3>
        <Link to="/loja" className="vila-text-link">Ver a loja ↗</Link>
      </div>
      <ul>
        {data.highlights.map((h) => (
          <li key={h.sku_id}>
            <Link to={`/loja/${h.product_slug}`}>
              <span className="ccalc__missed-pic">{h.image ? <img src={h.image} alt="" loading="lazy" /> : null}</span>
              <span className="ccalc__missed-name">{h.name}</span>
              <span className="ccalc__missed-prices"><s>{money(h.list_price_cents)}</s> <b>{money(h.member_price_cents)}</b></span>
              <span className="ccalc__missed-save">−{money(h.saving_cents)} no Club</span>
            </Link>
          </li>
        ))}
      </ul>
    </div>
  );
}
