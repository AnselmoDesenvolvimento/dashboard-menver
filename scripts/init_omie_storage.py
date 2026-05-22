import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from omie_storage import initialize_omie_storage


def main() -> int:
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        print("DATABASE_URL não definido.", file=sys.stderr)
        return 1

    initialize_omie_storage(database_url)
    print("Tabelas locais de persistência Omie inicializadas com sucesso.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
