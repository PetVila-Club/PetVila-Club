# Campanhas com QR Code, leads e atribuição

Pedido do Felipe (14/12/2026) para a ativação presencial com placa de QR Code.

## Onde fica

`/admin` › Marketing › **Campanhas e cupons**:

- **Campanhas**: cada campanha ganha um código curto e os botões **QR Code** e **Relatório**.
- **Leads**: todos os contatos deixados no convite, com filtro por campanha e situação, ações em lote
  (marcar contatado, brinde entregue) e exportação CSV.

## Como funciona

1. O QR impresso aponta para `store.petvilaclub.com.br/q/<código>`. A loja chama
   `POST /api/v1/marketing/qr/<código>/`, que registra a **leitura** e devolve o destino com as UTMs
   (`utm_source=<canal>&utm_medium=qr&utm_campaign=<utm>`). Trocar o destino depois não invalida a placa.
2. Quem chega por um link com `utm_campaign` (bio, post, WhatsApp) registra **visita** em `POST /marketing/visit/`.
3. O navegador guarda um id aleatório (`pv.vid`) e a campanha por 30 dias (último toque). A loja envia
   `X-PV-Ref: <visitante>.<utm_campaign>` em todas as chamadas. Cadastro, checkout rápido, pedido da loja e
   assinatura gravam uma **conversão** (`apps/marketing/models.py: Conversion`).
4. O **convite** (canto da tela, depois de 4 s, fecha com um toque e não volta) pede nome, WhatsApp e e-mail.
   Aceite do Aviso de Privacidade é obrigatório; ofertas por e-mail e por WhatsApp são opt-ins separados e
   desmarcados. O lead recebe o cupom na tela e por e-mail (aviso "Convite da campanha", editável em Marketing ›
   E-mails).
5. **Desconto na assinatura** (decisão do Felipe, 14/12/2026): quem chega pela campanha ganha X% na mensalidade
   do box, configurável por campanha (padrão: enquanto durar a assinatura). É uma exceção à regra "assinatura sem
   cupom", válida só para a campanha. Vale para quem tem visita registrada com o mesmo id do navegador ou deixou o
   contato com o mesmo e-mail, e que ainda não teve box. Campanha pausada, encerrada ou vencida não dá desconto.
   Com prazo (ex.: só o 1º box), a recorrência no Asaas volta ao preço cheio sozinha (`SubscriptionPromo`).
6. **Relatório**: leituras, visitas, pessoas, leads, cadastros, compras/assinaturas, vendas e leads que não
   compraram. Um lead conta como "comprou" quando o cliente com o mesmo e-mail pagou pedido ou assinatura depois
   de deixar o contato.

## LGPD

- O texto aceito e a versão ficam gravados no lead (`consent_text`, `consent_version`, `consented_at`, IP).
- A equipe só registra saída do opt-in, nunca liga.
- Excluir ou anonimizar o cliente em Clientes apaga também os leads dele (mesmo cliente ou mesmo e-mail).
  O gestor pode excluir um lead avulso na tela do lead.

## Pixel

A loja não tem Meta Pixel nem TikTok Pixel. A LP (Astro) tem suporte a GA4 e Meta Pixel atrás do banner de
cookies, ligado só se `PUBLIC_GA4_ID` / `PUBLIC_META_PIXEL_ID` estiverem definidos na Vercel.
