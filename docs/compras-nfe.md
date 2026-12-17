# Compras via NF-e e Central de Custos

O pedido veio em 13/12/2026, no PDR "Automação de cadastro, estoque e precificação via NF-e", com o complemento "Central de Custos e Aquisições". Todas as decisões D1 a D12 foram aprovadas pelo Felipe.

## Onde fica no /admin

- **Operação › Compras**
  - **Notas fiscais**: importação de XML (arrastar ou escolher, até 20 por vez), histórico com filtros e a conferência de cada nota.
  - **Fornecedores**: cadastro, vínculo do código do fornecedor com o SKU, notas e contas de cada um.
  - **Custos e aquisições**: a Central de Custos. Tem visão geral, agrupamento por dimensão, fornecedores, boxes (previsto x realizado), histórico do produto e alertas, com exportação em CSV que abre no Excel.
  - **Estoque valorizado**: valor por situação, insumos e receita de embalagem, baixas e perdas.
- **Financeiro › Contas a pagar**: duplicatas das notas e lançamentos manuais.
- **Configurações › Categorias de produto**: prefixo do SKU e desconto de assinante sugerido.
- **Produto › SKU**: EAN, CEST, situação do NCM, destinação e último custo.

## Fluxo de uma nota

1. **Importar.** O XML é lido com defusedxml, sem DTD nem entidades externas, até 3 MB. A importação é recusada se:
   - a nota não for modelo 55;
   - a nota for para outro CNPJ que não o da PetVila (Configurações › Nota fiscal);
   - a chave for inválida;
   - a chave já tiver sido importada.

   Uma nota que falha no meio fica com a situação "Erro" e pode ser reprocessada. O XML fica guardado no banco, nunca em /media.
2. **Conferir.** Cada item é identificado nesta ordem: EAN, código do fornecedor, EAN da unidade tributável (com fator) e vínculo anterior. Nome parecido aparece só como sugestão. Para cada item a tela mostra:
   - as pendências;
   - o fator de conversão (a caixa vira unidades). Quando a descrição diz quantas vêm na caixa ("Caixa com 10 Un", "CX 12UN", "Display 24 un"), o fator é sugerido sozinho e o nome sugerido fica sem a caixa: loja e box vendem unidade, nunca a caixa. O fator digitado na conferência é respeitado. Produto já cadastrado como caixa ganha um aviso para ser corrigido;
   - a destinação;
   - a categoria e o nome sugeridos (a marca só é preenchida quando já existe no cadastro);
   - o custo efetivo;
   - o preço sugerido;
   - o impacto nos boxes.

   É possível editar vários itens de uma vez.
3. **Aprovar.** Na aprovação:
   - o fornecedor é criado;
   - os produtos novos são criados em **rascunho** (inativos) com o código PREFIXO-00001;
   - os vínculos são gravados;
   - as propostas de preço vão para Financeiro › Preço dos produtos (nada é publicado);
   - as contas a pagar são criadas.

   Nada mexe no estoque nem no custo ainda.
4. **Receber.** A chegada física é registrada separadamente, e pode ser parcial, com lote e validade. Só aqui entra no estoque e o custo médio muda (D4). O recebimento pode ser estornado com motivo.

## Produto do box também é da loja (13/12/2026)

Todo produto comercial que entra por nota recebe preço de loja, inclusive o que vai para os boxes. Na conferência não existe mais a destinação "só box": ela vira "loja e boxes". A entrada no box é decidida depois, na composição.

Para uma nota aprovada antes dessa regra, use **Gerar propostas de preço** na tela da nota. O botão cria as propostas que faltam em Financeiro › Preço dos produtos, sem duplicar as que já estão abertas. Nessa tela, o filtro "Ativos e rascunhos" mostra também os produtos criados pela nota que ainda são rascunho.

A migração `purchasing/0003` passou os SKUs "só box" para "loja e boxes". Eles só aparecem na loja quando estão ativos, com preço e com estoque.

