# E-mails transacionais da loja

A loja envia avisos automáticos por e-mail. Eles fazem parte da execução do contrato (pedido, assinatura, acesso),
então vão para todo cliente, independentemente do opt-in de marketing.

## O que é enviado

| Aviso | Quando |
|---|---|
| Boas-vindas | Cadastro na loja |
| Recuperação de senha | "Esqueci minha senha" em /entrar (link vale 2 h, uso único, não fica salvo no banco) |
| Pedido confirmado | Pagamento do pedido avulso aprovado (itens, total, endereço) |
| Pedido cancelado | Pedido expirou ou a cobrança foi cancelada sem pagamento |
| Assinatura ativada | Primeiro pagamento de uma assinatura (box ou ração) aprovado |
| Mensalidade confirmada | Demais pagamentos da assinatura |
| Cobrança não aprovada | Cobrança da assinatura vencida/recusada (com link do Asaas para pagar) |
| Saiu para entrega | Expedição marcada como enviada (com transportadora e rastreio) |
| Cancelamento registrado | Cliente cancela a assinatura (imediato ou no fim da fidelidade) |

Cada aviso vira uma linha em **E-mails enviados** no painel Django (/painel/). Nada é enviado duas vezes para o mesmo
evento. Se o provedor falhar, o fluxo de origem (pagamento, expedição) segue normalmente e a rotina horária
(`run_daily_jobs`) tenta de novo por até 3 dias. Os modelos ficam em `backend/templates/emails/`.

## Provedor: Resend

Envio pela API HTTPS do Resend (não depende de SMTP liberado na VPS). Plano grátis: 3.000 e-mails/mês e 100/dia;
o Pro custa US$ 20/mês para 50 mil. Para usar outro provedor (Brevo, Amazon SES), deixe `RESEND_API_KEY` vazio e
preencha `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_HOST_USER` e `EMAIL_HOST_PASSWORD` (SMTP).

Sem chave nenhuma, os e-mails só aparecem no log do backend (desenvolvimento).

## Configuração (uma vez)

1. Crie a conta em https://resend.com e vá em **Domains > Add Domain**: `petvilaclub.com.br`, região **São Paulo (sa-east-1)**.
2. O Resend mostra 3 registros. Na GoDaddy (Meu Domínio > petvilaclub.com.br > DNS > **Adicionar novo registro**),
   crie cada um **como novo**, copiando nome e valor do painel do Resend:
   - `TXT` nome `resend._domainkey` (DKIM)
   - `MX` nome `send`, prioridade 10 (retorno de bounces)
   - `TXT` nome `send`, valor `v=spf1 include:amazonses.com ~all` (SPF)
   - Recomendado: `TXT` nome `_dmarc`, valor `v=DMARC1; p=none;` (só se ainda não existir um `_dmarc`)

   São todos subdomínios novos. **Não altere nem apague nenhum registro existente** (o e-mail Microsoft 365 fica no
   petvilaclub.com e não é afetado).
3. Volte ao Resend e clique em **Verify DNS Records** (costuma levar de minutos a 1 h).
4. **API Keys > Create API Key**, permissão *Sending access*, domínio `petvilaclub.com.br`. Copie a chave (`re_...`).
5. Na VPS, acrescente ao `.env`:

   ```bash
   ssh root@179.66.132.64
   cd /opt/petvila
   cat >> .env <<'ENV'
   RESEND_API_KEY=re_COLE_AQUI
   EMAIL_FROM=PetVila Club <nao-responda@petvilaclub.com.br>
   EMAIL_REPLY_TO=contato@petvilaclub.com
   ENV
   docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d
   ```

6. Confira: `curl -s https://store.petvilaclub.com.br/api/health/` deve mostrar `"email_provider": "resend"`.
   Depois use **Esqueci minha senha** na loja com o seu e-mail.
