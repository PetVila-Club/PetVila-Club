# Meta Ads: Pixel e Conversions API

Mede quais anúncios do Facebook e do Instagram trazem compras na Store e assinaturas no Club. Tela no painel:
**Marketing › Campanhas › Meta Ads**.

**Tudo nasce desligado**, e cada chave é ligada à mão pelo Gestor nessa tela: medição de origem e conversões (a chave
geral), Pixel, Conversions API, renovações e catálogo. Com a chave geral desligada, a loja não guarda a origem de nenhuma
venda, nada vai para a Meta e o cliente não vê aviso de cookies. O painel de visitas e funil é outra medição, com chave
própria, e não muda.

## Como funciona

```
Navegador ── /api/v1/tracking/touch   → origem (UTMs) e resposta sobre cookies
          ── /api/v1/tracking/events  → produto visto, busca, carrinho, checkout
Servidor  ── pedido, assinatura, contato, cadastro e pagamento confirmado
                    │
             tracking.Event (o que aconteceu, com event_id único)
                    ├── Pixel, no navegador: mesmo nome e mesmo event_id
                    └── tracking.Delivery → serviço scheduler → Conversions API
```

- O código fica em `backend/apps/tracking`, `frontend/src/lib/marketing.ts` e `frontend/src/components/MarketingTracker.tsx`.
- `Event` não depende da Meta. GA4 e Google Ads entram depois como outro destino de `Delivery`; UTMs e `gclid` já são
  guardados. Nada do Google é enviado hoje.
- Quem processa o pagamento só grava no banco, em savepoint. A chamada à Meta é feita depois, pelo serviço de rotinas,
  a cada 30 segundos, em lotes de até 50. Meta fora do ar não atrasa nem derruba compra.
- O serviço de rotinas também roda a rotina geral de hora em hora; enquanto ela roda, os envios esperam na fila.
- O navegador diz só o que aconteceu. Nome, código e preço saem do banco. Compra, assinatura, contato e cadastro nem são
  aceitos do navegador: só o servidor registra. Alguém mal-intencionado consegue, no máximo, simular a própria navegação.

## Mapa de eventos

| Evento | Quando | Quem registra | Valor |
| --- | --- | --- | --- |
| PageView | cada página da loja (também sem recarregar) | só Pixel | não |
| ViewContent | página do produto; `/club` com os planos | navegador | preço (produto) |
| Search | busca com 2 letras ou mais; e-mail, telefone e CPF digitados são ignorados | navegador | não |
| AddToCart | botões "Adicionar ao carrinho" e "Comprar" | navegador | preço × quantidade |
| InitiateCheckout | `/checkout` e `/assinar/<box>` | navegador | soma dos itens (loja) |
| AddPaymentInfo | cobrança criada (meio escolhido, ainda não paga) | servidor | total |
| Purchase | pagamento confirmado pelo Asaas: pedido ou 1ª cobrança da assinatura | servidor | valor pago |
| Subscribe | 1ª cobrança paga de um box do Club | servidor | nenhum, de propósito |
| Lead | convite da campanha, "Faça parte da Vila", lista de espera | servidor | não |
| CompleteRegistration | e-mail confirmado ou conta criada no checkout | servidor | não |
| SubscriptionRenewal | renovação paga; só é enviada se ligada no painel | servidor | valor pago |

Regras que importam para ler os números:

- **Subscribe vai sem valor** porque a mesma cobrança já é um Purchase. Somar os dois contaria a receita duas vezes.
- **Renovação nunca é Purchase nem assinante novo.**
- Ração recorrente: a 1ª cobrança é Purchase da Store (`subscription_initial`), sem Subscribe, que é só do Club.
- O valor é o confirmado pelo Asaas, com frete e desconto. Pedido pago só com crédito da loja não vira Purchase.
- Pix ou boleto pendente, cartão recusado, pedido cancelado e assinatura não paga não geram Purchase.
- Estorno e cancelamento: ver a seção seguinte.
- Diferença de troca de box não é enviada.
- Compras feitas com conta da equipe ficam de fora (exceto no modo Teste).
- Recarregar a página ou voltar nela em 30 minutos não repete ViewContent, Search e InitiateCheckout.

