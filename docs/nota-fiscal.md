# Nota fiscal: NF-e de produto pela Focus NFe

A PetVila vende mercadoria, então a nota é a **NF-e de produto (modelo 55)**, autorizada pela Secretaria da Fazenda
do estado. O Asaas emite só NFS-e (nota de serviço, da prefeitura) e não serve para isso. A emissão é feita pela
[Focus NFe](https://focusnfe.com.br) por API. A chave da NF-e autorizada libera a etiqueta real do Melhor Envio
(decisão de 09/12/2026) e a expedição.

## Quantas notas

Uma NF-e por expedição, ou seja, por pacote que sai:

- **Pedido da loja avulsa**: preço cobrado de cada item, frete e descontos do pedido. Crédito PetVila é forma de
  pagamento, não desconto. Pagamento Pix (17) ou cartão (03).
- **Box do Club**: o valor do ciclo é rateado entre os itens do box pelo critério de Configurações › Fiscal (abaixo),
  mais o frete do ciclo.
- **Ração recorrente**: valor e frete do ciclo.
- **Reenvio** (troca em garantia) não é venda: o documento fica para registro manual, como o contador orientar.

### Meio de pagamento do box e da ração recorrente

Vale a cobrança confirmada **daquele ciclo**: Pix (17), cartão de crédito (03), cartão de débito (04) ou boleto (15).
A configuração atual da assinatura não é usada, porque o cliente pode ter trocado de meio depois de pagar. Na
confirmação, a loja guarda o meio e o valor informados pelo Asaas (`Payment.paid_billing_type` e `paid_value_cents`).

A nota não sai, e a expedição mostra o motivo, quando não há cobrança confirmada, quando há mais de uma, quando ela foi
marcada como recebida fora do Asaas ou quando o meio não está na lista. Gestor ou financeiro confere no Asaas e registra
o meio no próprio documento fiscal, com a explicação (fica na auditoria). Cobrança estornada ou contestada não tem
registro à mão: a nota espera a decisão.

O Pix Automático sai como 17. O Informe Técnico 2024.002 v1.11 criou o código 23 para ele; confirmar com a contadora e
com a Focus NFe antes de mudar.

### Rateio fiscal dos boxes

O valor da mensalidade cobrada no ciclo (já com campanha, cupom e modalidade) é repartido em centavos inteiros entre os
produtos enviados. O frete cobrado vai no campo de frete, fora do valor dos produtos. O critério fica em
/admin › Configurações › **Fiscal**:

- **Custo de aquisição** (padrão, a regra de sempre): peso = custo do produto no fechamento do kit × quantidade.
- **Preço de venda de referência**: peso = preço de referência × quantidade.

| Produto | Referência | Na nota (box de R$ 140,00) |
| --- | --- | --- |
| Mordedor | R$ 80,00 | R$ 70,00 |
| Higiene | R$ 50,00 | R$ 43,75 |
| Snack | R$ 30,00 | R$ 26,25 |

**Qual é o preço de referência.** O preço público da loja, sem promoção e sem preço de membro, guardado na linha do kit
no fechamento. Mudança posterior no catálogo não altera o kit. Produto sem preço público (exclusivo do box ou exclusivo
para membros) usa a referência fiscal aprovada pela contadora, cadastrada na mesma tela. Sem ela, a nota não sai e a
expedição diz qual produto falta: não há troca por zero nem pelo custo. Ao cadastrar, os kits fechados que estavam sem
valor e sem nota são completados; valor já guardado num kit nunca é trocado.

**Mudar o critério.** Só o gestor, com justificativa e uma revisão nova da contadora (nome, data e confirmação). Tudo
fica no histórico da tela e na auditoria. Notas autorizadas não mudam.

**Prévia.** Na Expedição, o documento fiscal do box tem **Ver prévia do rateio do box**: referência, custo, valor
cobrado, valor de cada item e como ficaria no outro critério. Depois da emissão, mostra o cálculo usado.

**Registro de cada emissão.** Toda tentativa grava os valores, o critério, o meio de pagamento, as regras da NF-e e os
códigos fiscais por item (`FiscalCalculation`). Uma nova tentativa da mesma nota repete os valores, mesmo que preço,
custo ou critério tenham mudado; NCM, CFOP e CSOSN são relidos, porque é neles que está a correção de uma nota
rejeitada. Se o conteúdo mudar (troca de item, quantidade ou valor do ciclo), o cálculo é refeito. Nota de homologação
não prende os valores da nota real.

**Emissão automática.** Além de falta de dado, ela para e abre alerta quando o valor confirmado pelo Asaas difere do
ciclo, quando houve estorno parcial ou diferença de troca de box, ou quando há frete cobrado com a regra "Sem frete".
Nesses casos a nota sai pelo valor do ciclo só se alguém conferir e clicar em Emitir.

O rateio só existe na nota: margem, DRE, estoque, preços e cobranças continuam pelo custo real e não leem esses valores.

#### Validar com a contadora antes de mudar o critério

- Se o preço de referência é um critério aceito para repartir o valor da assinatura, e se a referência certa é o preço
  público de tabela, o de membro ou o promocional.
- O valor de referência de cada produto sem preço público, e a base usada.
- **Produtos com tratamento distinto** (substituição tributária, importados, monofásicos, isentos): o critério muda
  quanto da nota cai em cada produto e, por isso, pode mudar o imposto. NCM e origem são por produto; CFOP, CSOSN/CST,
  PIS e COFINS são um só para a nota inteira. Se um item precisar de código próprio (por exemplo, 5405 e CSOSN 500), isso
  ainda não está implementado. O CEST do cadastro também não vai na nota.
- **Pagamento antecipado**: a mensalidade é paga antes da curadoria e do envio, e a NF-e sai na expedição, com a data
  dela. Confirmar se a cobrança antecipada pede outro documento ou registro.
- Diferença de troca de box e estorno parcial, que hoje ficam fora do valor da nota.

## Como funciona no /admin

- **Expedição**: depois da conferência, o documento fiscal mostra **Emitir NF-e** (gestor, financeiro e operação).
  Antes do botão aparece a lista do que falta (CNPJ do emitente, CPF do cliente, endereço, NCM dos produtos).
  A nota vai para a SEFAZ e fica "Em processamento" por alguns segundos. O resultado chega pelo aviso (webhook)
  da Focus. **Atualizar** consulta na hora, e a rotina horária consulta as que ficaram paradas.
- **Autorizada**: chave, número e série entram sozinhos no documento fiscal. Aparecem os links do DANFE (PDF) e do
  XML. A etiqueta do Melhor Envio sai com essa chave.
- **Rejeitada**: o motivo da SEFAZ aparece na expedição e vira alerta. Corrija (por exemplo, o NCM no SKU) e clique
  em **Corrigi, emitir de novo**.
- **Cancelar NF-e** (gestor e financeiro): com justificativa de 15 a 255 caracteres, antes de o pacote sair e com a
  etiqueta do Melhor Envio já cancelada. A SEFAZ aceita cancelamento em até 24 horas da emissão.
- **Emitir sozinho na conferência**: opção nas regras da NF-e. Se faltar algum dado, abre um alerta e a nota espera
  o clique.
- **Homologação**: notas de teste, sem valor fiscal, com o destinatário trocado pelo texto exigido pela SEFAZ. Uma
  nota de teste não libera etiqueta nem envio. Ao trocar para produção, a mesma expedição pode emitir a nota real.
- Registro manual continua disponível ("Registrar à mão") para nota emitida fora da loja.

## Configuração (uma vez)

1. Contratar a Focus NFe (plano Solo) e cadastrar a empresa no painel: CNPJ, razão social, endereço, inscrição
   estadual, regime tributário, **certificado digital A1** (.pfx e senha) e a série/numeração da próxima NF-e.
   Habilitar NF-e para a empresa.
2. Copiar os tokens da empresa (homologação e produção são diferentes).
3. No `.env` da VPS:
   ```
   FOCUS_NFE_ENV=homologacao
   FOCUS_NFE_TOKEN=<token de homologação>
   FOCUS_NFE_WEBHOOK_TOKEN=<texto longo aleatório, ex.: openssl rand -hex 24>
   ```
   Depois `docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d`.
4. /admin › Configurações › **Fiscal**, card Nota fiscal: preencher CNPJ, UF e as regras combinadas com o contador
   (CFOP dentro e fora do estado, CSOSN/CST do ICMS, CST de PIS e COFINS, origem padrão, informações
   complementares) e clicar em **Cadastrar aviso (webhook) na Focus**.
5. /admin › Produtos: preencher o **NCM** (8 dígitos) de cada SKU e, se for importado, a origem.
6. Testar algumas notas em homologação. Depois trocar `FOCUS_NFE_ENV=producao` e o token de produção, reiniciar e
   cadastrar o aviso de novo (o de produção é separado).

Endereço do aviso: `https://store.petvilaclub.com.br/api/v1/fiscal/focusnfe/webhook/`. Ele só aceita chamadas com o
segredo `FOCUS_NFE_WEBHOOK_TOKEN` no cabeçalho Authorization e, mesmo assim, consulta a situação na API da Focus em
vez de confiar no corpo do aviso.

## Padrões (conferir com o contador)

| Campo | Padrão | Observação |
| --- | --- | --- |
| Natureza da operação | Venda de mercadoria | |
| CFOP dentro do estado | 5102 | 5405 se o produto tiver substituição tributária |
| CFOP para outro estado | 6108 | venda a não contribuinte (consumidor final) |
| CSOSN do ICMS | 102 | Simples Nacional sem permissão de crédito |
| CST PIS / COFINS | 49 / 49 | outras operações de saída |
| Origem | 0 | nacional; importados mudam no SKU |
| Frete | 0 | por conta do remetente |

Fora do Simples, vendas a consumidor final de outro estado podem exigir os campos do DIFAL. Isso ainda não está
implementado: avisar antes de mudar o regime.
