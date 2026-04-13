# Documentação Completa — Aplicação Dashboard Bar Rua Direita / GAM

**Versão:** 1.3  
**Data:** 2026-04-13  
**Projeto:** `menver/bar-rua-direita-dashboard`

---

## 1) Objetivo da aplicação

O Dashboard Bar Rua Direita / GAM é uma aplicação web de gestão financeira para dois negócios:
- **Bar Rua Direita** (`business=brd`)
- **GAM Asian Bar** (`business=gam`)

A aplicação consolida indicadores financeiros e operacionais por período, com filtros por plano de contas, suportando:
- análise de resultado (receitas, gastos, lucratividade e rentabilidade);
- análise operacional (gastos fixos/variáveis/investimentos e margem de contribuição);
- análise de provisionamentos;
- análises de endividamento (Página 4);
- análise de metas por macrogrupo e redistribuição por contas (Página 5);
- análises probabilísticas de previsibilidade (Página 6) com Monte Carlo, sensibilidade, trilha de auditoria e revisão de confiabilidade.

Também existe um fluxo operacional de **atualização de dados via Google Drive** com validação de qualidade e smoke test.

---

## 2) Visão de arquitetura

### 2.1 Stack
- **Backend:** FastAPI (Python)
- **Template engine:** Jinja2
- **Visualização:** Plotly.js / Plotly Python
- **Banco:** PostgreSQL 16
- **ORM/DB access:** SQLAlchemy
- **Containerização:** Docker + Docker Compose
- **Integração de dados:** `gog` CLI (Google Drive)

### 2.2 Componentes principais
- `main.py`: API + regras de negócio + geração de gráficos
- `templates/dashboard.html`: interface principal
- `templates/_charts_render.html`: render dinâmico e binding de eventos de Pareto
- `pareto.js`: modal Pareto + drilldown de itens
- `scripts/update_from_drive.sh`: atualização de dados
- `ops/check_data_divergence.py`: quality gate / detecção de divergência
- `scripts/smoke.sh`: validação funcional pós-atualização

### 2.3 Fluxo macro
1. Usuário acessa `/` com filtros de período/negócio/plano.
2. Backend consulta tabelas no Postgres e monta métricas/séries.
3. Backend renderiza template com KPIs + gráficos Plotly.
4. Na Página 2, `pareto.js` habilita drilldown interativo:
   - clique no gráfico de barras;
   - chamada de `/pareto`;
   - clique em barra do Pareto;
   - chamada de `/pareto_items`.

---

## 3) Infraestrutura e deploy

## 3.1 `docker-compose.yml`
Serviços:
- `db` (Postgres): persistência em volume `pgdata`
- `app` (FastAPI): expõe `APP_PORT` (default `8088`) mapeado para porta interna `8080`

Montagens importantes no `app`:
- `./:/workspace` (código e scripts)
- `/usr/local/bin/gog:/usr/local/bin/gog:ro`
- `/root/.config/gogcli:/root/.config/gogcli:ro`

## 3.2 `Dockerfile`
Imagem base: `python:3.12-slim`
Instala:
- dependências Python (fastapi, uvicorn, jinja2, sqlalchemy, psycopg2, pandas, openpyxl, plotly)
- utilitários (`curl`, `unzip`, `rclone`)

## 3.3 Variáveis críticas (`.env`)
- `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`
- `ADMIN_UPDATE_TOKEN`
- `ALLOW_UNAUTH_UPDATE`
- `UPDATE_WORKDIR`, `UPDATE_COMMAND`, `UPDATE_TIMEOUT_SEC`
- `GOG_ACCOUNT`, `GOG_KEYRING_BACKEND`, `GOG_KEYRING_PASSWORD`

### 3.4 Segurança operacional
- Não versionar `.env` com segredos.
- Manter `ALLOW_UNAUTH_UPDATE=false` em produção.
- Rotacionar periodicamente:
  - `POSTGRES_PASSWORD`
  - `ADMIN_UPDATE_TOKEN`
  - senha do keyring do `gog`.

---

## 4) Back-end (FastAPI)

## 4.1 Endpoints HTTP

