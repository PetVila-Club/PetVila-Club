#!/usr/bin/env bash
# Atualiza a loja na VPS para um commit da main: backup (banco + fotos), atualização do código,
# rebuild, conferência de saúde e, se algo falhar, volta para a versão anterior.
#
# Uso na VPS (root):   /opt/petvila/deploy/deploy.sh <sha-de-40-caracteres>
# Pelo GitHub Actions: a chave de deploy só pode rodar este script (command= no authorized_keys);
#                      o sha chega em SSH_ORIGINAL_COMMAND como "deploy <sha>".
#
# O banco NÃO é restaurado automaticamente no rollback (perderia pedidos feitos no meio do caminho).
# Se uma migração quebrar o banco, restaure à mão o backup pre-deploy-* indicado no log.
set -Eeuo pipefail

APP_DIR=/opt/petvila
INFRA_DIR=/opt/petvila-infra
COMPOSE=(docker compose -p petvila --project-directory "$APP_DIR" --env-file "$APP_DIR/.env" -f "$APP_DIR/docker-compose.yml" -f "$APP_DIR/docker-compose.prod.yml" -f "$INFRA_DIR/compose.caddy.yml")

log() { printf '[deploy %s] %s\n' "$(date +%H:%M:%S)" "$*"; }
fail() { log "ERRO: $*"; exit 1; }

domain() {
  # DOMAIN vem do .env (só leitura do valor, nada mais é impresso).
  sed -n 's/^DOMAIN=//p' .env 2> /dev/null | tail -1 | tr -d '"'"'"' \r'
}

healthy() {
  local dom running
  dom="$(domain)"
  for _ in $(seq 1 36); do
    running="$("${COMPOSE[@]}" ps --status running --services 2> /dev/null | sort | tr '\n' ' ')"
    if [[ "$running" == *backend* && "$running" == *frontend* && "$running" == *db* \
      && "$running" == *scheduler* && "$running" == *caddy* ]] \
      && "${COMPOSE[@]}" exec -T backend python -c \
        "import urllib.request; urllib.request.urlopen('http://localhost:8000/api/health/', timeout=5)" > /dev/null 2>&1; then
      # Caminho completo: Caddy (HTTPS) -> nginx -> Django, e a página da loja.
      if [ -z "$dom" ] || ! command -v curl > /dev/null; then
        return 1
      fi
      if curl -fsS --max-time 10 -o /dev/null --resolve "$dom:443:127.0.0.1" "https://$dom/api/health/" \
        && curl -fsS --max-time 10 -o /dev/null --resolve "$dom:443:127.0.0.1" "https://$dom/" \
        && curl -fsS --max-time 10 -o /dev/null --resolve "agents.petvilaclub.com.br:443:127.0.0.1" "https://agents.petvilaclub.com.br/" \
        && curl -fsS --max-time 10 -o /dev/null --resolve "agents.petvilaclub.com.br:443:127.0.0.1" "https://agents.petvilaclub.com.br/api/health"; then
        return 0
      fi
    fi
    sleep 5
  done
  return 1
}

up() {
  "${COMPOSE[@]}" config -q || return 1
  "${COMPOSE[@]}" up -d --build --wait --wait-timeout 300
}

main() {
  cd "$APP_DIR"

  local target="${1:-}"
  if [ -z "$target" ] && [ -n "${SSH_ORIGINAL_COMMAND:-}" ]; then
    read -r verb target extra <<< "$SSH_ORIGINAL_COMMAND" || true
    [ "${verb:-}" = "deploy" ] && [ -z "${extra:-}" ] || fail "comando não permitido"
  fi
  [[ "$target" =~ ^[0-9a-f]{40}$ ]] || fail "informe o sha completo do commit (40 caracteres)"

  exec 9> /var/lock/petvila-deploy.lock
  flock -w 900 9 || fail "outro deploy não terminou em 15 minutos"

  git fetch --quiet origin main
  git merge-base --is-ancestor "$target" origin/main || fail "$target não está na main"
  [ -z "$(git status --porcelain --untracked-files=no)" ] \
    || fail "há arquivos alterados à mão em $APP_DIR; resolva antes (git status)"

  local head deployed rollback=""
  head="$(git rev-parse HEAD)"
  deployed="$(tr -d ' \n' < DEPLOYED_FROM 2> /dev/null || true)"

  if [ "$head" != "$target" ] && git merge-base --is-ancestor "$target" "$head"; then
    log "A VPS já está numa versão mais nova (${head:0:7}); nada a fazer."
    exit 0
  fi
  if [ "$head" = "$target" ] && [ "$deployed" = "$target" ]; then
    log "Já está em ${target:0:7}; só conferindo a saúde."
    healthy || fail "a versão atual não responde"
    exit 0
  fi
  git merge-base --is-ancestor "$head" "$target" \
    || fail "a VPS está em ${head:0:7}, fora da história da main; atualize à mão"

  # Para onde voltar se a nova versão não subir.
  if [ "$head" != "$target" ]; then
    rollback="$head"
  elif [[ "$deployed" =~ ^[0-9a-f]{40}$ ]] && git merge-base --is-ancestor "$deployed" "$target"; then
    rollback="$deployed"
  fi

  log "Atualizando de ${deployed:0:7} para ${target:0:7}"
  log "Backup antes do deploy"
  ./deploy/backup.sh "pre-deploy-${target:0:7}"

  git merge --quiet --ff-only "$target"
  log "Rebuild e subida dos containers"
  if up && healthy; then
    echo "$target" > DEPLOYED_FROM
    log "OK: loja em ${target:0:7}"
    exit 0
  fi

  log "A nova versão não ficou saudável. Últimas linhas do backend:"
  "${COMPOSE[@]}" logs --tail 60 backend || true
  if [ -z "$rollback" ]; then
    fail "sem versão anterior conhecida para voltar; verifique a VPS"
  fi
  log "Voltando para ${rollback:0:7}"
  git reset --quiet --hard "$rollback"
  if up && healthy; then
    echo "$rollback" > DEPLOYED_FROM
    fail "deploy de ${target:0:7} falhou; a loja voltou para ${rollback:0:7} (banco não foi restaurado)"
  fi
  fail "deploy falhou e o rollback também; a loja pode estar fora do ar"
}

# Tudo numa linha: o bash lê o script inteiro antes do git trocar este arquivo.
main "$@"; exit $?
