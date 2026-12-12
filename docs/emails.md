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
2. Use **Manual setup** (não o Auto configure: ele propôs mexer em `@` e `www`, que são do site). Na GoDaddy
   (Meu Domínio > petvilaclub.com.br > DNS > **Adicionar novo registro**), crie **como novo** cada registro que o
   Resend mostrar, copiando tipo, nome e valor. Em 03/12/2026 foram: `TXT resend._domainkey` (DKIM) e os `CNAME`
   `rsend` e `send` (SPF/retorno). **Não altere nem apague nenhum registro existente** (o e-mail Microsoft 365 fica
   no petvilaclub.com e não é afetado).
3. Volte ao Resend e clique em **Verify DNS Records** (costuma levar de minutos a 1 h).
4. **API Keys > Create API Key**, permissão *Sending access*, domínio `petvilaclub.com.br`. Copie a chave (`re_...`).
5. Na VPS, acrescente ao `.env`:

   ```bash
   ssh root@179.66.132.64
   cd /opt/petvila
   cat >> .env <<'ENV'
   RESEND_API_KEY=re_COLE_AQUI
   EMAIL_FROM=PetVila Club <nao-responda@petvilaclub.com.br>
   ENV
   docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d
   ```

6. Confira: `curl -s https://store.petvilaclub.com.br/api/health/` deve mostrar `"email_provider": "resend"`.
   Depois use **Esqueci minha senha** na loja com o seu e-mail.

## Para onde vai a resposta do cliente

O remetente é sempre `nao-responda@petvilaclub.com.br` (domínio verificado no Resend, sem caixa de entrada).
A resposta (reply-to) e o e-mail do rodapé de cada aviso saem do departamento responsável pelo assunto, configurado em
**/admin → Configurações → E-mails de contato** (ver [contatos.md](contatos.md)). `EMAIL_REPLY_TO` no `.env` só é usado
se o endereço de um departamento estiver vazio, o que não acontece com o padrão.

## Visual dos e-mails (/admin → Marketing → E-mails → aba Visual)

Todos os avisos usam o mesmo layout (`backend/templates/emails/base.html`): faixa do topo com logo e ilustração,
título, texto, quadros de resumo, botão, assinatura e rodapé com frase, redes e linha da empresa.
O gestor escolhe logo (versões da marca ou um PNG próprio), tamanho do logo, ilustração, 10 cores, assinatura,
frase do rodapé, Instagram/TikTok/WhatsApp e a linha da empresa, com prévia de qualquer aviso no computador e no celular
e teste para o próprio e-mail. No banco (`EmailBrand.options`) fica só o que difere do padrão (`apps/notifications/brand.py`).
As imagens da marca ficam em `frontend/public/img/email/` e são carregadas pelo endereço da loja (`FRONTEND_URL`),
então precisam estar publicadas antes de aparecerem nos e-mails.
