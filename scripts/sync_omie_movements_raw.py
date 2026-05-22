import argparse
import logging
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from integrations.omie.movements import sync_movements_raw


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Sincronizar movimentos financeiros brutos do Omie.")
    parser.add_argument("--start-date", required=True, help="Data inicial no formato DD/MM/AAAA.")
    parser.add_argument("--end-date", required=True, help="Data final no formato DD/MM/AAAA.")
    parser.add_argument(
        "--date-filter-type",
        required=True,
        choices=["emissao", "vencimento", "previsao", "pagamento", "inclusao", "alteracao"],
    )
    parser.add_argument("--business-slug", default="brd")
    return parser


def main(argv: list[str] | None = None) -> int:
    load_dotenv()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        print("DATABASE_URL não definido.", file=sys.stderr)
        return 1

    args = _build_parser().parse_args(argv)
    result = sync_movements_raw(
        database_url,
        args.start_date,
        args.end_date,
        args.date_filter_type,
        business_slug=args.business_slug,
    )
    print(
        "Sincronização bruta de movimentos concluída: "
        f"importados={result['imported']} "
        f"ignorados_duplicidade={result['ignored_duplicates']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
