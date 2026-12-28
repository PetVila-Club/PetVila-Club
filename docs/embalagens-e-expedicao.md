# Embalagens, frete e expedição da loja

PDR de 28/12/2026. O frete do checkout e a etiqueta passam a usar o peso bruto (produtos + embalagem + proteção) e as
medidas externas da embalagem. Vale para pedidos da **loja avulsa** e reenvios deles. O box do Club continua com a caixa
cadastrada no plano, e a ração recorrente continua como antes.

## O problema encontrado

O sistema mandava cada produto solto ao Melhor Envio, com o peso dele. A caixa não entrava em lugar nenhum. Checkout e
etiqueta usavam o mesmo cálculo, então os dois saíam menores que o real: um produto de 370 g numa caixa de 130 g era
cotado com 370 g, não 500 g.

## Cadastro

- **Produtos › SKU › Na expedição**: peso bruto do produto (com a embalagem dele, sem a caixa de envio), medidas, se pode
  virar, se aceita outro em cima, frágil, proteção extra, embalagem original, volume separado.
- **Expedição › Embalagens**: peso vazia, medidas internas (o que cabe), externas (o que vai à transportadora), limite de
  peso, custo e proteção. A tela lista os produtos à venda sem peso ou medidas e tem um simulador.
- Produto sem peso ou medidas **não bloqueia a venda** (decisão de 13/12/2026): entra com 300 g e 16 × 11 × 6 cm, e a
  conferência exige o peso real.
- Sem embalagem que sirva, o volume é o tamanho do conjunto + 1 cm, com o peso de Configurações › "Peso da embalagem
  quando nenhuma cadastrada serve" (130 g).

## Motor (`apps/logistics/packing.py`)

Um só cálculo para checkout, conferência e simulador. Encaixe em três dimensões por pontos extremos, do maior para o menor
produto, com várias ordens e rotações. Uma posição só vale sem sobreposição, dentro das medidas internas, com 60% da base
apoiada e nada em cima de frágil ou não empilhável. Se não cabe em uma embalagem, divide em volumes. As composições são
ordenadas por uma estimativa e as 2 melhores (configurável) são cotadas: vence o menor frete + embalagem.

É uma heurística: quando diz que cabe, existe um encaixe; em casos muito justos pode sugerir uma caixa maior. Foi escrita
aqui porque a biblioteca avaliada (py3dbp) está parada e não trata apoio nem empilhamento.

## Do carrinho à etiqueta

1. **Checkout**: mudou carrinho ou CEP, calcula e cota de novo. Cotação igual vem do cache por 10 minutos.
2. **Pedido**: `Order.packing_estimate` guarda volumes, pesos, medidas, serviço, prazo, cotação e valor cobrado. Nunca muda.
3. **Conferência de expedição** (no envio): confirmar a sugestão, trocar embalagem, corrigir peso e medidas, mudar o número
   de volumes, redistribuir e recotar. Diferença relevante (100 g ou 10%, 1 cm, número de volumes, serviço ou R$ 1,00 de
   frete) pede um "conferi". O confirmado fica em `ShipmentVolume`, separado do estimado.
4. **Etiqueta**: só com a conferência confirmada e só com os dados dela. Uma etiqueta por volume, porque Correios, J&T e
   Loggi não aceitam vários volumes numa só. Se o preço subiu, avisa antes de comprar.
5. **Compra automática após a NF-e**, se ligada, espera a conferência. Reemissão nunca é automática.

## Cancelar e reemitir

- Confere a situação no Melhor Envio antes. Pacote postado não cancela.
- Só fica cancelada quando o Melhor Envio confirma. Sem confirmação, aparece "Cancelamento aguardando confirmação".
- Não mexe em pedido, pagamento, nota ou estoque. A conferência é reaberta com os dados preenchidos.
- `ShipmentLabel` guarda todas as etiquetas, com motivo, operador, datas e reembolso. Aviso atrasado da antiga não afeta a
  nova, e o cliente só vê rastreio ativo.
- O reembolso é conferido à mão em **Expedição › Etiquetas** (gestor ou financeiro), porque não achamos na API um aviso de
  estorno.

## Segurança contra compra dobrada

Uma operação por envio de cada vez (`label_busy_until`), uma etiqueta ativa por volume (restrição no banco), cada etiqueta
gravada assim que entra no carrinho, e pagamento sem resposta consultado antes de pagar de novo. Repetir continua de onde
parou.

## Financeiro

- Frete da loja: etiquetas ativas com ajustes + o que não foi devolvido. Reembolso pendente fica fora e aparece à parte.
- Embalagem: custo real da conferência; o custo médio "por pedido da loja" vale só para pedidos sem esse dado.
- Com a baixa de insumos ligada, o custo da embalagem vem só do estoque: vincule a embalagem ao insumo.

## Limites conhecidos

- Etiqueta de reenvio aparece no envio, mas não entra no resultado do mês (já era assim).
- Se a chamada que cria a etiqueta no carrinho ficar sem resposta, pode sobrar um item não pago no carrinho do Melhor Envio.
- A documentação oficial do Melhor Envio não abriu no ambiente de desenvolvimento; as regras vieram de buscas e do que já
  funcionava. Confirmar com uma compra e um cancelamento reais.

## Antes de publicar

1. Backup do banco (o deploy já faz). Migrações só acrescentam dados: catalog 0022, orders 0009, logistics 0007 e 0008.
2. Depois do deploy: cadastrar as embalagens, completar pesos e medidas, testar no simulador.
3. Fazer uma compra real pequena, conferir, comprar a etiqueta e comparar com a balança.
4. Cancelar uma etiqueta real não postada e conferir o reembolso na carteira.
5. Conferir um box do Club: caixa, peso e etiqueta iguais aos de antes.

Testes: `backend/tests/test_packing_logistics.py` (os 14 cenários do PDR).
