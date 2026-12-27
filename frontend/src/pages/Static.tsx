import { Link, useLocation, useParams } from 'react-router-dom';
import { useEffect, useState } from 'react';
import { api } from '../api/client';
import type { Payment, Subscription } from '../api/types';
import { Alert, Spinner } from '../components/common';
import { SectionBanners } from '../components/CampaignCarousel';
import { CookieChoice } from '../components/MarketingTracker';
import { PageHero } from '../components/PageHero';
import { PaymentBox } from '../components/PaymentBox';
import { useAuth } from '../lib/auth';
import { MailLink, useContacts } from '../lib/contacts';
import { metricsOff, setMetricsOff } from '../lib/siteMetrics';

export const FAQ = [
  { q: 'Como funciona a assinatura?', a: 'Você escolhe um dos três boxes (Vila Happy, para brincar; Vila Essential, para a rotina; Vila Care, para cuidar), a modalidade, cadastra seus cães e autoriza a cobrança mensal no cartão. A cada ciclo pago, a curadoria monta o box de cada cão a partir do perfil, revisa e envia com frete grátis. Tudo aparece na Minha Vila.' },
  { q: 'Qual a diferença entre as modalidades?', a: 'A entrega é mensal em todas. Na Mensal não há fidelidade. Na Trimestral, Semestral e Anual a mensalidade é menor e você se compromete pelo período: se pedir o cancelamento antes do fim, a assinatura segue ativa e cobrada até o último mês contratado. Nos 7 primeiros dias após a contratação você pode desistir sem custo.' },
  { q: 'Posso trocar de box?', a: 'Sim, a cada 3 meses, sem recomeçar o contrato. Você pede a troca em Minha Vila e ela vale a partir do próximo trimestre. Se o novo box for mais caro, a diferença do mês em andamento vira uma cobrança complementar. Se for mais barato, você escolhe entre crédito na loja ou reembolso da diferença.' },
  { q: 'Tenho dois cães. Eles dividem o kit?', a: 'Não. Cada cão tem a própria assinatura e o próprio kit, com a lista identificada por cão na separação e na entrega.' },
  { q: 'E se meu cão tiver restrições?', a: 'Restrições declaradas funcionam como bloqueio: itens com aqueles ingredientes ou materiais não entram no kit. Itens sem informação suficiente vão para revisão humana. A PetVila não faz diagnóstico nem recomendação clínica.' },
  { q: 'Posso cancelar?', a: 'Sim, pela Minha Vila. Na modalidade Mensal, antes da data de corte nenhuma nova cobrança é feita; depois do corte, o ciclo já processado é entregue e o cancelamento vale em seguida. Nas modalidades com fidelidade, o cancelamento vale ao fim do período contratado. A tela informa a data de efeito.' },
  { q: 'Quais formas de pagamento?', a: 'A assinatura dos boxes é cobrada no cartão de crédito. Compras avulsas da loja aceitam cartão e Pix. Os pagamentos são processados pelo Asaas; os dados de cartão são informados na página segura do Asaas e a PetVila não recebe nem armazena o número do cartão.' },
  { q: 'Como peço troca, devolução ou meus dados (LGPD)?', a: 'Abra uma solicitação em Minha Vila > Atendimento. Ela gera um protocolo e você acompanha cada etapa até a resposta.' },
];

export function Help() {
  const { user } = useAuth();
  const contacts = useContacts();
  return (
    <>
      <SectionBanners section="ajuda" fallback={
      <PageHero tone="patinha" label="Pode chegar, a gente ajuda" title="Como podemos" emphasis="ajudar?" art="dog">
        <p>Dúvidas frequentes e canais de atendimento. Solicitações de troca, cancelamento e privacidade geram protocolo rastreável.</p>
      </PageHero>} />
      <section className="wrap vila-faq" aria-labelledby="help-contact">
        <div>
          <p className="vila-label">Fale com a Vila</p>
          <h2 id="help-contact">Da primeira escolha ao pedido na sua casa.</h2>
          <p>Instagram: @petvilaclub</p>
          <Link to={user ? '/minha-vila/atendimento' : '/entrar?next=/minha-vila/atendimento'} className="btn vila-button">Abrir solicitação com protocolo ↗</Link>
          <dl className="vila-contacts">
            {contacts.list.map((c) => (
              <div key={c.key}>
                <dt>{c.label}</dt>
                <dd><MailLink to={c.email} /><span>{c.description}</span></dd>
              </div>
            ))}
          </dl>
        </div>
        <FaqList items={FAQ} />
      </section>
    </>
  );
}

