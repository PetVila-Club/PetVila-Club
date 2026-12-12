# Financeiro e precificação

Evolução do módulo Financeiro do /admin pedida no PDR de 12/12/2026. Entregue em etapas, um PR por etapa.

| Etapa | Conteúdo | Situação |
| --- | --- | --- |
| 1 | Camada de fórmulas + Estrutura de custos + menu Financeiro | este PR |
| 2 | Centros de resultado (Assinaturas, Loja, Corporativo) e rateio | próxima |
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
