#!/usr/bin/env bash
# Cópia do Postgres e das fotos de produto (volume petvila_media) em backups/.
# Diário no cron da VPS:
#   15 3 * * * /opt/petvila/deploy/backup.sh >> /var/log/petvila-backup.log 2>&1
# O deploy chama com um rótulo: deploy/backup.sh pre-deploy-abc1234
# Restaurar o banco: gunzip -c backups/ARQUIVO.sql.gz | docker compose exec -T db psql -U petvila petvila
# Restaurar as fotos: docker run --rm -i -v petvila_media:/m alpine:3.20 tar xzf - -C /m < backups/ARQUIVO-media.tar.gz
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p backups
chmod 700 backups

LABEL="${1:-petvila}"
case "$LABEL" in *[!A-Za-z0-9._-]*) echo "Rótulo inválido: $LABEL" >&2; exit 2 ;; esac
BASE="backups/${LABEL}-$(date +%Y%m%d-%H%M%S)"

docker compose exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB"' | gzip > "$BASE.sql.gz"
# Um dump vazio (banco fora do ar) não pode passar como backup bom.
if [ "$(gunzip -c "$BASE.sql.gz" | head -c 4096 | wc -c)" -lt 100 ]; then
  echo "Backup do banco saiu vazio: $BASE.sql.gz" >&2
  exit 1
fi
echo "Banco: $BASE.sql.gz"

if docker volume inspect petvila_media > /dev/null 2>&1; then
  docker run --rm -v petvila_media:/m:ro alpine:3.20 tar czf - -C /m . > "$BASE-media.tar.gz"
  echo "Fotos: $BASE-media.tar.gz"
fi

# Só apaga os automáticos (diário e pré-deploy); backups feitos à mão ficam.
find backups -maxdepth 1 \( -name 'petvila-*' -o -name 'pre-deploy-*' \) -mtime +14 -delete
