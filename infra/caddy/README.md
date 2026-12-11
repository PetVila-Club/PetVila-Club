# Operação do proxy compartilhado

Em srv2125659, a loja e o Paperclip usam o Caddy do projeto petvila. A fonte ativa das rotas é /opt/petvila-infra/caddy/Caddyfile. A loja usa frontend:80 com X-Forwarded-Proto https, o painel de gestão (gestao.petvilaclub.com.br, docs/admin-subdominio.md) também usa frontend:80 e o Paperclip usa paperclip:3100. O diretório inteiro está montado para leitura. Edite o arquivo persistente sob o lock de deploy, valide com DOMAIN do container e use caddy reload após a validação.

O executor ativo é /opt/petvila-infra/deploy.sh. A chave de deploy do Actions está restrita a ele. Para operação manual nessa VPS, execute o mesmo arquivo com o SHA completo da main. O executor usa os dois arquivos Compose do checkout mais /opt/petvila-infra/compose.caddy.yml por último, inclusive ao voltar a uma revisão anterior. Antes de atualizar qualquer cópia persistente, revise o diff, faça backup e valide sob /var/lock/petvila-deploy.lock. Alterações no repositório não atualizam automaticamente essas cópias.

Para inspecionar a configuração na VPS, execute em /opt/petvila:

    docker compose -p petvila -f docker-compose.yml -f docker-compose.prod.yml -f /opt/petvila-infra/compose.caddy.yml config -q

Use os mesmos argumentos em toda operação manual da stack. O checkout em revisões antigas pode conter um deploy.sh que ignora o terceiro arquivo. Desenvolvimento local e instalações independentes usam o Compose habitual.

A rede externa paperclip_proxy precisa aceitar o IP 172.19.0.2. Os volumes externos petvila_caddy_data e petvila_caddy_config devem existir. Preserve os volumes, o frontend na rede default e os containers do Paperclip e PostgreSQL.

## Recuperação da troca de 05/12/2026

Na VPS, /root/petvila-caddy-preflight-19Wvuuct contém recovery.json com a imagem original por ID, as duas redes, os volumes existentes e a configuração das duas rotas em caddy/. Confira a disponibilidade da imagem, dos backups, do IP e do frontend antes da recuperação. Sob o lock exclusivo de deploy, valide o arquivo com config -q e execute:

    docker compose -p petvila -f /root/petvila-caddy-preflight-19Wvuuct/recovery.json up -d --pull never --no-deps --force-recreate caddy

Confira HTTPS e certificados dos dois hosts, /api/health/ da loja, /api/health do Paperclip, resposta 403 de /api/companies sem sessão, mounts, IP estático, logs e identidade dos demais containers. O diretório de recuperação passa a fornecer o Caddyfile até a restauração do mount principal. O backup anterior do Compose e dos scripts está em /root/petvila-infra-backup-20261205-134650. Nenhum desses conjuntos substitui um backup de certificados ou de banco.
