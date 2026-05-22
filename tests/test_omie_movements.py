import tempfile
import unittest
from pathlib import Path

from sqlalchemy import select

from integrations.omie.movements import list_movements, sync_movements_raw
from omie_storage import create_omie_engine, omie_movements_raw


class OmieMovementsTests(unittest.TestCase):
    def test_list_movements_paginates_and_applies_requested_filter(self):
        calls = []

        def fake_post(endpoint, call, param):
            calls.append((endpoint, call, dict(param)))
            if param["nPagina"] == 1:
                return {"nTotPaginas": 2, "movimentos": [{"detalhes": {"nCodTitulo": 1}}]}
            return {"nTotPaginas": 2, "movimentos": [{"detalhes": {"nCodTitulo": 2}}]}

        rows = list_movements(
            "01/05/2026",
            "02/05/2026",
            "pagamento",
            registros_por_pagina=50,
            post_func=fake_post,
        )

        self.assertEqual(len(rows), 2)
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0][0], "financas/mf")
        self.assertEqual(calls[0][1], "ListarMovimentos")
        self.assertEqual(calls[0][2]["nPagina"], 1)
        self.assertEqual(calls[1][2]["nPagina"], 2)
        self.assertEqual(calls[0][2]["nRegPorPagina"], 50)
        self.assertEqual(calls[0][2]["dDtPagtoDe"], "01/05/2026")
        self.assertEqual(calls[0][2]["dDtPagtoAte"], "02/05/2026")

    def test_sync_movements_raw_deduplicates_by_composite_source_id(self):
        movement = {
            "detalhes": {
                "nCodTitulo": 10,
                "nCodMovCC": 20,
                "nCodBaixa": 30,
                "cNatureza": "P",
                "cStatus": "LIQUIDADO",
                "dDtEmissao": "01/05/2026",
                "dDtVenc": "05/05/2026",
                "dDtPrevisao": "04/05/2026",
                "dDtPagamento": "05/05/2026",
                "nValorMovCC": 100.0,
            },
            "resumo": {
                "nValPago": 100.0,
                "nValAberto": 0.0,
                "nValLiquido": 100.0,
            },
            "categorias": [{"cCodCateg": "2.1.1"}],
        }

        def fake_post(endpoint, call, param):
            return {"nTotPaginas": 1, "movimentos": [movement]}

        with tempfile.TemporaryDirectory() as tmpdir:
            database_url = f"sqlite:///{Path(tmpdir) / 'omie_movements.sqlite3'}"
            first = sync_movements_raw(
                database_url,
                "01/05/2026",
                "05/05/2026",
                "emissao",
                post_func=fake_post,
            )
            second = sync_movements_raw(
                database_url,
                "01/05/2026",
                "05/05/2026",
                "emissao",
                post_func=fake_post,
            )

            engine = create_omie_engine(database_url)
            with engine.connect() as conn:
                rows = conn.execute(select(omie_movements_raw)).mappings().all()
            engine.dispose()

            self.assertEqual(first, {"imported": 1, "ignored_duplicates": 0})
            self.assertEqual(second, {"imported": 0, "ignored_duplicates": 1})
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["source_id"], "brd|10|20|30|2.1.1")
            self.assertEqual(rows[0]["business_slug"], "brd")
            self.assertEqual(rows[0]["title_value"], 100.0)


if __name__ == "__main__":
    unittest.main()