/** Perguntas em sanfona, no visual da home. */
export function FaqList({ items }: { items: { q: string; a: string }[] }) {
  return (
    <div className="vila-faq__list">
      {items.map((f) => <details key={f.q}><summary>{f.q}<span aria-hidden="true">+</span></summary><p>{f.a}</p></details>)}
    </div>
  );
}

export function Privacy() {
  const contacts = useContacts();
  const { hash } = useLocation();
  useEffect(() => {
    if (hash !== '#cookies') return;
    const timer = window.setTimeout(() => document.getElementById('cookies')?.scrollIntoView(), 50); // depois de a página subir ao topo
    return () => window.clearTimeout(timer);
  }, [hash]);
  return (
    <>
    <PageHero tone="chamego" label="Documentos" title="Política de" emphasis="privacidade" compact art={null} />
    <div className="wrap page stack doc" style={{ maxWidth: '52rem' }}>
      <Alert tone="warn">Texto-base para validação jurídica (PRV-01/02). Finalidades, bases legais e prazos de retenção devem ser aprovados pela assessoria antes do lançamento.</Alert>
      <h2>Quais dados tratamos</h2>
      <p>Identificação e contato do tutor, endereço de entrega, CPF para cobrança, perfil dos cães (porte, peso, idade, preferências e restrições declaradas), histórico de pedidos, entregas e avaliações. Dados de cartão são tratados exclusivamente pelo provedor de pagamento (Asaas).</p>
      <h2>Para que usamos</h2>
      <p>Executar a assinatura e as compras, montar a curadoria de cada cão, emitir cobranças e documentos fiscais, entregar, prestar atendimento e cumprir obrigações legais. Comunicações de marketing só com o seu consentimento, que pode ser alterado a qualquer momento em Minha Vila &gt; Meus dados, sem afetar o serviço.</p>
      <h2>Medição de visitas</h2>
      <p>Para entender como o site é usado e melhorar a loja, registramos as páginas visitadas, os produtos vistos, os itens postos no carrinho, a origem da visita (por exemplo, Instagram ou Google) e o tipo de aparelho, junto de um código aleatório guardado no seu navegador. Se você entrar na sua conta ou se identificar no checkout, esse registro fica ligado ao seu cadastro e podemos usá-lo para ajudar com uma compra que não foi concluída. A medição é nossa: não usa cookies de terceiros, não guarda o seu endereço IP e não é vendida nem usada por outras empresas. Os registros são apagados depois de 13 meses.</p>
      <MetricsChoice />
      <h2>Origem das compras</h2>
      <p>Para saber quais divulgações funcionam, podemos guardar, junto do pedido, da assinatura ou do cadastro, o que trouxe você: a campanha do link, o site de onde veio e a primeira página aberta. Usamos isso só nos nossos relatórios. Antes da sua escolha sobre cookies de marketing, esse registro não leva endereço IP nem identificador de anúncio e não é compartilhado com a Meta. Quem não compra tem o registro apagado depois de 90 dias sem voltar; com o pedido, ficam o canal e a campanha, e o código do navegador é apagado em 13 meses. Não guardamos a origem de quem escolheu “Não contar minhas visitas” ou recusou os cookies de marketing.</p>
      <h2 id="cookies">Cookies de marketing (Meta)</h2>
      <p>Só com o seu aceite, usamos o Pixel e a API de Conversões da Meta (Facebook e Instagram) para saber quais anúncios funcionam e mostrar anúncios mais adequados. Nesse caso, a Meta recebe as páginas e os produtos vistos, buscas, carrinho, compras e assinaturas confirmadas (itens e valor), identificadores de navegador e de clique em anúncio, endereço IP e tipo de navegador. E-mail e celular vão apenas codificados (hash), para a Meta reconhecer quem já tem conta lá. Nunca enviamos CPF, endereço de entrega, dados de cartão ou o perfil do seu cão.</p>
      <p>A Meta pode tratar esses dados fora do Brasil, conforme a política dela. Do nosso lado, os identificadores ligados à compra são apagados em 30 dias (o de clique em anúncio do Google, em 90) e os dados de um navegador que não volta, em 90 dias. O registro das compras enviadas, sem nome, e-mail ou telefone, fica por 13 meses. Se você mudar de ideia, paramos na hora, cancelamos o que ainda não foi enviado e apagamos os identificadores guardados aqui; o que a Meta já recebeu segue as regras dela. Recusar não muda nada na loja, nos preços ou no atendimento, e você pode trocar a escolha quando quiser:</p>
      <CookieChoice />
      <h2>Com quem compartilhamos</h2>
      <p>Provedor de pagamento, transportadoras, emissor fiscal e serviços de hospedagem, apenas no necessário para cada finalidade. Só com o seu aceite dos cookies de marketing, também a Meta (Facebook e Instagram), como explicado acima.</p>
      <h2>Seus direitos</h2>
      <p>Acesso, correção, portabilidade, exclusão e revogação de consentimento, solicitados em Minha Vila &gt; Atendimento, com protocolo e resposta rastreável, ou pelo e-mail <MailLink to={contacts.email('atendimento')} />. Registros sujeitos a retenção legal (por exemplo, fiscais) são preservados pelo prazo exigido, e a resposta explica o tratamento aplicado.</p>
      <p className="small muted">Pet Vila Club LTDA · CNPJ 69.194.320/0001-26 · <MailLink to={contacts.email('contato')} /></p>
    </div>
    </>
  );
}

