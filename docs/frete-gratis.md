# Frete grátis da loja

Onde: /admin › Configurações › Frete › "Frete grátis". Quem edita: gestor e financeiro.

Cada regra tem condições opcionais; a opção de frete sai grátis quando todas as condições preenchidas valem:

- **Frete cotado até**: ex. R$ 15,00. Toda opção que custar até isso sai grátis.
- **Pedido a partir de**: valor dos produtos (já com preço de membro).
- **Vale para**: todas as opções dentro das condições ou só a mais barata.
- **Clientes**: todos ou só membros do Club.
- **CEP inicial/final**: limita a uma região.
- **Válida de/até**: campanhas com data.

Basta uma regra ativa valer. É preciso pelo menos uma condição (senão todo frete sairia grátis).
Vale para a loja avulsa e para a ração todo mês, na cotação do Melhor Envio e no frete de reserva. Boxes já têm frete grátis.

## Custo

O pedido guarda a cotação cheia (`shipping_quoted_cents`) e a regra aplicada (`free_shipping_rule`).
No Resultado do mês, o frete das entregas da loja entra em custos variáveis: custo da etiqueta comprada ou, antes
dela, a cotação. A nota do DRE mostra quanto foi frete grátis absorvido. Se houver um custo "por pedido da loja" na
categoria Frete e logística cadastrado em Custos, o DRE continua usando ele (para não contar duas vezes).

O antigo parâmetro "Frete grátis (opção mais barata) a partir de" virou uma regra equivalente na migração.

## Sem tabela de regiões (11/12/2026)

Decisão do Felipe: só um cadastro de frete. A tabela de regiões por CEP saiu.

- Loja e ração todo mês: cotação do Melhor Envio (ração usa a opção de menor preço final) + regras de frete grátis.
- Melhor Envio desligado ou fora do ar: frete de reserva (`shipping_reserve_price_cents` e `shipping_reserve_eta_days`,
  em Configurações › Frete), com as regras valendo por cima. A falha abre alerta de integração.
- Boxes e ração vendem para qualquer CEP onde o Melhor Envio tenha transportadora (checagem com um pacote padrão).
- Migração: maior frete/prazo das regiões ativas virou o frete de reserva; cada "grátis acima de" virou regra com a
  mesma faixa de CEP.

## Frete riscado e prazo no checkout (22/12/2026)

Mesmo com frete grátis, o cliente vê quanto o envio custaria (riscado) e em quantos dias úteis chega.

- **Loja e ração todo mês:** a cotação cheia aparece riscada quando uma regra (ou cupom) zera o frete.
- **Box do Club:** `POST /api/v1/checkout/subscription/shipping/` cota a caixa com o peso médio dos itens da
  composição vigente e devolve a opção mais barata para o CEP. O prazo do 1º box soma a montagem. O dia de receber usa
  essa mesma cotação. Módulo `apps/subscriptions/box_shipping.py`.
- **Ração junto do box:** o frete dela, que já era cobrado, agora aparece com valor e entra no total mensal.
- Sem cotação do Melhor Envio, o box mostra só "Grátis" e o prazo de reserva: nenhum valor inventado é riscado.
