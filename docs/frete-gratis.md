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
Vale para a loja avulsa, na cotação do Melhor Envio e na tabela de regiões (reserva). Boxes já têm frete grátis.

## Custo

O pedido guarda a cotação cheia (`shipping_quoted_cents`) e a regra aplicada (`free_shipping_rule`).
No Resultado do mês, o frete das entregas da loja entra em custos variáveis: custo da etiqueta comprada ou, antes
dela, a cotação. A nota do DRE mostra quanto foi frete grátis absorvido. Se houver um custo "por pedido da loja" na
categoria Frete e logística cadastrado em Custos, o DRE continua usando ele (para não contar duas vezes).

O antigo parâmetro "Frete grátis (opção mais barata) a partir de" virou uma regra equivalente na migração.
