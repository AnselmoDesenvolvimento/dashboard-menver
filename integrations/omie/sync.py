import logging
import os
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable

from integrations.omie.categories import sync_categories
from integrations.omie.movements import sync_movements_raw
from integrations.omie.normalizer import normalize_movements


logger = logging.getLogger(__name__)


def _parse_iso_date(value: str) -> date:
    return datetime.strptime(value, "%Y-%m-%d").date()


def _format_omie_date(value: date) -> str:
    return value.strftime("%d/%m/%Y")


def incremental_window(*, lookback_days: int | None = None, today: date | None = None) -> tuple[str, str]:
    effective_lookback = lookback_days
    if effective_lookback is None:
        effective_lookback = int(os.environ.get("OMIE_INCREMENTAL_LOOKBACK_DAYS", "15"))
    anchor = today or datetime.now(timezone.utc).date()
    start = anchor - timedelta(days=max(0, effective_lookback))
    return _format_omie_date(start), _format_omie_date(anchor)


def sync_omie_incremental(
    database_url: str,
    *,
    business_slug: str = "brd",
    lookback_days: int | None = None,
    sync_func: Callable[..., dict[str, int]] = sync_movements_raw,
    normalize_func: Callable[..., dict[str, Any]] = normalize_movements,
) -> dict[str, Any]:
    start_date, end_date = incremental_window(lookback_days=lookback_days)
    logger.info(
        "Iniciando sync incremental Omie: business_slug=%s window=%s..%s",
        business_slug,
        start_date,
        end_date,
    )
    raw_result = sync_func(
        database_url,
        start_date,
        end_date,
        "alteracao",
        business_slug=business_slug,
    )
    normalize_result = normalize_func(
        database_url,
        start_date,
        end_date,
        business_slug=business_slug,
    )
    result = {
        "business_slug": business_slug,
        "mode": "incremental",
        "start_date": start_date,
        "end_date": end_date,
        "raw": raw_result,
        "normalization": normalize_result,
    }
    logger.info(
        "Sync incremental Omie concluído: business_slug=%s imported=%s duplicates=%s normalized=%s inserted=%s",
        business_slug,
        raw_result.get("imported"),
        raw_result.get("ignored_duplicates"),
        normalize_result.get("total_normalized"),
        normalize_result.get("total_inserted"),
    )
    return result


def sync_omie_full(
    database_url: str,
    *,
    start_date: str,
    end_date: str,
    business_slug: str = "brd",
    date_filter_type: str = "emissao",
    sync_categories_first: bool = True,
    categories_func: Callable[..., dict[str, Any]] = sync_categories,
    sync_func: Callable[..., dict[str, int]] = sync_movements_raw,
    normalize_func: Callable[..., dict[str, Any]] = normalize_movements,
) -> dict[str, Any]:
    start = _format_omie_date(_parse_iso_date(start_date))
    end = _format_omie_date(_parse_iso_date(end_date))
    logger.info(
        "Iniciando sync histórico Omie: business_slug=%s window=%s..%s filter=%s",
        business_slug,
        start,
        end,
        date_filter_type,
    )
    categories_result = None
    if sync_categories_first:
        categories_result = categories_func(database_url, business_slug=business_slug)
    raw_result = sync_func(
        database_url,
        start,
        end,
        date_filter_type,
        business_slug=business_slug,
    )
    normalize_result = normalize_func(
        database_url,
        start,
        end,
        business_slug=business_slug,
    )
    result = {
        "business_slug": business_slug,
        "mode": "full",
        "start_date": start,
        "end_date": end,
        "date_filter_type": date_filter_type,
        "categories": categories_result,
        "raw": raw_result,
        "normalization": normalize_result,
    }
    logger.info(
        "Sync histórico Omie concluído: business_slug=%s imported=%s duplicates=%s normalized=%s inserted=%s",
        business_slug,
        raw_result.get("imported"),
        raw_result.get("ignored_duplicates"),
        normalize_result.get("total_normalized"),
        normalize_result.get("total_inserted"),
    )
    return result
