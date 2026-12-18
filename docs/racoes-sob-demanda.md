# Rações sob demanda (PDR de 18/12/2026)

A PetVila vende rações sem estoque próprio: depois do pagamento confirmado, a equipe compra no fornecedor, recebe,
e só então o pedido segue para a expedição. Tudo usa o catálogo, o estoque, Compras e a expedição que já existiam.

## Onde fica

- **/admin › Produtos › Rações**: fórmulas (produto principal), pesos (SKUs), fornecedores, preços, disponibilidade,
  publicação, abastecimento e vendas por marca.
- **Loja**: cada fórmula é um produto só, com seletor de peso. A loja **não** mostra "sob encomenda" (decisão do
  Felipe, 18/12/2026); o prazo do fornecedor entra só no prazo total da entrega.

## Modelo

| Peça | O que mudou |
| --- | --- |
| `catalog.SKU` | `supply_mode` (`stock` / `on_demand`), `commercial_status` (disponível sob demanda, temporariamente indisponível, aguardando fornecedor, inativo), data e responsável da última confirmação, observações, foto da embalagem. Peso em gramas (`net_weight_g`, `weight_g`). |
| `catalog.FoodDetails` | Ficha da ração (1:1 com Product): linha, sabor, espécie, fases da vida, portes, raça, características, composição, níveis de garantia, orientação de consumo, código-base. |
| `purchasing.SupplierProductLink` | Ganhou a oferta: custo combinado, frete de abastecimento por unidade, prazo (horas ou dias, úteis ou corridos), principal, ativo, fornecedor tem o produto, pedido mínimo, condições. Um principal ativo por SKU. |
| `purchasing.SupplierCostChange` | Histórico do custo combinado. |
| `purchasing.SupplyRequest` | Necessidade de compra: uma por linha de pedido (ou por ciclo de ração recorrente), com custo previsto e real, pedido ao fornecedor, previsão, recebimento, NF, lote, validade, problema e histórico. |

Migrations: `catalog/0018_racoes_sob_demanda`, `purchasing/0006_racoes_sob_demanda` (só campos e tabelas novos, com
padrão; produtos existentes continuam "estoque próprio").

## Regras

- **Venda**: SKU sob demanda vende se estiver ativo, publicado, com preço, com disponibilidade "disponível sob
  demanda" e um fornecedor disponível com custo. Não consulta nem reserva saldo; não há saldo fictício. Limite de 10
  unidades por pedido na página do produto.
- **Estoque próprio**: nada mudou (saldo, reserva no checkout, baixa na expedição).
- **Prazo**: maior prazo de fornecedor dos itens sob demanda (72 h = 3 dias úteis; corridos contam como úteis) +
  preparação (`on_demand_prep_days`, padrão 1) + frete. Envio conjunto do pedido misto.
- **Pagamento confirmado** → `on_demand.create_for_order`: uma necessidade por linha (OneToOne), idempotente.
- **Expedição**: não começa enquanto houver item sob demanda do pedido não liberado.
- **Recebimento**: entra no estoque (lote, validade, custo real) e fica reservado ao pedido pela chave da expedição.
  Parcial, avaria e produto incorreto ficam como problema, aguardando o restante.
- **Problema após a venda**: alerta, registro, suspender vendas do peso, trocar para fornecedor do mesmo SKU, ou
  cancelar/estornar o pedido pelo fluxo de sempre. Nunca troca fórmula, marca ou peso sozinho.
- **Custo**: o SKU sob demanda usa o custo efetivo do fornecedor que atende; a linha do pedido guarda o custo do
  momento da venda (mudanças futuras não alteram pedidos feitos).
- **Publicação**: exige marca, categoria visível e, em pelo menos um peso, preço, peso líquido, peso bruto e
  fornecedor com custo. Vale também pelo cadastro genérico de produtos.
- **Ração recorrente**: na cobrança, se já houver saldo livre (compra antecipada) reserva dele; senão gera
  necessidade de compra. A aba Abastecimento lista as cobranças dos próximos 21 dias com a data limite de compra.

## Permissões

Ver: toda a equipe. Ficha e pesos: gestor, operação, curadoria. Preço, custo, fornecedor e margem: gestor e
financeiro. Publicar e importar catálogo: gestor. Abastecimento: gestor, operação e financeiro.

## Catálogo inicial

Botão "Importar catálogo inicial" (gestor) ou `python manage.py importar_racoes`: 31 fórmulas e 38 pesos em
rascunho, sob demanda, "aguardando confirmação do fornecedor", sem preço, custo, EAN ou ficha nutricional.

## Rotas (/api/v1/admin/food/)

`GET/POST /`, `GET/PATCH /<id>/`, `POST /<id>/skus/`, `PATCH /skus/<id>/`, `POST /skus/<id>/image/`,
`POST /skus/<id>/offers/`, `PATCH /skus/<id>/offers/<link>/`, `POST /availability/`, `POST /publish/`,
`POST /import/`, `GET /supply/`, `POST /supply/bulk-request/`, `POST /supply/<id>/<request|receive|release|problem|switch|cancel>/`.
