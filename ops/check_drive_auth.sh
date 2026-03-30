#!/usr/bin/env bash
set -euo pipefail

ENV_FILE="/root/.config/gogcli/gog.env"
if [ -f "$ENV_FILE" ]; then
set -a
. "$ENV_FILE"
set +a
fi

ACCOUNT="${GOG_ACCOUNT:-mauricio.anselmo.menver@gmail.com}"
RCLONE_CONFIG="/root/.config/rclone/rclone.conf"
LOG_TS="$(date '+%Y-%m-%d %H:%M:%S')"

fail() {
echo "[$LOG_TS] ERRO: $1"
exit 1
}

gog auth list --plain | grep -q "$ACCOUNT" || fail "Conta $ACCOUNT não cadastrada no gog"
gog auth list --plain | grep "$ACCOUNT" | grep -q 'drive,sheets' || fail "Conta $ACCOUNT sem escopos drive/sheets"
rclone --config "$RCLONE_CONFIG" ls google-james: --max-depth 1 >/dev/null || fail "rclone não conseguiu listar google-james:"
rclone --config "$RCLONE_CONFIG" ls google-james: --max-depth 1 --files-only >/dev/null || fail "rclone não conseguiu listar google-james:"

echo "[$LOG_TS] OK: credenciais do Drive válidas"
