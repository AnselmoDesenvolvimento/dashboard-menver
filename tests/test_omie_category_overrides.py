import tempfile
import unittest
from pathlib import Path

from integrations.omie.category_overrides import (
    delete_category_override,
    list_category_overrides,
    upsert_category_override,
)
from omie_storage import create_omie_engine, initialize_omie_storage


class OmieCategoryOverridesTests(unittest.TestCase):
    def test_upsert_list_and_delete_override(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            database_url = f"sqlite:///{Path(tmpdir) / 'omie.sqlite3'}"
            initialize_omie_storage(database_url)
            engine = create_omie_engine(database_url)
            try:
                upsert_category_override(
                    engine,
                    codigo="9.9",
                    macro_group="Gastos_Fixos",
                    tag="Gastos_Fixos",
                    dre_flag=True,
                    flc_flag=True,
                    reason="Ajuste manual de governança",
                )
                upsert_category_override(
                    engine,
                    codigo="9.9",
                    macro_group="Receitas",
                    tag="Receitas",
                    dre_flag=True,
                    flc_flag=True,
                    reason="Reclassificação aprovada",
                )

                rows = list_category_overrides(engine)
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0]["business_slug"], "brd")
                self.assertEqual(rows[0]["macro_group"], "Receitas")
                self.assertEqual(rows[0]["reason"], "Reclassificação aprovada")

                self.assertTrue(delete_category_override(engine, "9.9"))
                self.assertEqual(list_category_overrides(engine), [])
            finally:
                engine.dispose()


if __name__ == "__main__":
    unittest.main()
