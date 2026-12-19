/** Toda a copy da página num só lugar, para revisão seção por seção. */

export const cta = {
  primary: 'Quero ser um dos Primeiros da Vila',
  short: 'Quero ser um dos primeiros',
};

export const hero = {
  headline: 'Cuidado que faz parte da rotina.',
};

export type MomentId = 'comer' | 'brincar' | 'passear' | 'cuidar' | 'junto';

export const rotina = {
  headline: 'A rotina é onde o cuidado acontece.',
  intro: 'A PetVila não começa quando uma caixa chega. Ela está nos pequenos momentos entre você e seu cão.',
  // Microcopy de cada momento: proposta inicial para revisão.
  moments: [
    { id: 'comer', label: 'Comer', copy: 'A tigela de todo dia, com mais cuidado em cada escolha.' },
    { id: 'brincar', label: 'Brincar', copy: 'Aquele tempo que é só de vocês dois. E que passa rápido.' },
    { id: 'passear', label: 'Passear', copy: 'A rua, o parque, o caminho de sempre que nunca é igual.' },
    { id: 'cuidar', label: 'Cuidar', copy: 'Os gestos pequenos que fazem diferença no dia a dia.' },
    { id: 'junto', label: 'Estar junto', copy: 'O sofá, o fim de tarde, o silêncio bom de ter companhia.' },
  ] satisfies { id: MomentId; label: string; copy: string }[],
};

export const curadoria = {
  headline: ['Menos coisas.', 'Mais coisas certas.'],
  intro:
    'A gente não quer só mandar produtos para a sua casa. Quer escolher o que faz sentido para a rotina de vocês.',
  support:
    'Tudo que entra na Vila passa por uma curadoria pensada para a rotina de quem realmente vive com um cão.',
  categories: [
    { id: 'brinquedos', label: 'Brinquedos', copy: 'Diversão com propósito.' },
    { id: 'snacks', label: 'Snacks', copy: 'Escolhas que fazem sentido.' },
    { id: 'cuidado', label: 'Cuidado', copy: 'Produtos para o dia a dia.' },
    { id: 'utilidades', label: 'Utilidades', copy: 'Soluções para uma rotina mais simples.' },
  ],
};

/**
 * Como funciona o Club. A entrega é sempre mensal; a modalidade é a duração do compromisso, nunca a frequência.
 * Mensal não tem fidelidade; Trimestral, Semestral e Anual têm mensalidade menor e fidelidade pelo período.
 */
export const comoFunciona = {
  headline: 'Como funciona o Club',
  intro:
    'A PetVila é um clube de assinatura mensal para cães. Todo mês, um box com curadoria chega para deixar a rotina com seu cão mais prática, interessante e cheia de descobertas.',
  steps: {
    vila: {
      title: 'Escolha seu box',
      copy: 'Três boxes, cada um com um propósito, e o mesmo cuidado na escolha de cada produto.',
    },
    ciclo: {
      title: 'Escolha a modalidade',
      copy: 'Mensal, sem fidelidade, ou por 3, 6 ou 12 meses com mensalidade menor. A cada 3 meses dá para trocar de box.',
    },
    mensal: {
      title: 'Receba todos os meses',
      copy: 'Seja qual for a modalidade, um box PetVila chega para o seu cão todo mês, com frete grátis.',
    },
    club: {
      title: 'Faça parte do Club',
      copy: 'Além do box mensal, quem é membro passa a ter condições exclusivas dentro do universo PetVila.',
      link: 'Veja o que muda para membros',
    },
  },
  cycles: [1, 3, 6, 12] as const,
  cycleLabels: { 1: 'Mensal', 3: 'Trimestral', 6: 'Semestral', 12: 'Anual' } as Record<number, string>,
  // Lido por leitores de tela quando a modalidade muda.
  cycleCaptions: {
    1: 'Mensal: um box por mês, sem fidelidade.',
    3: 'Trimestral: 3 meses de assinatura, 3 boxes, um por mês.',
    6: 'Semestral: 6 meses de assinatura, 6 boxes, um por mês.',
    12: 'Anual: 12 meses de assinatura, 12 boxes, um por mês.',
  } as Record<number, string>,
  cycleGroupLabel: 'Modalidade da assinatura',
  closing: 'Não é uma compra avulsa. É uma experiência que acompanha a rotina de vocês mês após mês.',
};

