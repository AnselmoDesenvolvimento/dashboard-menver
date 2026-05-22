#!/usr/bin/env bash
set -euo pipefail

ACCOUNT="${GOG_ACCOUNT:-mauricio.anselmo.menver@gmail.com}"
BASE_DIR="$(cd "$(dirname "$0")/.." && pwd)"
APP_CONTAINER="${APP_CONTAINER:-dashboard-menver-app-1}"
APP_PORT="${APP_PORT:-8092}"

ENV_FILE="/root/.config/gogcli/gog.env"
if [ -f "$ENV_FILE" ]; then
  set -a
  . "$ENV_FILE"
  set +a
fi

ACCOUNT="${GOG_ACCOUNT:-$ACCOUNT}"

preflight() {
  echo "[update] preflight"
  command -v gog >/dev/null 2>&1 || {
    echo "[update] ERRO: gog indisponível no ambiente atual"
    exit 1
  }
  [ -d "/root/.config/gogcli" ] || {
    echo "[update] ERRO: diretório /root/.config/gogcli não encontrado"
    exit 1
  }
  [ -f "/root/.config/gogcli/credentials.json" ] || {
    echo "[update] ERRO: credentials.json do gog não encontrado"
    exit 1
  }
  [ -n "${ACCOUNT:-}" ] || {
    echo "[update] ERRO: GOG_ACCOUNT não definido"
    exit 1
  }
  gog auth credentials list >/dev/null 2>&1 || {
    echo "[update] ERRO: gog sem credenciais OAuth utilizáveis"
    exit 1
  }
  echo "[update] preflight OK"
}

if [[ "${1:-}" == "--preflight" ]]; then
  preflight
  exit 0
fi

preflight

TMP_DIR="$BASE_DIR/tmp_update"
mkdir -p "$TMP_DIR"

# IDs das bases oficiais
declare -A FILES=(
  [compras]="1VdZkWYYeI7hxvt1jn57hrNUr2is4Q_8e"
  [pagamentos]="19pq2zoBy11tC3wo9VE1CG9ERDVJ65YzQ"
  [provisionamentos]="1HsdWL9bqeQ2TQIIiHcKsJXeJnLQmNBbJ"
  [compras_gam]="1knbka8WJUhvyiZDF8KsCry3_CaWYpCQx"
  [pagamentos_gam]="1G3eoJyBtas1vh8bHH2Zxc_xF_E3CFlge"
  [provisionamentos_gam]="1OIiO0f2cBvGCzcSRRAzi52dFDGRqLDqC"
)

echo "[update] baixando arquivos do Drive..."
for tbl in "${!FILES[@]}"; do
  id="${FILES[$tbl]}"
  out="$TMP_DIR/${tbl}.xlsx"
  gog drive download "$id" --out "$out" --account "$ACCOUNT" >/dev/null
  echo " - $tbl <- $id"
done

echo "[update] carregando para o Postgres (substituição total por tabela)..."

if command -v docker >/dev/null 2>&1; then
  PY_RUNNER="docker exec -i ${APP_CONTAINER} sh -lc 'python -'"
else
  PY_RUNNER="python -"
fi

bash -lc "$PY_RUNNER" <<'PY'
import os
import pandas as pd
from sqlalchemy import create_engine, text

base='/workspace/tmp_update'
engine=create_engine(os.environ['DATABASE_URL'])

mapping={
 'compras':'compras.xlsx',
 'pagamentos':'pagamentos.xlsx',
 'provisionamentos':'provisionamentos.xlsx',
 'compras_gam':'compras_gam.xlsx',
 'pagamentos_gam':'pagamentos_gam.xlsx',
 'provisionamentos_gam':'provisionamentos_gam.xlsx',
}

colmap={
 'Comp.':'comp_date',
 'Venc.':'venc_date',
 'Pgto.':'pgto_date',
 'Destino':'destino',
 'Observações':'observacoes',
 'ObservaÃ§Ãµes':'observacoes',
 'Plano de Contas':'plano_contas',
 'Banco':'banco',
 'Valor':'valor',
 'Status':'status',
 'Tags':'tag',
}

table_cols={
 'compras':['comp_date','pgto_date','venc_date','tag','valor','plano_contas','destino','observacoes','banco','status'],
 'compras_gam':['comp_date','pgto_date','venc_date','tag','valor','plano_contas','destino','observacoes','banco','status'],
 'pagamentos':['pgto_date','tag','valor','plano_contas','destino','observacoes','banco','status','venc_date'],
 'pagamentos_gam':['pgto_date','tag','valor','plano_contas','destino','observacoes','banco','status','venc_date'],
 'provisionamentos':['venc_date','tag','valor','plano_contas','destino','observacoes','banco','status'],
 'provisionamentos_gam':['venc_date','tag','valor','plano_contas','destino','observacoes','banco','status'],
}


def pick_sheet(path):
    xl=pd.ExcelFile(path)
    pref=[s for s in xl.sheet_names if '(2)' in s]
    return pref[0] if pref else xl.sheet_names[0]

for table,fn in mapping.items():
    path=os.path.join(base,fn)
    sh=pick_sheet(path)
    df=pd.read_excel(path, sheet_name=sh)
    df=df.rename(columns={c:colmap[c] for c in df.columns if c in colmap})

    wanted=table_cols[table]
    for c in wanted:
        if c not in df.columns:
            df[c]=None

    df=df[wanted].copy()
    # normalização
    for d in ['comp_date','pgto_date','venc_date']:
        if d in df.columns:
            df[d]=pd.to_datetime(df[d], errors='coerce').dt.date
    df['valor']=pd.to_numeric(df['valor'], errors='coerce').fillna(0.0)
    for t in ['tag','plano_contas','destino','observacoes','banco','status']:
        df[t]=df[t].astype('string').fillna('')
        df[t]=df[t].replace({'<NA>':''})

    # tag é obrigatória em schema
    df=df[df['tag'].str.strip()!='']

    with engine.begin() as conn:
        conn.execute(text(f'TRUNCATE TABLE {table} RESTART IDENTITY'))
    df.to_sql(table, engine, if_exists='append', index=False, method='multi', chunksize=1000)
    print(f'{table}: {len(df)} linhas (aba: {sh})')

print('UPDATE_OK')
PY

echo "[update] pós-validação..."
if command -v docker >/dev/null 2>&1; then
  docker exec "${APP_CONTAINER}" sh -lc 'python /app/ops/check_data_divergence.py'
  SMOKE_URL="http://127.0.0.1:${APP_PORT}"
else
  python /workspace/ops/check_data_divergence.py
  SMOKE_URL="http://127.0.0.1:8080"
fi
"$BASE_DIR/scripts/smoke.sh" "$SMOKE_URL"

echo "[update] concluído"
