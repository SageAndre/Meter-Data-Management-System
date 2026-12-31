"""Reprocessing (decoding spec §9, D-92): stored messages decoded again with the decoder version assigned now.

A message is reprocessed when the version its meter's model is assigned at the time of the run differs from
the version of its current decoding. The new decoding is written and made current, marked with the run's
batch id and the time the version was chosen at; the observations of the decoding it replaced are marked
superseded (`observation.supersede_decoding`), and the new decoding's observations are stored the way a live
message's are. The earlier decoding and its observations stay, so every result can be reproduced. Times,
clock conventions, the meter match and duplicate correlation are the message's own and are not redone.

Messages without a payload or without a meter match are left alone: a decoder version cannot change them.
A message whose model has no version assigned now keeps its decoding. A run is resumable: messages already
on the version assigned now are skipped. Needs `decoder.assign`.

    python -m mdms.intake.reprocess [--meter-model ID ...] [--batch N]

Options: --database-url (or MDMS_DATABASE_URL, a login role that may act as mdms_auth and mdms_app, like the
API's), --user PROVIDER:SUBJECT (the person the run is recorded for), --organization NAME when that user
belongs to more than one.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
import time
import uuid
from dataclasses import dataclass, field
from typing import Callable

import psycopg
from psycopg.rows import dict_row

from mdms.decoding.selection import choose_assignment
from mdms.intake.imports import OpenTx, _open_session, _session_tx, reuse_plans
from mdms.intake.processing import (Lookups, Result, _assignments, _selection_inputs, decode_message,
                                    record_observations)

BATCH = 200
# Outcomes a decoder version cannot change: there is no payload to decode, or no meter to choose a version for.
LEFT_ALONE = ("payload_invalid", "pending_resolution")


@dataclass
class Run:
    batch_id: uuid.UUID
    chosen_at: dt.datetime
    examined: int = 0
    reprocessed: int = 0
    unchanged: int = 0
    no_version_now: int = 0
    failed: int = 0
    superseded: int = 0
    readings: int = 0
    measurements: int = 0
    events: int = 0
    outcomes: dict = field(default_factory=dict)
    versions: dict = field(default_factory=dict)
    failures: dict = field(default_factory=dict)

    def summary(self) -> dict:
        out = {k: v for k, v in self.__dict__.items() if k not in ("batch_id", "chosen_at")}
        return dict(out, batch_id=str(self.batch_id), chosen_at=self.chosen_at.isoformat())


def _correlation(conn, raw: dict) -> str | None:
    """The duplicate status recorded for this message when it came in, in the worker's terms."""
    row = conn.execute("SELECT correlation_status, is_representative FROM ingest.transmission_observation "
                       "WHERE raw_message_id = %s AND raw_message_received_at = %s AND superseded_by IS NULL",
                       (raw["id"], raw["received_at"])).fetchone()
    if row is None:
        return None
    return "first" if row["is_representative"] else row["correlation_status"]


def reprocess_message(conn, current: dict, run: Run, look: Lookups) -> None:
    """Reprocess one message whose current decoding is ``current``, inside the caller's savepoint."""
    raw = conn.execute("SELECT * FROM ingest.raw_message WHERE id = %s AND received_at = %s",
                       (current["raw_message_id"], current["raw_message_received_at"])).fetchone()
    resolution = conn.execute("SELECT * FROM ingest.message_resolution WHERE id = %s AND superseded_by IS NULL",
                              (current["message_resolution_id"],)).fetchone()
    if raw is None or resolution is None or resolution["outcome"] != "resolved":
        run.unchanged += 1
        return
    at = resolution["event_time"] or resolution["event_time_latest"]
    inputs, _ = _selection_inputs(look, raw, resolution, at)
    choice = choose_assignment(_assignments(look, run.chosen_at), inputs, event_time=run.chosen_at,
                               organization_id=str(resolution["organization_id"]), meter_id=str(resolution["meter_id"]))
    if choice.outcome != "selected":
        run.no_version_now += 1
        return
    if choice.assignment.decoder_version_id == str(current["decoder_version_id"]):
        run.unchanged += 1
        return
    result = Result(raw["id"])
    output, decoded_id = decode_message(conn, raw, resolution, result, look, select_at=run.chosen_at,
                                        reprocess_batch_id=run.batch_id)
    run.superseded += conn.execute("SELECT observation.supersede_decoding(%s, %s) AS n",
                                   (current["id"], current["raw_message_received_at"])).fetchone()["n"]
    integration = look.one("SELECT * FROM ingest.integration WHERE id = %s", raw["integration_id"])
    record_observations(conn, raw, resolution, output, decoded_id, _correlation(conn, raw), integration, result, look)
    run.reprocessed += 1
    run.readings += result.readings
    run.measurements += result.measurements
    run.events += result.events
    run.outcomes[result.decode_outcome] = run.outcomes.get(result.decode_outcome, 0) + 1
    version = choice.assignment.decoder_version_id
    run.versions[version] = run.versions.get(version, 0) + 1


