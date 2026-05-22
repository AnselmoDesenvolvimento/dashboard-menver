# Dashboard Menver

Fonte de verdade do código e operação local da stack.

## Estrutura
- `main.py` — backend FastAPI
- `templates/` — frontend Jinja
- `pareto.js` — lógica de Pareto/drilldown
- `ops/check_data_divergence.py` — checagem de divergência de dados
- `docker-compose.yml` — stack app+db
- `scripts/backup-db.sh` — backup rápido do Postgres
- `scripts/smoke.sh` — validação funcional básica

## Estado atual
1. O repositório local é a fonte de trabalho e pode divergir da produção até haver deploy intencional.
2. Compose padronizado com variáveis via `.env` (não versionar segredos).
3. O dashboard já opera com navegação por páginas 1 a 6.
4. A Página 5 consolida metas por macrogrupo e redistribuição por contas com leitura do mês corrente.
5. A Página 6 concentra previsibilidade com Monte Carlo, histórico de runs e revisão de confiabilidade.
6. Endpoint `/pareto_items` ativo para drilldown sem 404.

## Setup
```bash
cp .env.example .env
# edite .env (principalmente ADMIN_UPDATE_TOKEN e senha do banco)
```

## Subir/atualizar
```bash
docker compose up -d --build
```

## Smoke test
```bash
./scripts/smoke.sh http://127.0.0.1:8092
```

## Backup de banco
```bash
./scripts/backup-db.sh ./backups
```

## Pré-checar atualização legada via Google Sheets
```bash
./scripts/update_from_drive.sh --preflight
```

O preflight valida a presença do binário `gog`, da configuração local esperada e de `GOG_ACCOUNT` antes de qualquer download ou substituição de tabelas.

Para ambiente local, configure no `.env` apenas os caminhos de montagem necessários:
```env
GOG_BIN_PATH=/caminho/host/para/gog
GOG_CONFIG_DIR=/caminho/host/para/gogcli
RCLONE_CONFIG_DIR=/caminho/host/para/rclone
```

O fluxo usa autenticação OAuth já estabelecida pelo `gog`; `LOGIN` e `PASSWORD` simples não substituem a configuração do `gog`.

## Inicializar persistência local Omie
```bash
python ./scripts/init_omie_storage.py
```

O comando usa `DATABASE_URL` e cria apenas a estrutura local necessária para desenvolvimento da integração Omie. Ele não consome a API nem altera a fonte atual do dashboard.

## Sincronizar categorias Omie
```bash
python ./scripts/sync_omie_categories.py --business-slug brd
```

O comando usa `OMIE_APP_KEY`, `OMIE_APP_SECRET`, `OMIE_API_TIMEOUT` e `OMIE_REGISTROS_POR_PAGINA` do ambiente. As categorias sem classificação são listadas em `reports/omie_categories_unclassified.json` para revisão manual.

### Edição segura da classificação de categorias
- A classificação padrão é automática e usa o prefixo gerencial do grupo pai, mesmo quando houver numeração antes dele, como `1.1. REC - ...` ou `3.4. GF - ...`.
- Para exceções futuras, use a tabela `omie_category_classification_overrides`, keyed por `business_slug + codigo` da categoria. Overrides explícitos têm prioridade sobre a regra automática e evitam alterar código quando o plano de contas mudar no Omie.
- Categorias sem classificação continuam sendo exportadas para revisão manual em `reports/omie_categories_unclassified.json`.

Comandos de manutenção:
```bash
python ./scripts/manage_omie_category_overrides.py --business-slug brd list
python ./scripts/manage_omie_category_overrides.py --business-slug brd set --codigo 9.9 --macro-group Gastos_Fixos --tag Gastos_Fixos --dre-flag true --flc-flag true --reason "Ajuste aprovado"
python ./scripts/manage_omie_category_overrides.py --business-slug brd delete --codigo 9.9
```

## Sincronizar movimentos financeiros brutos Omie
```bash
python ./scripts/sync_omie_movements_raw.py --business-slug brd --start-date 01/05/2026 --end-date 03/05/2026 --date-filter-type emissao
```

Filtros aceitos: `emissao`, `vencimento`, `previsao`, `pagamento`, `inclusao`, `alteracao`. A carga grava apenas dados brutos em `omie_movements_raw`, deduplicando por `business_slug + nCodTitulo + nCodMovCC + nCodBaixa + cCodCateg`.

## Normalizar movimentos Omie
```bash
python ./scripts/normalize_omie_movements.py --business-slug brd --start-date 10/05/2026 --end-date 16/05/2026
```

O comando transforma linhas brutas de `omie_movements_raw` em `financial_transactions_normalized`, ignora movimentos `CANCELADO`, preserva movimentações de capital fora da DRE gerencial e gera `reports/omie_normalization_report.json`.

## Comparar Google Sheets vs Omie em modo sombra
```bash
python ./scripts/compare_omie_shadow.py --business-slug brd --start-date 10/05/2026 --end-date 16/05/2026
```

O relatório compara a base legada (`pagamentos.pgto_date`) com o Omie normalizado (`payment_date`) em base caixa e grava `reports/omie_shadow_comparison.json`.

## Receber e processar Webhooks Omie
Com `OMIE_WEBHOOK_ENABLED=true`, o endpoint local recebe eventos em:
```text
POST /omie/webhooks?business=brd
```

O endpoint apenas grava o payload completo em `omie_webhook_events` com status `pending` e responde rapidamente. O processamento ocorre fora da requisição:
```bash
python ./scripts/process_omie_webhooks.py --business-slug brd --limit 50
```

O worker lê eventos pendentes, tenta identificar entidade/evento, roda sincronização incremental por uma janela curta e marca cada evento como `processed` ou `error`.

## Sincronização incremental e histórica Omie
A janela incremental padrão é controlada por:
```bash
OMIE_INCREMENTAL_LOOKBACK_DAYS=15
```

Processar eventos pendentes recebidos por webhook:
```bash
python ./scripts/process_omie_webhook_events.py --business-slug brd --limit 50
```

Rodar uma sincronização incremental manual:
```bash
python ./scripts/sync_omie_incremental.py --business-slug brd --lookback-days 15
```

Rodar uma sincronização histórica:
```bash
python ./scripts/sync_omie_full.py --business-slug brd --start-date 2026-05-10 --end-date 2026-05-16
```

Todos os comandos são idempotentes: a carga bruta deduplica por `business_slug + nCodTitulo + nCodMovCC + nCodBaixa + cCodCateg`, e a normalização atualiza a mesma `source_line_id` sem duplicar linhas.

## Próximos passos recomendados
- Rotacionar `ADMIN_UPDATE_TOKEN` e `POSTGRES_PASSWORD`.
- Formalizar governança de publicação entre branch local, GitHub e produção.
- Definir rotina de atualização de dados com trilha de auditoria (quem/quando/arquivo).
- Manter a fonte Google Sheets como rollback até a integração Omie ser validada.
