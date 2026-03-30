# Bar Rua Direita Dashboard

Fonte de verdade do código e operação local da stack.

## Estrutura
- `main.py` — backend FastAPI
- `templates/` — frontend Jinja
- `pareto.js` — lógica de Pareto/drilldown
- `ops/check_data_divergence.py` — checagem de divergência de dados
- `docker-compose.yml` — stack app+db
- `scripts/backup-db.sh` — backup rápido do Postgres
- `scripts/smoke.sh` — validação funcional básica

## Hardening aplicado
1. Fonte de código foi sincronizada do container em produção para este diretório.
2. Compose padronizado com variáveis via `.env` (não versionar segredos).
3. Entrada de Página 4 removida temporariamente (até regra de negócio ser fechada).
4. Endpoint `/pareto_items` ativo para drilldown sem 404.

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
./scripts/smoke.sh http://127.0.0.1:8088
```

## Backup de banco
```bash
./scripts/backup-db.sh ./backups
```

## Próximos passos recomendados
- Rotacionar `ADMIN_UPDATE_TOKEN` e `POSTGRES_PASSWORD`.
- Fechar regra de negócio da Página 4 e implementar backend correspondente.
- Definir rotina de atualização de dados com trilha de auditoria (quem/quando/arquivo).
