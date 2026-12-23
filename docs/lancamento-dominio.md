# Lançamento: site único em petvilaclub.com.br, vagas do Club e CRM

> Depois do lançamento, a pedido do Felipe (23/12/2026), a loja virou a página inicial: `/` mostra a loja e `/store`
> redireciona para `/` com os parâmetros. A home institucional descrita abaixo saiu; a história da marca está em
> `/sobre` e o Club em `/club`. O Caddy não muda: `store…/` segue indo para `/store`, que leva à página inicial.

Runbook do PDR de pré-lançamento (18/12/2026). Nada aqui é feito sozinho pelo deploy: cada passo marcado
**[Felipe]** precisa da autorização dele. O merge do PR só publica o código; o site continua como está até a virada.

## 1. O que o merge muda (e o que não muda)

Vai ao ar com o merge (deploy automático):

- Loja em `store.petvilaclub.com.br`: home nova em `/`, a home antiga da loja em `/store`, `/club` (antigo
  `/planos`, que redireciona mantendo parâmetros), `/sobre`, formulário "Faça parte da Vila", CTAs do Club pelo estado.
- `/admin`: Boxes e preços › **Vagas do Club**; Campanhas › **CRM** e **Lista de espera**.
- API: `GET /api/v1/club/status/`, `POST /api/v1/crm/signup/`, APIs do admin.
- Migrations aditivas (tabelas novas, uma coluna nova em `marketing_lead`). Os boxes que já existem viram vagas
  "anteriores ao controle"; os leads de QR viram contatos do CRM.

Não muda com o merge:

- **O modo das vagas começa em "Sem controle"**: a loja continua vendendo assinatura como hoje.
- `petvilaclub.com.br` continua sendo a landing (container `lp`). DNS, Caddy, Asaas, webhooks: nada muda.
- Nenhuma importação de leads é feita e nenhuma mensagem é enviada.

## 2. Mapa de URLs (depois da virada)

| Antigo | Novo | Como |
|---|---|---|
| `petvilaclub.com.br/` (landing) | `petvilaclub.com.br/` (home nova) | mesma URL, outro servidor |
| `petvilaclub.com.br/privacidade`, `/termos` | as páginas da loja | mesma URL |
| `petvilaclub.com.br/crm` | `gestao.petvilaclub.com.br/admin/campanhas/crm` | 301 no Caddy |
| `petvilaclub.com.br/api/leads` | não é mais usado (formulário novo: `/api/v1/crm/signup/`) | 410 depois da importação final |
| `store…/` | `petvilaclub.com.br/store` | 301 |
| `store…/planos` | `petvilaclub.com.br/club` | 301 (o React também redireciona) |
| `store…/<qualquer página>` | `petvilaclub.com.br/<mesmo caminho e parâmetros>` | 301 |
| `store…/q/<código>` (QR impresso) | `petvilaclub.com.br/q/<código>` | 301; a leitura continua registrada |
| `store…/api/*`, `/media/*`, `/static/*`, `/painel/*` | **sem redirect** | webhooks Asaas/Focus/Melhor Envio e app |
| `www.` e `petvilaclub.com` | `petvilaclub.com.br` | 308 (já é assim) |

Parâmetros (`?utm_…`, `?plano=`, `?section=`) e âncoras são mantidos. Redirects só em GET de página; POST, API e
callbacks continuam respondendo no `store…`.

## 3. Pré-condições da virada

1. PR mergeado e deploy verde. Conferir em `store.petvilaclub.com.br`: `/`, `/club`, `/store`, `/sobre`,
   produto, carrinho, login, Minha Vila, `/admin` (Vagas do Club, CRM).
2. **[Felipe]** Textos da home, `/club` e `/sobre` aprovados.
3. **[Felipe]** Importação da base da landing em simulação conferida (seção 5).
4. Backup: `deploy/backup.sh` (banco + fotos) e cópia do Caddyfile (`cp Caddyfile Caddyfile.bak-$(date +%F-%H%M)`).

## 4. Virada (ordem)

Tudo pelo Terminal do hPanel (root), em `/opt/petvila`. Janela sugerida: madrugada.

