# Painel de gestão em subdomínio próprio

Desde o PR deste guia, o painel abre em **https://gestao.petvilaclub.com.br/admin** e a loja continua em
**https://store.petvilaclub.com.br**. O mesmo frontend e o mesmo backend atendem os dois endereços.

## Por que

- **Sessão isolada.** O login do painel fica guardado no navegador por endereço. Em endereços separados, um
  script que entrasse na loja não consegue ler a sessão do painel.
- **Fora das buscas.** O subdomínio responde com `X-Robots-Tag: noindex, nofollow`.
- **Dá para trancar depois** (lista de IPs ou senha extra no Caddy) sem afetar a loja.

## Atenção: Caddy da VPS de produção

Na VPS (srv2125659) o Caddy **não** usa o `deploy/Caddyfile` do repositório: a fonte ativa é
`/opt/petvila-infra/caddy/Caddyfile` (ver `infra/caddy/README.md`), compartilhada com o Paperclip. O bloco do
`gestao` foi incluído nesse arquivo à mão (validar com `caddy validate` e aplicar com `caddy reload`). O
redirecionamento `store…/admin` → `gestao…` é feito pelo frontend (`src/lib/hosts.ts`), então não depende do Caddy.

## Como funciona

- `deploy/Caddyfile`: `store…/admin/*` redireciona (308) para `gestao…` com o mesmo caminho e parâmetros;
  `gestao…/` vai para `/admin`. O Caddy emite o certificado HTTPS do subdomínio sozinho.
- `docker-compose.prod.yml`: `ADMIN_DOMAIN` tem padrão `gestao.petvilaclub.com.br` (não precisa mexer no `.env`).
- Django (`config/settings.py`): com `ADMIN_DOMAIN`, o host entra em `ALLOWED_HOSTS` e `CSRF_TRUSTED_ORIGINS`
  e `ADMIN_URL` aponta para ele (volta da conexão do Melhor Envio).
- Frontend (`src/lib/hosts.ts`): no subdomínio, páginas que não são do painel vão para `/admin`; no site da loja,
  sessões antigas do painel (`pv.admin.*`) são apagadas. "Ver a loja" leva para o site da loja.

## Antes do merge: DNS (GoDaddy, domínio petvilaclub.com.br)

**Só adicionar** um registro; não alterar nenhum existente.

| Tipo | Nome | Valor | TTL |
|---|---|---|---|
| A | `gestao` | o mesmo IP do registro `store` (VPS: 179.66.132.64) | 1 hora |

Se o `store` também tiver registro AAAA (IPv6), crie o AAAA `gestao` com o mesmo valor. Espere o registro
propagar (`nslookup gestao.petvilaclub.com.br` devolve o IP) e só então faça o merge: sem o DNS, o Caddy não
consegue o certificado e o painel fica fora do ar até o registro existir.

## Depois do merge

1. Abrir https://gestao.petvilaclub.com.br e entrar de novo (a sessão antiga ficou no endereço da loja).
2. Atualizar favoritos. Links antigos `store…/admin/...` continuam funcionando (redirecionam).
3. Nada muda no Melhor Envio: o callback continua em `store…/api/v1/logistics/melhorenvio/callback/`.

## Voltar atrás

Definir `ADMIN_DOMAIN=` no `.env` não basta (o Caddyfile exige o subdomínio). Para desfazer, reverta o PR.
