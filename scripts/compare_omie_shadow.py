import argparse
import json
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from integrations.omie.shadow_compare import compare_shadow_period


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Comparar Google Sheets vs Omie normalizado em modo sombra.")
    parser.add_argument("--start-date", required=True)
    parser.add_argument("--end-date", required=True)
    parser.add_argument("--business-slug", default="brd")
    return parser


def main(argv: list[str] | None = None) -> int:
    load_dotenv()
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        print("DATABASE_URL não definido.", file=sys.stderr)
        return 1
    args = _build_parser().parse_args(argv)
    report = compare_shadow_period(
        database_url,
        args.start_date,
        args.end_date,
        business_slug=args.business_slug,
    )
    print(json.dumps(report, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
