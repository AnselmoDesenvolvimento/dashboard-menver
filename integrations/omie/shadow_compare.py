import json
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any

from sqlalchemy import text

from omie_storage import create_omie_engine


COMPARABLE_MACRO_GROUPS = ("Receitas", "Gastos_Variaveis", "Gastos_Fixos", "Investimentos")


def _parse_date(value: str):
    return datetime.strptime(value, "%d/%m/%Y").date()


def _empty_totals() -> dict[str, float]:
    return {group: 0.0 for group in COMPARABLE_MACRO_GROUPS}


def compare_shadow_period(
    database_url: str,
    start_date: str,
    end_date: str,
    *,
    business_slug: str = "brd",
    report_path: str | Path = "reports/omie_shadow_comparison.json",
) -> dict[str, Any]:
    start = _parse_date(start_date)
    end = _parse_date(end_date)
    engine = create_omie_engine(database_url)
    try:
        with engine.connect() as conn:
            legacy_rows = conn.execute(
                text(
                    """
                    SELECT tag, COALESCE(SUM(valor), 0) AS total
                    FROM pagamentos
                    WHERE pgto_date BETWEEN :start AND :end
                      AND tag IN ('Receitas', 'Gastos_Variaveis', 'Gastos_Fixos', 'Investimentos')
                    GROUP BY tag
                    """
                ),
                {"start": start, "end": end},
            ).fetchall()
            omie_rows = conn.execute(
                text(
                    """
                    SELECT macro_group, COALESCE(SUM(value), 0) AS total
                    FROM financial_transactions_normalized
                    WHERE payment_date BETWEEN :start AND :end
                      AND business_slug = :business_slug
                      AND dre_flag = TRUE
                      AND is_capital_movement = FALSE
                      AND macro_group IN ('Receitas', 'Gastos_Variaveis', 'Gastos_Fixos', 'Investimentos')
                    GROUP BY macro_group
                    """
                ),
                {"start": start, "end": end, "business_slug": business_slug},
            ).fetchall()
    finally:
        engine.dispose()

    legacy = _empty_totals()
    omie = _empty_totals()
    for tag, total in legacy_rows:
        legacy[tag] = float(total or 0.0)
    for macro_group, total in omie_rows:
        omie[macro_group] = float(total or 0.0)

    rows = []
    for macro_group in COMPARABLE_MACRO_GROUPS:
        legacy_total = legacy[macro_group]
        omie_total = omie[macro_group]
        rows.append(
            {
                "macro_group": macro_group,
                "google_sheet_total": legacy_total,
                "omie_total": omie_total,
                "difference": omie_total - legacy_total,
            }
        )

    report = {
        "period": {"start_date": start_date, "end_date": end_date},
        "business_slug": business_slug,
        "basis": "cash",
        "rows": rows,
        "google_sheet_total": sum(legacy.values()),
        "omie_total": sum(omie.values()),
        "difference_total": sum(omie.values()) - sum(legacy.values()),
    }
    path = Path(report_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report
