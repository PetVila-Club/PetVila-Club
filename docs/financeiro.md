# Financeiro e precificação

Evolução do módulo Financeiro do /admin pedida no PDR de 12/12/2026. Entregue em etapas, um PR por etapa.

| Etapa | Conteúdo | Situação |
| --- | --- | --- |
| 1 | Camada de fórmulas + Estrutura de custos + menu Financeiro | PR #83 |
| 2 | Centros de resultado (Assinaturas, Loja, Corporativo) e rateio | PR seguinte |
| 3 | Precificação de assinaturas | — |
| 4 | Precificação de produtos | — |
| 5 | Simulador financeiro | — |
| 6 | Visão geral e histórico completo | — |

## Regras que valem sempre

- Preço publicado nunca muda sozinho. Custo novo só recalcula margens estimadas.
- Pedidos, kits, assinaturas e cobranças guardam os valores da venda (OrderLine, KitLine, Subscription, Payment).
- Estimativa aparece marcada como estimativa. Não usamos "margem líquida".
- Todas as contas ficam em `apps/backoffice/fincalc.py` (centavos inteiros, Decimal nas contas, arredondamento meio
  para cima). Telas só exibem.

## Estrutura de custos (etapa 1)

`CostItem` continua sendo a única tabela de custos. A incidência (`kind`) diz como o custo entra no mês:

| Incidência | Base no resultado do mês |
| --- | --- |
| Fixo mensal / Pontual | valor no mês (pontual só no mês de início) |
| Por box enviado | boxes pagos no mês |
| Por pedido da loja | pedidos pagos no mês |
| Por produto vendido | unidades e valor dos itens da loja |
| Por envio de box | etiqueta real do envio do box; sem etiqueta, o valor cadastrado (estimado) |
| Por cobrança | cobranças pagas no mês (da operação). Com meio de pagamento = tarifa do meio |
| Por nota fiscal | notas emitidas pelo emissor (fora da homologação), menos a franquia |
| % da receita | receita bruta da operação (Assinaturas = Club + troca de box; Loja = loja + ração) |

- Formato: R$, % ou composto (% + R$). Franquia mensal. Opcional (ex.: antecipação) não entra no realizado.
- Taxa de pagamento no realizado: valor efetivo do Asaas (bruto − líquido). Sem líquido, a tarifa cadastrada do meio
  de pagamento; sem tarifa, a taxa média histórica. Tarifa do meio nunca é somada em cima do efetivo.
- Histórico (`CostItemChange`): antes, depois, justificativa, quem, quando e vigência. "Novo valor a partir de" encerra
  o custo na véspera e cria a continuação ligada (`previous`), preservando os meses anteriores.
- "Custos iniciais sugeridos" (`GET/POST /api/v1/admin/costs/defaults/`) cadastra os valores do PDR e desmarca os que
  parecem já cadastrados.

API: `/api/v1/admin/costs/` (CRUD, `change_reason`), `/costs/{id}/new-value/`, `/costs/{id}/history/`,
`/costs/changes/`, `/costs/defaults/`. Papéis: gestor e financeiro.

## Centros de resultado e rateio (etapa 2)

`month_result` monta o mês por operação e o consolidado é a soma (o mesmo código, sem conta paralela):

- **Assinaturas**: cobranças do Club e de troca de box, custo dos kits, custos por box e por envio de box.
- **Loja**: pedidos avulsos e ração recorrente (decisão de 12/12/2026), custo dos itens, frete da loja, custos por
  pedido e por produto vendido.
- **Corporativo**: custos fixos com operação Corporativo ou Todas, e campanhas.

Custos variáveis de "Todas as operações" (imposto %, notificação por cobrança) são calculados sobre a base de cada
operação; nota fiscal além da franquia é dividida pelas notas de cada operação.

Rateio (`CostItem.allocation_method`, só para fixo compartilhado): manter no Corporativo (padrão), percentual manual
(`allocation_subscriptions_bp`; a Loja fica com o resto, soma sempre 100%), quantidade de pedidos (boxes × pedidos da
loja e ração), faturamento, assinaturas ativas + pedidos avulsos. Divisão com `fincalc.split_proportional` (maior
resto, sem perder centavo). Sem base no mês, a despesa fica no Corporativo e continua no consolidado. O resultado
traz `corporate.reconciles`: a soma dos centros sempre fecha com o consolidado.

