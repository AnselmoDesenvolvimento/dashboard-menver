import unittest

from financial_data_repositories import (
    GoogleSheetFinancialDataRepository,
    OmieDatabaseFinancialDataRepository,
    build_financial_data_repository,
)


class FinancialDataRepositoryTests(unittest.TestCase):
    def test_google_sheet_repository_keeps_current_table_mapping(self):
        repository = GoogleSheetFinancialDataRepository()

        brd_tables = repository.get_transactions("brd")
        gam_tables = repository.get_transactions("gam")

        self.assertEqual(
            (brd_tables.pagamentos, brd_tables.provisionamentos, brd_tables.compras),
            ("pagamentos", "provisionamentos", "compras"),
        )
        self.assertEqual(
            (gam_tables.pagamentos, gam_tables.provisionamentos, gam_tables.compras),
            ("pagamentos_gam", "provisionamentos_gam", "compras_gam"),
        )

    def test_omie_database_repository_returns_compatibility_views(self):
        repository = OmieDatabaseFinancialDataRepository()

        tables = repository.get_transactions("brd")

        self.assertEqual(
            (tables.pagamentos, tables.provisionamentos, tables.compras),
            (
                "omie_pagamentos_compat_brd",
                "omie_provisionamentos_compat_brd",
                "omie_compras_compat_brd",
            ),
        )

        gam_tables = repository.get_transactions("gam")
        self.assertEqual(
            (gam_tables.pagamentos, gam_tables.provisionamentos, gam_tables.compras),
            (
                "omie_pagamentos_compat_gam",
                "omie_provisionamentos_compat_gam",
                "omie_compras_compat_gam",
            ),
        )

    def test_repository_factory_defaults_to_google_sheet(self):
        repository = build_financial_data_repository("")

        self.assertIsInstance(repository, GoogleSheetFinancialDataRepository)


if __name__ == "__main__":
    unittest.main()
