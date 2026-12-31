"""Refresh planner statistics on partitioned tables.

Usage: python -m mdms.db.statistics [DATABASE_URL]

PostgreSQL's autovacuum analyzes each partition but never a partitioned table itself, so the planner has no
row counts or value statistics for raw_message, decoded_message, the observation tables and the others, and
guesses. Run this as the migration owner after a large import, upload or reprocessing run, and on a schedule
(for example nightly). It only reads the tables.
"""

from __future__ import annotations

import os
import sys

import psycopg
from psycopg import sql

PARTITIONED = ("SELECT n.nspname, c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
               "WHERE c.relkind = 'p' ORDER BY 1, 2")


def refresh(dsn: str) -> list[str]:
    done: list[str] = []
    with psycopg.connect(dsn, autocommit=True) as conn:
        for schema, table in conn.execute(PARTITIONED).fetchall():
            conn.execute(sql.SQL("ANALYZE {}.{}").format(sql.Identifier(schema), sql.Identifier(table)))
            done.append(f"{schema}.{table}")
    return done


def main() -> None:
    dsn = sys.argv[1] if len(sys.argv) > 1 else os.environ["DATABASE_URL"]
    for name in refresh(dsn):
        print(f"analyzed {name}")


if __name__ == "__main__":
    main()
