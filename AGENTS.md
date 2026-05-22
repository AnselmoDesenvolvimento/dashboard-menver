# AGENTS.md — dashboard-menver

## Escopo
Trabalhe exclusivamente dentro deste repositório. Não altere arquivos fora da pasta `dashboard-menver`.

## Objetivo do projeto
Evoluir a aplicação copiada de `bar-rua-direita-dashboard` para uma nova aplicação chamada `dashboard-menver`, com alimentação financeira via API e Webhooks do Omie, preservando a compatibilidade com a fonte atual via Google Sheets.

## Regras de segurança
- Não alterar visual, dashboards, templates ou regras financeiras sem pedido explícito.
- Não remover a fonte Google Sheets.
- Toda integração Omie deve funcionar primeiro em modo sombra.
- Nenhuma credencial real deve ser gravada no repositório.
- `.env` é local e não deve ser versionado.
- `.env.example` deve conter apenas variáveis sem valores sensíveis.

## Porta local
Use preferencialmente `127.0.0.1:8092`.

## Estratégia de implementação
- Trabalhar por sprints pequenas.
- Antes de alterar, apresentar plano curto.
- Ao final, informar arquivos alterados, comandos executados e testes realizados.
- Evitar refatorações amplas.
- Criar testes simples para normalização e classificação financeira.

## Integração Omie
A Categoria do Omie será o campo central de classificação gerencial.
Prefixos:
- REC = Receitas
- GV = Gastos Variáveis
- GF = Gastos Fixos
- INVT = Investimentos
- MOVIMENTAÇÕES DE CAPITAL / FINANCIAMENTO = fora da DRE gerencial

## Critério principal
A aplicação deve conseguir voltar imediatamente para a fonte Google Sheets por variável de ambiente.
