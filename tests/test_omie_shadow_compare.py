import json
import tempfile
import unittest
from pathlib import Path

from sqlalchemy import text

from integrations.omie.shadow_compare import compare_shadow_period
from omie_storage import create_omie_engine, initialize_omie_storage


class OmieShadowCompareTests(unittest.TestCase):
    def test_compare_shadow_period_excludes_capital_movements(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            database_url = f"sqlite:///{Path(tmpdir) / 'shadow.sqlite3'}"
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
                            INSERT INTO pagamentos (pgto_date, tag, valor) VALUES
                            ('2026-05-10', 'Receitas', 100.0),
                            ('2026-05-10', 'Gastos_Fixos', -30.0)
                            """
                        )
                    )
                    conn.execute(
                        text(
                            """
                            INSERT INTO financial_transactions_normalized
                            (id, business_slug, source, source_id, source_line_id, payment_date, value, dre_flag, flc_flag, tag, macro_group, is_capital_movement)
                            VALUES
                            ('a', 'brd', 'omie', 'a', 'a', '2026-05-10', 100.0, 1, 1, 'Receitas', 'Receitas', 0),
                            ('b', 'brd', 'omie', 'b', 'b', '2026-05-10', -25.0, 1, 1, 'Gastos_Fixos', 'Gastos_Fixos', 0),
                            ('c', 'brd', 'omie', 'c', 'c', '2026-05-10', -10.0, 0, 1, 'Movimentacao_Capital', 'Movimentacao_Capital', 1)
                            """
                        )
                    )
            finally:
                engine.dispose()

            report = compare_shadow_period(database_url, "10/05/2026", "10/05/2026", business_slug="brd")
            rows = {row["macro_group"]: row for row in report["rows"]}
            self.assertEqual(rows["Receitas"]["difference"], 0.0)
            self.assertEqual(rows["Gastos_Fixos"]["difference"], 5.0)
            self.assertEqual(report["omie_total"], 75.0)
            self.assertEqual(report["business_slug"], "brd")


if __name__ == "__main__":
    unittest.main()