/**
 * Chaves de funcionalidade da página. PetVila Originals suspensos desde 01/12/2026: não há produto próprio
 * no lançamento, então nada sobre eles aparece (nem como "em breve"). O texto fica guardado para reativar.
 */
export const features = {
  originals: false,
  /** Links da LP para a loja (hoje só o "Ver valores na loja" dos cards do Club). Desligado a pedido do Felipe em 16/12/2026; para religar, troque para true. */
  storeLinks: false,
} as const;

const originalsCopy = {
  title: 'PetVila Originals',
  copy: 'Acesso antecipado e prioridade em lançamentos de produtos originais PetVila, incluindo edições e disponibilidades limitadas.',
};

/** Endereço da página de planos da loja: é o único lugar onde aparecem os valores do Club. */
export const storePlansUrl = 'https://store.petvilaclub.com.br/planos';

/**
 * Boxes do Club. Nome, frase, propósito, texto e "o que vem" são os mesmos da página de planos da loja
 * (store.petvilaclub.com.br/planos, cadastrados no /admin). A LP não mostra valores: eles ficam só na loja.
 */
export const club = {
  headline: 'Existe um jeito PetVila de cuidar.',
  shipping: 'Frete grátis em todas as entregas do box',
  pricesLink: 'Ver valores na loja',
  badge: 'Mais completo',
  plans: [
    {
      id: 'happy' as const,
      name: 'Vila Happy',
      tagline: 'Para brincar.',
      purpose: 'Brincadeira e diversão',
      copy: 'Um box para brincar: brinquedos e um mordedor resistente para gastar energia e se divertir. Brincadeira nova todo mês, escolhida para o jeito do seu cão.',
      includes: ['Brinquedos', 'Mordedor resistente'],
      core: false,
    },
    {
      id: 'essential' as const,
      name: 'Vila Essential',
      tagline: 'Para a rotina.',
      purpose: 'O essencial do mês',
      copy: 'O essencial para o mês do seu cão: um item de higiene, um complemento alimentar e um mordedor, escolhidos para o perfil dele.',
      includes: ['Higiene', 'Complemento alimentar', 'Mordedor'],
      core: false,
    },
    {
      id: 'care' as const,
      name: 'Vila Care',
      tagline: 'Para cuidar.',
      purpose: 'Pelos, mordedores e snacks naturais',
      copy: 'Cuidado com o seu cão: um item de cuidado e bem-estar, mordedor natural e snacks naturais, escolhidos a partir do perfil dele.',
      includes: ['Cuidado e bem-estar', 'Mordedor natural', 'Snacks naturais'],
      core: true,
      originals: features.originals ? originalsCopy : undefined,
    },
  ],
};

/**
 * PetVila Store + Club. A Store é outra aplicação, aberta a todos; aqui só o conceito.
 * Nada de percentual, cashback ou benefícios não definidos. Valores só na página de planos da loja.
 */
export const store = {
  headline: ['A loja é para todos.', 'O Club é para quem quer viver mais da PetVila.'],
  intro:
    'Em breve, a PetVila Store abre para todo mundo, assinante ou não. Quem faz parte do Club entra nela com vantagens de membro.',
  items: ([
    {
      id: 'store',
      title: 'PetVila Store',
      copy: 'Aberta para todos, com produtos escolhidos pelo mesmo olhar da curadoria.',
    },
    {
      id: 'membro',
      title: 'Preço de membro',
      copy: 'Preços e condições especiais para membros em produtos selecionados. As condições podem variar conforme o produto e o plano.',
    },
    {
      id: 'originals',
      title: 'PetVila Originals',
      copy: 'Os produtos próprios da PetVila, com vantagens para membros. No Vila Care, acesso antecipado e prioridade nos lançamentos.',
    },
  ] as const).filter((item) => features.originals || item.id !== 'originals'),
  note: 'A Store e as assinaturas ainda não estão abertas. Por enquanto, por aqui, dá para entrar nos Primeiros da Vila.',
};

export const manifesto = {
  lines: ['Cães não são parte da nossa rotina.', 'Eles fazem parte da nossa vida.'],
  closing: 'Por isso criamos uma Vila inteira pensando neles.',
};

