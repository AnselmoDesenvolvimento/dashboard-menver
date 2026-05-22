# RUNBOOK — Dashboard Menver

## Objetivo
Guia operacional rápido para manter o dashboard atualizado com confiabilidade.

---

## 1) Atualização padrão (produção)

### Via interface
1. Abrir dashboard.
2. Clicar em **Atualizar Dados**.
3. Aguardar status:
   - **Amarelo** = atualizando
   - **Verde** = concluído
   - **Vermelho** = erro

### Via terminal (fallback)
```bash
cd /root/.openclaw/workspace/menver/dashboard-menver
./scripts/update_from_drive.sh --preflight
./scripts/update_from_drive.sh
```

### Via deploy seguro da aplicação
```bash
cd /root/.openclaw/workspace/menver/dashboard-menver
APP_URL=http://127.0.0.1:8092 ./scripts/production_deploy_safe.sh
```

---

## 2) O que a atualização faz

1. Baixa 6 arquivos do Drive:
   - BRD: compra, pagamento, vencimento
   - GAM: compra, pagamento, vencimento
2. Lê abas principais (prioriza sufixo `(2)`).
3. Substitui totalmente as 6 tabelas no Postgres.
4. Executa validação de qualidade (`DQ`).
5. Executa smoke test do dashboard.

---

## 3) Critérios de sucesso

- Status final do update: `success` (returncode 0)
- `DQ_OK`
- Smoke OK (`/?page=1`, `/?page=5`, `/pareto`, `/pareto_items`)
- Dashboard renderizando BRD/GAM sem erro

## 3.1 Critérios de abortar antes de publicar

- `bash -n` falhar em `scripts/update_from_drive.sh` ou `scripts/smoke.sh`
- Endpoint `/admin/update-data/status` não responder na versão corrente
- Smoke da versão corrente falhar antes do rebuild
- Backup do banco não for gerado com sucesso

## 3.2 Critérios de rollback imediato

- App não voltar a responder após `docker compose up -d --build`
- Smoke pós-release falhar
- Página 5 renderizar erro ao abrir metas do mês corrente
- Endpoint `/admin/update-data/status` deixar de responder após o release

--- 

## 4) Diagnóstico rápido de erro

### Ver status da última execução
```bash
curl -s http://127.0.0.1:8092/admin/update-data/status | jq
```

### Erros comuns
- `No such file or directory` → caminho do `UPDATE_COMMAND` incorreto
- `gog: command not found` / `gog indisponível` → montagem/binário gog indisponível no container
- `credentials.json do gog não encontrado` → falta montar o diretório autenticado do `gog`
- `gog sem credenciais OAuth utilizáveis` → executar autenticação OAuth do `gog` antes do update
- `unauthorized` → modo com token ativo e token inválido
- erro no smoke por porta → validar contexto host/container (8092/8080)

---

## 5) Recuperação / rollback

### Backup
```bash
cd /root/.openclaw/workspace/menver/dashboard-menver
./scripts/backup-db.sh ./backups
```

### Restore (quando necessário)
> Executar com cautela e janela de manutenção.
```bash
gunzip -c ./backups/<arquivo>.sql.gz | docker exec -i dashboard-menver-db-1 psql -U brd -d bar_rua_direita
```

### Retomada da aplicação para a versão anterior
1. Identificar o commit anterior salvo no manifesto `backups/release-<timestamp>/release.env`.
2. Voltar o código da aplicação:
```bash
git checkout <commit_anterior>
docker compose up -d --build
```
3. Validar com smoke:
```bash
./scripts/smoke.sh http://127.0.0.1:8092
```
4. Restaurar a base apenas se o problema envolver inconsistência de dados ou falha durante atualização:
```bash
gunzip -c ./backups/<arquivo>.sql.gz | docker exec -i dashboard-menver-db-1 psql -U brd -d bar_rua_direita
```

---

## 6) Regras de continuidade

- Toda mudança estrutural deve ser versionada no workspace.
- Sempre validar com DQ + smoke após intervenção.
- Não reativar Página 4 sem regra de negócio formal definida.
- Manter rollback para a fonte Google Sheets até a integração Omie estar validada.
- Manter este runbook atualizado a cada alteração relevante.
