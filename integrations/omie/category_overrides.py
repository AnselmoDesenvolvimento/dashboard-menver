from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.engine import Engine

from omie_storage import omie_category_classification_overrides


def list_category_overrides(engine: Engine, business_slug: str = "brd") -> list[dict[str, Any]]:
    with engine.connect() as conn:
        rows = conn.execute(
            select(omie_category_classification_overrides)
            .where(omie_category_classification_overrides.c.business_slug == business_slug)
            .order_by(
                omie_category_classification_overrides.c.codigo
            )
        ).mappings().all()
    return [dict(row) for row in rows]


def upsert_category_override(
    engine: Engine,
    *,
    business_slug: str = "brd",
    codigo: str,
    macro_group: str,
    tag: str,
    dre_flag: bool,
    flc_flag: bool,
    reason: str | None = None,
) -> None:
    row = {
        "business_slug": business_slug,
        "codigo": codigo,
        "macro_group": macro_group,
        "tag": tag,
        "dre_flag": dre_flag,
        "flc_flag": flc_flag,
        "reason": reason,
        "updated_at": datetime.now(timezone.utc),
    }
    with engine.begin() as conn:
        exists = conn.execute(
            select(omie_category_classification_overrides.c.codigo).where(
                omie_category_classification_overrides.c.codigo == codigo
            ).where(
                omie_category_classification_overrides.c.business_slug == business_slug
            )
        ).first()
        if exists:
            conn.execute(
                omie_category_classification_overrides.update()
                .where(omie_category_classification_overrides.c.codigo == codigo)
                .where(omie_category_classification_overrides.c.business_slug == business_slug)
                .values(**row)
            )
        else:
            conn.execute(omie_category_classification_overrides.insert().values(**row))


def delete_category_override(engine: Engine, codigo: str, business_slug: str = "brd") -> bool:
    with engine.begin() as conn:
        result = conn.execute(
            omie_category_classification_overrides.delete().where(
                omie_category_classification_overrides.c.codigo == codigo
            ).where(
                omie_category_classification_overrides.c.business_slug == business_slug
            )
        )
    return bool(result.rowcount)
