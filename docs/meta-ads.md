# Meta Ads: Pixel e Conversions API

Mede quais anúncios do Facebook e do Instagram trazem compras na Store e assinaturas no Club. Tela no painel:
**Marketing › Campanhas › Meta Ads**. A integração nasce desligada: sem ligar no painel, nada vai para a Meta e o
cliente não vê aviso de cookies.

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
- O navegador diz só o que aconteceu. Nome, código e preço saem do banco: ninguém forja uma compra ou um valor.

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
- Pix ou boleto pendente, cartão recusado, pedido cancelado e assinatura não paga não geram Purchase. Estorno ou
  cancelamento antes do envio tira o evento da fila. Estorno depois do envio não é avisado à Meta.
- Diferença de troca de box não é enviada.
- Compras feitas com conta da equipe ficam de fora (exceto no modo Teste).
- Recarregar a página ou voltar nela em 30 minutos não repete ViewContent, Search e InitiateCheckout.

Parâmetros próprios: `business_vertical` (`store`/`club`), `purchase_type` (`one_time`, `subscription_initial`,
`subscription_renewal`), `plan_id`, `plan_name`, `subscription_period`, `product_id`, `sku`, `order_id`.

`content_ids` usa `pv-<número interno do SKU>`, igual ao catálogo, e não muda se o código do SKU for editado. Planos usam
`club-<código>` e não estão no catálogo; a Meta pode avisar que esses itens não têm correspondência.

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
- **Sem aceite não há Pixel nem Conversions API.** As UTMs ficam guardadas como dado próprio da loja, sem identificador
  de anúncio, IP ou navegador, e quem escolheu "Não contar minhas visitas" nem isso.
- Retirar o aceite apaga os identificadores, os cookies `_fbp`/`_fbc` e cancela o que estava na fila.
- Vai para a Meta: e-mail, celular, país e código interno com SHA-256; IP, navegador, `fbp` e `fbc`; dados do evento.
  Não vão: nome, CPF, endereço, dados do cartão, dados do cão.
- O Pixel não carrega no painel, na Minha Vila nem nas páginas com link secreto (senha e confirmação de e-mail).
- Retenção: dados do envio somem quando a Meta recebe; IP, navegador e identificadores da compra, 30 dias; `gclid` e
  navegador que não volta, 90 dias; eventos de navegação, 90 dias; conversões sem dados pessoais, 13 meses. Excluir ou
  anonimizar um cliente apaga tudo o que o ligava a isso.
- O texto da Política de privacidade **precisa de validação jurídica** antes de ligar em produção.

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

## Ativação

O conjunto de dados é um só, para teste e produção. Por isso o modo Teste restringe **quem** envia, e o código de teste
restringe **como**:

| | Teste | Produção |
| --- | --- | --- |
| Quem envia | só navegadores abertos pelo link de teste | visitantes que aceitarem os cookies |
| Código de teste | obrigatório em todo envio do servidor | nunca é lido nem enviado |
| Exige | nada | Asaas em produção |

Atenção: segundo a Meta, **eventos com código de teste não são descartados**; eles também entram no conjunto de dados.
E o Pixel, no navegador, não leva esse código. Valide antes de começar as campanhas, com poucas compras, e anote as datas.
Se quiser separação total, use um segundo conjunto de dados durante a validação e troque o ID e o token ao ir para Produção.

1. Informe ID, token e código de teste (painel ou `.env` da VPS). Se for no `.env`, recrie os containers `backend` e
   `scheduler`.
2. No painel, modo **Teste**, ligue Pixel e Conversions API, salve e clique em **Testar conexão**.
3. Abra o link de teste mostrado na tela, aceite os cookies e siga o checklist abaixo com o Gerenciador de Eventos aberto.
4. Com tudo certo e o texto de privacidade validado, mude para **Produção** e teste a conexão de novo. O que sobrou de
   teste na fila é descartado.
5. Confira no dia seguinte: falhas no painel, qualidade da correspondência e eventos desduplicados na Meta.

Ligar não envia o passado. Só eventos novos entram na fila.

### Checklist de validação

- [ ] Cliente comum, sem link de teste, não vê aviso nem carrega `fbevents.js`
- [ ] Antes de aceitar, nada aparece em Eventos de teste; recusar mantém assim
- [ ] PageView ao navegar por Store e Club, uma vez por página
- [ ] ViewContent, Search, AddToCart e InitiateCheckout com `content_ids` e valor certos
- [ ] Pix pendente: AddPaymentInfo, sem Purchase
- [ ] Pix pago: um Purchase, com o valor pago, recebido de Navegador e Servidor e marcado como desduplicado
- [ ] Recarregar a página do pedido não repete o Purchase
- [ ] Cartão aprovado: Purchase; recusado: nenhum
- [ ] 1ª assinatura: Purchase com valor e Subscribe sem valor, `business_vertical` = `club`
- [ ] Renovação: nenhum Purchase novo
- [ ] Contato e cadastro: Lead e CompleteRegistration
- [ ] Painel: enviados sobem, falhas em zero, histórico com a referência do pedido
- [ ] Depois de mudar para Produção: nada novo em Eventos de teste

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

1. **Painel:** desmarcar Pixel e Conversions API. O Pixel para na próxima página que o cliente abrir ou recarregar.
2. **Configurações › Meta Ads: medir origem e conversões:** desliga até o registro interno.
3. **Reverter o merge.** As tabelas `tracking_*` são novas e nenhuma tabela existente mudou, então o código anterior
   funciona com elas no banco; só a exclusão de clientes, pedidos e assinaturas com origem registrada passa a esbarrar
   nelas. Se for ficar na versão antiga, rode antes `python manage.py migrate tracking zero` com a versão nova.

## Catálogo

`/api/v1/tracking/catalog/meta.csv?key=…`, desligado até clicar em **Publicar catálogo**. É gerado na hora, com o preço e
o estoque da loja; a Meta lê na frequência definida no Gerenciador de Comércio. Itens sem foto ficam de fora e o painel
lista o que falta. Produtos exclusivos de membros ou do box não entram.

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
