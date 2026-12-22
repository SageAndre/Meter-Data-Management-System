"""Run the exception detectors for every organization, once.

Usage: MDMS_DETECTOR_DATABASE_URL=... python -m mdms.exceptions.detect

Meant to be started on a schedule (for example every 15 minutes). The login role it connects with
must be a member of `mdms_detector` and nothing more; each run switches to that role, so it can only
call `ops.detector_organizations()` and `ops.detect(org)`. Detection is idempotent: running it twice,
or two runs overlapping, neither raises nor counts the same evidence twice.
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass

import psycopg
from psycopg.rows import dict_row


@dataclass
class TypeRun:
    organization_id: str
    type_code: str
    subjects_checked: int | None
    raised: int | None
    recurred: int | None
    auto_resolved: int | None
    error: str | None


def run(conn: psycopg.Connection) -> list[TypeRun]:
    """One pass over all organizations; each organization in its own transaction."""
    with conn.transaction():
        conn.execute("SET LOCAL ROLE mdms_detector")
        orgs = [r["detector_organizations"] for r in conn.execute("SELECT ops.detector_organizations()")]
    results: list[TypeRun] = []
    for org in orgs:
        with conn.transaction():
            conn.execute("SET LOCAL ROLE mdms_detector")
            for r in conn.execute("SELECT * FROM ops.detect(%s)", (org,)):
                results.append(TypeRun(organization_id=str(org), **r))
    return results


def main(argv: list[str]) -> int:
    dsn = argv[1] if len(argv) > 1 else os.environ.get("MDMS_DETECTOR_DATABASE_URL")
    if not dsn:
        print("usage: python -m mdms.exceptions.detect DATABASE_URL (or set MDMS_DETECTOR_DATABASE_URL)", file=sys.stderr)
        return 2
    with psycopg.connect(dsn, row_factory=dict_row) as conn:
        results = run(conn)
    failed = [r for r in results if r.error]
    for r in results:
        if r.raised or r.auto_resolved or r.error:
            print(f"{r.organization_id} {r.type_code}: raised {r.raised}, recurred {r.recurred}, "
                  f"auto-resolved {r.auto_resolved}" + (f", error {r.error}" if r.error else ""))
    print(f"checked {len({r.organization_id for r in results})} organizations, {len(failed)} detector errors")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