/** Direito de oposição (LGPD): vale para este navegador. A equipe também usa para não contar as próprias visitas. */
function MetricsChoice() {
  const [off, setOff] = useState(metricsOff);
  const toggle = () => { setMetricsOff(!off); setOff(metricsOff()); };
  return (
    <p>
      <button type="button" className="btn btn--ghost btn--sm" onClick={toggle}>{off ? 'Voltar a contar minhas visitas' : 'Não contar minhas visitas'}</button>{' '}
      <span className="small muted" role="status">{off ? 'As visitas deste navegador não são registradas.' : 'A escolha vale para este navegador.'}</span>
    </p>
  );
}

export function Terms() {
  const contacts = useContacts();
  return (
    <>
    <PageHero tone="chamego" label="Documentos" title="Termos de uso e" emphasis="contratação" compact art={null} />
    <div className="wrap page stack doc" style={{ maxWidth: '52rem' }}>
      <Alert tone="warn">Texto-base. Periodicidade, fidelidade, reajuste, frete, trocas e cancelamento dependem das decisões P01–P10 do PDR e de validação jurídica.</Alert>
      <h2>Assinatura</h2>
      <p>A assinatura é de um dos três boxes do Club (Vila Happy, Vila Essential ou Vila Care), com entrega e cobrança mensais no cartão de crédito e frete grátis nas entregas do box. Cada cão atendido possui uma assinatura própria. O valor e as condições contratadas ficam registrados na versão da oferta aceita; mudanças futuras não alteram ciclos já fechados e só se aplicam conforme a política comunicada.</p>
      <h2>Modalidades e fidelidade</h2>
      <p>Na modalidade Mensal não há fidelidade. Nas modalidades Trimestral, Semestral e Anual, o assinante se compromete a permanecer pelo período contratado em troca de mensalidade menor. Ao fim do período, a assinatura é renovada na mesma modalidade, salvo pedido de cancelamento. O direito de arrependimento pode ser exercido em até 7 dias da contratação.</p>
      <h2>Troca de box</h2>
      <p>A cada 3 meses o assinante pode trocar de box sem reiniciar o período contratado. A troca vale a partir do trimestre seguinte. Diferenças de valor no mês da troca geram cobrança complementar (box mais caro) ou crédito na loja ou reembolso, à escolha do assinante (box mais barato), sem cobranças ou créditos em duplicidade.</p>
      <h2>Curadoria</h2>
      <p>A composição do box segue as categorias publicadas para cada box e o perfil do cão (porte, idade, temperamento, intensidade de mordida, restrições e condições de saúde informadas). A seleção usa regras de compatibilidade e decisão humana; não há promessa de personalização ilimitada nem de adequação clínica. Substituições por falta de estoque respeitam categoria, quantidade e compatibilidade.</p>
      <h2>Cancelamento e pausa</h2>
      <p>Na modalidade Mensal, cancelamentos antes da data de corte impedem novas cobranças; após o corte, o ciclo já processado é cobrado e entregue. Nas modalidades com fidelidade, o cancelamento solicitado vale ao fim do período contratado e as mensalidades seguem até lá. A pausa só está disponível fora do período de fidelidade. A data de efeito é informada na tela e o histórico é preservado.</p>
      <h2>Compras avulsas</h2>
      <p>Produtos, quantidades, descontos, frete, prazo e total são exibidos antes da confirmação. Pedidos não pagos no prazo são cancelados e a reserva de estoque é liberada.</p>
      <h2>Contato</h2>
      <p>Pedidos, entregas, trocas e cancelamentos: <MailLink to={contacts.email('atendimento')} />. Acesso à conta e problemas no checkout: <MailLink to={contacts.email('suporte')} />. Cobranças e notas fiscais: <MailLink to={contacts.email('financeiro')} />.</p>
      <p className="small muted">Pet Vila Club LTDA · CNPJ 69.194.320/0001-26 · <MailLink to={contacts.email('contato')} /></p>
    </div>
    </>
  );
}

