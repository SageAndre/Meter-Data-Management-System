"""Apply SQL migrations in order, recording each with its checksum.

Usage: python -m mdms.db.migrate [DATABASE_URL]

Runs as the migration owner (never as a runtime role). Each file is applied in one
transaction. A changed checksum for an already-applied file is an error: migrations
are append-only.
"""

from __future__ import annotations

import hashlib
import os
import sys
from pathlib import Path

import psycopg

MIGRATIONS_DIR = Path(__file__).resolve().parents[2] / "db" / "migrations"


def migration_files() -> list[Path]:
    return sorted(MIGRATIONS_DIR.glob("[0-9][0-9][0-9][0-9]_*.sql"))


def apply(dsn: str) -> list[str]:
    applied_now: list[str] = []
    with psycopg.connect(dsn, autocommit=True) as conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS public.schema_migration ("
            " filename text PRIMARY KEY, sha256 text NOT NULL, applied_at timestamptz NOT NULL DEFAULT now())"
        )
        done = dict(conn.execute("SELECT filename, sha256 FROM public.schema_migration").fetchall())
        for path in migration_files():
            sql = path.read_text(encoding="utf-8")
            digest = hashlib.sha256(sql.encode("utf-8")).hexdigest()
            if path.name in done:
                if done[path.name] != digest:
                    raise RuntimeError(f"migration {path.name} changed after it was applied")
                continue
            with conn.transaction():
                conn.execute(sql)
                conn.execute(
                    "INSERT INTO public.schema_migration (filename, sha256) VALUES (%s, %s)",
                    (path.name, digest),
                )
            applied_now.append(path.name)
    return applied_now


def main() -> None:
    dsn = sys.argv[1] if len(sys.argv) > 1 else os.environ["DATABASE_URL"]
    for name in apply(dsn):
        print(f"applied {name}")


if __name__ == "__main__":
    main()
