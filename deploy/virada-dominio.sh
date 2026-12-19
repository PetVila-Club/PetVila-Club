#!/usr/bin/env bash
# Virada do domínio no lançamento: petvilaclub.com.br passa a ser o site único.
# Faz backup, troca o FRONTEND_URL, ativa o Caddyfile.lancamento e confere. Se alguma conferência falhar, volta tudo.
# O site cadastrado no Asaas é trocado à mão (Minha conta › Informações).
set -uo pipefail
cd /opt/petvila
STAMP=$(date +%F-%H%M)
LOG=/opt/petvila/backups/virada-$STAMP.log
exec > >(tee -a "$LOG") 2>&1
echo "== Virada $(date)"
CF=/opt/petvila-infra/caddy
COMPOSE="docker compose -p petvila -f docker-compose.yml -f docker-compose.prod.yml -f /opt/petvila-infra/compose.caddy.yml"
exec 9> /var/lock/petvila-deploy.lock
flock -w 900 9 || { echo "FALHA: deploy em andamento há 15 min; nada mudou"; exit 1; }

./deploy/backup.sh pre-virada || { echo "FALHA no backup; nada mudou"; exit 1; }
cp "$CF/Caddyfile" "$CF/Caddyfile.bak-virada-$STAMP"
cp .env ".env.bak-virada-$STAMP"
C=$(docker ps -qf name=caddy | head -1)
docker exec -i "$C" caddy validate --adapter caddyfile --config /dev/stdin < "$CF/Caddyfile.lancamento" \
  || { echo "FALHA: Caddyfile.lancamento inválido; nada mudou"; exit 1; }

sed -i 's#^FRONTEND_URL=.*#FRONTEND_URL=https://petvilaclub.com.br#' .env
$COMPOSE up -d backend scheduler
cp "$CF/Caddyfile.lancamento" "$CF/Caddyfile"
docker exec "$C" caddy reload --config /etc/caddy/Caddyfile
sleep 30

ok=1
check() {
  local code; code=$(curl -s -o /dev/null -m 20 -w '%{http_code}' "https://$2$3")
  echo "  $2$3 -> $code (esperado $1)"; [ "$code" = "$1" ] || ok=0
}
echo "== Conferência"
check 200 petvilaclub.com.br /
check 200 petvilaclub.com.br /club
check 200 petvilaclub.com.br /api/v1/club/status/
check 308 www.petvilaclub.com.br /
check 301 store.petvilaclub.com.br /
check 301 store.petvilaclub.com.br /planos
check 200 store.petvilaclub.com.br /api/v1/club/status/
check 200 gestao.petvilaclub.com.br /admin

if [ "$ok" = 0 ]; then
  echo "== Algo não respondeu como esperado: VOLTANDO"
  cp "$CF/Caddyfile.bak-virada-$STAMP" "$CF/Caddyfile"
  docker exec "$C" caddy reload --config /etc/caddy/Caddyfile
  cp ".env.bak-virada-$STAMP" .env
  $COMPOSE up -d backend scheduler
  echo "== VOLTOU como estava. Log: $LOG"
  exit 1
fi

echo "== Novos cadastros da landing desde 19/12"
$COMPOSE exec -T backend python manage.py import_legacy_leads --apply
echo "== VIRADA OK $(date). Falta: site no Asaas = https://petvilaclub.com.br. Log: $LOG"
