import tempfile
import unittest
from datetime import date
from pathlib import Path

from sqlalchemy import text

from integrations.omie.audit import build_omie_audit_snapshot
from omie_storage import create_omie_engine, initialize_omie_storage


class OmieAuditTests(unittest.TestCase):
    def test_build_omie_audit_snapshot_summarizes_current_state(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            database_url = f"sqlite:///{Path(tmpdir) / 'audit.sqlite3'}"
            initialize_omie_storage(database_url)
            engine = create_omie_engine(database_url)
            try:
                with engine.begin() as conn:
                    conn.execute(
                        text(
                            """
                            CREATE TABLE pagamentos (
                                pgto_date DATE,
                                tag TEXT,
                                valor REAL
                            )
                            """
                        )
                    )
                    conn.execute(
                        text(
                            """
                            INSERT INTO omie_categories
                            (business_slug, codigo, descricao, macro_group, tag, dre_flag, flc_flag)
                            VALUES
                            ('brd', '1', 'Receita', 'Receitas', 'Receitas', 1, 1),
                            ('brd', '9', 'Sem grupo', NULL, NULL, NULL, NULL)
                            """
                        )
                    )
                    conn.execute(
                        text(
                            """
                            INSERT INTO omie_movements_raw
                            (source_id, business_slug)
                            VALUES ('brd|a', 'brd')
                            """
                        )
                    )
                    conn.execute(
                        text(
                            """
                            INSERT INTO financial_transactions_normalized
                            (id, business_slug, source, source_id, value, dre_flag, flc_flag, tag, macro_group, is_capital_movement, payment_date)
                            VALUES ('brd|a', 'brd', 'omie', 'brd|a', 100, 1, 1, 'Receitas', 'Receitas', 0, '2026-05-10')
                            """
                        )
                    )
                    conn.execute(
                        text(
                            """
                            INSERT INTO pagamentos (pgto_date, tag, valor)
                            VALUES ('2026-05-10', 'Receitas', 80)
                            """
                        )
                    )
            finally:
                engine.dispose()

            audit = build_omie_audit_snapshot(
                database_url,
                business_slug="brd",
                start_date=date(2026, 5, 10),
                end_date=date(2026, 5, 10),
            )

            self.assertEqual(audit["categories_total"], 2)
            self.assertEqual(len(audit["categories_unclassified"]), 1)
            self.assertEqual(audit["raw_total"], 1)
            self.assertEqual(audit["normalized_total"], 1)
            self.assertTrue(audit["google_available"])
            rows = {row["macro_group"]: row for row in audit["comparison"]["rows"]}
            self.assertEqual(rows["Receitas"]["difference"], 20.0)


if __name__ == "__main__":
    unittest.main()