## Aprovar em lote e ir para a loja (13/12/2026)

- Em Financeiro › Preço dos produtos, o gestor marca as propostas (ou "selecionar todas") e usa **Aprovar e publicar selecionadas**. Uma proposta que falha não desfaz as outras, e o motivo aparece na mensagem.
- Um produto criado pela nota (rascunho) fica **ativo na loja ao publicar o primeiro preço**. Um produto que já existia e foi desativado à mão não é reativado.
- Peso, medidas e descrição **não bloqueiam mais a venda**: viram aviso no produto. Sem medidas, o frete usa o pacote padrão do Melhor Envio (300 g, 16×11×6 cm). Para aparecer na loja, o produto ainda precisa de preço e estoque.

## Selecionar vários no admin (13/12/2026)

Toda lista com ação item a item tem caixa de seleção e "selecionar todos". Ao marcar, aparece uma barra com as ações em lote. A ação roda item a item pelos mesmos endpoints, com as mesmas regras e permissões, e um item que falha não para os outros:
- Produtos: ativar e desativar.
- Preço dos produtos: aprovar e publicar.
- Avaliações: publicar, despublicar, sinalizar e tirar o sinal.
- Alertas: assumir e resolver, com uma solução para todos.
- Atendimento: atribuir responsável e concluir.
- Fotos dos assinantes: aprovar, tirar do mural e voltar ao mural.
- Aprovações dos agentes: aprovar e recusar.
- Boards: tirar do board e voltar ao board; na curadoria, aprovar os kits sem pendência e fechar os aprovados. Cada coluna tem o próprio "selecionar todos".
- Contas a pagar: marcar pagas pelo valor, na data escolhida.
- Cupons: ativar e desativar.
- Vendas e cobranças: já tinha (exportar e conferir no Asaas).

Peças comuns em `frontend/src/admin/ui.tsx`: `useSelection`, `SelectAllBox`, `SelectBox`, `BulkBar` e `useBulk`.

## Regras de custo

- O custo efetivo do item soma produtos, frete, seguro, outras despesas, IPI, IPI devolvido, ICMS ST, FCP ST e II, menos o desconto e o ICMS desonerado que a nota abateu do total.
- ICMS, PIS e COFINS destacados já estão dentro do preço do produto (não somam de novo).
- O que a nota não distribuiu entre os itens, incluindo **impostos que só aparecem no total** (comum em nota lida do PDF), mais o frete e outros custos de fora da nota (CT-e), é rateado. A aba Custos mostra, valor por valor, quanto veio na nota, quanto já estava nos itens e quanto foi rateado (17/12/2026). O rateio padrão é por valor e pode ser por quantidade, peso ou manual (D3).
- No Simples Nacional não há crédito (D2). Se o regime mudar, a configuração `purchase_tax_credits` (por exemplo `["ipi"]`) tira esses impostos do custo.
- A tela mostra se o custo dos itens fecha com o total da nota mais os extras.
- O custo médio ponderado móvel vira `SKU.cost_cents` (D1). O histórico fica em SkuCostChange.

## Sem dupla contagem

- No Resultado, a mercadoria entra pelo CMV congelado no pedido ou no box. Pagar a conta não lança despesa.
- Brinde, uso interno, insumo e perda saem do estoque como consumo ao custo médio e entram no Resultado como despesa, nunca como CMV (D9).
- A receita de embalagem (D7) está **desligada** por padrão (`packaging_consumption_enabled`). Quando ligada, cada envio baixa os insumos e o Resultado deixa de usar os custos de embalagem por box e por pedido cadastrados em Custos.
- No Estoque valorizado, cada unidade cai numa faixa só, e a tela confere a soma com o físico.

## NF-e do box

O contador confirmou que o box sai com NF-e. A nota lista os produtos enviados, e o valor do ciclo é repartido pelo custo de cada um, como já era feito. O texto desse rateio vai nas informações complementares. Antes de emitir, a Expedição avisa (sem bloquear) quando há brinde no envio, porque o CFOP de bonificação deve ser confirmado com o contador, e quando há NCM divergente ou não validado.

