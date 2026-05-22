import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from sqlalchemy import select
from sqlalchemy.engine import Engine

from financial_classification import normalize_omie_category
from integrations.omie.client import post_omie
from omie_storage import (
    create_omie_engine,
    initialize_omie_storage,
    omie_categories,
    omie_category_classification_overrides,
)


CLASSIFICATION_MAP = {
    "REC - RECEITAS NAO OPERACIONAIS": ("Receitas", "Receita_Nao_Operacional", True, True),
    "REC": ("Receitas", "Receitas", True, True),
    "GV": ("Gastos_Variaveis", "Gastos_Variaveis", True, True),
    "GF": ("Gastos_Fixos", "Gastos_Fixos", True, True),
    "INVT": ("Investimentos", "Investimentos", True, True),
    "MOVIMENTACOES DE CAPITAL": ("Movimentacao_Capital", "Movimentacao_Capital", False, True),
    "FINANCIAMENTO": ("Movimentacao_Capital", "Movimentacao_Capital", False, True),
}


def _extract_categories(response: dict[str, Any]) -> list[dict[str, Any]]:
    for key in ("categoria_cadastro", "categorias", "lista_categorias"):
        value = response.get(key)
        if isinstance(value, list):
            return value
    return []


def _to_bool(value: Any) -> bool | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return value
    normalized = str(value).strip().upper()
    if normalized in {"S", "SIM", "1", "TRUE"}:
        return True
    if normalized in {"N", "NAO", "NÃO", "0", "FALSE"}:
        return False
    return None


def _parent_classification(parent_description: str | None) -> tuple[str | None, str | None, bool | None, bool | None]:
    normalized = _strip_hierarchy_prefix(normalize_omie_category(parent_description))
    for prefix, classification in CLASSIFICATION_MAP.items():
        if normalized.startswith(prefix):
            return classification
    return None, None, None, None


def _strip_hierarchy_prefix(value: str) -> str:
    return value.lstrip("0123456789. -")


def classify_categories(
    categories: list[dict[str, Any]],
    overrides: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    by_code = {str(item.get("codigo") or ""): item for item in categories if item.get("codigo")}
    overrides = overrides or {}
    classified = []
    for item in categories:
        codigo = str(item.get("codigo") or "")
        override = overrides.get(codigo)
        if override:
            classified.append(
                {
                    **item,
                    "macro_group": override["macro_group"],
                    "tag": override["tag"],
                    "dre_flag": override["dre_flag"],
                    "flc_flag": override["flc_flag"],
                    "classification_source": "override",
                }
            )
            continue
        parent_code = str(item.get("categoria_superior") or "")
        parent = by_code.get(parent_code)
        macro_group, tag, dre_flag, flc_flag = _parent_classification(
            (parent or {}).get("descricao") if parent else item.get("descricao")
        )
        classified.append(
            {
                **item,
                "macro_group": macro_group,
                "tag": tag,
                "dre_flag": dre_flag,
                "flc_flag": flc_flag,
                "classification_source": "automatic",
            }
        )
    return classified


def _load_overrides(engine: Engine, business_slug: str) -> dict[str, dict[str, Any]]:
    with engine.connect() as conn:
        rows = conn.execute(
            select(omie_category_classification_overrides).where(
                omie_category_classification_overrides.c.business_slug == business_slug
            )
        ).mappings().all()
    return {
        row["codigo"]: {
            "macro_group": row["macro_group"],
            "tag": row["tag"],
            "dre_flag": row["dre_flag"],
            "flc_flag": row["flc_flag"],
        }
        for row in rows
    }


def _upsert_categories(engine: Engine, categories: list[dict[str, Any]], business_slug: str) -> int:
    synced_at = datetime.now(timezone.utc)
    written = 0
    with engine.begin() as conn:
        for item in categories:
            codigo = str(item.get("codigo") or "").strip()
            if not codigo:
                continue
            row = {
                "business_slug": business_slug,
                "codigo": codigo,
                "descricao": item.get("descricao"),
                "categoria_superior": item.get("categoria_superior"),
                "totalizadora": _to_bool(item.get("totalizadora")),
                "macro_group": item.get("macro_group"),
                "tag": item.get("tag"),
                "dre_flag": item.get("dre_flag"),
                "flc_flag": item.get("flc_flag"),
                "raw_json": json.dumps(item, ensure_ascii=False, default=str),
                "synced_at": synced_at,
            }
            exists = conn.execute(
                select(omie_categories.c.codigo).where(omie_categories.c.codigo == codigo)
                .where(omie_categories.c.business_slug == business_slug)
            ).first()
            if exists:
                conn.execute(
                    omie_categories.update()
                    .where(omie_categories.c.codigo == codigo)
                    .where(omie_categories.c.business_slug == business_slug)
                    .values(**row)
                )
            else:
                conn.execute(omie_categories.insert().values(**row))
            written += 1
    return written


def _write_unclassified_report(
    categories: list[dict[str, Any]],
    report_path: str | Path = "reports/omie_categories_unclassified.json",
) -> list[dict[str, Any]]:
    unclassified = [
        {
            "codigo": item.get("codigo"),
            "descricao": item.get("descricao"),
            "categoria_superior": item.get("categoria_superior"),
        }
        for item in categories
        if item.get("macro_group") is None
    ]
    path = Path(report_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(unclassified, ensure_ascii=False, indent=2), encoding="utf-8")
    return unclassified


def sync_categories(
    database_url: str,
    *,
    business_slug: str = "brd",
    registros_por_pagina: int = 100,
    post_func: Callable[[str, str, dict[str, Any]], dict[str, Any]] = post_omie,
    report_path: str | Path = "reports/omie_categories_unclassified.json",
) -> dict[str, Any]:
    initialize_omie_storage(database_url)
    engine = create_omie_engine(database_url)
    try:
        categories: list[dict[str, Any]] = []
        page = 1
        total_pages = 1
        while page <= total_pages:
            response = post_func(
                "geral/categorias",
                "ListarCategorias",
                {
                    "pagina": page,
                    "registros_por_pagina": registros_por_pagina,
                },
            )
            categories.extend(_extract_categories(response))
            total_pages = int(response.get("total_de_paginas") or response.get("total_paginas") or 1)
            page += 1

        classified = classify_categories(categories, overrides=_load_overrides(engine, business_slug))
        written = _upsert_categories(engine, classified, business_slug)
        unclassified = _write_unclassified_report(classified, report_path)
        return {
            "read": len(categories),
            "written": written,
            "unclassified": unclassified,
        }
    finally:
        engine.dispose()
