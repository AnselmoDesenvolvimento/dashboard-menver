# Deploy seguro — dashboard-menver

Este documento prepara o deploy da aplicação `dashboard-menver` em uma VPS exclusiva, sem executar deploy automaticamente e sem alterar a aplicação original `bar-rua-direita-dashboard`.

## 1. Como o projeto roda hoje

A aplicação roda com Docker Compose:

- serviço `app`: FastAPI via `uvicorn main:app`;
- serviço `db`: PostgreSQL `postgres:16-alpine`;
- porta pública/local padrão: `8092`;
- porta interna do container: `8092`;
- banco definido por `DATABASE_URL`;
- fonte padrão dos dashboards: `APP_DATA_SOURCE=google_sheet`;
- endpoint público de webhook Omie: `/omie/webhooks`.

A aplicação antiga usa outro diretório, outro compose e outra porta. Não reutilizar volumes, containers, `.env`, banco ou diretório da aplicação antiga.

## 2. Portas recomendadas

Para evitar conflito com a aplicação antiga:

```env
APP_PORT=8092
APP_INTERNAL_PORT=8092
```

Em proxy reverso, publicar somente HTTPS externo e encaminhar para:

```text
http://127.0.0.1:8092
```

## 3. Variáveis de ambiente de produção

Obrigatórias/recomendadas:

```env
APP_NAME=dashboard-menver
APP_ENV=production
APP_HOST=0.0.0.0
APP_PORT=8092
APP_INTERNAL_PORT=8092
APP_DATA_SOURCE=google_sheet

POSTGRES_DB=dashboard_menver
POSTGRES_USER=dashboard_menver
POSTGRES_PASSWORD=<senha-forte>
DATABASE_URL=postgresql+psycopg2://dashboard_menver:<senha-forte>@db:5432/dashboard_menver

ADMIN_UPDATE_TOKEN=<token-forte>
ALLOW_UNAUTH_UPDATE=false

OMIE_SYNC_ENABLED=true
OMIE_WEBHOOK_ENABLED=true
OMIE_SHADOW_MODE=true
OMIE_APP_KEY=<segredo>
OMIE_APP_SECRET=<segredo>
OMIE_REGISTROS_POR_PAGINA=100
OMIE_API_TIMEOUT=60
OMIE_SYNC_START_DATE=2025-01-01
OMIE_INCREMENTAL_LOOKBACK_DAYS=15

UPDATE_WORKDIR=/app
UPDATE_COMMAND=./scripts/update_from_drive.sh
UPDATE_TIMEOUT_SEC=1800
UPDATE_LOCK_PATH=/tmp/dashboard_menver_update.lock
UPDATE_LOG_DIR=/tmp
```

Se a fonte Google Sheets continuar ativa como rollback, também configurar o ambiente `gog`/Google Drive conforme o runbook, sem gravar credenciais no repositório.

## 4. Healthcheck

Endpoint:

```text
GET /health
```

Resposta esperada:

```json
{"ok": true}
```

Validação manual:

```bash
curl -fsS http://127.0.0.1:8092/health
```

O `docker-compose.yml` já contém healthcheck apontando para a porta interna configurada.

## 5. Inicialização/migração do banco

Após subir a stack, inicializar estruturas Omie:

```bash
docker compose run --rm app python scripts/init_omie_storage.py
```

Esse comando cria/ajusta tabelas locais da integração Omie e preserva dados existentes.

## 6. Sincronização histórica inicial

Antes de promover Omie como fonte oficial, rodar em modo sombra:

```bash
docker compose run --rm app python scripts/sync_omie_categories.py --business-slug brd
docker compose run --rm app python scripts/sync_omie_full.py --business-slug brd --start-date 2025-01-01 --end-date YYYY-MM-DD
```

Substituir `YYYY-MM-DD` pela data final desejada.

Validar auditoria:

```text
https://<dominio>/admin/omie-audit?business=brd&start_date=2026-05-10&end_date=2026-05-16&token=<ADMIN_UPDATE_TOKEN>
```

## 7. Webhook público Omie

Endpoint:

```text
POST https://<dominio>/omie/webhooks?business=brd
```

Regras:

- `OMIE_WEBHOOK_ENABLED=true`;
- endpoint apenas enfileira o payload e responde rapidamente;
- não chama API Omie durante a requisição;
- processamento ocorre por comando separado.

Processar fila:

```bash
docker compose run --rm app python scripts/process_omie_webhook_events.py --business-slug brd --limit 50
```

Sugestão operacional: agendar o comando via cron/systemd timer na VPS.

## 8. Smoke test pós-subida

```bash
./scripts/smoke.sh http://127.0.0.1:8092
curl -fsS http://127.0.0.1:8092/health
```

Também validar:

```bash
curl -fsS "http://127.0.0.1:8092/admin/update-data/status?token=<ADMIN_UPDATE_TOKEN>"
```

## 9. Sequência segura de deploy

1. Preparar VPS nova e diretório exclusivo para `dashboard-menver`.
2. Copiar código ou clonar repositório.
3. Criar `.env` de produção sem reutilizar `.env` da aplicação antiga.
4. Subir stack:
   ```bash
   docker compose up -d --build
   ```
5. Inicializar persistência:
   ```bash
   docker compose run --rm app python scripts/init_omie_storage.py
   ```
6. Rodar healthcheck e smoke.
7. Rodar sincronização histórica em modo sombra.
8. Conferir `/admin/omie-audit`.
9. Configurar proxy HTTPS.
10. Configurar webhook Omie apontando para `/omie/webhooks?business=brd`.
11. Configurar processamento periódico da fila.

## 10. Garantia de não alteração da aplicação antiga

Não executar comandos no diretório da aplicação antiga.

Checklist:

- [ ] VPS ou diretório exclusivo para `dashboard-menver`;
- [ ] compose project separado;
- [ ] volumes Docker separados;
- [ ] porta `8092` para Menver;
- [ ] porta antiga preservada;
- [ ] banco separado ou, no mínimo, volume separado;
- [ ] nenhum arquivo em `bar-rua-direita-dashboard` alterado.

## 11. Rollback

### Rollback de aplicação

1. Identificar commit anterior.
2. Voltar código:
   ```bash
   git checkout <commit-anterior>
   docker compose up -d --build
   ```
3. Validar:
   ```bash
   curl -fsS http://127.0.0.1:8092/health
   ./scripts/smoke.sh http://127.0.0.1:8092
   ```

### Rollback de dados

Antes de mudanças relevantes:

```bash
./scripts/backup-db.sh ./backups
```

Restaurar somente se o problema envolver dados:

```bash
gunzip -c ./backups/<arquivo>.sql.gz | docker exec -i dashboard-menver-db-1 psql -U dashboard_menver -d dashboard_menver
```

### Rollback de fonte

Enquanto a integração Omie não estiver validada:

```env
APP_DATA_SOURCE=google_sheet
OMIE_SHADOW_MODE=true
```

Recriar/reiniciar app:

```bash
docker compose up -d --build app
```

Isso mantém o dashboard usando Google Sheets, mesmo com dados Omie carregados em paralelo.

## 12. O que não fazer no primeiro deploy

- Não apontar o domínio da aplicação antiga para esta stack.
- Não reutilizar token, `.env` ou volume da aplicação antiga.
- Não ativar `APP_DATA_SOURCE=omie_database` como fonte oficial antes da auditoria.
- Não gravar `OMIE_APP_KEY` ou `OMIE_APP_SECRET` no repositório.
- Não executar sincronização histórica sem backup prévio.
