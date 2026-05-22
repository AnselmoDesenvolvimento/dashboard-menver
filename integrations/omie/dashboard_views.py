from sqlalchemy import text


def ensure_dashboard_compatibility_views(engine) -> None:
    """Expose normalized Omie data with the legacy dashboard table contract."""
    statements: list[str] = []
    for business_slug in ("brd", "gam"):
        statements.extend(
            statement.format(business_slug=business_slug)
            for statement in (
        """
        CREATE OR REPLACE VIEW omie_pagamentos_compat_{business_slug} AS
        SELECT
            ROW_NUMBER() OVER (ORDER BY payment_date NULLS LAST, id) AS id,
            payment_date AS pgto_date,
            tag,
            value::numeric(14,2) AS valor,
            account_plan_name AS plano_contas,
            counterparty AS destino,
            description AS observacoes,
            NULL::text AS banco,
            status,
            due_date AS venc_date
        FROM financial_transactions_normalized
        WHERE business_slug = '{business_slug}'
          AND payment_date IS NOT NULL
          AND COALESCE(dre_flag, FALSE) = TRUE
          AND COALESCE(is_capital_movement, FALSE) = FALSE
        """,
        """
        CREATE OR REPLACE VIEW omie_provisionamentos_compat_{business_slug} AS
        SELECT
            ROW_NUMBER() OVER (ORDER BY due_date NULLS LAST, id) AS id,
            due_date AS venc_date,
            tag,
            value::numeric(14,2) AS valor,
            account_plan_name AS plano_contas,
            counterparty AS destino,
            description AS observacoes,
            NULL::text AS banco,
            'Provisionado'::text AS status
        FROM financial_transactions_normalized
        WHERE business_slug = '{business_slug}'
          AND due_date IS NOT NULL
          AND payment_date IS NULL
          AND status IN ('A VENCER', 'ATRASADO')
          AND COALESCE(dre_flag, FALSE) = TRUE
          AND COALESCE(is_capital_movement, FALSE) = FALSE
        """,
        """
        CREATE OR REPLACE VIEW omie_compras_compat_{business_slug} AS
        SELECT
            ROW_NUMBER() OVER (ORDER BY competence_date NULLS LAST, id) AS id,
            competence_date AS comp_date,
            payment_date AS pgto_date,
            due_date AS venc_date,
            tag,
            value::numeric(14,2) AS valor,
            account_plan_name AS plano_contas,
            counterparty AS destino,
            description AS observacoes,
            NULL::text AS banco,
            status
        FROM financial_transactions_normalized
        WHERE business_slug = '{business_slug}'
          AND competence_date IS NOT NULL
          AND COALESCE(dre_flag, FALSE) = TRUE
          AND COALESCE(is_capital_movement, FALSE) = FALSE
        """,
            )
        )
    with engine.begin() as conn:
        for statement in statements:
            conn.execute(text(statement))
