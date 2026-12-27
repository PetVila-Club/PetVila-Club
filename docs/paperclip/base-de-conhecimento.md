# Paperclip: Base de Conhecimento Corporativa

Registro do trabalho de 05/12/2026 que alimentou a Base de Conhecimento Corporativa da PetVila Club no Paperclip (agents.petvilaclub.com.br). Pedido do Felipe; executado pelo Claude como facilitador, com o agente Chief Of Staff fazendo as gravações.

Este arquivo não contém segredos nem o conteúdo das tarefas privadas PET-2 (financeiro) e PET-3 (contratos e negociações). Para ler esse conteúdo, entre no Paperclip.

## Onde fica

| Item | Onde |
|---|---|
| Empresa | PetVila Club (prefixo PET) |
| Projeto | PetVila Club — Base de Conhecimento Corporativa |
| Tarefa central (aberta) | PET-1, 11 documentos: `/PET/issues/PET-1#document-<chave>` |
| Financeiro (privada) | PET-2, documento `financeiro` |
| Contratos e negociações (privada) | PET-3, documento `contratos-negociacoes` |
| Responsável pela manutenção | Chief Of Staff (sob demanda, sem rotinas recorrentes) |

Chaves dos documentos em PET-1: `institucional`, `governanca-organizacao`, `produtos-servicos`, `comercial`, `marketing-branding`, `fornecedores-parceiros`, `financeiro` (só ponteiro para PET-2), `operacoes-logistica`, `tecnologia`, `estrategia-metas`, `registro-decisoes`.

Cada gravação gera uma revisão nova no Paperclip, então o histórico de cada documento fica preservado lá.

## Como foi feito

1. Leitura dos 11 documentos, de PET-1, PET-2 e PET-3 e do histórico de comentários. Em 04/12 o fundador tinha pausado o preenchimento; a missão de 05/12 encerrou a pausa (no Registro de decisões, a decisão nova substitui a antiga, que continua lá marcada como Substituída).
2. Verificação dos fatos no repositório (main em `c42ef5d`) e nas notas do projeto. Os preços, tetos de custo, nomes e vagas dos três boxes em `backend/apps/plans/boxes.py` batem com a definição do fundador.
3. A missão foi passada ao Chief Of Staff em comentários: o conteúdo aberto em PET-1, os números financeiros só em PET-2 e os contratos só em PET-3.
4. Validação de acesso antes de gravar nas tarefas privadas: a empresa tem 1 membro humano (o fundador, owner), nenhum convite pendente e 1 agente (Chief Of Staff), e PET-2 e PET-3 são `private`. Não existia outra identidade para um teste de negação. A regra registrada é revalidar o acesso quando entrar um novo agente ou membro.
5. Conferência das revisões gravadas: o Institucional v1.0 aprovado ficou intacto (mesma revisão); o documento Financeiro de PET-1 não tem valores.

Nada de infraestrutura, modelos, adapters, permissões, agentes, heartbeats ou rotinas foi alterado.

## Classificação usada

- **[Confirmado]**: decisão ou informação aprovada.
- **[Proposto]**: direcionamento sugerido, ainda sem aprovação.
- **[Hipótese]**: premissa que precisa de validação (inclui simulações e projeções).
- **[Pendente]**: falta informação ou decisão.

## O que ficou registrado (resumo)

- **Governança:** fundador como autoridade máxima; Chief Of Staff é o único agente existente; CFO, COO, CMO, CCO e Market Intelligence como estrutura [Proposto]; alçadas (sem compras, contratos, publicação externa, mudança de preço, política ou infraestrutura); protocolo de consulta; regra de acesso às tarefas privadas.
- **Produtos e serviços:** três boxes (Vila Happy, Vila Essential, Vila Care) com composição e preço por modalidade, substituindo os dois planos antigos; regras do clube (frete grátis, preço de membro por SKU, troca de box a cada 3 meses, fidelidade); curadoria por grupos de perfis; Store; Originals suspensos.
- **Comercial, Marketing, Operações, Tecnologia, Estratégia:** diretrizes da missão, com o que está de fato implementado na loja marcado como [Confirmado] e o planejado como [Proposto] ou [Pendente].
- **Fornecedores:** Jambo, BioBone, Natuka, Pet Delícia, Premier e Royal Canin como [Hipótese], com status comercial "não verificado".
- **Registro de decisões:** 25 decisões com ID (D-01 a D-25), incluindo a retomada do preenchimento (D-21, que substitui D-03) e a autorização das tarefas privadas (D-25); datas sem comprovação ficaram como "pendente de confirmação".

## Pendências para o fundador

1. Divergência: o Institucional v1.0 fala em dois pilares (Club e Store); a missão de 05/12 fala em três (com Originals como desenvolvimento futuro). O texto aprovado foi mantido.
2. Datas históricas: implantação do Paperclip, PostgreSQL dedicado, descontinuação da Nuvemshop, especialização em cães, posicionamento como ecossistema.
3. Status real de cada fornecedor (cotação, pedido, compra recebida, parceria ou contrato) e dados das 100 caixas personalizadas (fornecedor, valor, nota).
4. Distribuição do primeiro lote de boxes com três planos (o lote de 50 com 30 Care e 20 Essential é anterior e ficou como Substituído).
5. Confirmar se o PR #46 resolveu a pendência do Caddyfile persistente e da independência dos deploys.
6. Financeiro: se a tela de Projeção do /admin atende ao "simulador financeiro"; orçamento, fluxo de caixa e despesas fixas; validação dos custos efetivos de embalagem, frete, impostos e taxas.
7. Quem dos futuros agentes poderá acessar PET-2 e PET-3.
8. Metas numéricas, data de lançamento, alçadas por função, política de cães por assinatura, revisão jurídica de upgrade/downgrade e fidelidade.