1. **Importação inicial** da base da landing (seção 5, com `--apply`).
2. **`.env`** (`/opt/petvila/.env`), acrescentar o domínio novo sem tirar o antigo:

       DJANGO_ALLOWED_HOSTS=petvilaclub.com.br,store.petvilaclub.com.br,localhost
       DJANGO_CSRF_TRUSTED_ORIGINS=https://petvilaclub.com.br,https://store.petvilaclub.com.br
       CORS_ALLOWED_ORIGINS=https://petvilaclub.com.br,https://store.petvilaclub.com.br
       FRONTEND_URL=https://petvilaclub.com.br

   `FRONTEND_URL` muda os links dos e-mails e a URL de volta do pagamento. Recriar backend e scheduler:

       docker compose -p petvila -f docker-compose.yml -f docker-compose.prod.yml -f /opt/petvila-infra/compose.caddy.yml up -d backend scheduler

3. **[Felipe] Asaas**: em Minha conta › Informações, o site cadastrado precisa ser `https://petvilaclub.com.br`
   (o Asaas recusa URL de retorno de outro domínio). O webhook **não muda** (continua em `store…/api/v1/payments/asaas/webhook/`).
4. **Caddy** (`/opt/petvila-infra/caddy/Caddyfile`, não o do repo). Trocar o bloco da landing e o da loja por:

       petvilaclub.com.br, www.petvilaclub.com.br {
       	encode zstd gzip
       	@www host www.petvilaclub.com.br
       	redir @www https://petvilaclub.com.br{uri} 308
       	@admin path /admin /admin/*
       	redir @admin https://gestao.petvilaclub.com.br{uri} 308
       	redir /crm https://gestao.petvilaclub.com.br/admin/campanhas/crm 301
       	reverse_proxy frontend:80 {
       		header_up X-Forwarded-Proto https
       	}
       }

       store.petvilaclub.com.br {
       	encode zstd gzip
       	# API, webhooks, fotos, painel técnico e app do celular continuam aqui.
       	# "route" mantém a ordem (sem ele o Caddy roda redir antes de handle e a API seria redirecionada).
       	route {
       		@keep path /api/* /media/* /static/* /painel/*
       		reverse_proxy @keep frontend:80 {
       			header_up X-Forwarded-Proto https
       		}
       		@admin path /admin /admin/*
       		redir @admin https://gestao.petvilaclub.com.br{uri} 308
       		redir /planos https://petvilaclub.com.br/club{?query} 301
       		redir / https://petvilaclub.com.br/store 301
       		redir * https://petvilaclub.com.br{uri} 301
       	}
       }

   (Se o `.com` tiver bloco próprio hoje, manter o redirect 308 dele para `petvilaclub.com.br`.)
   Validar e recarregar:

       docker exec $(docker ps -qf name=petvila-caddy) caddy validate --config /etc/caddy/Caddyfile
       docker exec $(docker ps -qf name=petvila-caddy) caddy reload --config /etc/caddy/Caddyfile

5. **Conferir** (seção 6).
6. **Delta da importação**: rodar a importação de novo (pega quem se cadastrou na landing entre a importação inicial e a
   virada; o que já entrou não duplica).
7. Container `lp`: pode ficar parado depois de alguns dias sem erro (`docker compose … stop lp`). A planilha **não** é apagada.

DNS: **não muda**. `petvilaclub.com.br` e `www` já apontam para a VPS. Nada de mexer em MX/TXT.

## 5. Importação da base da landing

A fonte é a planilha do Apps Script (as mesmas `LEADS_SHEETS_URL`/`LEADS_SHEETS_TOKEN` do `.env`).

    # Simulação: não grava nada, mostra o relatório (sem dados pessoais).
    docker compose -p petvila -f docker-compose.yml -f docker-compose.prod.yml exec backend python manage.py import_legacy_leads
    # Gravar:
    docker compose -p petvila -f docker-compose.yml -f docker-compose.prod.yml exec backend python manage.py import_legacy_leads --apply

O relatório soma: contatos novos + já existiam + já importadas antes + sem e-mail válido (+ descartadas, só com
`--skip-discarded`) = total da planilha. "conferência: OK, soma bate" é obrigatório. Também lista as linhas com
mesmo WhatsApp e outro e-mail (revisar no CRM; não são juntadas) e as linhas sem data legível (ficam com data
desconhecida, não com a data de hoje).

Regras: interesse = Club; plano de interesse mantido; opt-in de WhatsApp só onde foi marcado; **sem opt-in de e-mail**
(a landing não pediu); perfil do cão guardado no histórico do contato. Reexecutar não duplica.

Backup antes: `docker compose … exec backend python manage.py import_legacy_leads --json > /root/leads-relatorio.json`
e o próprio backup do banco. Não versionar nem enviar esses arquivos.

## 6. Checagens depois da virada

- `curl -sI https://petvilaclub.com.br/` → 200; `/club`, `/store`, `/sobre`, `/loja/<produto>` → 200.
- `curl -sI "https://store.petvilaclub.com.br/planos?utm_source=x"` → 301 para `https://petvilaclub.com.br/club?utm_source=x`.
- `curl -sI https://store.petvilaclub.com.br/loja/<produto>` → 301 para o mesmo caminho no domínio novo.
- `curl -s https://store.petvilaclub.com.br/api/health/` → 200 (sem redirect).
- Um QR impresso (`store…/q/ativacao`) abre a página certa.
- Login, carrinho, checkout de produto com Pix (pode cancelar), cadastro no "Faça parte da Vila" aparece no CRM.
- Webhook do Asaas: tela Vendas e cobranças › Eventos recebe eventos novos.
- Quem estava logado em `store…` precisa entrar de novo no domínio novo (o login fica guardado por endereço).

## 7. Abrir as vagas

**[Felipe]** Só depois de operação, estoque e serviços conferidos. Em `/admin/planos/vagas` › Mudar modo ou limites:

- **Pré-lançamento**: ninguém assina; a loja mostra "Quero ser um dos primeiros membros" e o cadastro.
- **Aberto**, com um limite para cada box (Happy, Essential, Care), conforme a capacidade de montar cada um. Todos
  começam em 50 (valor de homologação). Cada cão assinado é uma vaga do box dele.
- Quando as confirmadas de um box chegam ao limite dele, só aquele box fica **esgotado**: o card dele mostra "Entrar na
  lista de espera" e a inscrição vai para a lista com aquele box. Os outros seguem vendendo. Para reabrir, aumente o
  limite do box.
- **Pausado**: lista de espera, sem novas assinaturas. Quem já reservou e pagar é ativado normalmente.
- "Contar boxes anteriores ao controle" decide se os boxes que já existiam entram na conta.

Reservas: cartão 180 min, Pix 48 h (editáveis). Vencida, o sistema confere a cobrança no Asaas antes de liberar.
Pagamento que chega sem vaga não ativa o box: aparece em "Pagos sem vaga" para liberar vaga extra ou estornar.

## 8. Abortar e voltar

Critérios: perda de cadastro de leads, redirect em loop ou quebrado, login ou pagamento falhando, contagem de vagas
inconsistente, erro 5xx persistente.

1. Caddy: voltar o `Caddyfile.bak-*` e `caddy reload` (a landing volta em `petvilaclub.com.br`, a loja em `store…`).
2. `.env`: voltar `FRONTEND_URL=https://store.petvilaclub.com.br` e recriar backend e scheduler.
3. Asaas: voltar o site cadastrado, se tiver sido trocado.
4. Vagas: modo "Sem controle" no /admin (a loja volta a vender como antes).
5. Dados: nada é apagado. Contatos e inscrições criados depois da virada continuam no CRM; a planilha continua
   intacta; nenhum rollback de banco é necessário (migrations só acrescentam).

## 9. Configuração externa necessária

| Onde | O quê | Quem |
|---|---|---|
| `/opt/petvila/.env` | domínios novos e `FRONTEND_URL` (seção 4) | Felipe, no hPanel |
| Caddy compartilhado | blocos da seção 4 | Felipe, no hPanel |
| Asaas › Minha conta | site `https://petvilaclub.com.br` | Felipe |
| Melhor Envio, Focus NFe, Resend | nada (continuam em `store…/api`) | — |
| GoDaddy (DNS) | nada | — |
| Vercel | pode ser desligada | Felipe |