### `GET /`
Renderiza o dashboard HTML com filtros:
- globais: `business`, `plano`, `page`
- página 1: `p1_cards_start`, `p1_cards_end`, `p1_cards_preset`, `p1_start`, `p1_end`
- página 2: `p2_charts_start`, `p2_charts_end`, `p2_vel_start`, `p2_vel_end`, `p2_vel_preset`
- página 3: `p3_start`, `p3_end`, `p3_pe_mode`
- página 4: `p4_start`, `p4_end`
- página 5: `p5_forecast_revenue`, `p5_meta_variaveis_pct`, `p5_meta_fixos_pct`, `p5_meta_invest_pct`, `p5_save`
- página 6: `p6_horizon`, `p6_iterations`, `p6_target_revenue`, `p6_margin_floor`, `p6_runs_start`, `p6_runs_end`, `p6_runs_limit`, `p6_paths_lines`, `p6_run_id`, `p6_profit_min`, `p6_profit_max`, `p6_execute`

### `GET /pareto`
Calcula Pareto por `plano_contas` para um `tag` e `month` (com interseção opcional de janela de gráficos).

### `GET /pareto_items`
Drilldown por itens (destino/observações) de um `plano_contas` dentro do mês e tag selecionados.

### `POST /admin/update-data/start`
Dispara atualização assíncrona de dados (com lock e log).

### `GET /admin/update-data/status`
Retorna estado da atualização + tail do log.

### `GET /forecast/summary`
Executa simulação Monte Carlo e retorna resumo de previsibilidade (probabilidades, cenários, distribuição e sensibilidade).

### `GET /forecast/sensitivity/latest`
Retorna sensibilidade da última execução registrada.

### `GET /forecast/runs`
Retorna trilha de auditoria das simulações, com filtros por período, `run_id` e faixa de lucro P50.

### `GET /forecast/runs.csv`
Exporta CSV da trilha de auditoria respeitando os mesmos filtros de `/forecast/runs`.

### `GET /forecast/reliability/latest`
Retorna a última revisão de confiabilidade (backtest) registrada.

## 4.2 Motor de atualização assíncrona
Implementado por `_run_update_async` + thread daemon:
- executa comando shell configurável (`UPDATE_COMMAND`)
- registra log em arquivo
- aplica timeout
- atualiza estado em memória (`_update_state`)
- remove lock ao finalizar

## 4.3 Regras de cálculo principais
- Receitas totais = `Receitas + Receita_Nao_Operacional`
- Gastos totais = `|Gastos_Fixos| + |Gastos_Variaveis| + |Investimentos|`
- Resultado mensal = receita total - gastos totais
- Lucratividade (%) = resultado / receita de vendas
- Rentabilidade (%) = resultado / gastos totais
- Margem de contribuição (%) = (receita - gastos variáveis) / receita
- Ponto de equilíbrio = (custos fixos + investimentos) / margem de contribuição

---

## 5) Modelo de dados

## 5.1 Tabelas operacionais
- `compras`
- `pagamentos`
- `provisionamentos`
- `compras_gam`
- `pagamentos_gam`
- `provisionamentos_gam`

## 5.2 Colunas de referência
`comp_date`, `pgto_date`, `venc_date`, `tag`, `valor`, `plano_contas`, `destino`, `observacoes`, `banco`, `status`

## 5.3 Mapeamento por negócio
Função `_tables(business)`:
- `brd` -> `pagamentos`, `provisionamentos`, `compras`
- `gam` -> `pagamentos_gam`, `provisionamentos_gam`, `compras_gam`

## 5.4 Qualidade e auditoria
Script `ops/check_data_divergence.py` cria/atualiza snapshots em `dq_snapshots` com:
- volume de linhas
- datas min/max
- % não nulo da data primária
- soma de valores
- presença de tags críticas
- comparação com snapshot anterior para alertas de variação extrema

---

## 6) Front-end e experiência de uso

## 6.1 Estrutura visual
Arquivo: `templates/dashboard.html`

Componentes principais:
- cabeçalho com seleção de negócio/plano
- botão **Atualizar Dados** com indicador de status
- navegação por páginas (1, 2, 3, 4)
- filtros específicos por página
- grade de cards e gráficos

## 6.2 Mapa de telas (funcional)

