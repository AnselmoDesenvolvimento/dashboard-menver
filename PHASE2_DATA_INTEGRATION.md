# Fase 2 — Integração e Qualidade dos Dados

Status: iniciado em 2026-03-09.

## Baseline executado
- DQ script: `DQ_OK`
- Cobertura de datas primárias: 100% em todas as 6 tabelas
- Janela de dados atual:
  - pagamentos / pagamentos_gam: até 2026-02
  - compras / provisionamentos (BRD e GAM): até 2026-04

## Próxima atualização (entrada via Google Sheets)
Objetivo: garantir que cada base alimente a tabela correta sem troca de fontes.

### Mapeamento esperado
- BRD
  - Filtro Compra -> `compras`
  - Filtro Pagamento -> `pagamentos`
  - Filtro Vencimento -> `provisionamentos`
- GAM
  - Filtro Compra -> `compras_gam`
  - Filtro Pagamento -> `pagamentos_gam`
  - Filtro Vencimento -> `provisionamentos_gam`

### Checks obrigatórios após carga
1. `python /app/ops/check_data_divergence.py`
2. Contagem por tabela (não pode zerar; variação extrema precisa justificativa)
3. Percentual de data primária não-nula (esperado alto; hoje 100%)
4. Presença de tags críticas (`Receitas`, `Gastos_Variaveis`)
5. Validação funcional no dashboard (`./scripts/smoke.sh`)

### Critério de aceite da atualização
- DQ = OK
- Smoke = OK
- Sem 404 em Pareto drilldown
- Página 1/2/3 carregando BRD e GAM com filtros
