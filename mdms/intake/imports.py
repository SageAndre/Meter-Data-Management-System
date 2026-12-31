"""Uplink history import (I3): files of network-server envelopes, one per line, go through the same intake
path as a live uplink.

A file is registered with an integration (`ingest.register_import_file`) and kept in private storage; each
non-empty line becomes an import record. Processing takes the pending records in line order. For each one
the integration's adapter reads the stored line, `ingest.import_delivery` records it through
`ingest.record_delivery` (its received time is the earliest gateway time in the envelope, or the network
time), and the processing worker resolves, correlates, decodes and stores observations, all in one
savepoint. A record is accepted, a duplicate (the same envelope already delivered to the integration), or
rejected with a reason; a rejected record keeps its line and nothing else of it is stored. Processing is
resumable: whatever is still pending is taken up by the next run.

    python -m mdms.intake.imports upload --integration ID|auto FILE...   # register (and process with --process)
    python -m mdms.intake.imports process FILE_ID...|--all              # process pending records
    python -m mdms.intake.imports status

Options before the subcommand: --database-url (or MDMS_DATABASE_URL, a login role that may act as
mdms_auth and mdms_app, like the API's), --user PROVIDER:SUBJECT (the person the import is recorded for),
--organization NAME when that user belongs to more than one, and MDMS_STORAGE for the stored file.
"""

from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import hashlib
import os
import pathlib
import sys
import time
import uuid
from dataclasses import dataclass, field
from typing import Callable, ContextManager, Iterator

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from mdms.intake import adapters
from mdms.intake.message import Lookups
from mdms.intake.processing import process

MAX_BYTES = 64 * 1024 * 1024
BATCH = 100

OpenTx = Callable[[], ContextManager[psycopg.Connection]]


class ImportRefused(ValueError):
    """The file cannot be imported (nothing is stored)."""


def lines(data: bytes) -> list[tuple[int, bytes]]:
    """(line number, bytes) for each non-empty line. The file must be UTF-8."""
    if not data:
        raise ImportRefused("empty_file")
    if len(data) > MAX_BYTES:
        raise ImportRefused("file_too_large")
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        raise ImportRefused("not_utf8") from None
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    out = []
    for number, line in enumerate(data.split(b"\n"), start=1):
        line = line.rstrip(b"\r")
        if line.strip():
            out.append((number, line))
    if not out:
        raise ImportRefused("empty_file")
    return out


def register(conn, store, integration_id, file_name: str, data: bytes) -> dict:
    """Register a payload history file (conn: mdms_app transaction with a verified session). Returns
    {id, records_total, duplicate}; the same file again returns the existing file with duplicate=True."""
    if not conn.execute("SELECT tenancy.has_permission('import.run') AS ok").fetchone()["ok"]:
        raise PermissionError("not_allowed")
    records = lines(data)
    digest = hashlib.sha256(data).digest()
    existing = conn.execute("SELECT id, records_total FROM ingest.import_file WHERE purpose = 'payload_history' AND sha256 = %s",
                            (digest,)).fetchone()
    if existing:
        return {"id": existing["id"], "records_total": existing["records_total"], "duplicate": True}
    if store is None:
        raise ImportRefused("storage_not_configured")
    org = conn.execute("SELECT tenancy.current_org() AS o").fetchone()["o"]
    key = f"org/{org}/imports/{digest.hex()}.jsonl"
    store.put(key, data, "application/x-ndjson")
    fid = conn.execute("SELECT ingest.register_import_file(%s, %s, %s, %s, %s) AS id",
                       (integration_id, pathlib.PurePath(file_name).name[:200], digest, len(data), key)).fetchone()["id"]
    for i in range(0, len(records), 1000):      # COPY is not allowed under row-level security
        chunk = records[i:i + 1000]
        conn.execute("INSERT INTO ingest.import_record (organization_id, import_file_id, record_number, raw_record) "
                     "SELECT %s, %s, n, r FROM unnest(%s::int[], %s::bytea[]) AS t(n, r)",
                     (org, fid, [n for n, _ in chunk], [line for _, line in chunk]))
    conn.execute("UPDATE ingest.import_file SET records_total = %s WHERE id = %s", (len(records), fid))
    return {"id": fid, "records_total": len(records), "duplicate": False}


def received_time(delivery: adapters.Delivery) -> dt.datetime | None:
    """The earliest gateway time of the envelope's receptions, else its network time."""
    def instants(key_values):
        return [dt.datetime.fromisoformat(v) for v in key_values if v]
    gateway = instants(r.get("gateway_time") for m in delivery.messages for r in m.get("receptions", []))
    if gateway:
        return min(gateway)
    network = instants(m.get("network_time") for m in delivery.messages)
    return min(network) if network else None


def reuse_plans(conn) -> None:
    """For this transaction, plan each repeated statement once. The tables have a partition per month, so
    planning again for every message takes longer than running it."""
    conn.execute("SET LOCAL plan_cache_mode = force_generic_plan")


