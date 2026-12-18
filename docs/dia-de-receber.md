# Dia de receber (assinaturas)

O assinante escolhe o dia do mês em que quer receber o box e a ração (mensal ou a cada 60 dias). A loja calcula
para trás, a partir desse dia:

```
postar até   = dia de receber − prazo do frete para o CEP (dias úteis; Melhor Envio ou frete de reserva)
preparo      = postar até − dias de preparo (box: curadoria e montagem; ração: separação)
cobrança     = preparo − folga do pagamento (cartão recusado, Pix pago mais tarde)
```

Dias úteis viram dias corridos com folga para o fim de semana (5 úteis = 7 corridos). O recuo é fixo por
assinatura, então a cobrança cai sempre no mesmo dia do mês.

## Asaas

- **Contratação:** a assinatura é criada no Asaas com `nextDueDate` = cobrança do primeiro ciclo alinhado. O
  cliente paga a 1ª mensalidade já no checkout (pela fatura ou QR Code), e ela vale para a primeira entrega. Daí
  em diante o Asaas repete o mesmo dia todo mês (ou a cada 2 meses na ração de 60 dias).
- **Troca do dia (Minha Vila ou /admin):** `nextDueDate` só vale para cobranças que o Asaas ainda não gerou (ele
  gera com até 40 dias de antecedência). Se a próxima cobrança já existe e está pendente, mudamos o vencimento
  dela (`POST /payments/{id}` com `dueDate`) e a assinatura passa a gerar as seguintes a partir do ciclo depois
  dela; se não existe, mudamos só o `nextDueDate`. Se o Asaas recusar, nada muda, o cliente vê o erro e abre um
  alerta no /admin.
- A nova cobrança fica a pelo menos `delivery_change_min_days` de hoje e a pelo menos 20 dias (40 no de 60 dias)
  da última paga, para não cobrar duas vezes em poucos dias.
- Pix Automático: mudar a data de cobrança pode exigir nova autorização. A troca abre um alerta para conferir.
- Retomar uma assinatura pausada volta alinhada ao dia escolhido.

## Onde fica

- Regras: `backend/apps/subscriptions/delivery_day.py`.
- Configuração: /admin › Configurações › Dia de receber (dias liberados de 1 a 28, prazos, simulação e agenda de
  despachos). Parâmetros `delivery_*` em `apps/core/services.py`.
- Ciclo: `Cycle.ship_on` (postar até) e `Cycle.expected_delivery_on`. Aparecem na Curadoria, na Expedição e na
  assinatura no /admin.
- Assinatura: `Subscription.delivery_day` e `delivery_transit_days` (prazo do frete na escolha).

## Limites conhecidos

- Ração quinzenal (14 dias) não tem dia do mês.
- Feriados não entram no cálculo (só fim de semana).
- Ração sob demanda: só a primeira entrega soma o prazo do fornecedor (`apps.purchasing.on_demand.extra_days_for`).
- Assinaturas antigas seguem sem dia até o cliente escolher um na Minha Vila. O app (mobile/) ainda não mostra a
  escolha: sem dia, vale a regra antiga (cobra no dia da contratação).