## Permissões

| Ação | Quem |
|---|---|
| Importar, conferir e aprovar | gestor e financeiro |
| Ver notas | também operação e curadoria |
| Receber e estornar | gestor e operação |
| Central de Custos e Contas a pagar | gestor e financeiro |
| Baixas | gestor e operação |
| Receita de embalagem | gestor |

## Configurações novas (Configurações › Operação e integrações)

- `purchase_tax_credits`, `purchase_auto_publish_prices` (desligado, D12) e `packaging_consumption_enabled`.
- `purchase_alert_cost_increase` (10%), `purchase_alert_margin_drop` (5 p.p.), `purchase_alert_low_turnover_days` (90), `purchase_alert_stock_capital_cents` (0 = sem limite) e `purchase_alert_supplier_share` (50%).

## Banco de dados

- App novo `apps.purchasing`: Supplier, PurchaseInvoice, PurchaseInvoiceItem, SupplierProductLink, GoodsReceipt, GoodsReceiptLine, SkuCostChange, Payable e ConsumptionRule.
- catalog 0009/0010:
  - Category.member_discount_bp e sku_prefix;
  - SKU.gtin, cest, ncm_status, purpose e last_cost_cents;
  - as categorias Rações, Acessórios e Insumos operacionais, e Snacks convencionais se ainda não existir;
  - os prefixos.
- inventory 0002: StockMovement.unit_cost_cents, cost_category, operation, e os tipos consumo e estorno.

## Pendências do Felipe

- Preencher o desconto de assinante de cada categoria. Sem ele, o preço de membro fica pendente (D5).
- Validar com o contador o NCM dos produtos, que vem como "informado pelo fornecedor", e o CFOP de brinde no box.
- Antes de ligar a baixa automática, cadastrar a receita de embalagem.
- A consulta de notas emitidas contra o CNPJ (Focus MDe) ficou para uma etapa seguinte.

## Importar pelo PDF (DANFE)

Desde 13/12/2026, quando o fornecedor não manda o XML, a nota também entra pelo PDF do DANFE, nos layouts MOC 7.0 e NT 2026.010. O leitor (`apps/purchasing/nfe_pdf.py`, com a biblioteca pypdf) lê do texto do PDF:
- a chave de acesso, de onde saem o número, a série e o CNPJ do fornecedor;
- o nome do fornecedor e o destinatário;
- as datas e o protocolo;
- os totais e as duplicatas;
- os itens: código, descrição, NCM, CFOP, unidade, quantidade, valor unitário, total e IPI.

Um item só é aceito quando quantidade × unitário = total. Os itens são lidos em todas as folhas: da segunda folha em diante o DANFE costuma repetir só o cabeçalho das colunas, e isso basta.

Quando o emissor imprime o EAN ("GTIN/EAN: …") ou os lotes ("#lotes: 131700 (21/08/2099)") embaixo da descrição, eles também são lidos. O CFOP pode vir com ponto (5.101).

O PDF nem sempre traz EAN e lotes, e não traz todos os impostos de cada item, então:
- a nota entra com o selo "Lida do PDF" e um aviso pedindo conferência;
- a identificação dos produtos usa o código do fornecedor e os vínculos anteriores;
- o IPI e o ICMS ST que não vierem por item são repartidos pelo valor de cada item, com aviso.

O PDF fica guardado no banco, no campo `pdf_content`. PDF escaneado, protegido por senha, acima de 10 MB ou com mais de 30 páginas é recusado.

Enquanto a nota lida do PDF não foi aprovada, "Reprocessar" (ou enviar o mesmo PDF de novo) relê o arquivo guardado, sem duplicar a nota. As escolhas feitas nos itens são refeitas.

Se o XML chegar depois:
- se a nota ainda está em conferência, o XML substitui a leitura do PDF;
- se a nota já foi aprovada, o XML fica guardado junto e os dados aprovados não mudam.
