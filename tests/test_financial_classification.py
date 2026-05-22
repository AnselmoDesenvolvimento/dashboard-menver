import unittest

from financial_classification import (
    MANAGEMENT_CATEGORY_GASTOS_FIXOS,
    MANAGEMENT_CATEGORY_GASTOS_VARIAVEIS,
    MANAGEMENT_CATEGORY_INVESTIMENTOS,
    MANAGEMENT_CATEGORY_RECEITAS,
    classify_omie_category,
    normalize_omie_category,
)


class FinancialClassificationTests(unittest.TestCase):
    def test_normalize_omie_category_trims_spaces_and_removes_accents(self):
        self.assertEqual(
            normalize_omie_category("  movimentações   de capital  "),
            "MOVIMENTACOES DE CAPITAL",
        )

    def test_classify_omie_category_uses_expected_prefixes(self):
        self.assertEqual(classify_omie_category("REC Vendas"), MANAGEMENT_CATEGORY_RECEITAS)
        self.assertEqual(classify_omie_category("GV - Frete"), MANAGEMENT_CATEGORY_GASTOS_VARIAVEIS)
        self.assertEqual(classify_omie_category("GF.Aluguel"), MANAGEMENT_CATEGORY_GASTOS_FIXOS)
        self.assertEqual(classify_omie_category("INVT Equipamentos"), MANAGEMENT_CATEGORY_INVESTIMENTOS)

    def test_classify_omie_category_excludes_capital_movements_from_management_dre(self):
        self.assertIsNone(classify_omie_category("Movimentações de Capital / Aporte"))
        self.assertIsNone(classify_omie_category("Financiamento Bancário"))

    def test_classify_omie_category_returns_none_for_unknown_or_empty_values(self):
        self.assertIsNone(classify_omie_category(""))
        self.assertIsNone(classify_omie_category(None))
        self.assertIsNone(classify_omie_category("OUTROS"))


if __name__ == "__main__":
    unittest.main()
