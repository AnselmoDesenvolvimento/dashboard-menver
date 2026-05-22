from pathlib import Path

from sqlalchemy import (
    Boolean,
    Column,
    Date,
    DateTime,
    Float,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    create_engine,
    func,
    text,
)
from sqlalchemy.engine import Engine
from sqlalchemy.engine.url import make_url


metadata = MetaData()


omie_categories = Table(
    "omie_categories",
    metadata,
    Column("business_slug", String(120), primary_key=True),
    Column("codigo", String(120), primary_key=True),
    Column("descricao", Text),
    Column("categoria_superior", String(120)),
    Column("totalizadora", Boolean),
    Column("macro_group", String(120)),
    Column("tag", String(120)),
    Column("dre_flag", Boolean),
    Column("flc_flag", Boolean),
    Column("raw_json", Text),
    Column("synced_at", DateTime(timezone=True)),
)


omie_category_classification_overrides = Table(
    "omie_category_classification_overrides",
    metadata,
    Column("business_slug", String(120), primary_key=True),
    Column("codigo", String(120), primary_key=True),
    Column("macro_group", String(120), nullable=False),
    Column("tag", String(120), nullable=False),
    Column("dre_flag", Boolean, nullable=False),
    Column("flc_flag", Boolean, nullable=False),
    Column("reason", Text),
    Column("updated_at", DateTime(timezone=True), server_default=func.now()),
)


omie_movements_raw = Table(
    "omie_movements_raw",
    metadata,
    Column("source_id", String(120), primary_key=True),
    Column("business_slug", String(120), nullable=False),
    Column("movement_id", String(120)),
    Column("baixa_id", String(120)),
    Column("category_code", String(120)),
    Column("nature", String(120)),
    Column("status", String(120)),
    Column("issue_date", Date),
    Column("due_date", Date),
    Column("forecast_date", Date),
    Column("payment_date", Date),
    Column("title_value", Float),
    Column("paid_value", Float),
    Column("open_value", Float),
    Column("liquid_value", Float),
    Column("raw_json", Text),
    Column("imported_at", DateTime(timezone=True), server_default=func.now()),
)


financial_transactions_normalized = Table(
    "financial_transactions_normalized",
    metadata,
    Column("id", String(120), primary_key=True),
    Column("business_slug", String(120), nullable=False),
    Column("source", String(120), nullable=False),
    Column("source_id", String(120), nullable=False),
    Column("source_line_id", String(120)),
    Column("competence_date", Date),
    Column("due_date", Date),
    Column("payment_date", Date),
    Column("forecast_date", Date),
    Column("counterparty", Text),
    Column("description", Text),
    Column("account_plan_code", String(120)),
    Column("account_plan_name", Text),
    Column("parent_account_plan_name", Text),
    Column("value", Float),
    Column("status", String(120)),
    Column("dre_flag", Boolean),
    Column("flc_flag", Boolean),
    Column("tag", String(120)),
    Column("macro_group", String(120)),
    Column("is_capital_movement", Boolean),
    Column("raw_json", Text),
)


omie_sync_jobs = Table(
    "omie_sync_jobs",
    metadata,
    Column("id", String(120), primary_key=True),
    Column("job_type", String(120), nullable=False),
    Column("started_at", DateTime(timezone=True), server_default=func.now()),
    Column("finished_at", DateTime(timezone=True)),
    Column("status", String(120), nullable=False),
    Column("cursor", Text),
    Column("records_read", Integer),
    Column("records_written", Integer),
    Column("error_message", Text),
    Column("metadata_json", Text),
)


omie_webhook_events = Table(
    "omie_webhook_events",
    metadata,
    Column("event_id", String(120), primary_key=True),
    Column("business_slug", String(120), nullable=False),
    Column("received_at", DateTime(timezone=True), server_default=func.now()),
    Column("payload", Text),
    Column("processed_at", DateTime(timezone=True)),
    Column("status", String(120)),
    Column("error_message", Text),
)


def _ensure_sqlite_parent_dir(database_url: str) -> None:
    url = make_url(database_url)
    if url.get_backend_name() != "sqlite" or not url.database or url.database == ":memory:":
        return

    db_path = Path(url.database)
    if not db_path.is_absolute():
        db_path = Path.cwd() / db_path
    db_path.parent.mkdir(parents=True, exist_ok=True)


def create_omie_engine(database_url: str) -> Engine:
    _ensure_sqlite_parent_dir(database_url)
    return create_engine(database_url, pool_pre_ping=True)


def initialize_omie_storage(database_url: str) -> None:
    engine = create_omie_engine(database_url)
    try:
        metadata.create_all(engine)
        _migrate_existing_omie_storage(engine)
    finally:
        engine.dispose()


def _migrate_existing_omie_storage(engine: Engine) -> None:
    if engine.dialect.name != "postgresql":
        return
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                ALTER TABLE omie_categories
                  ADD COLUMN IF NOT EXISTS business_slug varchar(120);
                UPDATE omie_categories SET business_slug = 'brd' WHERE business_slug IS NULL;
                ALTER TABLE omie_categories ALTER COLUMN business_slug SET NOT NULL;
                ALTER TABLE omie_categories DROP CONSTRAINT IF EXISTS omie_categories_pkey;
                ALTER TABLE omie_categories ADD PRIMARY KEY (business_slug, codigo);

                ALTER TABLE omie_category_classification_overrides
                  ADD COLUMN IF NOT EXISTS business_slug varchar(120);
                UPDATE omie_category_classification_overrides SET business_slug = 'brd' WHERE business_slug IS NULL;
                ALTER TABLE omie_category_classification_overrides ALTER COLUMN business_slug SET NOT NULL;
                ALTER TABLE omie_category_classification_overrides
                  DROP CONSTRAINT IF EXISTS omie_category_classification_overrides_pkey;
                ALTER TABLE omie_category_classification_overrides
                  ADD PRIMARY KEY (business_slug, codigo);

                ALTER TABLE omie_movements_raw
                  ADD COLUMN IF NOT EXISTS business_slug varchar(120);
                UPDATE omie_movements_raw SET business_slug = 'brd' WHERE business_slug IS NULL;
                ALTER TABLE omie_movements_raw ALTER COLUMN business_slug SET NOT NULL;

                UPDATE omie_movements_raw
                SET source_id = 'brd|' || source_id
                WHERE business_slug = 'brd'
                  AND source_id NOT LIKE 'brd|%';

                UPDATE financial_transactions_normalized
                SET id = 'brd|' || id,
                    source_id = 'brd|' || source_id,
                    source_line_id = 'brd|' || source_line_id
                WHERE business_slug = 'brd'
                  AND source = 'omie'
                  AND id NOT LIKE 'brd|%';

                ALTER TABLE omie_webhook_events
                  ADD COLUMN IF NOT EXISTS business_slug varchar(120);
                UPDATE omie_webhook_events SET business_slug = 'brd' WHERE business_slug IS NULL;
                ALTER TABLE omie_webhook_events ALTER COLUMN business_slug SET NOT NULL;
                """
            )
        )