### Página 1 — Resultados
- Cards de KPI (7)
- Faturamento
- Resultado
- Lucratividade
- Rentabilidade

### Página 2 — Operacional
- Receita vs Margem de contribuição
- 3 velocímetros (% gastos no faturamento)
- 3 gráficos de gastos (variáveis, fixos, investimentos)
- Clique nos gráficos de gasto abre Pareto

### Página 3 — Provisionamentos
- Receita vs Ponto de equilíbrio (base total ou só vendas)
- Provisionado de gastos variáveis/fixos/investimentos

### Página 4 — Endividamento
- Receita vs GV por compra/pagamento/vencimento
- Receitas vs margens por abordagem
- Saldo mensal e acumulado (pagamento - compra)

### Página 5 — Metas
- Formulário de metas por macrogrupo
- Tabela de metas por macrogrupo
- Tabelas de redistribuição por contas para:
  - gastos variáveis
  - gastos fixos
  - investimentos
- Colunas por conta:
  - `Conta`
  - `Participação`
  - `Meta R$`
  - `Realizado Pago`
  - `Provisionado`
  - `Pag. + Prov.`
- Comparação visual por cor nas colunas monetárias:
  - azul = dentro da meta
  - amarelo = a partir de 90% da meta
  - vermelho = acima da meta

Na tabela de macrogrupos, a aplicação também exibe:
- `Realizado Pago`
- `Provisionado`
- `Pag. + Prov.`

Esses valores usam a mesma lógica de leitura do mês corrente e da mesma referência de meta monetária do macrogrupo.

Regra de negócio atual da redistribuição:
- `Realizado Pago`, `Provisionado` e `Pag. + Prov.` usam sempre o mês corrente no fuso `America/Sao_Paulo`
- `Participação (%)` é calculada por macrogrupo usando a fórmula:
  - `(Realizado Pago + Provisionado da conta) / soma de (Realizado Pago + Provisionado) de todas as contas do macrogrupo no mês corrente`
- `Meta R$` da conta é calculada como:
  - `Meta total do macrogrupo x Participação da conta`
- Contas que tenham apenas provisionamento também entram na distribuição de `Participação (%)` e `Meta R$`
- A redistribuição é feita separadamente por macrogrupo e agrupada por `plano_contas`

### Página 6 — Previsibilidade
- Formulário de simulação (horizonte, iterações, meta, piso de margem)
- Cards executivos de probabilidade/risco
- Tabela de cenários P10/P50/P90
- Histograma de distribuição de lucro
- Tornado de sensibilidade + tabela detalhada
- Trilha de auditoria com filtros (`run_id`, lucro P50 min/máx, período)
- Exportação CSV da trilha
- Modal de ajuda com sumário por âncoras
- Indicador visual de execução (loader)

> Observação de governança: havia diretriz anterior para manter Página 4 adiada/oculta até regra formal; tecnicamente a página está implementada e acessível via rota/navegação atual.

## 6.3 Pareto e drilldown
Arquivo: `pareto.js`
- cria modal on-demand
- consulta endpoint `/pareto`
- renderiza barras + curva acumulada
- no clique da barra, consulta `/pareto_items`
- mostra tabela de itens com filtro de limite (Top 50/100/300/todos)

---

## 7) Pipeline de atualização de dados

## 7.1 Script principal
Arquivo: `scripts/update_from_drive.sh`

Etapas:
1. Download de 6 planilhas do Google Drive (IDs fixos)
2. Seleção de aba (prioriza nome com `(2)`)
3. Normalização de colunas e tipos
4. `TRUNCATE` + recarga total por tabela
5. Validação com `check_data_divergence.py`
6. Smoke test (`/`, `/pareto`, `/pareto_items`)

## 7.2 Mapeamento de origem para destino
- BRD compra -> `compras`
- BRD pagamento -> `pagamentos`
- BRD vencimento -> `provisionamentos`
- GAM compra -> `compras_gam`
- GAM pagamento -> `pagamentos_gam`
- GAM vencimento -> `provisionamentos_gam`

## 7.3 Critérios de sucesso da atualização
- retorno do script = 0
- `DQ_OK`
- smoke OK
- dashboard renderizando sem erros

---

## 8) Operação e suporte

