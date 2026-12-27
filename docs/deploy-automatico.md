# Deploy automático da loja

A cada merge na `main` que mexe na loja (`backend/`, `frontend/`, `mobile/`, `deploy/` ou `docker-compose*.yml`),
o CI **E-commerce** roda. Se passar, o workflow **Deploy loja** entra na VPS e roda `deploy/deploy.sh`, que:

1. faz backup do banco e das fotos (volume `petvila_media`) em `/opt/petvila/backups/pre-deploy-<sha>-*`;
2. atualiza o código (`git merge --ff-only`, só commits da `main`);
3. reconstrói e sobe os containers (`docker compose ... up -d --build --wait`);
4. confere a saúde: todos os serviços rodando, `/api/health/` no Django e a loja pelo HTTPS do Caddy;
5. se não ficar saudável, volta para a versão anterior e o workflow fica vermelho (o GitHub avisa por e-mail).

O banco **não** é restaurado sozinho no rollback, para não perder pedidos. Se uma migração estragar dados,
restaure à mão o `pre-deploy-*.sql.gz` (comandos no topo de `deploy/backup.sh`).

Mudanças só na LP (Astro, Vercel) não disparam deploy da VPS. Para rodar à mão:
**Actions > Deploy loja > Run workflow**.

## Configuração (uma vez só)

1. Faça o merge do PR que trouxe este arquivo. O primeiro "Deploy loja" vai aparecer amarelo,
   avisando que falta configurar. É esperado.
2. No Terminal do Mac, rode:

   ```bash
   ssh root@179.66.132.64 'cd /opt/petvila && git fetch -q origin main && git merge --ff-only origin/main && ./deploy/setup-deploy-key.sh'
   ```

   Isso só baixa os scripts novos e cria uma chave de deploy presa a um único comando
   (`deploy/deploy.sh`): ela não abre terminal nem roda outra coisa na VPS. No final aparecem dois blocos.
3. Abra <https://github.com/PetVila-Club/PetVila-Club/settings/secrets/actions/new> e crie dois secrets:
   - `VPS_DEPLOY_KEY`: o bloco 1 inteiro, da linha `-----BEGIN OPENSSH PRIVATE KEY-----` até a `-----END ...-----`;
   - `VPS_KNOWN_HOSTS`: a linha do bloco 2 (começa com `179.66.132.64 ssh-ed25519`).
4. Abra <https://github.com/PetVila-Club/PetVila-Club/actions/workflows/deploy.yml>, clique em
   **Run workflow** (branch `main`) e espere ficar verde. Esse primeiro deploy já reconstrói a loja na versão atual.

Para trocar a chave, rode `deploy/setup-deploy-key.sh` de novo e atualize os dois secrets.
Para desligar o deploy automático, apague o secret `VPS_DEPLOY_KEY` (ou a linha `petvila-github-deploy`
em `/root/.ssh/authorized_keys`).

## Deploy à mão (se o GitHub estiver fora)

```bash
ssh root@179.66.132.64 'cd /opt/petvila && git fetch -q origin main && ./deploy/deploy.sh $(git rev-parse origin/main)'
```

Na VPS compartilhada com o [Paperclip](paperclip.md), use o [procedimento do proxy](../infra/caddy/README.md) e /opt/petvila-infra/deploy.sh para operações manuais, inclusive em revisões antigas.