## Precificação de assinaturas (etapa 3)

Aba **Financeiro › Precificação de assinaturas** (`/admin/financeiro/assinaturas`), para gestor e financeiro.

- Cartões dos boxes com preço do Mensal, custo dos produtos e margem após custos variáveis.
- Simulação por box: modalidade, meio de pagamento, antecipação, rateio (com boxes por mês), custo dos produtos (kits reais, composição atual mais barata/média/mais cara ou composição simulada), e dois modos: preço → margem e margem desejada → preço.
- Composição do preço por box: produtos, embalagem, subsídio de frete, tributação, taxa de pagamento, notificações, emissão fiscal, antecipação e rateio. Três margens: bruta, após custos variáveis e após rateio.
- Tabela de modalidades: todas cobram mês a mês no Asaas, então cada mês tem 1 box, 1 cobrança, 1 nota e 1 notificação.
- Meta de margem (padrão 30%, parâmetro `plan_margin_target_bp`) com auditoria.
- "Usar este preço" cria uma **oferta em rascunho** (financeiro também pode criar) e, se marcado, a envia para revisão (status novo "Em revisão"). Aprovar e publicar continuam só com o gestor em Boxes e preços. Nada muda o preço publicado sozinho.
- Código: `apps/backoffice/plan_pricing.py`, APIs `GET/POST /api/v1/admin/pricing/plans/` e `POST /api/v1/admin/pricing/plans/<id>/`.

## Precificação de produtos (etapa 4)

Aba **Financeiro › Precificação de produtos** (`/admin/financeiro/produtos`), para gestor e financeiro.

