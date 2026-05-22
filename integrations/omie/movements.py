import json
import logging
import os
from datetime import datetime, timezone
from typing import Any, Callable

from sqlalchemy import select
from sqlalchemy.engine import Engine

from integrations.omie.client import post_omie
from omie_storage import create_omie_engine, initialize_omie_storage, omie_movements_raw


logger = logging.getLogger(__name__)


DATE_FILTER_FIELDS = {
    "emissao": ("dDtEmisDe", "dDtEmisAte"),
    "vencimento": ("dDtVencDe", "dDtVencAte"),
    "previsao": ("dDtPrevDe", "dDtPrevAte"),
    "pagamento": ("dDtPagtoDe", "dDtPagtoAte"),
    "inclusao": ("dDtIncDe", "dDtIncAte"),
    "alteracao": ("dDtAltDe", "dDtAltAte"),
}


def _parse_omie_date(value: Any):
    if not value:
        return None
    if isinstance(value, str):
        for fmt in ("%d/%m/%Y", "%Y-%m-%d"):
            try:
                return datetime.strptime(value, fmt).date()
            except ValueError:
                continue
    return None


def _as_money(value: Any) -> float | None:
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _movement_details(movement: dict[str, Any]) -> dict[str, Any]:
    return movement.get("detalhes") if isinstance(movement.get("detalhes"), dict) else movement


def _movement_summary(movement: dict[str, Any]) -> dict[str, Any]:
    return movement.get("resumo") if isinstance(movement.get("resumo"), dict) else {}


def _movement_categories(movement: dict[str, Any]) -> list[dict[str, Any]]:
    categories = movement.get("categorias")
    if isinstance(categories, list) and categories:
        return [item for item in categories if isinstance(item, dict)]
    details = _movement_details(movement)
    return [{"cCodCateg": details.get("cCodCateg")}]


def _source_id(details: dict[str, Any], category_code: Any, business_slug: str) -> str:
    parts = [
        business_slug,
        str(details.get("nCodTitulo") or ""),
        str(details.get("nCodMovCC") or ""),
        str(details.get("nCodBaixa") or ""),
        str(category_code or ""),
    ]
    return "|".join(parts)


def _extract_rows(movement: dict[str, Any], business_slug: str) -> list[dict[str, Any]]:
    details = _movement_details(movement)
    summary = _movement_summary(movement)
    rows = []
    for category in _movement_categories(movement):
        category_code = category.get("cCodCateg") or category.get("codigo_categoria") or details.get("cCodCateg")
        rows.append(
            {
                "source_id": _source_id(details, category_code, business_slug),
                "business_slug": business_slug,
                "movement_id": details.get("nCodMovCC"),
                "baixa_id": details.get("nCodBaixa"),
                "category_code": category_code,
                "nature": details.get("cNatureza"),
                "status": details.get("cStatus"),
                "issue_date": _parse_omie_date(details.get("dDtEmissao") or details.get("dDtEmis")),
                "due_date": _parse_omie_date(details.get("dDtVenc") or details.get("dDtVencimento")),
                "forecast_date": _parse_omie_date(details.get("dDtPrevisao")),
                "payment_date": _parse_omie_date(details.get("dDtPagamento")),
                "title_value": _as_money(details.get("nValorTitulo") or details.get("nValorMovCC")),
                "paid_value": _as_money(summary.get("nValPago")),
                "open_value": _as_money(summary.get("nValAberto")),
                "liquid_value": _as_money(summary.get("nValLiquido")),
                "raw_json": json.dumps(movement, ensure_ascii=False, default=str),
                "imported_at": datetime.now(timezone.utc),
            }
        )
    return rows


def list_movements(
    start_date: str,
    end_date: str,
    date_filter_type: str,
    *,
    registros_por_pagina: int | None = None,
    post_func: Callable[[str, str, dict[str, Any]], dict[str, Any]] = post_omie,
) -> list[dict[str, Any]]:
    if date_filter_type not in DATE_FILTER_FIELDS:
        raise ValueError(
            "date_filter_type inválido. Use: "
            + ", ".join(sorted(DATE_FILTER_FIELDS))
        )

    page_size = registros_por_pagina or int(os.environ.get("OMIE_REGISTROS_POR_PAGINA", "100"))
    start_field, end_field = DATE_FILTER_FIELDS[date_filter_type]
    page = 1
    total_pages = 1
    movements: list[dict[str, Any]] = []

    while page <= total_pages:
        response = post_func(
            "financas/mf",
            "ListarMovimentos",
            {
                "nPagina": page,
                "nRegPorPagina": page_size,
                start_field: start_date,
                end_field: end_date,
            },
        )
        movements.extend(response.get("movimentos") or [])
        total_pages = int(response.get("nTotPaginas") or response.get("total_paginas") or 1)
        page += 1

    logger.info("Movimentos Omie listados: paginas=%s movimentos=%s", total_pages, len(movements))
    return movements


def _save_raw_movements(engine: Engine, movements: list[dict[str, Any]], business_slug: str) -> dict[str, int]:
    imported = 0
    ignored_duplicates = 0
    with engine.begin() as conn:
        for movement in movements:
            for row in _extract_rows(movement, business_slug):
                exists = conn.execute(
                    select(omie_movements_raw.c.source_id).where(
                        omie_movements_raw.c.source_id == row["source_id"]
                    )
                ).first()
                if exists:
                    conn.execute(
                        omie_movements_raw.update()
                        .where(omie_movements_raw.c.source_id == row["source_id"])
                        .values(**row)
                    )
                    ignored_duplicates += 1
                    continue
                conn.execute(omie_movements_raw.insert().values(**row))
                imported += 1
    return {"imported": imported, "ignored_duplicates": ignored_duplicates}


def sync_movements_raw(
    database_url: str,
    start_date: str,
    end_date: str,
    date_filter_type: str,
    *,
    business_slug: str = "brd",
    registros_por_pagina: int | None = None,
    post_func: Callable[[str, str, dict[str, Any]], dict[str, Any]] = post_omie,
) -> dict[str, int]:
    initialize_omie_storage(database_url)
    movements = list_movements(
        start_date,
        end_date,
        date_filter_type,
        registros_por_pagina=registros_por_pagina,
        post_func=post_func,
    )
    engine = create_omie_engine(database_url)
    try:
        result = _save_raw_movements(engine, movements, business_slug)
    finally:
        engine.dispose()

    logger.info(
        "Sincronização bruta Omie concluída: paginas processadas via API, importados=%s ignorados_duplicidade=%s",
        result["imported"],
        result["ignored_duplicates"],
    )
    return result
