import tempfile
import unittest
from pathlib import Path

from sqlalchemy import select

from integrations.omie.categories import classify_categories, sync_categories
from omie_storage import create_omie_engine, omie_categories


class OmieCategoriesTests(unittest.TestCase):
    def test_classify_categories_uses_parent_prefix(self):
        categories = [
            {"codigo": "1", "descricao": "1.1. REC - Receitas Operacionais", "categoria_superior": ""},
            {"codigo": "2", "descricao": "Vendas", "categoria_superior": "1"},
            {"codigo": "5", "descricao": "1.2. REC - Receitas Não Operacionais", "categoria_superior": ""},
            {"codigo": "6", "descricao": "Rendimentos", "categoria_superior": "5"},
            {"codigo": "3", "descricao": "5. MOVIMENTAÇÕES DE CAPITAL / FINANCIAMENTO", "categoria_superior": ""},
            {"codigo": "4", "descricao": "Aporte", "categoria_superior": "3"},
        ]

        classified = {item["codigo"]: item for item in classify_categories(categories)}

        self.assertEqual(classified["2"]["macro_group"], "Receitas")
        self.assertEqual(classified["2"]["tag"], "Receitas")
        self.assertTrue(classified["2"]["dre_flag"])
        self.assertEqual(classified["6"]["macro_group"], "Receitas")
        self.assertEqual(classified["6"]["tag"], "Receita_Nao_Operacional")
        self.assertEqual(classified["4"]["macro_group"], "Movimentacao_Capital")
        self.assertFalse(classified["4"]["dre_flag"])

    def test_classify_categories_allows_explicit_override_by_code(self):
        categories = [
            {"codigo": "9", "descricao": "Categoria editada no Omie", "categoria_superior": ""},
        ]
        overrides = {
            "9": {
                "macro_group": "Gastos_Fixos",
                "tag": "Gastos_Fixos",
                "dre_flag": True,
                "flc_flag": True,
            }
        }

        classified = classify_categories(categories, overrides=overrides)

        self.assertEqual(classified[0]["macro_group"], "Gastos_Fixos")
        self.assertEqual(classified[0]["classification_source"], "override")

    def test_sync_categories_persists_rows_and_reports_unclassified(self):
        responses = [
            {
                "total_de_paginas": 1,
                "categoria_cadastro": [
                    {"codigo": "1", "descricao": "GV Gastos Variáveis", "categoria_superior": "", "totalizadora": "S"},
                    {"codigo": "2", "descricao": "Frete", "categoria_superior": "1"},
                    {"codigo": "9", "descricao": "Sem Grupo", "categoria_superior": ""},
                ],
            }
        ]

        def fake_post(endpoint, call, param):
            self.assertEqual(endpoint, "geral/categorias")
            self.assertEqual(call, "ListarCategorias")
            self.assertEqual(param["pagina"], 1)
            return responses[0]

        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "omie_categories.sqlite3"
            report_path = Path(tmpdir) / "unclassified.json"
            database_url = f"sqlite:///{db_path}"

            result = sync_categories(
                database_url,
                post_func=fake_post,
                report_path=report_path,
            )

            engine = create_omie_engine(database_url)
            with engine.connect() as conn:
                rows = conn.execute(select(omie_categories)).mappings().all()
            engine.dispose()

            self.assertEqual(result["read"], 3)
            self.assertEqual(result["written"], 3)
            self.assertEqual(len(result["unclassified"]), 1)
            self.assertTrue(report_path.exists())
            row_by_code = {row["codigo"]: row for row in rows}
            self.assertEqual(row_by_code["2"]["business_slug"], "brd")
            self.assertEqual(row_by_code["2"]["macro_group"], "Gastos_Variaveis")
            self.assertEqual(row_by_code["2"]["tag"], "Gastos_Variaveis")
            self.assertTrue(row_by_code["1"]["totalizadora"])


if __name__ == "__main__":
    unittest.main()
