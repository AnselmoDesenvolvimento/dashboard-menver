#!/usr/bin/env bash
set -euo pipefail

BASE_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$BASE_DIR"

APP_URL="${APP_URL:-http://127.0.0.1:8092}"
CONTAINER_DB="${CONTAINER_DB:-dashboard-menver-db-1}"
BACKUP_DIR="${BACKUP_DIR:-$BASE_DIR/backups}"
TS="$(date +%Y%m%d-%H%M%S)"
MANIFEST_DIR="${BACKUP_DIR}/release-${TS}"
mkdir -p "$MANIFEST_DIR"
STATUS_URL="${APP_URL}/admin/update-data/status"
if [[ -n "${ADMIN_UPDATE_TOKEN:-}" ]]; then
  STATUS_URL="${STATUS_URL}?token=${ADMIN_UPDATE_TOKEN}"
fi

CURRENT_COMMIT="$(git rev-parse HEAD)"
CURRENT_BRANCH="$(git rev-parse --abbrev-ref HEAD)"

echo "[deploy] branch atual: ${CURRENT_BRANCH}"
echo "[deploy] commit atual: ${CURRENT_COMMIT}"

echo "[deploy] preflight: shell syntax"
bash -n ./scripts/update_from_drive.sh
bash -n ./scripts/smoke.sh

echo "[deploy] preflight: status do update"
curl -fsS "${STATUS_URL}" >/dev/null || {
  echo "[deploy] ERRO: endpoint de status do update indisponivel"
  exit 1
}

echo "[deploy] preflight: smoke da versao corrente"
./scripts/smoke.sh "${APP_URL}"

echo "[deploy] criando backup antes do release"
./scripts/backup-db.sh "${BACKUP_DIR}"
LATEST_BACKUP="$(ls -1t "${BACKUP_DIR}"/bar_rua_direita-*.sql.gz | head -n 1)"

cat > "${MANIFEST_DIR}/release.env" <<EOF
RELEASE_AT=${TS}
APP_URL=${APP_URL}
BRANCH=${CURRENT_BRANCH}
COMMIT=${CURRENT_COMMIT}
BACKUP_FILE=${LATEST_BACKUP}
EOF

echo "[deploy] rebuild da stack"
docker compose up -d --build

echo "[deploy] aguardando aplicacao responder"
for _ in $(seq 1 30); do
  if curl -fsS "${APP_URL}/?page=1&business=brd&plano=__ALL__" >/dev/null; then
    break
  fi
  sleep 2
done

echo "[deploy] smoke pos-release"
./scripts/smoke.sh "${APP_URL}"

cat <<EOF
[deploy] OK
[deploy] manifesto: ${MANIFEST_DIR}/release.env
[deploy] rollback de aplicacao:
  git checkout ${CURRENT_COMMIT}
  docker compose up -d --build
[deploy] rollback de base:
  gunzip -c "${LATEST_BACKUP}" | docker exec -i "${CONTAINER_DB}" psql -U "\$POSTGRES_USER" -d "\$POSTGRES_DB"
EOF
