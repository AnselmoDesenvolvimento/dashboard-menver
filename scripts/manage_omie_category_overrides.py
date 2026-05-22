import argparse
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from integrations.omie.category_overrides import (
    delete_category_override,
    list_category_overrides,
    upsert_category_override,
)
from omie_storage import create_omie_engine, initialize_omie_storage


def _parse_bool(value: str) -> bool:
    normalized = value.strip().lower()
    if normalized in {"1", "true", "t", "yes", "y", "sim", "s"}:
        return True
    if normalized in {"0", "false", "f", "no", "n", "nao", "não"}:
        return False
    raise argparse.ArgumentTypeError(f"Valor booleano inválido: {value}")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Gerenciar overrides de classificação de categorias Omie.")
    parser.add_argument("--business-slug", default="brd")
    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser("list", help="Listar overrides existentes.")

    set_parser = subparsers.add_parser("set", help="Criar ou atualizar um override.")
    set_parser.add_argument("--codigo", required=True)
    set_parser.add_argument("--macro-group", required=True)
    set_parser.add_argument("--tag", required=True)
    set_parser.add_argument("--dre-flag", required=True, type=_parse_bool)
    set_parser.add_argument("--flc-flag", required=True, type=_parse_bool)
    set_parser.add_argument("--reason")

    delete_parser = subparsers.add_parser("delete", help="Remover um override.")
    delete_parser.add_argument("--codigo", required=True)

    return parser


def main(argv: list[str] | None = None) -> int:
    load_dotenv()
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        print("DATABASE_URL não definido.", file=sys.stderr)
        return 1

    args = _build_parser().parse_args(argv)
    initialize_omie_storage(database_url)
    engine = create_omie_engine(database_url)
    try:
        if args.command == "list":
            rows = list_category_overrides(engine, args.business_slug)
            if not rows:
                print("Nenhum override cadastrado.")
                return 0
            for row in rows:
                print(
                    f"{row['codigo']} | macro_group={row['macro_group']} | tag={row['tag']} | "
                    f"dre_flag={row['dre_flag']} | flc_flag={row['flc_flag']} | reason={row['reason'] or ''}"
                )
            return 0

        if args.command == "set":
            upsert_category_override(
                engine,
                business_slug=args.business_slug,
                codigo=args.codigo,
                macro_group=args.macro_group,
                tag=args.tag,
                dre_flag=args.dre_flag,
                flc_flag=args.flc_flag,
                reason=args.reason,
            )
            print(f"Override salvo para categoria {args.codigo}.")
            return 0

        if args.command == "delete":
            deleted = delete_category_override(engine, args.codigo, args.business_slug)
            print(
                f"Override removido para categoria {args.codigo}."
                if deleted
                else f"Nenhum override encontrado para categoria {args.codigo}."
            )
            return 0
    finally:
        engine.dispose()

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
