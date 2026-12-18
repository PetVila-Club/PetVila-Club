import { Link } from 'react-router-dom';
import type { Plan } from '../api/types';
import { SectionBanners } from '../components/CampaignCarousel';
import { PageHero } from '../components/PageHero';
import { FAQ, FaqList } from './Static';
import { COMMITMENT_LABEL, money } from '../lib/format';
import { PlanCard } from '../components/Cards';
import { Alert, Spinner } from '../components/common';
import { CampaignPromoNote } from '../components/CampaignInvite';
import { useApi } from '../lib/useApi';
import { ClubCalculator, useClubAdvantage } from '../components/ClubCalculator';

export default function Plans() {
  const { data, loading, error } = useApi<Plan[]>('/plans/');
  const advantage = useClubAdvantage();

  return (
    <>
    <CampaignPromoNote />
    <SectionBanners section="club" fallback={
    <PageHero tone="terra" label="Club PetVila" title="Escolha o box" emphasis="do seu cão." art="boxes">
      <p>São três boxes, cada um com um propósito: brincar, a rotina ou cuidar. Todo mês chega um box montado a partir do perfil do seu cão, com frete grátis. Enquanto a assinatura estiver ativa, você paga preço de membro nos produtos marcados da loja.</p>
    </PageHero>} />
    <div className="wrap page plans">
      {loading && <Spinner />}
      {error && <Alert tone="error">{error.message}</Alert>}
      {data && <div className="grid grid--3">{data.map((p) => <PlanCard key={p.code} plan={p} />)}</div>}
      {advantage && <ClubCalculator data={advantage} />}
      {data && data.some((p) => p.offer) && <PriceTable plans={data} />}
      <p className="small muted" style={{ marginTop: '1.5rem' }}>A curadoria respeita as restrições declaradas de cada cão, mas não substitui orientação veterinária.</p>
    </div>
    <section className="wrap vila-faq" aria-labelledby="plans-faq">
      <div>
        <p className="vila-label">Pode chegar, a gente ajuda</p>
        <h2 id="plans-faq">Ficou com<br />alguma dúvida?</h2>
        <p>Assinatura, modalidades, troca de box e cancelamento.</p>
        <Link to="/ajuda" className="btn vila-button">Ver todas as dúvidas ↗</Link>
      </div>
      <FaqList items={FAQ.slice(0, 6)} />
    </section>
    </>
  );
}

/** Preço mensal de cada box por modalidade. Quanto maior a fidelidade, menor a mensalidade. */
function PriceTable({ plans }: { plans: Plan[] }) {
  // Só as modalidades que algum box vende na loja (as desligadas no /admin não vêm na API).
  const months = [1, 3, 6, 12].filter((m) => plans.some((p) => p.offer?.prices.some((x) => x.commitment_months === m)));
  return (
    <section className="price-table card" aria-labelledby="price-table-title">
      <h2 id="price-table-title">Mensalidade por modalidade</h2>
      <div className="table-scroll">
        <table className="table">
          <thead>
            <tr><th scope="col">Box</th>{months.map((m) => <th key={m} scope="col">{COMMITMENT_LABEL[m]}</th>)}</tr>
          </thead>
          <tbody>
            {plans.filter((p) => p.offer).map((p) => (
              <tr key={p.code}>
                <th scope="row">{p.name}</th>
                {months.map((m) => {
                  const price = p.offer!.prices.find((x) => x.commitment_months === m);
                  return <td key={m}>{price ? money(price.price_cents) : '—'}</td>;
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="small muted">
        Valores por mês, cobrados no cartão de crédito, com frete grátis. Na modalidade Mensal você cancela quando quiser. Na Trimestral,
        Semestral e Anual, a assinatura fica ativa até o fim do período contratado, com 7 dias para desistir após a contratação.
        A cada 3 meses você pode trocar de box sem recomeçar o contrato.
      </p>
    </section>
  );
}