export const primeiros = {
  headline: ['A Vila ainda nem abriu.', 'Mas você já pode entrar.'],
  sub: 'Seja um dos Primeiros da Vila.',
  copy:
    'Estamos preparando o lançamento da PetVila Club. Faça parte da nossa primeira comunidade e tenha acesso antecipado às novidades e às condições especiais que estamos preparando para a estreia.',
  note: 'Entrar não é comprar nem assinar nada.',
};

export const form = {
  steps: {
    tutor: { title: 'Como podemos te chamar?', label: 'Seu nome' },
    dog: { title: 'E quem é o protagonista dessa história?', label: 'Nome do seu cão' },
    about: { title: 'Conta um pouquinho sobre {dog}.', sizeLabel: 'Porte', ageLabel: 'Idade aproximada' },
    contact: { title: 'Por onde a gente te avisa?' },
    plan: {
      title: 'Qual plano mais combina com você e seu cão?',
      hint: 'Não se preocupe com valores agora. Queremos entender qual experiência faz mais sentido para a sua rotina.',
    },
    interests: {
      title: 'O que mais faria diferença na rotina com {dog}?',
      hint: 'Opcional. Pode marcar mais de um.',
    },
  },
  sizes: [
    { value: 'pequeno', label: 'Pequeno' },
    { value: 'medio', label: 'Médio' },
    { value: 'grande', label: 'Grande' },
  ],
  ages: [
    { value: 'filhote', label: 'Filhote (até 1 ano)' },
    { value: 'jovem', label: '1 a 3 anos' },
    { value: 'adulto', label: '4 a 7 anos' },
    { value: 'senior', label: '8 anos ou mais' },
  ],
  // Etapa exibida só quando o cadastro não foi aberto pelo botão de um dos planos.
  // Nome e frase de Essential e Care vêm dos próprios cards da seção O Club.
  plans: [
    // Detalhes iguais aos dos cards: quem abre o cadastro pelo topo pode não ter visto a seção.
    ...club.plans.map((p) => ({
      value: p.id,
      label: p.name,
      copy: p.tagline,
      description: p.copy as string | undefined,
      originals: 'originals' in p ? p.originals : undefined,
    })),
    { value: 'undecided', label: 'Ainda não sei', copy: 'Quero conhecer melhor antes de escolher.', description: undefined, originals: undefined },
  ],
  // Passeios e Viagens saíram das opções em 16/12/2026 (Felipe); o schema ainda aceita esses valores
  // para os cadastros antigos e o CRM continuar mostrando o que já foi marcado.
  interests: [
    { value: 'alimentacao', label: 'Alimentação' },
    { value: 'brinquedos', label: 'Brinquedos' },
    { value: 'higiene', label: 'Higiene e cuidado' },
    { value: 'organizacao', label: 'Organização' },
  ],
  // Versão do texto de consentimento: grave junto do lead para auditoria LGPD.
  // 2026-10-07: o WhatsApp saiu deste texto e ganhou opt-in próprio (abaixo).
  consentVersion: '2026-10-07',
  consentText: 'Quero receber novidades da PetVila Club por e-mail. Li e concordo com a Política de Privacidade.',
  // Opt-in explícito do WhatsApp: opcional, desmarcado por padrão, gravado no lead.
  // Pergunta da etapa de contato: identifica quem veio de um lugar com cupom próprio (ex.: condomínio).
  heardFromLabel: 'Por onde você conheceu a PetVila?',
  whatsappOptInText: 'Aceito receber novidades, lançamentos e comunicações da PetVila Club pelo WhatsApp.',
  success: {
    title: 'Bem-vindos à Vila.',
    body: 'Você e {dog} agora fazem parte dos Primeiros da Vila.',
    complement:
      'Estamos preparando tudo para abrir as portas da PetVila Club. Quando chegar a hora, vocês estarão entre os primeiros a saber.',
    instagram: 'Acompanhe a Vila no Instagram',
  },
};

export const cookies = {
  title: 'Cookies na Vila',
  text: 'Usamos cookies do Google Analytics e da Meta para contar visitas e entender quais anúncios trazem gente para a Vila. Eles só entram se você aceitar.',
  more: 'Saiba mais',
  accept: 'Aceitar',
  deny: 'Recusar',
  prefs: 'Preferências de cookies',
};

export const ufs = [
  'AC','AL','AP','AM','BA','CE','DF','ES','GO','MA','MT','MS','MG','PA','PB',
  'PR','PE','PI','RJ','RN','RS','RO','RR','SC','SP','SE','TO',
];
