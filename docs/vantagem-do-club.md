# Vantagem do Club (calculadora e economia no pedido)

Pedido do Felipe (18/12/2026): mostrar ao cliente, com a identidade da PetVila, quanto ele economiza sendo membro do
Club, inspirado (não copiado) na calculadora do clube de descontos da Petlove. Tudo sai da precificação real.

## Onde aparece na loja

- **Página do Club (`/planos#calculadora`)**: calculadora com uma régua de gasto mensal por departamento, pedidos por
  mês, cães em casa e box/modalidade. Mostra a economia por mês e em 12 meses, separada em preço de membro, frete
  grátis e produtos a mais no box, e a faixa "Sem o Club, só nestes produtos ficam R$ X na mesa".
- **Faixa do Club (home e loja)**: link "Calcular minha economia".
- **Página do produto**: o aviso do Club diz quanto o produto sai mais barato e leva para a calculadora.
- **Carrinho e checkout, quem não é membro**: a oferta do Club soma preço de membro **e** o frete que o Club deixaria
  de cobrar nesta entrega ("Você economiza R$ X já nesta compra").
- **Carrinho e checkout, membro**: caixa "Sendo da Vila, você economiza R$ X" (preço de membro + frete grátis do Club).

## A conta

- **Preço de membro**: por departamento, `(soma dos preços da loja − soma dos preços de membro) / soma dos preços da loja`
  dos produtos à venda. Produto sem preço de membro entra com 0%. Promoção não entra (acaba).
- **Frete**: só conta com regra de frete grátis ativa **"só membros do Club"** (Configurações › Frete). Valor por pedido:
  média do frete cotado dos pedidos pagos dos últimos 90 dias (com 5 ou mais), senão o valor fixo (vazio = frete de
  reserva). O limite "frete cotado até" da regra corta o valor.
- **Box** (desde 21/12/2026, decisão D5 do PDR de precificação): valor dos produtos do box no **preço público** regular
  (composição média, sem frete; o mesmo "Valor individual na loja" de Financeiro › Preço dos boxes › Vantagem comercial)
  menos a mensalidade da modalidade escolhida, vezes o número de cães. Só entra se for positivo. Se a comparação for
  parcial (produto exclusivo do box ou vaga sem preço), o box fica sem valor na calculadora.
- No pedido, o servidor reaplica as regras de frete grátis à mesma cotação com o "outro lado" (membro/não membro),
  sem chamar o Melhor Envio de novo (`apps/orders/delivery.price_for`). O quote devolve `club_advantage`.

## Configuração

`/admin › Campanhas e cupons › Vantagem do Club` (Gestor e Financeiro editam): liga/desliga, título e texto, base do
frete, gasto sugerido por departamento, máximo da régua, pedidos por mês, valor do box na conta, quantos produtos na
faixa e se mostra no carrinho/produto. A tela lista pontos de atenção (sem regra de frete de membro, departamento sem
preço de membro, box sem valor na loja). Parâmetro único `club_advantage`. API pública `GET /api/v1/club/advantage/`
com cache de 5 minutos.

Código: `backend/apps/backoffice/club_advantage.py`, `frontend/src/lib/clubAdvantage.ts`,
`frontend/src/components/ClubCalculator.tsx`, `frontend/src/admin/pages/ClubAdvantage.tsx`.
