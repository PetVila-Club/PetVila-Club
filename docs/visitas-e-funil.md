# Visitas e funil do site

Pedido do Felipe (22/12/2026): saber quantas pessoas entram, quantas põem no carrinho e quantas abandonam.

Tela: `/admin` › Visão geral › **Visitas e funil** (`/admin/funil`), para gestor, financeiro e atendimento.

## Como mede

- `frontend/src/components/SiteMetrics.tsx` observa rota, carrinho e conta; `lib/siteMetrics.ts` junta os passos e
  envia depois de 1,5 s para `POST /api/v1/site/visita/`, sem esperar resposta. Checkout e carrinho não foram alterados.
- A compra é reconhecida na chegada em `/pedido/:id?pagar=1` ou `/assinatura/confirmada`. O servidor só aceita
  pedido ou assinatura da própria conta, feitos nas últimas 24 h. "Pagou" vem do pedido real, não do navegador.
- Visita: até 30 minutos sem atividade, ou até chegar por outro link com UTM. Origem: UTM, depois o site anterior,
  depois o aplicativo.
- A loja é a página inicial (`/`). `/store`, `/planos` e `/q/` só redirecionam e não contam como página vista: quem
  entra por eles conta uma vez, no destino, com a origem do link mantida. Em "Páginas mais vistas", os registros antigos
  de `/` são da home institucional (até a troca de dezembro de 2026) e os de `/store`, da loja no endereço antigo.
- Funil: conta pessoas (navegadores). Quem chega a um passo conta nos anteriores.
- Carrinho abandonado: tem itens e está parado há mais de 1 hora, sem pedido da mesma conta depois.
- Ficam fora: robôs e navegadores que já entraram na loja com conta da equipe.

## Não atrapalha a loja

- O endpoint responde 204 mesmo com erro, desiste em 2 s se o banco estiver ocupado e tem limite de chamadas próprio.
- Para desligar sem deploy: Configurações › "Medição de visitas e funil do site" (`site_metrics_enabled`).

## Privacidade

Sem IP, sem parâmetros de URL, sem cookie de terceiros. Os registros saem depois de 13 meses (rotina diária). Cadastro
excluído ou anonimizado é desligado das visitas. `/privacidade` explica a medição e tem o botão "Não contar minhas
visitas", que também serve para o navegador da equipe.
