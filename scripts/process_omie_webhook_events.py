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

from integrations.omie.webhooks import process_pending_webhooks


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Processar eventos pendentes do webhook Omie.")
    parser.add_argument("--business-slug", default="brd")
    parser.add_argument("--limit", type=int, default=50)
    parser.add_argument("--lookback-days", type=int, default=None)
    return parser


def main(argv: list[str] | None = None) -> int:
    load_dotenv()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        print("DATABASE_URL não definido.", file=sys.stderr)
        return 1
    args = _build_parser().parse_args(argv)
    result = process_pending_webhooks(
        database_url,
        business_slug=args.business_slug,
        limit=args.limit,
        lookback_days=args.lookback_days,
    )
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
