#!/usr/bin/env bash
# Rode UMA vez na VPS, como root, para ligar o deploy automático pelo GitHub Actions:
#   /opt/petvila/deploy/setup-deploy-key.sh
#
# Cria uma chave SSH só para o deploy. No authorized_keys ela fica presa a um único comando
# (deploy/deploy.sh): não abre terminal, não faz túnel e não roda mais nada.
# Imprime os dois valores que vão nos secrets do repositório e apaga a chave privada da VPS.
# Rodar de novo troca a chave (a anterior deixa de funcionar).
set -euo pipefail

APP_DIR="$(cd "$(dirname "$0")/.." && pwd)"
HOST="${1:-179.66.132.64}"
COMMENT="petvila-github-deploy"
DEPLOY_COMMAND="$APP_DIR/deploy/deploy.sh"
if [[ "$APP_DIR" == /opt/petvila && "$(hostname -s)" == srv2125659 ]]; then
  DEPLOY_COMMAND=/opt/petvila-infra/deploy.sh
  [[ -x "$DEPLOY_COMMAND" ]] || { echo "Executor persistente ausente" >&2; exit 1; }
fi
AUTH=/root/.ssh/authorized_keys

[ "$(id -u)" = 0 ] || { echo "Rode como root." >&2; exit 1; }
command -v flock > /dev/null || { echo "Falta o flock (apt install util-linux)." >&2; exit 1; }
chmod +x "$APP_DIR/deploy/deploy.sh" "$APP_DIR/deploy/backup.sh"

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
ssh-keygen -q -t ed25519 -N "" -C "$COMMENT" -f "$TMP/key"

mkdir -p /root/.ssh && chmod 700 /root/.ssh
touch "$AUTH" && chmod 600 "$AUTH"
# Tira a chave de deploy anterior, se houver, e grava a nova com restrições.
grep -v " $COMMENT\$" "$AUTH" > "$TMP/auth" || true
printf 'restrict,command="%s" %s\n' "$DEPLOY_COMMAND" "$(cat "$TMP/key.pub")" >> "$TMP/auth"
cat "$TMP/auth" > "$AUTH"

HOSTKEY="$(cut -d' ' -f1,2 /etc/ssh/ssh_host_ed25519_key.pub)"

cat << EOF

Pronto. Copie os dois valores abaixo para os secrets do repositório
(GitHub > Settings > Secrets and variables > Actions > New repository secret).

=== Secret 1: nome VPS_DEPLOY_KEY (copie da linha BEGIN até a linha END, inclusive) ===
$(cat "$TMP/key")

=== Secret 2: nome VPS_KNOWN_HOSTS (uma linha só) ===
$HOST $HOSTKEY

EOF
