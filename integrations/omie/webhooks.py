import json
import logging
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable
from uuid import uuid4

from sqlalchemy import and_, select

from integrations.omie.movements import sync_movements_raw
from integrations.omie.normalizer import normalize_movements
from integrations.omie.sync import incremental_window
from omie_storage import (
    create_omie_engine,
    initialize_omie_storage,
    omie_webhook_events,
)


logger = logging.getLogger(__name__)


def enqueue_webhook_event(database_url: str, payload: dict[str, Any], *, business_slug: str = "brd") -> str:
    initialize_omie_storage(database_url)
    event_id = f"{business_slug}|{uuid4()}"
    engine = create_omie_engine(database_url)
    try:
        with engine.begin() as conn:
            conn.execute(
                omie_webhook_events.insert().values(
                    event_id=event_id,
                    business_slug=business_slug,
                    received_at=datetime.now(timezone.utc),
                    payload=json.dumps(payload, ensure_ascii=False, default=str),
                    status="pending",
                )
            )
    finally:
        engine.dispose()
    logger.info("Webhook Omie enfileirado: event_id=%s business_slug=%s", event_id, business_slug)
    return event_id


def _event_descriptor(payload: dict[str, Any]) -> dict[str, str | None]:
    candidates = [
        payload.get("event"),
        payload.get("evento"),
        payload.get("cEvent"),
        payload.get("topic"),
        payload.get("tipo"),
    ]
    entity_candidates = [
        payload.get("entity"),
        payload.get("entidade"),
        payload.get("cEntidade"),
        payload.get("origem"),
    ]
    return {
        "event_type": next((str(value) for value in candidates if value), None),
        "entity": next((str(value) for value in entity_candidates if value), None),
    }


def _incremental_window(payload: dict[str, Any], today: date | None = None) -> tuple[str, str]:
    today = today or datetime.now(timezone.utc).date()
    for key in ("date", "data", "dDtAlteracao", "dDtInclusao", "dDtEmissao"):
        raw = payload.get(key)
        if not raw:
            continue
        for fmt in ("%Y-%m-%d", "%d/%m/%Y"):
            try:
                anchor = datetime.strptime(str(raw), fmt).date()
                return (
                    (anchor - timedelta(days=1)).strftime("%d/%m/%Y"),
                    (anchor + timedelta(days=1)).strftime("%d/%m/%Y"),
                )
            except ValueError:
                continue
    return (
        (today - timedelta(days=1)).strftime("%d/%m/%Y"),
        (today + timedelta(days=1)).strftime("%d/%m/%Y"),
    )


def process_pending_webhooks(
    database_url: str,
    *,
    business_slug: str = "brd",
    limit: int = 50,
    lookback_days: int | None = None,
    sync_func: Callable[..., dict[str, int]] = sync_movements_raw,
    normalize_func: Callable[..., dict[str, Any]] = normalize_movements,
) -> dict[str, int]:
    initialize_omie_storage(database_url)
    engine = create_omie_engine(database_url)
    processed = 0
    errors = 0
    try:
        with engine.connect() as conn:
            rows = conn.execute(
                select(omie_webhook_events)
                .where(
                    and_(
                        omie_webhook_events.c.business_slug == business_slug,
                        omie_webhook_events.c.status == "pending",
                    )
                )
                .order_by(omie_webhook_events.c.received_at)
                .limit(limit)
            ).mappings().all()

        for row in rows:
            payload = json.loads(row["payload"] or "{}")
            descriptor = _event_descriptor(payload)
            start_date, end_date = incremental_window(lookback_days=lookback_days)
            logger.info(
                "Processando webhook Omie: event_id=%s entity=%s event_type=%s window=%s..%s",
                row["event_id"],
                descriptor["entity"],
                descriptor["event_type"],
                start_date,
                end_date,
            )
            try:
                with engine.begin() as conn:
                    conn.execute(
                        omie_webhook_events.update()
                        .where(omie_webhook_events.c.event_id == row["event_id"])
                        .values(status="processing", error_message=None)
                    )
                sync_func(
                    database_url,
                    start_date,
                    end_date,
                    "alteracao",
                    business_slug=business_slug,
                )
                normalize_func(
                    database_url,
                    start_date,
                    end_date,
                    business_slug=business_slug,
                )
                with engine.begin() as conn:
                    conn.execute(
                        omie_webhook_events.update()
                        .where(omie_webhook_events.c.event_id == row["event_id"])
                        .values(
                            processed_at=datetime.now(timezone.utc),
                            status="processed",
                            error_message=None,
                        )
                    )
                processed += 1
            except Exception as exc:
                logger.exception("Erro ao processar webhook Omie: event_id=%s", row["event_id"])
                with engine.begin() as conn:
                    conn.execute(
                        omie_webhook_events.update()
                        .where(omie_webhook_events.c.event_id == row["event_id"])
                        .values(
                            processed_at=datetime.now(timezone.utc),
                            status="error",
                            error_message=str(exc),
                        )
                    )
                errors += 1
    finally:
        engine.dispose()
    return {"pending_read": len(rows), "processed": processed, "errors": errors}
