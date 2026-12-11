"""
Skrip Seed Database Operasional SQLite NutriNexa (Milestone T04).

Membangun `data/operational/nutrinexa_ops.db` secara deterministik dari
`data/operational/nutrinexa_operations.json`.

Cara Eksekusi:
    uv run python scripts/seed_operations_db.py
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.operations_db import (
    DEFAULT_OPERATIONS_JSON_PATH,
    DEFAULT_OPERATIONS_SQLITE_PATH,
    seed_operations_database,
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Seed database operasional SQLite NutriNexa dari berkas JSON.")
    parser.add_argument(
        "--json-path",
        type=Path,
        default=DEFAULT_OPERATIONS_JSON_PATH,
        help="Jalur berkas seed JSON operasional.",
    )
    parser.add_argument(
        "--db-path",
        type=Path,
        default=DEFAULT_OPERATIONS_SQLITE_PATH,
        help="Jalur keluaran berkas SQLite (.db).",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    counts = seed_operations_database(json_path=args.json_path, db_path=args.db_path)
    print(f"Database SQLite berhasil dibuat secara deterministik di: {args.db_path}")
    for table, count in counts.items():
        print(f"  - {table}: {count} baris")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