def reprocess(open_tx: OpenTx, meter_models: list[str] | None = None, batch: int = BATCH,
              stop: Callable[[], bool] | None = None, on_progress: Callable[[Run], None] | None = None) -> Run:
    """Reprocess the organization's stored messages in the order they were received, one transaction per batch
    and one savepoint per message. A message that fails keeps its decoding and is counted with its reason."""
    run = Run(uuid.uuid7() if hasattr(uuid, "uuid7") else uuid.uuid4(), dt.datetime.now(dt.timezone.utc))
    with open_tx() as conn:
        if not conn.execute("SELECT tenancy.has_permission('decoder.assign') AS ok").fetchone()["ok"]:
            raise PermissionError("decoder.assign")
        conn.execute("SELECT audit.write('decoding.reprocess.start', 'decoding', 'reprocess_batch', %s, %s::jsonb)",
                     (run.batch_id, json.dumps({"chosen_at": run.chosen_at.isoformat(), "meter_models": meter_models})))
    model_filter = "AND m.model_id = ANY(%(models)s::uuid[])" if meter_models else ""
    with open_tx() as conn:                       # the messages to look at, listed once, in the order received
        keys = [(r["raw_message_received_at"], r["raw_message_id"]) for r in conn.execute(f"""
            SELECT d.raw_message_received_at, d.raw_message_id
              FROM decoding.decoded_message d
              JOIN ingest.message_resolution r ON r.id = d.message_resolution_id
              JOIN registry.meter m ON m.id = r.meter_id
             WHERE d.is_current AND d.outcome <> ALL(%(left)s) {model_filter}
             ORDER BY d.raw_message_received_at, d.raw_message_id""",
            {"left": list(LEFT_ALONE), "models": meter_models})]
    for i in range(0, len(keys), batch):
        if stop and stop():
            break
        part = keys[i:i + batch]
        with open_tx() as conn:
            reuse_plans(conn)
            rows = conn.execute("""
                SELECT d.id, d.raw_message_id, d.raw_message_received_at, d.message_resolution_id, d.decoder_version_id
                  FROM unnest(%s::timestamptz[], %s::uuid[]) AS k(received_at, raw_id)
                  JOIN decoding.decoded_message d ON d.raw_message_received_at = k.received_at AND d.raw_message_id = k.raw_id
                 WHERE d.is_current ORDER BY d.raw_message_received_at, d.raw_message_id""",
                ([k[0] for k in part], [k[1] for k in part])).fetchall()
            look = Lookups(conn)
            for current in rows:
                run.examined += 1
                try:
                    with conn.transaction():
                        reprocess_message(conn, current, run, look)
                except Exception as exc:  # the message keeps its decoding; the fault is counted, never hidden
                    run.failed += 1
                    reason = f"{type(exc).__name__}: {str(exc).splitlines()[0][:200]}" if str(exc) else type(exc).__name__
                    run.failures[reason] = run.failures.get(reason, 0) + 1
        if on_progress:
            on_progress(run)
    with open_tx() as conn:
        conn.execute("SELECT audit.write('decoding.reprocess.finish', 'decoding', 'reprocess_batch', %s, %s::jsonb)",
                     (run.batch_id, json.dumps(run.summary())))
    return run


# ------------------------------------------------------------------------------------------- command

def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="python -m mdms.intake.reprocess", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--database-url", default=os.environ.get("MDMS_DATABASE_URL"))
    p.add_argument("--user", required=True, help="PROVIDER:SUBJECT of the person the run is recorded for")
    p.add_argument("--organization")
    p.add_argument("--meter-model", action="append", dest="models", help="only meters of this model (repeatable)")
    p.add_argument("--batch", type=int, default=BATCH)
    a = p.parse_args(argv)
    if not a.database_url:
        p.error("--database-url or MDMS_DATABASE_URL is required")
    start = time.monotonic()

    def progress(run: Run) -> None:
        print(f"{time.monotonic() - start:7.0f} s  examined {run.examined}, reprocessed {run.reprocessed}, "
              f"unchanged {run.unchanged}, failed {run.failed}; readings {run.readings}", flush=True)

    with psycopg.connect(a.database_url, row_factory=dict_row, options="-c jit=off") as conn:
        token = _open_session(conn, a.user, a.organization)
        run = reprocess(lambda: _session_tx(conn, token), a.models, a.batch, on_progress=progress)
    print(json.dumps(run.summary(), indent=1))
    return 1 if run.failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
