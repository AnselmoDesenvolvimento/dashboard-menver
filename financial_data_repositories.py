from dataclasses import dataclass


class FinancialDataSourceNotImplementedError(RuntimeError):
    """Raised when a configured financial data source is not ready yet."""


@dataclass(frozen=True)
class FinancialTransactionTables:
    pagamentos: str
    provisionamentos: str
    compras: str


class GoogleSheetFinancialDataRepository:
    """Adapter for the current legacy tables populated from Google Sheets."""

    def get_transactions(self, business: str) -> FinancialTransactionTables:
        normalized_business = (business or "brd").lower()
        if normalized_business in ("gam", "gamasian", "gamasianbar"):
            return FinancialTransactionTables(
                pagamentos="pagamentos_gam",
                provisionamentos="provisionamentos_gam",
                compras="compras_gam",
            )
        return FinancialTransactionTables(
            pagamentos="pagamentos",
            provisionamentos="provisionamentos",
            compras="compras",
        )


class OmieDatabaseFinancialDataRepository:
    """Adapter backed by compatibility views over normalized Omie transactions."""

    def get_transactions(self, business: str) -> FinancialTransactionTables:
        normalized_business = (business or "brd").lower()
        suffix = "gam" if normalized_business in ("gam", "gamasian", "gamasianbar") else "brd"
        return FinancialTransactionTables(
            pagamentos=f"omie_pagamentos_compat_{suffix}",
            provisionamentos=f"omie_provisionamentos_compat_{suffix}",
            compras=f"omie_compras_compat_{suffix}",
        )


def build_financial_data_repository(source: str):
    normalized_source = (source or "google_sheet").strip().lower()
    if normalized_source == "google_sheet":
        return GoogleSheetFinancialDataRepository()
    if normalized_source == "omie_database":
        return OmieDatabaseFinancialDataRepository()
    raise ValueError(
        f"APP_DATA_SOURCE inválido: {source!r}. "
        "Valores suportados: google_sheet, omie_database."
    )