Parâmetros próprios: `business_vertical` (`store`/`club`), `purchase_type` (`one_time`, `subscription_initial`,
`subscription_renewal`), `plan_id`, `plan_name`, `subscription_period`, `product_id`, `sku`, `order_id`.

`content_ids` usa `pv-<número interno do SKU>`, igual ao catálogo, e não muda se o código do SKU for editado. Planos usam
`club-<código>` e não estão no catálogo; a Meta pode avisar que esses itens não têm correspondência.

### Cancelamentos e estornos

| Situação | O que vai para a Meta | Painel |
| --- | --- | --- |
| Cancelado antes do envio | nada (sai da fila e do Pixel) | não conta |
| Estornado por inteiro ou contestado antes do envio | nada | receita líquida zero |
| Estorno parcial antes do envio | Purchase com o valor que ficou com a loja | líquido descontado |
| Estorno (total ou parcial) depois do envio | nada muda na Meta | líquido descontado; total também sai da contagem de vendas |
| Assinatura cancelada sem estorno | o Purchase continua; o Subscribe só não vai se ainda não saiu | a venda conta, com "já canceladas" ao lado |
| Renovação | nunca Purchase; evento próprio, se ligado | linha separada da primeira mensalidade |

**Limitação da Meta.** Não encontramos na documentação oficial um meio de retirar, corrigir ou reduzir um evento de compra
do site já aceito. Há textos de terceiros sugerindo Purchase com valor negativo, mas eles se contradizem e um segundo
evento não apaga o primeiro. Por isso não enviamos compra negativa nem evento artificial. Os números da Meta ficam brutos;
**para decidir verba, use a "Receita líquida" por campanha do nosso painel.** Os envios saem em até 1 minuto, então quase
todo estorno acontece depois deles.

A "Receita das vendas do período" soma as cobranças pagas no período menos os estornos delas, mesmo posteriores. O DRE
desconta o estorno no mês em que ele aconteceu, por isso os dois podem diferir.

### event_id e contagem dupla

| Evento | event_id |
| --- | --- |
| Compra | `pv.purchase.order.<id>` ou `pv.purchase.subscription.<id>` |
| Assinatura | `pv.subscribe.<id>` |
| Meio de pagamento | `pv.payinfo.order.<id>` ou `pv.payinfo.subscription.<id>` |
| Cadastro, contato | `pv.registration.<id>`, `pv.lead.<tipo>.<id>` |
| Navegação | `pv.web.<uuid>` |

O `event_id` é único no banco: webhook repetido, conciliação e clique duplo não criam outro. O Pixel usa o mesmo código e
só dispara depois de reservar o evento no servidor, então duas abas abertas não disparam duas vezes. A Meta junta as
cópias por 48 horas; se o servidor não conseguir enviar em 47 horas depois do Pixel, desiste.

## Consentimento e dados pessoais

- O aviso de cookies só aparece com a integração ligada. Aceitar e recusar têm o mesmo destaque; ele não aparece no
  checkout nem nas páginas de pagamento. A escolha pode ser trocada em Privacidade › Cookies de marketing.
- **Sem aceite não há Pixel nem Conversions API**, e nenhum evento é gravado.
- Quem ainda não respondeu: só a campanha do link, o site de origem e a página de entrada, como dado próprio da loja, sem
  identificador de anúncio, IP ou navegador. Quem recusou ou escolheu "Não contar minhas visitas": nada.
- Retirar o aceite interrompe tudo, apaga os identificadores, a origem do navegador e os cookies `_fbp`/`_fbc`, e cancela o
  que estava na fila, inclusive um lote que já estivesse saindo. Vale mesmo com a medição desligada. O pedido já feito
  guarda só o canal e a campanha.
