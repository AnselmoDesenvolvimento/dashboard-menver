import re
import unicodedata
from typing import Optional


MANAGEMENT_CATEGORY_RECEITAS = "Receitas"
MANAGEMENT_CATEGORY_GASTOS_VARIAVEIS = "Gastos_Variaveis"
MANAGEMENT_CATEGORY_GASTOS_FIXOS = "Gastos_Fixos"
MANAGEMENT_CATEGORY_INVESTIMENTOS = "Investimentos"


def normalize_omie_category(value: Optional[str]) -> str:
    """Normalize Omie category text for deterministic prefix matching."""
    if value is None:
        return ""

    collapsed = " ".join(str(value).strip().split())
    without_accents = "".join(
        char
        for char in unicodedata.normalize("NFKD", collapsed)
        if not unicodedata.combining(char)
    )
    return without_accents.upper()


def classify_omie_category(value: Optional[str]) -> Optional[str]:
    """Map Omie category prefixes to the current managerial classification."""
    normalized = normalize_omie_category(value)
    if not normalized:
        return None

    if re.match(r"^REC(?:\b|[\s._-])", normalized):
        return MANAGEMENT_CATEGORY_RECEITAS
    if re.match(r"^GV(?:\b|[\s._-])", normalized):
        return MANAGEMENT_CATEGORY_GASTOS_VARIAVEIS
    if re.match(r"^GF(?:\b|[\s._-])", normalized):
        return MANAGEMENT_CATEGORY_GASTOS_FIXOS
    if re.match(r"^INVT(?:\b|[\s._-])", normalized):
        return MANAGEMENT_CATEGORY_INVESTIMENTOS
    if normalized.startswith("MOVIMENTACOES DE CAPITAL") or normalized.startswith("FINANCIAMENTO"):
        return None

    return None
