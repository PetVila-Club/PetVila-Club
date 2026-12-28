# Melhor Envio: frete, etiqueta e rastreio

A loja cota o frete no checkout pelo Melhor Envio, compra e imprime a etiqueta no /admin e acompanha o rastreio
pelo webhook. Sandbox e produção são contas e aplicativos separados no Melhor Envio.

## O que faz

- **Checkout da loja**: com "Frete pelo Melhor Envio no checkout" ligado (/admin › Configurações › Parâmetros), o
  cliente vê as transportadoras com preço e prazo (prazo da transportadora + dias de separação). A mais barata vem
  marcada. Frete grátis pelas regras de /admin › Configurações › Frete (ex.: frete cotado até R$ 15 sai grátis; também
  por valor do pedido, CEP, só membros e período; ver docs/frete-gratis.md). Se o Melhor Envio
  não responder, vale o frete de reserva (valor e prazo únicos em Configurações › Frete) e abre um alerta.
- **Expedição** (/admin › Expedição, depois da conferência): "Comprar etiqueta" com o serviço escolhido pelo cliente
  (dá para trocar), pago com o saldo da carteira do Melhor Envio. Se parar no meio (ex.: sem saldo), repetir continua
  de onde parou sem criar outra etiqueta. Depois: imprimir, atualizar rastreio ou cancelar (com motivo).
- **NF-e** (decisão de 09/12/2026): em produção a etiqueta só sai com a chave da NF-e autorizada registrada no
  documento fiscal da expedição. No sandbox sai com declaração de conteúdo.
- **Rastreio**: o webhook atualiza a expedição. Na postagem, o envio é confirmado sozinho (baixa de estoque e e-mail
  ao cliente); na entrega, marca como entregue. Problemas de entrega viram alerta. A rotina diária renova o token e
  consulta etiquetas em aberto caso algum aviso se perca.
- Ração todo mês também é cotada pelo Melhor Envio (menor preço final, valor fixado na contratação). Boxes do Club têm
  frete grátis; as etiquetas deles também podem ser compradas pelo Melhor Envio na expedição.

## Configuração (uma vez por ambiente)

1. Criar a conta em https://sandbox.melhorenvio.com.br (teste) ou https://melhorenvio.com.br (produção).
2. No painel do Melhor Envio: Integrações › Área Dev. › Cadastrar aplicativo. Callback:
   `https://store.petvilaclub.com.br/api/v1/logistics/melhorenvio/callback/`
3. No mesmo aplicativo, "Novo Webhook": `https://store.petvilaclub.com.br/api/v1/logistics/melhorenvio/webhook/`
4. No `.env` da VPS: `MELHOR_ENVIO_ENV` (sandbox ou production), `MELHOR_ENVIO_CLIENT_ID`,
   `MELHOR_ENVIO_CLIENT_SECRET` e `MELHOR_ENVIO_CONTACT_EMAIL` (e-mail técnico exigido pelo Melhor Envio).
   Depois `docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d`.
5. No /admin › Configurações › Integrações: "Conectar conta do Melhor Envio" (autorizar na tela do Melhor Envio) e
   preencher o remetente (CNPJ, inscrição estadual, endereço de postagem).
6. Habilitar as transportadoras desejadas no painel do Melhor Envio e colocar saldo na carteira.
7. Ligar "Frete pelo Melhor Envio no checkout" em Parâmetros.

Loja avulsa: o frete usa a embalagem escolhida, com o peso bruto e as medidas externas dela, e a etiqueta só sai depois da
Conferência de expedição. Regras em `embalagens-e-expedicao.md`. Ração recorrente segue com peso e medidas de cada SKU (sem
eles, 300 g e 16×11×6 cm).
