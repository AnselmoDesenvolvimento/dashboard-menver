import unittest
from pathlib import Path


class OmieDashboardViewsTests(unittest.TestCase):
    def test_view_sql_contains_legacy_contract_columns(self):
        # This guards the adapter contract without duplicating
        # PostgreSQL-specific view behavior in SQLite.
        joined = Path("integrations/omie/dashboard_views.py").read_text(encoding="utf-8")

        for expected in (
            "omie_pagamentos_compat_{business_slug}",
            "omie_provisionamentos_compat_{business_slug}",
            "omie_compras_compat_{business_slug}",
            "WHERE business_slug = '{business_slug}'",
            "payment_date AS pgto_date",
            "due_date AS venc_date",
            "competence_date AS comp_date",
            "account_plan_name AS plano_contas",
            "value::numeric(14,2) AS valor",
            "'Provisionado'::text AS status",
        ):
            self.assertIn(expected, joined)

        self.assertNotIn("AND tag = 'Gastos_Variaveis'", joined)


if __name__ == "__main__":
    unittest.main()
