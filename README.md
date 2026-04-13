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
./scripts/smoke.sh http://127.0.0.1:8088
```

## Backup de banco
```bash
./scripts/backup-db.sh ./backups
```

## Próximos passos recomendados
- Rotacionar `ADMIN_UPDATE_TOKEN` e `POSTGRES_PASSWORD`.
- Formalizar governança de publicação entre branch local, GitHub e produção.
- Definir rotina de atualização de dados com trilha de auditoria (quem/quando/arquivo).
