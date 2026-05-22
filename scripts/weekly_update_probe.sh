#!/usr/bin/env bash
set -euo pipefail

BASE_DIR="$(cd "$(dirname "$0")/.." && pwd)"
LOG_DIR="$BASE_DIR/logs"
LOG_FILE="$LOG_DIR/weekly_update_probe.log"
mkdir -p "$LOG_DIR"

notify_failure() {
  local tail_log
  tail_log="$(tail -n 30 "$LOG_FILE" 2>/dev/null || true)"
  openclaw system event --text "Falha no teste semanal de atualização do Bar Rua Direita. Verificar ${LOG_FILE}. Últimas linhas: ${tail_log}" --mode now >/dev/null 2>&1 || true
}

exec >>"$LOG_FILE" 2>&1

echo
echo "=== WEEKLY UPDATE PROBE START $(date --iso-8601=seconds) ==="

trap 'echo "[probe] FAILED"; notify_failure' ERR

cd "$BASE_DIR"

# Garante que o script de update usado em produção reflita a versão corrigida do workspace.
if ! bash -n ./scripts/update_from_drive.sh; then
  echo "[probe] ERRO: update_from_drive.sh inválido em sintaxe"
  exit 1
fi

echo "[probe] executando update completo..."
bash -lc 'set -a; [ -f /root/.config/gogcli/gog.env ] && . /root/.config/gogcli/gog.env; set +a; ./scripts/update_from_drive.sh'

echo "[probe] smoke pós-update..."
./scripts/smoke.sh "http://127.0.0.1:8092"

echo "=== WEEKLY UPDATE PROBE OK $(date --iso-8601=seconds) ==="