- Lista dos SKUs da loja com custo, preço público, de membro e promocional, margem após custos variáveis de cada um, meta e preço que entrega a meta (e o piso da margem mínima). Filtros por busca, categoria, marca, fornecedor, situação e meio de pagamento. Originals ficam fora da lista (meta própria guardada, `originals_margin_target_bp`).
- Custos da loja por unidade: tributação, taxa do meio de pagamento, custos por produto e custos por pedido divididos pela média de produtos por pedido dos últimos 90 dias.
- **Assinante com frete grátis (21/12/2026):** a coluna "Membro c/ frete grátis" desconta do preço que o assinante paga o frete que a PetVila absorve pelas regras de Configurações › Frete. O frete é do pedido, então é dividido pelos produtos: *pedido médio* (média de produtos por pedido) e *menor pedido* que ganha o frete grátis (sem valor mínimo na regra, o produto sozinho). Com valor mínimo, o produto não carrega mais que a parte dele nesse mínimo. Frete = média cotada dos pedidos pagos de 90 dias dentro do limite da regra (mínimo de 5 pedidos) ou o frete de reserva, cortado pelo limite. Frete por pedido já lançado em Custos (categoria Frete e logística) não conta duas vezes. Sem regra ligada, a conta usa a regra de membros desligada, com aviso; a tela deixa escolher outra regra e simular produtos por pedido e, em Simular, o frete. Não muda a situação (Na meta/Crítico) do produto. Código: `apps/backoffice/member_shipping.py`.
- Metas: padrão da loja (`store_margin_target_bp` 35%, `store_margin_min_bp` 15%) e por categoria (`Category.margin_target_bp`/`margin_min_bp`). A meta vale para o preço público; a mínima para todos os preços.
- Produto ganhou marca e fornecedor; SKU ganhou preço promocional com período e preço mínimo (piso). A promoção vale no checkout da loja avulsa só dentro do período; a ração recorrente parte do preço cheio. Nenhum preço salvo pode ficar abaixo do piso.
- **Desconto fixo de membro (21/12/2026):** card **Desconto de membro** (`GET/POST /api/v1/admin/pricing/member-discount/`, só o gestor grava). Uma porcentagem para a loja; cadastra-se só o preço e o de membro é calculado (`apps/catalog/member_pricing.py`) e gravado em `SKU.member_price_cents`, arredondado para baixo no centavo. Categoria com porcentagem própria (Metas de margem ou Configurações › Categorias) vale no lugar da geral; 0% = sem desconto. O produto sai da regra em "Definir à mão" (`member_price_auto=False`). Se o desconto levaria abaixo do custo, do preço mínimo ou da ração recorrente abaixo do custo, o membro recebe só o que couber. A prévia mostra cada preço antes de salvar e pergunta se troca os que já foram digitados. Desligar mantém os preços como estão. Nasce desligado. O valor sugerido é a média dos descontos das modalidades dos boxes que estão à venda.
- **Proteção contra prejuízo (PDR Precificação estratégica, fase 1, 21/12/2026):** nenhum preço (público, de membro, promocional e o recorrente da ração) entra abaixo do **custo de aquisição**, mesmo sem piso cadastrado. Vale para a edição direta do produto, a aba Rações, a importação de nota e as propostas (ao criar e ao publicar, com o custo do momento). A trava só olha os preços que estão mudando: um custo que subiu não impede editar outros campos. Exceção: proposta marcada como **venda abaixo do custo (campanha)**, com justificativa própria; o gestor precisa escrever o motivo ao aprovar; tudo vai para a auditoria (`abaixo_do_custo`). Abaixo do **preço mínimo sustentável** (margem mínima da categoria) o preço passa com aviso. Produto **sem custo** não mostra margem nem preço sugerido (situação "Informação insuficiente"). O desconto de recorrência da ração é recusado se levar alguma ração abaixo do custo. No /painel/ os preços ficam só leitura. Relatório só leitura: `python manage.py precos_abaixo_do_custo [--json]`. Categoria ganhou "desconto de membro sugerido" editável em Metas de margem.
- Propostas de preço (`PriceProposal`): o financeiro simula e propõe (rascunho ou em revisão), o gestor aprova e publica; recusar exige motivo. Ao publicar, o SKU muda e o antes/depois vai para a auditoria. Se os preços mudaram depois da proposta, a publicação é bloqueada.
- Código: `apps/backoffice/product_pricing.py`; APIs `/api/v1/admin/pricing/products/`, `/pricing/products/<id>/simulate/`, `/pricing/proposals/` e `/pricing/proposals/<id>/<review|approve|reject|archive|publish>/`.

## Simulador no servidor (etapa 5)

A calculadora de projeção (**Financeiro › Simulador**) agora calcula no servidor (`apps/backoffice/simulator.py`, `POST /api/v1/admin/projection/run/`), com o mesmo modelo de antes e os mesmos cenários salvos. A tela ganhou:

- **O que mais mexe no resultado**: resultado acumulado com cada premissa (preço, churn, custo dos produtos, novos assinantes, fixos, CAC) 10% para cima e para baixo.
- **Comparar cenários**: até 3 cenários salvos lado a lado com as premissas atuais.

Simular nunca muda preço, custo ou assinatura.

## Visão geral e histórico (etapa 6)

