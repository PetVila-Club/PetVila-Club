# LP na VPS (saída da Vercel)

A LP (Astro, raiz do repositório) roda na mesma VPS da loja, no container `lp` (porta interna 4321),
definido em `docker-compose.prod.yml`. O Caddy encaminha `petvilaclub.com.br` para ele.

- Build: `deploy/lp/Dockerfile` (adapter `@astrojs/node`), servidor em `deploy/lp/server.mjs`.
- O servidor faz o que estava no `vercel.json`: redireciona `www.petvilaclub.com.br`, `petvilaclub.com` e
  `www.petvilaclub.com` para `https://petvilaclub.com.br` (308), aplica os cabeçalhos de segurança/cache e responde
  `/healthz` para o healthcheck.
- Deploy: igual ao da loja. Mudança na LP (src/, public/, package.json...) passa pelo CI "E-commerce" (job `lp`) e o
  merge na main publica sozinho. Se o container da LP não ficar saudável, o deploy inteiro volta para a versão anterior.
- Variáveis: no mesmo `/opt/petvila/.env` da VPS (lista no fim de `.env.docker.example`).

## Passo a passo da troca (uma vez)

1. **Merge do PR.** O deploy automático sobe o container `lp` na VPS. Nada muda para o público: o DNS ainda aponta
   para a Vercel.
2. **Variáveis no `.env` da VPS.** Copie da Vercel (Settings > Environment Variables, Production) para
   `/opt/petvila/.env`: `LEADS_SHEETS_URL`, `LEADS_SHEETS_TOKEN`, `CRM_PASSWORD`, `CRM_SESSION_SECRET` e, se existirem,
   as `WHATSAPP_*`. Depois recrie só a LP:

       cd /opt/petvila
       docker compose -p petvila -f docker-compose.yml -f docker-compose.prod.yml -f /opt/petvila-infra/compose.caddy.yml up -d lp

3. **Conferir por dentro** (o DNS ainda não mudou):

       docker exec $(docker ps -qf name=petvila-caddy) wget -qS -O /dev/null --header 'Host: petvilaclub.com.br' http://lp:4321/

   Tem que mostrar `HTTP/1.1 200 OK`.
4. **DNS na GoDaddy** (`petvilaclub.com.br` > DNS). Mexer **só** nestes dois registros, nada de MX/TXT/e-mail:
   - `A @` → `179.66.132.64` (apagar outros `A @` da Vercel, ex. 76.76.21.21).
   - `www` → `CNAME @` (ou `A` → `179.66.132.64`).
   - Se a loja (`store`) tiver registro `AAAA`, crie `AAAA @` igual; se não tiver, não crie.
5. **Esperar o DNS** (de 5 min a 1 h): `dig +short petvilaclub.com.br` tem que responder `179.66.132.64`.
6. **Bloco no Caddy da VPS.** Em `/opt/petvila-infra/caddy/Caddyfile` (não o do repo), acrescente:

       petvilaclub.com.br, www.petvilaclub.com.br {
       	encode zstd gzip
       	reverse_proxy lp:4321
       }

   Valide e recarregue (sob o lock de deploy, como em `infra/caddy/README.md`):

       flock /var/lock/petvila-deploy.lock sh -c '
         C=$(docker ps -qf name=petvila-caddy)
         docker exec $C caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile &&
         docker exec $C caddy reload --config /etc/caddy/Caddyfile --adapter caddyfile'

   O Caddy emite o certificado em menos de um minuto. Confira `https://petvilaclub.com.br`, um cadastro de teste e o
   login em `/crm`.
7. **(Opcional) `petvilaclub.com`.** Hoje aponta para a Lovable. Para redirecionar para o `.com.br`, troque só `A @`
   e `www` do `.com` para `179.66.132.64` (**nunca** MX, TXT ou `autodiscover`, que são o e-mail Microsoft 365) e
   acrescente `petvilaclub.com, www.petvilaclub.com` na primeira linha do bloco acima.
8. **Desligar a Vercel por último**, depois de alguns dias com tudo certo: remova os domínios do projeto e
   depois apague o projeto (ou desconecte o Git).

## Voltar atrás

Se algo der errado depois do passo 4, volte o `A @` e o `www` para os valores da Vercel. O bloco do Caddy pode
ficar; ele só atende quando o DNS aponta para a VPS.