export function NotFound() {
  return (
    <PageHero tone="patinha" title="Essa casinha" emphasis="não existe." art="dog">
      <p>A página que você procura não está na Vila.</p>
      <Link to="/" className="btn vila-button">Voltar ao início ↗</Link>
    </PageHero>
  );
}

/** Destino da fatura no provedor simulado (desenvolvimento local). */
export function SimulatedPayment() {
  const { id } = useParams();
  const { user, loading } = useAuth();
  const [payment, setPayment] = useState<Payment | null>(null);
  const [error, setError] = useState('');

  useEffect(() => {
    if (!user) return;
    Promise.all([api<Payment[]>('/me/payments/'), api<Subscription[]>('/me/subscriptions/')])
      .then(([list, subs]) => {
        // Checkout de cartão de assinatura (simulado): ainda não é uma cobrança, vem da assinatura.
        const found = list.find((p) => p.external_id === id)
          || subs.map((s) => s.pending_payment).find((p) => p?.external_id === id);
        if (found) setPayment(found); else setError('Cobrança não encontrada para esta conta.');
      })
      .catch(() => setError('Não foi possível carregar a cobrança.'));
  }, [id, user]);

  if (loading) return <Spinner />;
  if (!user) return <div className="wrap page"><Alert tone="info">Entre na sua conta para ver esta fatura. <Link to={`/entrar?next=/pagamento-simulado/${id}`}>Entrar</Link></Alert></div>;
  return (
    <>
    <PageHero tone="chamego" label="Fatura de teste" title="Pagamento" emphasis="simulado" compact art={null} />
    <div className="wrap page stack" style={{ maxWidth: '36rem' }}>
      <p className="muted">Esta página substitui a fatura do Asaas quando o backend roda sem chave de API.</p>
      {error && <Alert tone="error">{error}</Alert>}
      {payment && <PaymentBox payment={payment} onChange={setPayment} />}
    </div>
    </>
  );
}
