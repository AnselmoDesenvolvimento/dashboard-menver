import os
import tempfile
import unittest
from pathlib import Path

from sqlalchemy import inspect

from omie_storage import create_omie_engine, initialize_omie_storage


class OmieStorageTests(unittest.TestCase):
    def test_initialize_omie_storage_creates_expected_tables_in_sqlite(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "dashboard_menver_dev.sqlite3"
            database_url = f"sqlite:///{db_path}"

            initialize_omie_storage(database_url)

            engine = create_omie_engine(database_url)
            table_names = set(inspect(engine).get_table_names())
            engine.dispose()

            self.assertTrue(
                {
                    "omie_categories",
                    "omie_category_classification_overrides",
                    "omie_movements_raw",
                    "financial_transactions_normalized",
                    "omie_sync_jobs",
                    "omie_webhook_events",
                }.issubset(table_names)
            )


if __name__ == "__main__":
    unittest.main()
