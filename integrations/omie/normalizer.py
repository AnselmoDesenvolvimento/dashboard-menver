import json
from collections import Counter
from datetime import date, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import and_, select
from sqlalchemy.engine import Engine

from omie_storage import (
    create_omie_engine,
    financial_transactions_normalized,
    initialize_omie_storage,
    omie_categories,
    omie_movements_raw,
)


def _parse_date(value: str | date | None) -> date | None:
    if value is None or isinstance(value, date):
        return value
    return datetime.strptime(value, "%d/%m/%Y").date()


def _as_float(value: Any) -> float | None:
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _rateio_value(raw: dict[str, Any], category_code: str | None) -> float | None:
    for item in raw.get("categorias") or []:
        if not isinstance(item, dict):
            continue
        item_code = item.get("cCodCateg") or item.get("codigo_categoria")
        if str(item_code or "") != str(category_code or ""):
            continue
        for key in ("nValor", "nValorRateio", "nValorDistribuicao", "valor"):
            value = _as_float(item.get(key))
            if value is not None:
                return value
    return None


def _base_value(raw_row: dict[str, Any], raw_json: dict[str, Any]) -> float | None:
    rateio = _rateio_value(raw_json, raw_row.get("category_code"))
    if rateio is not None:
        return rateio
    return raw_row.get("title_value") if raw_row.get("title_value") is not None else raw_row.get("liquid_value")


def _signed_value(value: float | None, nature: str | None) -> float | None:
    if value is None:
        return None
    absolute = abs(float(value))
    if nature == "P":
        return -absolute
    if nature == "R":
        return absolute
    return float(value)


def _source_line_id(raw_row: dict[str, Any]) -> str:
    return "|".join(
        str(raw_row.get(field) or "")
        for field in ("source_id", "movement_id", "baixa_id", "category_code")
    )


def _load_raw_rows(engine: Engine, start_date: date, end_date: date, business_slug: str) -> list[dict[str, Any]]:
    with engine.connect() as conn:
        rows = conn.execute(
            select(omie_movements_raw).where(
                and_(
                    omie_movements_raw.c.issue_date >= start_date,
                    omie_movements_raw.c.issue_date <= end_date,
                    omie_movements_raw.c.business_slug == business_slug,
                )
            )
        ).mappings().all()
    return [dict(row) for row in rows]


def _load_categories(engine: Engine, business_slug: str) -> dict[str, dict[str, Any]]:
    with engine.connect() as conn:
        rows = conn.execute(
            select(omie_categories).where(omie_categories.c.business_slug == business_slug)
        ).mappings().all()
    return {str(row["codigo"]): dict(row) for row in rows}


def _upsert_normalized_row(engine: Engine, row: dict[str, Any]) -> bool:
    with engine.begin() as conn:
        exists = conn.execute(
            select(financial_transactions_normalized.c.id).where(
                financial_transactions_normalized.c.id == row["id"]
            )
        ).first()
        if exists:
            conn.execute(
                financial_transactions_normalized.update()
                .where(financial_transactions_normalized.c.id == row["id"])
                .values(**row)
            )
            return False
        conn.execute(financial_transactions_normalized.insert().values(**row))
        return True


def normalize_movements(
    database_url: str,
    start_date: str,
    end_date: str,
    *,
    business_slug: str = "brd",
    report_path: str | Path = "reports/omie_normalization_report.json",
) -> dict[str, Any]:
    initialize_omie_storage(database_url)
    engine = create_omie_engine(database_url)
    try:
        start = _parse_date(start_date)
        end = _parse_date(end_date)
        raw_rows = _load_raw_rows(engine, start, end, business_slug)
        categories = _load_categories(engine, business_slug)

        categories_not_found: set[str] = set()
        categories_without_macro_group: set[str] = set()
        total_by_macro_group = Counter()
        total_by_nature = Counter()
        total_by_status = Counter()
        normalized = 0
        inserted = 0
        ignored = 0

        for raw_row in raw_rows:
            category_code = str(raw_row.get("category_code") or "")
            category = categories.get(category_code)
            total_by_nature[raw_row.get("nature") or ""] += 1
            total_by_status[raw_row.get("status") or ""] += 1

            if raw_row.get("status") == "CANCELADO":
                ignored += 1
                continue
            if category is None:
                categories_not_found.add(category_code)
                ignored += 1
                continue
            if not category.get("macro_group"):
                categories_without_macro_group.add(category_code)
                ignored += 1
                continue

            raw_json = json.loads(raw_row["raw_json"])
            source_line_id = _source_line_id(raw_row)
            macro_group = category["macro_group"]
            normalized_row = {
                "id": source_line_id,
                "business_slug": business_slug,
                "source": "omie",
                "source_id": raw_row["source_id"],
                "source_line_id": source_line_id,
                "competence_date": raw_row["issue_date"],
                "due_date": raw_row["due_date"],
                "payment_date": raw_row["payment_date"],
                "forecast_date": raw_row["forecast_date"],
                "counterparty": None,
                "description": None,
                "account_plan_code": category_code,
                "account_plan_name": category["descricao"],
                "parent_account_plan_name": None,
                "value": _signed_value(_base_value(raw_row, raw_json), raw_row.get("nature")),
                "status": raw_row.get("status"),
                "dre_flag": category.get("dre_flag"),
                "flc_flag": category.get("flc_flag"),
                "tag": category.get("tag"),
                "macro_group": macro_group,
                "is_capital_movement": macro_group == "Movimentacao_Capital",
                "raw_json": raw_row["raw_json"],
            }
            if _upsert_normalized_row(engine, normalized_row):
                inserted += 1
            normalized += 1
            total_by_macro_group[macro_group] += 1

        report = {
            "business_slug": business_slug,
            "total_read": len(raw_rows),
            "total_normalized": normalized,
            "total_inserted": inserted,
            "total_ignored": ignored,
            "categories_not_found": sorted(code for code in categories_not_found if code),
            "categories_without_macro_group": sorted(code for code in categories_without_macro_group if code),
            "total_by_macro_group": dict(total_by_macro_group),
            "total_by_nature": dict(total_by_nature),
            "total_by_status": dict(total_by_status),
        }
        path = Path(report_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        return report
    finally:
        engine.dispose()