- **Financeiro › Visão geral** (`/admin/financeiro`, `GET /api/v1/admin/finance/overview/`): alertas com link para a aba que resolve; **realizado** do mês (DRE até hoje, por centro, últimos 6 meses) e **projetado** dos próximos 3 meses (Simulador com premissas reais), sempre separados; margens dos boxes e situação dos produtos. O DRE do mês passou para `/admin/financeiro/resultado`.
- **Financeiro › Histórico** ganhou a aba **Preços, ofertas e metas** (`GET /api/v1/admin/finance/price-history/`): mudanças de preço de produto, propostas, ofertas dos boxes e metas de margem, com antes e depois, quem fez e justificativa (vem da auditoria).
- **Loja avulsa no Simulador** (18/12/2026): a loja deixou de ser um valor fixo por mês. Premissas em `inputs.store`: % da base de assinantes que compra na loja no mês, pedidos por mês de quem compra e ticket médio (preço de membro); % da base com ração todo mês, valor e margem da ração; pedidos por mês e ticket de quem não é assinante (crescem com o crescimento dos novos); margem bruta a preço cheio, desconto médio de membro (margem de membro = 1 − (1 − margem)/(1 − desconto)) e custo por pedido (frete grátis pago pela loja + embalagem). A parte dos assinantes acompanha a base simulada. Saem: receita da loja por origem, loja por assinante, contribuição por assinante (box + loja) e LTV com a loja; a sensibilidade ganhou ticket da loja, assinantes que compram e pedidos sem assinatura. Padrões: últimos 90 dias de pedidos pagos (com 5 ou mais no grupo), catálogo à venda (margem e desconto), custos "por pedido da loja" e referências quando não há histórico (`store.source` diz de onde veio cada um). Cenários antigos sem `store` usam a conta antiga (venda/margem). A Visão geral, na base padrão, continua projetando a loja pela média realizada.
- **Cenário na Visão geral** (18/12/2026): o "Projetado" da Visão geral usa o cenário salvo marcado com `use_in_overview` (só um por vez; marcar um desmarca os outros), com todas as premissas dele (inclusive a loja) e horizonte de 3 meses. Sem cenário marcado, usa a base padrão (dados reais de hoje). Troca pelo seletor "Premissas" na própria Visão geral ou pelo botão "Usar na Visão geral" do Simulador. Se o cenário marcado não roda mais no simulador, a Visão geral cai na base padrão e avisa. A migração 0015 marcou o cenário salvo mais recente.
- Abas do Financeiro: Visão geral, Resultado do mês, Custos, Centros de resultado, Preço dos boxes, Preço dos produtos, Simulador, Histórico.

## Pendências e riscos conhecidos

- Os custos iniciais sugeridos do PDR só entram quando alguém clica em "Custos iniciais sugeridos" (Custos).
- Imposto de 4% é estimativa também nas assinaturas (box sai com NFS-e; confirmar alíquota com o contador).
- Frete das etiquetas do box só entra no DRE como custo por envio cadastrado; a loja usa o frete real.
- Cupom continua somando com promoção na loja avulsa (regra de cupom não mudou).
- Todas as modalidades cobram mês a mês no Asaas; antecipação e parcelamento são só hipóteses do simulador.

## Valor do box na loja e exclusividades (17/12/2026, revisto em 21/12/2026)

