# Paperclip (agentes de IA) na VPS

O Paperclip é a plataforma onde ficam os agentes de IA da PetVila (Chief Of Staff, COO etc.).
Ele roda na mesma VPS da loja, mas em containers próprios e fora do deploy automático da loja.

- Endereço: https://agents.petvilaclub.com.br
- Containers: `paperclip` (servidor, porta `127.0.0.1:3100`) e `paperclip-postgres` (banco próprio).
- Rede Docker `paperclip_proxy` (alias `paperclip`). O Caddy da loja chega nele por essa rede (ver [infra/caddy/README.md](../infra/caddy/README.md)).
- Dados no volume `paperclip-data`, montado em `/paperclip`.
- Variáveis em `/opt/paperclip/paperclip-public.env` (só root; tem segredos, não copiar para o git nem para o chat).
- Sandbox: seccomp `/opt/paperclip/security/seccomp-codex.json` e AppArmor `paperclip-codex`.
- Modo: `authenticated` + `public` (login obrigatório, site na internet).

O container foi criado com `docker run`, não com compose. Para mudar uma variável é preciso recriar o
container repetindo todas as opções:

```sh
docker run -d --name paperclip \
  --network paperclip_proxy --network-alias paperclip \
  -p 127.0.0.1:3100:3100 \
  -v paperclip-data:/paperclip \
  --env-file /opt/paperclip/paperclip-public.env \
  --restart unless-stopped \
  --memory 3g --memory-swap 6g --cpus 1 \
  --security-opt seccomp=/opt/paperclip/security/seccomp-codex.json \
  --security-opt apparmor=paperclip-codex \
  ghcr.io/paperclipai/paperclip:beta
```

Antes de recriar: `docker inspect paperclip > /root/paperclip-inspect-AAAAMMDD.json`, `docker stop paperclip`
e `docker rename paperclip paperclip-prev-AAAAMMDD` (não apague o antigo até conferir o novo).

## Conexão dos agentes com o Claude (05/12/2026)

Os agentes usam a **assinatura do Claude do Felipe** (conexão "My Claude subscription"), sem chave de API.
O uso por agentes consome o crédito mensal separado que a Anthropic dá para uso programático nos planos pagos,
não o limite normal do chat.

### Problema 1: "This environment does not support browser sign-in"

Na tela Connect account > Claude Subscription o botão Connect ficava desabilitado.

Causa: em modo `authenticated/public` o Paperclip desliga o login de assinatura no próprio servidor, a menos que
a variável `PAPERCLIP_TRUSTED_MCP_RUNTIME_HOST` exista (código do Paperclip:
`server/src/services/local-ai-login-policy.ts`).

Correção: adicionada a linha `PAPERCLIP_TRUSTED_MCP_RUNTIME_HOST=srv2125659` em
`/opt/paperclip/paperclip-public.env` e recriado o container. O valor só identifica o host; o que importa é a
variável existir. Conferência: `https://agents.petvilaclub.com.br/api/health` mostra `localAiLoginSupported: true`.

### Problema 2: tela parada em "Preparing browser sign-in..."

Causa: o Claude CLI do container (2.1.333) passou a imprimir o link de login num formato curto
(`https://claude.ai/oauth/authorize?<token>`). A imagem do Paperclip instalada só reconhecia o formato antigo,
então nunca mostrava o link. A correção do Paperclip é o commit `d1680baf` (PR 23379, 01/12/2026).

Correção: o container foi recriado com a imagem `ghcr.io/paperclipai/paperclip:beta` (revisão `89c6e38`, de
03/12/2026), que já tem essa correção. A `latest` ainda não tinha. No boot o Paperclip aplicou as migrações
0500 a 0513 no banco dele.

Resultado: o Felipe conectou a assinatura e o Chief Of Staff rodou uma tarefa com sucesso pelo Claude
(provedor anthropic, cobrança `subscription_included`). A loja não foi afetada.

### Backups e volta atrás

- Banco do Paperclip antes da atualização: `/root/paperclip-db-20261205-preupdate.sql.gz`.
- Env antes da variável nova: `/opt/paperclip/paperclip-public.env.bak-20261205`.
- Configuração do container original: `/root/paperclip-inspect-20261205.json`.
- Containers antigos parados: `paperclip-old-20261205` (antes da variável) e `paperclip-prev-20261205b`
  (antes da beta).

Voltar para a imagem anterior exige restaurar também o backup do banco, porque as migrações novas já rodaram.

### Ligar outro agente à assinatura

1. Abra o agente no Paperclip.
2. Na escolha de conexão, aceite "Adopt Connections" ("Use this binding when saved").
3. Clique em Save.
4. Dispare uma tarefa simples ("responda só OK") e confira que terminou com sucesso.

Configuração recomendada do agente: Execution engine Default (ACP), Enable Chrome desligado (só se precisar
navegar), Skip permissions ligado (sem isso o agente trava esperando aprovação), Max turns 30 a 50.

## Pendências

- Voltar da `beta` para a `latest` quando a `latest` incluir o commit `d1680baf`.
- Remover os containers antigos parados depois de alguns dias estável.
- Criar um compose ou script versionado para o Paperclip, para mudanças futuras não dependerem de `docker run` à mão.
