import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from sqlalchemy import select

from integrations.omie.normalizer import normalize_movements
from omie_storage import (
    create_omie_engine,
    financial_transactions_normalized,
    initialize_omie_storage,
    omie_categories,
    omie_movements_raw,
)


class OmieNormalizerTests(unittest.TestCase):
    def test_normalize_movements_is_idempotent_and_excludes_cancelled(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            database_url = f"sqlite:///{Path(tmpdir) / 'normalize.sqlite3'}"
            initialize_omie_storage(database_url)
            engine = create_omie_engine(database_url)
            try:
                with engine.begin() as conn:
                    conn.execute(
                        omie_categories.insert(),
                        [
                            {
                                "business_slug": "brd",
                                "codigo": "1.1",
                                "descricao": "Receita",
                                "macro_group": "Receitas",
                                "tag": "Receitas",
                                "dre_flag": True,
                                "flc_flag": True,
                            },
                            {
                                "business_slug": "brd",
                                "codigo": "5.1",
                                "descricao": "Capital",
                                "macro_group": "Movimentacao_Capital",
                                "tag": "Movimentacao_Capital",
                                "dre_flag": False,
                                "flc_flag": True,
                            },
                        ],
                    )
                    conn.execute(
                        omie_movements_raw.insert(),
                        [
                            {
                                "source_id": "a",
                                "business_slug": "brd",
                                "movement_id": "m1",
                                "baixa_id": "b1",
                                "category_code": "1.1",
                                "nature": "R",
                                "status": "RECEBIDO",
                                "issue_date": datetime(2026, 5, 10).date(),
                                "title_value": 100.0,
                                "raw_json": json.dumps({"detalhes": {"nValorMovCC": 100.0}}),
                            },
                            {
                                "source_id": "b",
                                "business_slug": "brd",
                                "movement_id": "m2",
                                "baixa_id": "b2",
                                "category_code": "5.1",
                                "nature": "P",
                                "status": "PAGO",
                                "issue_date": datetime(2026, 5, 11).date(),
                                "title_value": 50.0,
                                "raw_json": json.dumps({"detalhes": {"nValorMovCC": 50.0}}),
                            },
                            {
                                "source_id": "c",
                                "business_slug": "brd",
                                "movement_id": "m3",
                                "baixa_id": "b3",
                                "category_code": "1.1",
                                "nature": "R",
                                "status": "CANCELADO",
                                "issue_date": datetime(2026, 5, 12).date(),
                                "title_value": 20.0,
                                "raw_json": json.dumps({"detalhes": {"nValorMovCC": 20.0}}),
                            },
                        ],
                    )
            finally:
                engine.dispose()

            first = normalize_movements(database_url, "10/05/2026", "16/05/2026")
            second = normalize_movements(database_url, "10/05/2026", "16/05/2026")

            engine = create_omie_engine(database_url)
            with engine.connect() as conn:
                rows = conn.execute(select(financial_transactions_normalized)).mappings().all()
            engine.dispose()

            self.assertEqual(first["total_normalized"], 2)
            self.assertEqual(first["business_slug"], "brd")
            self.assertEqual(first["total_ignored"], 1)
            self.assertEqual(second["total_inserted"], 0)
            self.assertEqual(len(rows), 2)
            by_category = {row["account_plan_code"]: row for row in rows}
            self.assertEqual(by_category["1.1"]["value"], 100.0)
            self.assertEqual(by_category["5.1"]["value"], -50.0)
            self.assertTrue(by_category["5.1"]["is_capital_movement"])
            self.assertFalse(by_category["5.1"]["dre_flag"])


if __name__ == "__main__":
    unittest.main()