- **Só informação, sem meta (Felipe, 21/12/2026)**. A regra de 17/12 (soma na loja X% acima do box, com alerta "box
  abaixo da regra" nos produtos) saiu: o box tem serviço embutido (curadoria, surpresa, entrega) e quem compra avulso
  paga frete, então o preço de cada produto segue só a margem da categoria. Os settings `box_value_premium_bp` e
  `box_value_basis` não são mais lidos. Código em `apps/backoffice/box_value.py`.
- **Conta**: produtos de cada vaga = os mesmos do custo do box (escolhidos com estoque > em estoque > cadastro); valor
  da vaga = média dos preços × quantidade; exclusivo do box fica fora. **Avulso** = preço público sem promoção + frete
  médio cotado dos pedidos pagos (90 dias, mínimo 5 pedidos; senão o frete de reserva). **Membro** = preço de membro sem
  promoção, sem frete (é a soma que a Vantagem do Club usa). **Box** = preço do Mensal.
- Preço dos boxes mostra o card "Valor do box na loja" (avulso e membro por vaga, frete, total e % vs. box) e o resumo
  "Avulso na loja" em cada box. Preço dos produtos só diz em quais boxes o produto entra (filtro "Produtos dos boxes")
  e, na simulação, mostra como ficariam os totais do box com o preço novo. Nada disso gera alerta.
- **Disponibilidade do SKU** (Produtos › SKU): Loja e boxes, Só loja, Exclusivo do box (aparece no catálogo com selo
  "Só no box" e "Assine o Club", sem preço e sem venda) e Exclusivo para membros (todos veem com selo; quem não é membro
  vê "Torne-se membro"; o checkout recusa para não membro). Exclusivo para membros também entra nos boxes.


## Vantagem comercial do box (PDR Precificação estratégica, fase 2, 21/12/2026)

- Código: `apps/backoffice/box_advantage.py`. Economia = (valor na loja − preço do box) ÷ **valor na loja**.
- Por modalidade **à venda** (respeita as modalidades desligadas); simular preço de uma modalidade não usa o Mensal.
- Bases separadas: preço público regular (classifica), preço de membro, com promoções vigentes e avulso + frete (frete em linha própria, nunca classifica).
- Composição: menor, médio e maior valor e custo, vaga a vaga (mesmos produtos da base de custo do box). Kits fechados entram a preços de hoje. Composição simulada usa exatamente os SKUs e quantidades, no custo e no valor.
- Exclusivo do box: sem valor inventado, listado como benefício exclusivo, comparação **parcial**. Exclusivo para membros fica fora do público/avulso e entra no de membro.
- Faixas (setting `box_advantage_bands`, global e por box, auditadas): Crítico < 0% ≤ Atenção < meta (15%) ≤ Adequado < Excelente (20%). Classificação pela composição média; alerta à parte se a pior composição possível ou um kit montado ficar negativo (D3).
- Tela Financeiro › Preço dos boxes: card "Vantagem comercial" (custo, valor na loja, preço, economia, barra contra a meta, margem bruta, custo operacional completo, margem após custos variáveis, resultado após rateio, valor mínimo para a meta e diferença, por vaga, histórico) e botão "Metas de vantagem". O card antigo "Valor do box na loja" saiu da tela (a API `store_value` continua).
- Histórico: `BoxAdvantageSnapshot`, um por box por dia, gravado pela rotina diária (`run_daily_jobs`).
- Nada aqui muda preço.

## Inteligência financeira da composição (PDR complementar, 21/12/2026)

Em **Boxes e preços › Montar com o estoque**, o topo mostra o painel financeiro da composição, recalculado a cada
produto marcado, meta ou unidade digitada (prévia, sem gravar). Código: `apps/backoffice/box_composition.py`.

- **Orçamento do box** = custo máximo interno do plano. **Meta por vaga** (`CompositionLine.budget_cents`): referência,
  editável por gestor e financeiro. Uma vaga pode passar se outra compensar; o status ("Dentro/Acima do orçamento")
  sai do total. A soma das metas não pode passar do orçamento do box. "Distribuir orçamento pelas vagas" sugere metas
  na proporção do custo de hoje (só vale depois de salvar).
- **Distribuição planejada** (`CompositionLine.planned_units`, gestor e curadoria): unidades previstas de cada produto
  no mês. Com ela, custo e valor na loja da vaga saem pela **média ponderada**; sem ela, pela **média simples**, e a
  tela diz qual foi usada. A visão estimada (média simples, com menor e maior possível) continua ao lado.
- **Faixa de preço**: mínimo = custo completo + meta de margem do Financeiro (preço sugerido); máximo = valor na loja
  (preço público) − meta de economia Adequada. Mínimo acima do máximo gera alerta.
- **Matriz**: margem após custos variáveis ≥ meta × economia do assinante ≥ faixa Adequada → Ideal, Rever valor
  entregue, Rever custos ou Crítico. Dentro do orçamento não basta para Ideal.
- Orçamento e distribuição nunca entram na curadoria do cão (quantidades, restrições e perfil seguem iguais) e nada
  muda preço, estoque ou assinatura.

### Composição realizada e rentabilidade no mês (PR B)

- No fechamento do kit, cada linha guarda o preço público e o de membro do dia (`KitLine.unit_public_cents`,
  `unit_member_cents`, `prices_frozen_at`), como já acontecia com o custo. A análise do box montado não muda se o
  preço do produto mudar depois. Kits fechados antes de 21/12/2026 usam o preço de hoje e aparecem marcados.
- **Financeiro › Preço dos boxes › Rentabilidade no mês** (`GET /admin/pricing/plans/<id>/month/?month=AAAA-MM`):
  boxes do plano fechados no mês (decisão E4), um a um (preço contratado, custo, valor na loja, economia, margens,
  situação na matriz) e somados em reais: receita, custo médio ponderado, menor e maior, custos operacionais, margem
  bruta, margem após custos variáveis, resultado após rateio (só com todos os custos lançados), economia média,
  boxes acima do orçamento e abaixo da meta de economia. Margens sempre sobre os totais, nunca média de percentuais.
- Mês sem boxes fechados: simulação com N boxes (padrão 30) da composição atual (planejada ou estimada).

### Composição do box pelo valor na loja (Felipe, 22/12/2026)

O box não tem quantidade fixa de itens: a curadoria põe itens até a soma deles, comprados avulso na loja, chegar ao preço
do box no Mensal. No Mensal empata; nas outras modalidades vale o desconto da regra, com o mesmo conteúdo.

- Liga, desliga e ajusta em **Financeiro › Preço dos boxes › Regra dos boxes** (mesma tela e mesmo setting
  `box_price_rule`): `fill_by_value` (ligado), folga acima do preço (`fill_max_over_bp`, 10%) e máximo de itens por caixa
  (`fill_max_items`, 7). Desligado, volta a quantidade de cada vaga.
- Entra pelo menos um item de cada vaga, sem repetir produto. O custo máximo é calculado: o que ainda deixa a trava por caixa na
  modalidade à venda mais barata (ou o teto do box, se for menor). Entre as caixas possíveis vence a melhor para o cão, depois a
  mais variada e, por fim, a de menor custo. Código: `apps/curation/value_fill.py`.
- Preço contado: o que um visitante paga hoje (promoção vigente conta pelo preço promocional). Exclusivo do box e exclusivo
  para membros podem entrar, mas não somam.
- Não chegou ao valor, passou da folga ou do custo: o kit vai para "Exige revisão" dizendo quanto falta. Em "Ver e trocar
  itens" dá para incluir, tirar e trocar; aprovar abaixo do valor pede justificativa.
- Com a regra ligada, o "Preço pela regra" parte do Mensal publicado (não da soma dos itens), e custo, valor na loja e margem
  dos boxes saem da média das caixas que o estoque monta (até 60). Kit sugerido antes da regra segue a conferência antiga.

### Regra de preço dos boxes (Felipe, 21/12/2026)

Com a composição pelo valor desligada, o preço sugerido sai da soma dos itens, como abaixo.


Preço do box = soma dos preços públicos dos itens do box × (1 − desconto da modalidade), sem acumular descontos.
Mensal 0% (sem fidelidade, pode empatar com o site), Trimestral 5%, Semestral 10%, Anual 15%. Os preços de plano cadastrados
antes não são âncora. Código: `apps/backoffice/box_price_rule.py` (setting `box_price_rule`).

- Editável em **Financeiro › Preço dos boxes › Regra dos boxes** (gestor e financeiro, auditado): desconto de cada
  modalidade sobre a loja (0/5/10/15%, não pode cair com o prazo), faixa Excelente (+5 pontos), trava por caixa (R$ 10 após custos
  variáveis, na modalidade com mais desconto) e teto de compra (custo ≤ 50% do preço público).
- Card "Preço pela regra" de cada box: soma dos itens na loja, custo, preço sugerido por modalidade (maior valor
  terminado em ,90 que não passa da conta), quanto fica abaixo da loja, sobra por caixa e o publicado hoje. Se a
  trava não fecha, diz quanto o box precisa valer na loja pelo mesmo custo, ou custar a menos. "Criar oferta com
  estes preços" abre a oferta em rascunho já preenchida; nada muda até o gestor publicar.
- Montar com o estoque mostra o preço pela regra ao vivo e alerta produto acima do teto de compra; o preço mínimo
  da faixa considera a trava por caixa. Só entram as modalidades à venda (Boxes e preços › Na loja): o painel mostra uma
  linha por modalidade ligada, e os cartões e a trava usam a ligada de maior desconto, a de menor sobra.
- A meta de economia do assinante de cada modalidade é o próprio desconto dela (o Mensal empatado não gera alerta);
  substitui as faixas únicas de vantagem (15/20%).