@dataclass
class Run:
    file_id: uuid.UUID
    accepted: int = 0
    duplicate: int = 0
    rejected: int = 0
    resolved: int = 0
    unresolved: int = 0
    decoded: int = 0
    readings: int = 0
    measurements: int = 0
    events: int = 0
    reasons: dict = field(default_factory=dict)
    progress: dict = field(default_factory=dict)

    def reject(self, reason: str) -> str:
        key = reason.split(":", 1)[0]
        self.reasons[key] = self.reasons.get(key, 0) + 1
        self.rejected += 1
        return reason


def _record(conn, rec: dict, integration_type: str, run: Run, look: Lookups) -> None:
    """One record: reject it, or record and process it. Raises only for unexpected failures."""
    delivery = adapters.parse(integration_type, bytes(rec["raw_record"]))
    reason = None
    if delivery.parse_status != "ok":
        reason = f"envelope_{delivery.parse_status}: {'; '.join(delivery.problems)}"
    elif not delivery.messages:
        reason = "no_uplink_in_envelope"
    elif any(m["external_device_ref"] == "unknown" for m in delivery.messages):
        reason = f"no_device_identity: the envelope has no device identity a {integration_type} envelope carries"
    when = received_time(delivery) if reason is None else None
    if reason is None and when is None:
        reason = "no_time_in_envelope: neither a gateway time nor a network time"
    if reason:
        conn.execute("SELECT ingest.reject_import_record(%s, %s)", (rec["id"], run.reject(reason)))
        return
    out = conn.execute("SELECT ingest.import_delivery(%s,%s,%s,%s,%s,%s) AS r",
                       (rec["id"], when, delivery.transport_message_id, Jsonb(delivery.envelope_json),
                        delivery.parse_status, Jsonb(delivery.messages))).fetchone()["r"]
    if out["outcome"] == "duplicate":
        run.duplicate += 1
        return
    run.accepted += 1
    for raw in conn.execute("SELECT id, received_at FROM ingest.raw_message WHERE delivery_id = %s AND received_at = %s "
                            "ORDER BY ordinal", (out["delivery_id"], when)).fetchall():
        result = process(conn, raw["id"], raw["received_at"], look)
        if result.resolution_outcome == "resolved":
            run.resolved += 1
        else:
            run.unresolved += 1
        if result.decode_outcome in ("decoded", "decoded_with_warnings"):
            run.decoded += 1
        run.readings += result.readings
        run.measurements += result.measurements
        run.events += result.events


def process_file(open_tx: OpenTx, file_id, batch: int = BATCH, stop: Callable[[], bool] | None = None,
                 on_progress: Callable[[Run], None] | None = None) -> Run:
    """Process a file's pending records in line order, one transaction per batch and one savepoint per
    record. Several runs may share a file (records are locked, never taken twice)."""
    run = Run(file_id)
    with open_tx() as conn:
        f = conn.execute("SELECT f.id, f.status, i.integration_type FROM ingest.import_file f "
                         "JOIN ingest.integration i ON i.id = f.integration_id WHERE f.id = %s AND f.purpose = 'payload_history'",
                         (file_id,)).fetchone()
        if f is None:
            raise LookupError("import file not found")
    integration_type = f["integration_type"]
    while not (stop and stop()):
        with open_tx() as conn:
            reuse_plans(conn)
            records = conn.execute("SELECT id, record_number, raw_record FROM ingest.import_record "
                                   "WHERE import_file_id = %s AND outcome = 'pending' ORDER BY record_number "
                                   "LIMIT %s FOR UPDATE SKIP LOCKED", (file_id, batch)).fetchall()
            look = Lookups(conn)
            for rec in records:
                try:
                    with conn.transaction():
                        _record(conn, rec, integration_type, run, look)
                except psycopg.Error as exc:
                    reason = f"processing_failed: {(exc.diag.message_primary or type(exc).__name__)[:500]}"
                    conn.execute("SELECT ingest.reject_import_record(%s, %s)", (rec["id"], run.reject(reason)))
                except Exception as exc:  # a fault in adapter or worker rejects the record, visibly, never silently
                    reason = f"processing_failed: {type(exc).__name__}: {str(exc)[:500]}"
                    conn.execute("SELECT ingest.reject_import_record(%s, %s)", (rec["id"], run.reject(reason)))
            run.progress = conn.execute("SELECT ingest.import_file_progress(%s) AS p", (file_id,)).fetchone()["p"]
        if on_progress:
            on_progress(run)
        if not records:
            break
    return run


# ------------------------------------------------------------------------------------------- command

@contextlib.contextmanager
def _session_tx(conn: psycopg.Connection, token: str) -> Iterator[psycopg.Connection]:
    with conn.transaction():
        conn.execute("SET LOCAL ROLE mdms_app")
        conn.execute("SELECT set_config('app.session_token', %s, true)", (token,))
        yield conn