## 8.1 Comandos úteis
Subir stack:
```bash
docker compose up -d --build
```

Smoke:
```bash
./scripts/smoke.sh http://127.0.0.1:8088
```

Backup:
```bash
./scripts/backup-db.sh ./backups
```

Status update:
```bash
curl -s http://127.0.0.1:8088/admin/update-data/status | jq
```

## 8.2 Erros comuns
- token inválido -> `unauthorized`
- lock ativo -> `update already running`
- `gog` indisponível -> falha de download
- erro de porta no smoke -> validar contexto host/container

## 8.3 Procedimento de intervenção segura para dev
1. Ler `README.md`, `RUNBOOK.md`, `PHASE2_DATA_INTEGRATION.md`.
2. Criar backup antes de alterações estruturais.
3. Aplicar alteração em branch dedicado.
4. Rodar update + DQ + smoke.
5. Validar páginas 1/2/3 (e 4 se aplicável).
6. Registrar mudança no runbook/documentação.

---

## 9) Mapa técnico de arquivos

- `main.py`: núcleo de API e lógica analítica
- `templates/dashboard.html`: template principal
- `templates/_charts_render.html`: render e binding de eventos
- `pareto.js`: modal + drilldown
- `scripts/update_from_drive.sh`: carga de dados
- `ops/check_data_divergence.py`: DQ
- `scripts/smoke.sh`: validação funcional
- `scripts/backup-db.sh`: backup PostgreSQL
- `docker-compose.yml`: orquestração
- `.env.example`: configuração base
- `RUNBOOK.md`: operação diária

---

## 10) Recomendações de evolução (próximos passos)

1. **Controle de versão formal** (git remoto + PR obrigatório).
2. **Auditoria de update** com usuário, horário e hash dos arquivos de entrada.
3. **Observabilidade**: logs estruturados e métricas (latência por endpoint).
4. **Testes automatizados** de regressão visual/matemática dos indicadores.
5. **Política de acesso** para endpoints administrativos (token + IP allowlist ou autenticação robusta).
6. **Governança da Página 4**: formalizar regra de negócio e critério de publicação.

---

## 11) Critérios atuais de previsibilidade (Página 6)

Critérios implementados para suportar previsibilidade com governança:

1. **Distribuição probabilística (Monte Carlo)** com iterações configuráveis.
2. **Cenários P10/P50/P90** para faturamento, lucro e margem.
3. **Probabilidade de bater meta** e **risco de margem abaixo do piso**.
4. **Sensibilidade** por variável (tornado + tabela numérica).
5. **Trilha de auditoria** de runs com filtros e export CSV.
6. **Revisão de confiabilidade** via backtest (selo Alta/Média/Baixa).
7. **UX operacional**: modal de ajuda, padrão BR para números e loader de execução.

### 11.1 Espaços de melhoria para tornar a Página 6 mais assertiva

Prioridade alta:
- **Janela de treino explícita para a simulação** (hoje a simulação usa histórico disponível; expor opção de janela de treino melhora transparência).
- **Versionamento de premissas** (salvar premissas com nome e finalidade de cenário).
- **Sensibilidade por elasticidade real** (substituir +10% fixo por elasticidades calibradas em histórico).

Prioridade média:
- **Calibração robusta de caudas** (distribuições assimétricas por variável em vez de normal única).
- **Comparação multi-run no painel** (até 3 runs lado a lado com deltas).
- **Alertas automáticos** quando probabilidade-meta < limiar ou risco de margem > limiar.

Prioridade operacional:
- **Tempo de execução e telemetria** por run no painel.
- **Página de histórico dedicada** (se trilha crescer acima de uso confortável no card atual).

## 12) Resumo executivo para onboarding técnico

Se um novo dev precisar assumir/intervir:
- Ambiente: Docker Compose com FastAPI + Postgres.
- Front-end: Jinja + Plotly + JS custom para Pareto.
- Dados: 6 bases Excel vindas do Drive, recarga total controlada por script.
- Qualidade: DQ snapshot + smoke obrigatório.
- Pontos críticos: cálculo financeiro por tag, consistência de datas, segurança do endpoint de update.

Com este material + `RUNBOOK.md`, o dev consegue diagnosticar, evoluir e operar a aplicação com segurança.
