#!/usr/bin/env bash
set -euo pipefail

OUT_DIR="${1:-./backups}"
mkdir -p "$OUT_DIR"
TS="$(date +%Y%m%d-%H%M%S)"
OUT_FILE="$OUT_DIR/bar_rua_direita-$TS.sql.gz"

# Usa os nomes do compose atual em produção
CONTAINER_DB="${CONTAINER_DB:-dashboard-menver-db-1}"

echo "[backup] criando dump em $OUT_FILE"
docker exec "$CONTAINER_DB" sh -lc 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB"' | gzip > "$OUT_FILE"

echo "[backup] OK: $OUT_FILE"
