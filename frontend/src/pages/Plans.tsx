import type { Plan } from '../api/types';
import { COMMITMENT_LABEL, money } from '../lib/format';
import { PlanCard } from '../components/Cards';
import { Alert, Spinner } from '../components/common';
import { useApi } from '../lib/useApi';

export default function Plans() {
  const { data, loading, error } = useApi<Plan[]>('/plans/');

  return (
    <div className="wrap page">
      <header className="page__head">
        <h1>Escolha o box do seu cão</h1>
        <p>São três boxes, cada um com um propósito: brincar, a rotina ou cuidar. Todo mês chega um box montado a partir do perfil do seu cão, com frete grátis. Enquanto a assinatura estiver ativa, você paga preço de membro nos produtos marcados da loja.</p>
      </header>
      {loading && <Spinner />}
      {error && <Alert tone="error">{error.message}</Alert>}
      {data && <div className="grid grid--3">{data.map((p) => <PlanCard key={p.code} plan={p} />)}</div>}
      {data && data.some((p) => p.offer) && <PriceTable plans={data} />}
      <p className="small muted" style={{ marginTop: '1.5rem' }}>A curadoria respeita as restrições declaradas de cada cão, mas não substitui orientação veterinária.</p>
    </div>
  );
}

/** Preço mensal de cada box por modalidade. Quanto maior a fidelidade, menor a mensalidade. */
function PriceTable({ plans }: { plans: Plan[] }) {
  const months = [1, 3, 6, 12];
  return (
    <section className="price-table" aria-labelledby="price-table-title">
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
