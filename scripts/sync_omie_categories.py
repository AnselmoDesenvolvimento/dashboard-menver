import argparse
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from integrations.omie.categories import sync_categories


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Sincronizar categorias Omie.")
    parser.add_argument("--business-slug", default="brd")
    return parser


def main(argv: list[str] | None = None) -> int:
    load_dotenv()
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        print("DATABASE_URL não definido.", file=sys.stderr)
        return 1

    args = _build_parser().parse_args(argv)
    registros_por_pagina = int(os.environ.get("OMIE_REGISTROS_POR_PAGINA", "100"))
    result = sync_categories(
        database_url,
        business_slug=args.business_slug,
        registros_por_pagina=registros_por_pagina,
    )
    print(
        "Sincronização de categorias Omie concluída: "
        f"lidas={result['read']} gravadas={result['written']} "
        f"sem_classificacao={len(result['unclassified'])}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