- Vai para a Meta: e-mail, celular, país e código interno com SHA-256; IP, navegador, `fbp` e `fbc`; dados do evento.
  Não vão: nome, CPF, endereço, dados do cartão, dados do cão.
- O Pixel não carrega no painel, na Minha Vila nem nas páginas com link secreto (senha e confirmação de e-mail).
- Retenção: dados do envio somem quando a Meta recebe; IP, navegador e identificadores da compra, 30 dias; `gclid` e
  navegador que não volta, 90 dias; eventos de navegação, 90 dias; conversões enviadas, 13 meses; com o pedido
  ficam o canal e a campanha, e o código do navegador sai em 13 meses. Excluir ou
  anonimizar um cliente apaga tudo o que o ligava a isso.
- O texto da Política de privacidade foi aprovado pelo jurídico em 28/12/2026. Mudou o que é coletado ou enviado? Volta para revisão.

## Configuração

| Variável | Para quê |
| --- | --- |
| `META_PIXEL_ID` | ID do conjunto de dados (Pixel) |
| `META_CAPI_ACCESS_TOKEN` | token da Conversions API |
| `META_TEST_EVENT_CODE` | código da aba Eventos de teste; só é lido no modo Teste |
| `META_GRAPH_VERSION` | versão da Graph API; vazia = `v27.0` |
| `META_TIMEOUT_SECONDS` | espera máxima por resposta (padrão 10; não está no docker-compose) |
| `TRACKING_ENCRYPTION_KEY` | cifra o token salvo pelo painel; vazia = `DJANGO_SECRET_KEY` |

Todas são opcionais: ID, token e código também podem ser preenchidos no painel (só o papel Gestor). A variável de
ambiente vale mais. O token salvo pelo painel fica cifrado no banco; a API do painel devolve só os 4 últimos caracteres,
e a auditoria registra apenas que ele mudou. Chaves de agente não alteram esta área.

## Teste e Produção

O conjunto de dados é um só. Por isso o modo Teste restringe **quem** envia, e o código de teste restringe **como**:

| | Teste | Produção |
| --- | --- | --- |
| Quem envia | só navegadores abertos pelo link de teste | visitantes que aceitarem os cookies |
| Código de teste | obrigatório em todo envio do servidor | nunca é lido nem enviado |
| Exige | nada | Asaas em produção |

Segundo a Meta, **eventos com código de teste não são descartados**: também entram no conjunto de dados. E o Pixel, no
navegador, não leva esse código. Por isso: valide antes de começar as campanhas, com o mínimo de compras, e anote as datas.
Para separação total, use um segundo conjunto de dados na validação e troque o ID e o token no passo 10.

## Guia pós-deploy (para o fundador)

Faça na ordem. Se um passo falhar, pare nele: a loja segue vendendo normalmente. Ligar nunca envia o passado.

