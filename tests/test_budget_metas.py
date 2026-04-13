import importlib
import os
import sys
import tempfile
import unittest
from datetime import date

from sqlalchemy import create_engine, text


class BudgetMetasTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmpdir = tempfile.TemporaryDirectory()
        cls.db_path = os.path.join(cls.tmpdir.name, "budget_metas.sqlite")
        os.environ["DATABASE_URL"] = f"sqlite+pysqlite:///{cls.db_path}"

        if "main" in sys.modules:
            del sys.modules["main"]
        cls.main = importlib.import_module("main")

    @classmethod
    def tearDownClass(cls):
        cls.tmpdir.cleanup()

    def setUp(self):
        engine = create_engine(f"sqlite+pysqlite:///{self.db_path}", future=True)
        self.main.engine.dispose()
        self.main.engine = engine
        with engine.begin() as conn:
            conn.execute(text("DROP TABLE IF EXISTS pagamentos"))
            conn.execute(text("DROP TABLE IF EXISTS provisionamentos"))
            conn.execute(
                text(
                    """
                    CREATE TABLE pagamentos (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        pgto_date TEXT,
                        tag TEXT NOT NULL,
                        valor REAL,
                        plano_contas TEXT,
                        destino TEXT,
                        observacoes TEXT,
                        banco TEXT,
                        status TEXT,
                        venc_date TEXT
                    )
                    """
                )
            )
            conn.execute(
                text(
                    """
                    CREATE TABLE provisionamentos (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        venc_date TEXT,
                        tag TEXT NOT NULL,
                        valor REAL,
                        plano_contas TEXT,
                        destino TEXT,
                        observacoes TEXT,
                        banco TEXT,
                        status TEXT
                    )
                    """
                )
            )

    def _insert_pagamento(self, *, pgto_date, tag, valor, plano_contas, status="Pago"):
        with self.main.engine.begin() as conn:
            conn.execute(
                text(
                    """
                    INSERT INTO pagamentos (pgto_date, tag, valor, plano_contas, status, venc_date)
                    VALUES (:pgto_date, :tag, :valor, :plano_contas, :status, :venc_date)
                    """
                ),
                {
                    "pgto_date": pgto_date,
                    "tag": tag,
                    "valor": valor,
                    "plano_contas": plano_contas,
                    "status": status,
                    "venc_date": pgto_date,
                },
            )

    def _insert_provisionamento(self, *, venc_date, tag, valor, plano_contas, status):
        with self.main.engine.begin() as conn:
            conn.execute(
                text(
                    """
                    INSERT INTO provisionamentos (venc_date, tag, valor, plano_contas, status)
                    VALUES (:venc_date, :tag, :valor, :plano_contas, :status)
                    """
                ),
                {
                    "venc_date": venc_date,
                    "tag": tag,
                    "valor": valor,
                    "plano_contas": plano_contas,
                    "status": status,
                },
            )

    def test_total_abs_by_date_filters_only_provisionado_status(self):
        self._insert_provisionamento(
            venc_date="2026-04-05",
            tag="Gastos_Variaveis",
            valor=-100.0,
            plano_contas="Marketing",
            status="Provisionado",
        )
        self._insert_provisionamento(
            venc_date="2026-04-06",
            tag="Gastos_Variaveis",
            valor=-45.0,
            plano_contas="Marketing",
            status="Pago",
        )
        self._insert_provisionamento(
            venc_date="2026-04-07",
            tag="Gastos_Variaveis",
            valor=-25.0,
            plano_contas="Operacao",
            status="Provisionado",
        )

        total = self.main._total_abs_by_date(
            "provisionamentos",
            "venc_date",
            "Gastos_Variaveis",
            date(2026, 4, 1),
            date(2026, 4, 30),
            "Marketing",
            status_provisionado=True,
        )

        self.assertEqual(total, 100.0)

    def test_build_budget_account_rows_redistributes_meta_with_paid_plus_provisioned_base(self):
        self._insert_pagamento(
            pgto_date="2026-04-03",
            tag="Gastos_Variaveis",
            valor=-200.0,
            plano_contas="Marketing",
        )
        self._insert_pagamento(
            pgto_date="2026-04-04",
            tag="Gastos_Variaveis",
            valor=-100.0,
            plano_contas="Frete",
        )
        self._insert_provisionamento(
            venc_date="2026-04-10",
            tag="Gastos_Variaveis",
            valor=-50.0,
            plano_contas="Marketing",
            status="Provisionado",
        )
        self._insert_provisionamento(
            venc_date="2026-04-11",
            tag="Gastos_Variaveis",
            valor=-150.0,
            plano_contas="Frete",
            status="Provisionado",
        )
        self._insert_provisionamento(
            venc_date="2026-04-12",
            tag="Gastos_Variaveis",
            valor=-100.0,
            plano_contas="Taxas",
            status="Provisionado",
        )

        rows = self.main._build_budget_account_rows(
            "pagamentos",
            "provisionamentos",
            "Gastos_Variaveis",
            "__ALL__",
            date(2026, 4, 1),
            date(2026, 4, 30),
            900.0,
        )

        self.assertEqual([row["conta"] for row in rows], ["Frete", "Marketing", "Taxas"])

        by_account = {row["conta"]: row for row in rows}
        self.assertAlmostEqual(by_account["Marketing"]["pago_mais_prov"], 250.0)
        self.assertAlmostEqual(by_account["Frete"]["pago_mais_prov"], 250.0)
        self.assertAlmostEqual(by_account["Taxas"]["pago_mais_prov"], 100.0)
        self.assertAlmostEqual(by_account["Marketing"]["share"], 250.0 / 600.0)
        self.assertAlmostEqual(by_account["Frete"]["share"], 250.0 / 600.0)
        self.assertAlmostEqual(by_account["Taxas"]["share"], 100.0 / 600.0)
        self.assertAlmostEqual(by_account["Taxas"]["meta_valor"], 150.0)


if __name__ == "__main__":
    unittest.main()
