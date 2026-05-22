#!/usr/bin/env bash
set -euo pipefail
BASE_URL="${1:-http://127.0.0.1:8092}"

echo "[smoke] GET / page=1"
curl -fsS "$BASE_URL/?page=1&business=brd&plano=__ALL__" >/dev/null

echo "[smoke] GET / page=5"
curl -fsS "$BASE_URL/?page=5&business=brd&plano=__ALL__" >/dev/null

echo "[smoke] GET /pareto"
PARETO_JSON="$(curl -fsS "$BASE_URL/pareto?tag=Gastos_Variaveis&month=2026-02-01&business=brd&plano=__ALL__")"

PLANO="$(printf '%s' "$PARETO_JSON" | python3 -c 'import json,sys;j=json.load(sys.stdin);i=j.get("items") or [];print(i[0]["plano_contas"] if i else "")')"

if [[ -n "$PLANO" ]]; then
  echo "[smoke] GET /pareto_items"
  curl -fsS --get "$BASE_URL/pareto_items" \
    --data-urlencode "tag=Gastos_Variaveis" \
    --data-urlencode "month=2026-02-01" \
    --data-urlencode "plano_contas=$PLANO" \
    --data-urlencode "business=brd" \
    --data-urlencode "plano=__ALL__" >/dev/null
fi

echo "[smoke] OK"