**Antes de começar:** texto da Política de privacidade aprovado pelo jurídico; campanhas ainda pausadas; duas abas abertas,
a tela Meta Ads do painel e o [Gerenciador de Eventos](https://business.facebook.com/events_manager2) em *Eventos de teste*.

1. **Dados da Meta.** Marketing › Campanhas › Meta Ads › Configuração. Preencha ID do Pixel, token e código de teste. Salve.
   *Certo quando:* o campo do token mostra "Salvo, termina em …".
2. **Modo Teste.** Ambiente "Teste". Marque a medição interna, o Pixel e a Conversions API. Salve.
   *Certo quando:* a tela avisa que só o link de teste envia eventos.
3. **Conexão.** Clique em **Testar conexão**. *Certo quando:* "A Meta recebeu o evento de teste" e `PetVilaTeste` aparece em
   Eventos de teste.
4. **Sem consentimento, nada sai.** Numa janela anônima, abra a loja sem o link de teste: não pode aparecer aviso de cookies.
   Feche-a, abra outra, use o **link de teste**, clique em **Recusar** e navegue. *Certo quando:* nada aparece na Meta.
5. **Eventos.** Feche a janela anônima, abra outra com o link de teste, clique em **Aceitar** e faça uma vez cada: abra um produto,
   busque, ponha no carrinho, abra o checkout e abra `/club`. *Certo quando:* PageView, ViewContent, Search, AddToCart e
   InitiateCheckout aparecem. PageView vem só do Navegador; os outros, de Navegador e Servidor.
6. **Uma compra e uma assinatura.** No mesmo navegador, compre o item mais barato por Pix e confira:
   - antes de pagar: AddPaymentInfo e **nenhum** Purchase;
   - depois de pagar, com a página aberta: **um** Purchase com o valor pago, vindo de Navegador e Servidor e marcado como
     desduplicado; atualizar a página não cria outro;
   - depois, assine um box: **um** Purchase com valor e **um** Subscribe sem valor.

   Prefira uma conta de loja da equipe: assim essas compras não entram nos indicadores do painel. Ao terminar, cancele a
   assinatura e estorne as duas cobranças pelo painel. A Meta não desconta esses estornos: anote data e valor.
7. **Catálogo no ar.** Na mesma tela, em Catálogo, resolva a lista "Ver quais" (fotos, marcas) e clique em
   **Publicar catálogo**. Copie o endereço e não o divulgue. Se ele vazar, use **Gerar outro endereço**.
8. **Gerenciador de Comércio.** [Abra o Gerenciador](https://business.facebook.com/commerce), crie um catálogo de
   comércio eletrônico e, em Fontes de dados, adicione um **feed programado** com o endereço copiado. Frequência: **de hora
   em hora**, moeda BRL, sem usuário e senha. Ligue o catálogo ao mesmo Pixel.
9. **Conferir os produtos.** *Certo quando:* a quantidade aceita é igual aos "itens prontos" do painel; não há planos do Club
   nem produto exclusivo do box ou de membros; e, em 5 itens (uma ração com vários pesos, um com promoção, um esgotado), o
   link abre na variante certa, com o mesmo preço e disponibilidade.
10. **Produção.** Só com os passos 1 a 6 certos. Mude o ambiente para **Produção**, salve e teste a conexão de novo. O que
    sobrou de teste na fila é descartado e o código de teste deixa de ser usado; pode apagá-lo. Numa janela anônima, sem link
    de teste, confira que o aviso de cookies aparece. No dia seguinte, veja se há falhas no painel e só então ligue as
    campanhas.

**Se algo der errado:** desmarque "Medição de origem e conversões" e salve. Para tudo na hora, sem mexer nas vendas.

## Problemas comuns

| Sinal no painel | O que fazer |
| --- | --- |
| "A Meta recusou o token" e alerta | gerar outro token e salvar; a fila continua sozinha |
| Falha em um evento | ler a resposta da Meta no histórico; depois de corrigir, selecionar e **Reenviar** (até 6 dias) |
| Fila parada | conferir o container `scheduler` |
| "O token salvo não pode mais ser lido" | a chave do servidor mudou; colar o token de novo |

A Meta rejeita o lote inteiro se um evento tiver mais de 7 dias, por isso a fila desiste com 6 dias e meio. O que a Meta
já recebeu nunca é reenviado.

## Desligar e voltar atrás

Do mais leve ao mais completo; nenhum afeta pedidos, pagamentos ou assinaturas:

1. **Pixel e Conversions API:** desmarcar no painel. Quem já está com a loja aberta para ao recarregar; o servidor recusa
   eventos novos na hora.
2. **Medição de origem e conversões** (chave geral, na mesma tela): desliga também o registro interno.
3. **Reverter o merge.** As tabelas `tracking_*` são novas e nenhuma tabela existente mudou, então o código anterior
   funciona com elas no banco; só a exclusão de clientes, pedidos e assinaturas com origem registrada passa a esbarrar
   nelas. Se for ficar na versão antiga, rode antes `python manage.py migrate tracking zero` com a versão nova.

## Publicação e impacto na VPS

- A migração `tracking.0001` só cria cinco tabelas novas, vazias. Nenhuma tabela existente muda. Ensaiada em cima do banco da
  versão atual: menos de 2 segundos, e a versão atual do código roda normalmente com as tabelas novas (volta sem restauração).
- O deploy faz backup do banco e das fotos antes (`/opt/petvila/backups/pre-deploy-<sha>-*`) e volta o código sozinho se a loja
  não responder. O banco não é restaurado sozinho, e aqui não precisa ser.
- Com tudo desligado: uma consulta curta a mais por pedido, assinatura, cadastro e contato, e uma por página aberta pelo
  cliente (a loja pergunta se a medição está ligada). O scheduler olha a fila a cada 30 segundos.
- Medido com 300 mil eventos: rodada do scheduler em 2 ms, limpeza de hora em hora em menos de 50 ms, painel de 90 dias em 0,2 s.

## Catálogo

`/api/v1/tracking/catalog/meta.csv?key=…`, desligado até clicar em **Publicar catálogo**. É gerado na hora; a Meta vê uma
mudança de preço ou estoque na leitura seguinte, por isso a frequência de hora em hora.

- **Um item por variante** (peso, tamanho, sabor), com `id` igual ao `content_ids` do Pixel e da Conversions API e agrupado
  por `item_group_id`.
- **Link da variante:** `/loja/<produto>?sku=<número>` abre a página já nela, mesmo esgotada, e o ViewContent sai com o mesmo
  código. Se a variante deixar de existir, abre a primeira à venda.
- **Preço:** o de quem não é membro, com a promoção em `sale_price`. É o mesmo que o visitante vê na página.
- **Disponibilidade:** a mesma regra do botão Comprar. Sob encomenda vale a confirmação do fornecedor, não o saldo; marcado
  como Inativo sai do arquivo. A loja não anuncia "encomenda" e o arquivo também não.
- **Variação:** peso e tamanho vão em `size`; sabor, cor e outras, em `additional_variant_attribute`.
- **Ficam fora:** exclusivos do box ou de membros, inativos, sem preço, categoria escondida, Originals enquanto desligados e
  itens sem foto. Esgotado continua, como indisponível: a Meta não o mostra em anúncio.
- **Fotos:** a Meta pede JPG ou PNG com pelo menos 500 × 500. O painel lista as que não atendem.
- **Endereço secreto:** a chave só dá acesso a dados que já são públicos na loja, e aparece no log de acesso da VPS. **Gerar outro endereço** invalida o atual.

Os **planos do Club não entram**. A política comercial da Meta proíbe assinaturas digitais e não deixa claro o caso de
caixa física por assinatura. Confirme a elegibilidade no Gerenciador de Comércio antes de incluir. Anúncios do Club
funcionam sem catálogo.

## Referências

Conferido em 26/12/2026. O site de desenvolvedores da Meta não abria no ambiente usado; as regras vieram dos resultados de
busca dessas páginas e do SDK oficial `facebook-business` 27.0.2.

- [Versões da Graph API](https://developers.facebook.com/documentation/development/graph-api/changelog)
- [Parâmetros do cliente e hash](https://developers.facebook.com/documentation/ads-commerce/conversions-api/parameters/customer-information-parameters)
- [Uso da API e código de teste](https://developers.facebook.com/documentation/ads-commerce/conversions-api/using-the-api)
- [Políticas comerciais](https://www.facebook.com/policies_center/commerce)
- [Variantes no catálogo](https://developers.facebook.com/documentation/ads-commerce/catalog/guides/product-variants) e
  [campos do catálogo](https://developers.facebook.com/documentation/ads-commerce/commerce-platform/catalog/fields)
- Estorno, fontes de terceiros que se contradizem: [taggingdocs](https://taggingdocs.com/server-side/advanced/conversion-adjustments/),
  [PartialLeads](https://partialleads.com/why-refunds-inflate-attributed-revenue),
  [metricuno](https://www.metricuno.com/refund-clawback-poas-signal-meta-capi)
