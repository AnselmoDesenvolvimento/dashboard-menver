import argparse
import json
import logging
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from integrations.omie.sync import sync_omie_full


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Sincronização histórica Omie.")
    parser.add_argument("--business-slug", default="brd")
    parser.add_argument("--start-date", required=True, help="Data inicial em YYYY-MM-DD.")
    parser.add_argument("--end-date", required=True, help="Data final em YYYY-MM-DD.")
    parser.add_argument(
        "--date-filter-type",
        default="emissao",
        choices=["emissao", "vencimento", "previsao", "pagamento", "inclusao", "alteracao"],
    )
    parser.add_argument("--skip-categories", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    load_dotenv()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        print("DATABASE_URL não definido.", file=sys.stderr)
        return 1
    args = _build_parser().parse_args(argv)
    result = sync_omie_full(
        database_url,
        business_slug=args.business_slug,
        start_date=args.start_date,
        end_date=args.end_date,
        date_filter_type=args.date_filter_type,
        sync_categories_first=not args.skip_categories,
    )
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
