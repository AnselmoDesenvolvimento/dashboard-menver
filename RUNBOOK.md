# RUNBOOK — Dashboard Bar Rua Direita / GAM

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
cd /root/.openclaw/workspace/menver/bar-rua-direita-dashboard
./scripts/update_from_drive.sh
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
- Smoke OK (`/`, `/pareto`, `/pareto_items`)
- Dashboard renderizando BRD/GAM sem erro

---

## 4) Diagnóstico rápido de erro

### Ver status da última execução
```bash
curl -s http://127.0.0.1:8088/admin/update-data/status | jq
```

### Erros comuns
- `No such file or directory` → caminho do `UPDATE_COMMAND` incorreto
- `gog: command not found` → montagem/binário gog indisponível no container
- `unauthorized` → modo com token ativo e token inválido
- erro no smoke por porta → validar contexto host/container (8088/8080)

---

## 5) Recuperação / rollback

### Backup
```bash
cd /root/.openclaw/workspace/menver/bar-rua-direita-dashboard
./scripts/backup-db.sh ./backups
```

### Restore (quando necessário)
> Executar com cautela e janela de manutenção.
```bash
gunzip -c ./backups/<arquivo>.sql.gz | docker exec -i bar-rua-direita-dashboard-db-1 psql -U brd -d bar_rua_direita
```

---

## 6) Regras de continuidade

- Toda mudança estrutural deve ser versionada no workspace.
- Sempre validar com DQ + smoke após intervenção.
- Não reativar Página 4 sem regra de negócio formal definida.
- Manter este runbook atualizado a cada alteração relevante.