def _open_session(conn: psycopg.Connection, user: str, organization: str | None) -> str:
    """A session for an existing, bound user, through the same functions as sign-in."""
    provider, _, subject = user.partition(":")
    with conn.transaction():
        conn.execute("SET LOCAL ROLE mdms_auth")
        user_id = conn.execute("SELECT tenancy.resolve_identity(%s, %s, NULL) AS u", (provider, subject)).fetchone()["u"]
        rows = conn.execute("SELECT * FROM tenancy.user_organizations(%s)", (user_id,)).fetchall()
        if organization:
            rows = [r for r in rows if r["name"] == organization]
        if len(rows) != 1:
            raise SystemExit(f"user {user}: no active organization" if not rows
                             else f"user {user}: more than one active organization (use --organization)")
        return conn.execute("SELECT tenancy.open_session(%s, %s) AS t",
                            (user_id, rows[0]["organization_id"])).fetchone()["t"]


def _auto_integration(conn, path: pathlib.Path) -> str:
    """The active integration whose envelope format is a dot-separated part of the file name
    (`<device>.chirpstack_v4.jsonl`), when exactly one matches."""
    parts = set(path.name.split("."))
    rows = [r for r in conn.execute("SELECT id, integration_type FROM ingest.integration WHERE status = 'active'")
            if r["integration_type"] in parts]
    if len(rows) != 1:
        raise SystemExit(f"{path.name}: {len(rows)} active integrations match its name; give --integration ID")
    return str(rows[0]["id"])


def _print_run(name: str, run: Run, seconds: float) -> None:
    p = run.progress
    reasons = ", ".join(f"{k} {v}" for k, v in sorted(run.reasons.items()))
    print(f"{name}: {p.get('status')}; this run accepted {run.accepted}, duplicate {run.duplicate}, rejected {run.rejected}"
          + (f" ({reasons})" if reasons else "")
          + f"; resolved {run.resolved}, unresolved {run.unresolved}, decoded {run.decoded}; readings {run.readings}, "
            f"measurements {run.measurements}, events {run.events}; pending {p.get('pending')}; {seconds:.0f} s", flush=True)


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="python -m mdms.intake.imports", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--database-url", default=os.environ.get("MDMS_DATABASE_URL"))
    p.add_argument("--user", required=True, help="PROVIDER:SUBJECT of the person the import is recorded for")
    p.add_argument("--organization")
    sub = p.add_subparsers(dest="command", required=True)
    up = sub.add_parser("upload")
    up.add_argument("--integration", required=True, help="integration id, or auto (envelope format in the file name)")
    up.add_argument("--process", action="store_true", help="process each file after registering it")
    up.add_argument("files", nargs="+", type=pathlib.Path)
    pr = sub.add_parser("process")
    pr.add_argument("file_ids", nargs="*")
    pr.add_argument("--all", action="store_true", help="every file of the organization with pending records")
    sub.add_parser("status")
    a = p.parse_args(argv)
    if not a.database_url:
        p.error("--database-url or MDMS_DATABASE_URL is required")

    with psycopg.connect(a.database_url, row_factory=dict_row, options="-c jit=off") as conn:
        token = _open_session(conn, a.user, a.organization)
        tx = lambda: _session_tx(conn, token)  # noqa: E731
        failed = 0
        if a.command == "upload":
            from mdms.storage import store_from_config
            store = store_from_config(os.environ.get("MDMS_STORAGE"))
            for path in a.files:
                with tx() as c:
                    integration = _auto_integration(c, path) if a.integration == "auto" else a.integration
                    try:
                        reg = register(c, store, integration, path.name, path.read_bytes())
                    except ImportRefused as exc:
                        print(f"{path.name}: refused, {exc}")
                        failed += 1
                        continue
                print(f"{path.name}: {'already registered' if reg['duplicate'] else 'registered'} "
                      f"{reg['id']}, {reg['records_total']} records", flush=True)
                if a.process:
                    start = time.monotonic()
                    _print_run(path.name, process_file(tx, reg["id"]), time.monotonic() - start)
        elif a.command == "process":
            ids = list(a.file_ids)
            if a.all:
                with tx() as c:
                    ids += [str(r["import_file_id"]) for r in c.execute(
                        "SELECT import_file_id, min(record_number) FROM ingest.import_record WHERE outcome = 'pending' "
                        "GROUP BY import_file_id ORDER BY 1")]
            for fid in dict.fromkeys(ids):
                start = time.monotonic()
                _print_run(fid, process_file(tx, fid), time.monotonic() - start)
        else:
            with tx() as c:
                for r in c.execute("SELECT f.status, count(*) AS files, sum(f.records_total) AS records, "
                                   "sum(f.records_accepted) AS accepted, sum(f.records_duplicate) AS duplicate, "
                                   "sum(f.records_rejected) AS rejected FROM ingest.import_file f "
                                   "WHERE f.purpose = 'payload_history' GROUP BY 1 ORDER BY 1"):
                    print(dict(r))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
