from datetime import date
from typing import Any

from sqlalchemy import text

from omie_storage import create_omie_engine


def build_omie_audit_snapshot(
    database_url: str,
    *,
    business_slug: str = "brd",
    start_date: date | None = None,
    end_date: date | None = None,
) -> dict[str, Any]:
    engine = create_omie_engine(database_url)
    is_sqlite = engine.dialect.name == "sqlite"
    try:
        with engine.connect() as conn:
            categories_total = conn.execute(
                text(
                    """
                    SELECT COUNT(*)
                    FROM omie_categories
                    WHERE business_slug = :business_slug
                    """
                ),
                {"business_slug": business_slug},
            ).scalar_one()
            categories_unclassified = conn.execute(
                text(
                    """
                    SELECT codigo, descricao
                    FROM omie_categories
                    WHERE business_slug = :business_slug
                      AND macro_group IS NULL
                    ORDER BY codigo
                    """
                ),
                {"business_slug": business_slug},
            ).mappings().all()
            raw_total = conn.execute(
                text(
                    """
                    SELECT COUNT(*)
                    FROM omie_movements_raw
                    WHERE business_slug = :business_slug
                    """
                ),
                {"business_slug": business_slug},
            ).scalar_one()
            normalized_total = conn.execute(
                text(
                    """
                    SELECT COUNT(*)
                    FROM financial_transactions_normalized
                    WHERE business_slug = :business_slug
                      AND source = 'omie'
                    """
                ),
                {"business_slug": business_slug},
            ).scalar_one()
            last_category_sync = conn.execute(
                text(
                    """
                    SELECT MAX(synced_at)
                    FROM omie_categories
                    WHERE business_slug = :business_slug
                    """
                ),
                {"business_slug": business_slug},
            ).scalar_one()
            last_raw_import = conn.execute(
                text(
                    """
                    SELECT MAX(imported_at)
                    FROM omie_movements_raw
                    WHERE business_slug = :business_slug
                    """
                ),
                {"business_slug": business_slug},
            ).scalar_one()
            last_jobs = conn.execute(
                text(
                    """
                    SELECT job_type, started_at, finished_at, status, error_message
                    FROM omie_sync_jobs
                    WHERE error_message IS NOT NULL
                    ORDER BY started_at DESC NULLS LAST
                    LIMIT 5
                    """
                )
            ).mappings().all()
            last_webhook_errors = conn.execute(
                text(
                    """
                    SELECT event_id, received_at, status, error_message
                    FROM omie_webhook_events
                    WHERE error_message IS NOT NULL
                    ORDER BY received_at DESC NULLS LAST
                    LIMIT 5
                    """
                )
            ).mappings().all()
            month_expr = (
                "date(COALESCE(payment_date, due_date, competence_date), 'start of month')"
                if is_sqlite
                else "date_trunc('month', COALESCE(payment_date, due_date, competence_date))::date"
            )
            monthly_summary = conn.execute(
                text(
                    f"""
                    SELECT
                      {month_expr} AS month,
                      macro_group,
                      COUNT(*) AS transactions,
                      COALESCE(SUM(value), 0) AS total
                    FROM financial_transactions_normalized
                    WHERE business_slug = :business_slug
                      AND source = 'omie'
                    GROUP BY 1, 2
                    ORDER BY month DESC, macro_group
                    LIMIT 24
                    """
                ),
                {"business_slug": business_slug},
            ).mappings().all()

            if is_sqlite:
                google_available = bool(
                    conn.execute(
                        text(
                            """
                            SELECT COUNT(*)
                            FROM sqlite_master
                            WHERE type='table' AND name='pagamentos'
                            """
                        )
                    ).scalar_one()
                )
            else:
                google_available = conn.execute(
                    text(
                        """
                        SELECT to_regclass('public.pagamentos') IS NOT NULL
                        """
                    )
                ).scalar_one()
            comparison = None
            if google_available and start_date and end_date:
                legacy_rows = conn.execute(
                    text(
                        """
                        SELECT tag AS macro_group, COALESCE(SUM(valor), 0) AS total
                        FROM pagamentos
                        WHERE pgto_date BETWEEN :start_date AND :end_date
                          AND tag IN ('Receitas', 'Gastos_Variaveis', 'Gastos_Fixos', 'Investimentos')
                        GROUP BY tag
                        """
                    ),
                    {"start_date": start_date, "end_date": end_date},
                ).fetchall()
                omie_rows = conn.execute(
                    text(
                        """
                        SELECT macro_group, COALESCE(SUM(value), 0) AS total
                        FROM financial_transactions_normalized
                        WHERE business_slug = :business_slug
                          AND source = 'omie'
                          AND payment_date BETWEEN :start_date AND :end_date
                          AND dre_flag = TRUE
                          AND is_capital_movement = FALSE
                          AND macro_group IN ('Receitas', 'Gastos_Variaveis', 'Gastos_Fixos', 'Investimentos')
                        GROUP BY macro_group
                        """
                    ),
                    {
                        "business_slug": business_slug,
                        "start_date": start_date,
                        "end_date": end_date,
                    },
                ).fetchall()
                legacy_totals = {name: float(total or 0) for name, total in legacy_rows}
                omie_totals = {name: float(total or 0) for name, total in omie_rows}
                comparison_rows = []
                for macro_group in ("Receitas", "Gastos_Variaveis", "Gastos_Fixos", "Investimentos"):
                    google_sheet_total = legacy_totals.get(macro_group, 0.0)
                    omie_total = omie_totals.get(macro_group, 0.0)
                    comparison_rows.append(
                        {
                            "macro_group": macro_group,
                            "google_sheet_total": google_sheet_total,
                            "omie_total": omie_total,
                            "difference": omie_total - google_sheet_total,
                        }
                    )
                comparison = {
                    "start_date": start_date,
                    "end_date": end_date,
                    "rows": comparison_rows,
                }
    finally:
        engine.dispose()

    return {
        "business_slug": business_slug,
        "categories_total": int(categories_total or 0),
        "categories_unclassified": [dict(row) for row in categories_unclassified],
        "raw_total": int(raw_total or 0),
        "normalized_total": int(normalized_total or 0),
        "last_category_sync": last_category_sync,
        "last_raw_import": last_raw_import,
        "last_errors": [dict(row) for row in [*last_jobs, *last_webhook_errors]],
        "monthly_summary": [dict(row) for row in monthly_summary],
        "google_available": bool(google_available),
        "comparison": comparison,
    }
