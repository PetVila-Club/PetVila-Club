import { useEffect } from 'react';
import { Link, useLocation, useSearchParams } from 'react-router-dom';
import type { Plan } from '../api/types';
import { SectionBanners } from '../components/CampaignCarousel';
import { CommunityBand } from '../components/CommunityCarousel';
import { PageHero } from '../components/PageHero';
import { FAQ, FaqList } from './Static';
import { COMMITMENT_LABEL, money } from '../lib/format';
import { PlanCard } from '../components/Cards';
import { Alert, Spinner } from '../components/common';
import { CampaignPromoNote } from '../components/CampaignInvite';
import { useApi } from '../lib/useApi';
import { ClubCalculator, useClubAdvantage } from '../components/ClubCalculator';
import { JoinVila } from '../components/JoinVila';
import { statusFor, useClubStatus } from '../lib/club';
import { CURADORIA, HOW_IT_WORKS } from './club-content';
import './home.css';
import { useMemberPricing } from '../lib/memberPricing';
import './unified.css';

/** /club: página do Club (planos, como funciona, curadoria, valores, FAQ) com o CTA pelo estado real das vagas. */
export default function Plans() {
  const { data, loading, error } = useApi<Plan[]>('/plans/');
  const advantage = useClubAdvantage();
  const memberPricing = useMemberPricing();
  const clubStatus = useClubStatus();
  const [params] = useSearchParams();
  const location = useLocation();
  // Cada box esgota sozinho: vindo do card de um box esgotado (?plano=care), o formulário é a lista de espera dele.
  const chosen = params.get('plano') || '';
  const status = statusFor(clubStatus, chosen);
  const closed = status !== null && !status.accepting;
  const prelaunch = status?.state === 'pre_launch';
  const formId = prelaunch ? 'faca-parte' : closed ? 'lista-de-espera' : 'faca-parte';

  // Links como /club?plano=care#lista-de-espera: rola até o formulário quando ele aparece.
  useEffect(() => {
    if (!location.hash || !status) return;
    const el = document.getElementById(location.hash.slice(1));
    if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' });
  }, [location.hash, status]);

  return (
    <>
    <CampaignPromoNote />
    <SectionBanners section="club" fallback={
    <PageHero tone="terra" label="Club PetVila" title="Escolha o box" emphasis="do seu cão." art="boxes">
      <p>São três boxes, cada um com um propósito: brincar, a rotina ou cuidar. Todo mês chega um box montado a partir do perfil do seu cão, com frete grátis.{memberPricing && ' Enquanto a assinatura estiver ativa, você paga preço de membro nos produtos marcados da loja.'}</p>
    </PageHero>} />
    <div className="wrap page plans">
      {closed && status && status.message && (
        <Alert tone="info">{status.message} <a href={`#${formId}`}>{status.cta}</a></Alert>
      )}
      {loading && <Spinner />}
      {error && <Alert tone="error">{error.message}</Alert>}
      {data && <div className="grid grid--3">{data.map((p) => <PlanCard key={p.code} plan={p} />)}</div>}
      {advantage && memberPricing && <ClubCalculator data={advantage} />}
      {data && data.some((p) => p.offer) && <PriceTable plans={data} />}
      <p className="small muted" style={{ marginTop: '1.5rem' }}>A curadoria respeita as restrições declaradas de cada cão, mas não substitui orientação veterinária.</p>
    </div>
    <section className="wrap uh-section" aria-labelledby="club-how">
      <div className="vila-section-head"><div><p className="vila-label">Simples assim</p><h2 id="club-how">Como funciona o Club</h2></div></div>
      <ol className="uh-steps">
        {HOW_IT_WORKS.map((s, i) => (
          <li key={s.title} className="uh-step"><span className="uh-step__n" aria-hidden="true">{i + 1}</span><h3>{s.title}</h3><p>{s.copy}</p></li>
        ))}
      </ol>
    </section>
    <section className="wrap uh-section uh-prose" aria-labelledby="club-curadoria">
      <p className="vila-label">Curadoria</p>
      <h2 id="club-curadoria">{CURADORIA.title[0]} {CURADORIA.title[1]}</h2>
      <p>{CURADORIA.intro}</p>
      <p>{CURADORIA.support}</p>
    </section>
    <CommunityBand id="club-vila" label="Quem já faz parte" title={<>Todo mês,<br /><span>um momento novo.</span></>}
      text="Fotos de quem recebe o box em casa. É a Vila de verdade, com os cães de verdade." />
    {status && (
      <div className="wrap uh-section">
        {closed
          ? <JoinVila key={formId} mode={prelaunch ? 'interest' : 'waitlist'} id={formId} source={prelaunch ? 'club-pre-lancamento' : 'club-lista-de-espera'}
              defaultPlan={params.get('plano') || ''}
              title={prelaunch ? 'Quero ser um dos primeiros membros' : undefined}
              intro={prelaunch ? 'O Club ainda não abriu. Deixe seu contato e avisamos quando as assinaturas começarem. Nada é cobrado agora.' : undefined} />
          : <JoinVila mode="interest" id={formId} source="club" defaultPlan={params.get('plano') || ''}
              intro="Ainda decidindo? Deixe seu contato e receba as novidades do Club e da Store. Sem compra e sem criar conta." />}
      </div>
    )}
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
