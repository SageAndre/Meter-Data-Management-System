"""History import (I3): files of envelopes, one per line, through record_delivery and the worker. Synthetic data."""

import datetime as dt
import json
import uuid

import psycopg
import pytest

from mdms.intake import imports
from mdms.storage import LocalStore

from .conftest import as_app
from .test_intake import envelope, make_site, payload


@pytest.fixture()
def store(tmp_path):
    return LocalStore(tmp_path)


@pytest.fixture()
def site(world, decoder):
    return make_site(world)


def tx(world, who="admin"):
    return lambda: as_app(world, world.a.tokens[who])


def register(world, store, integration, data: bytes, name="history.jsonl", who="admin"):
    with as_app(world, world.a.tokens[who]) as c:
        return imports.register(c, store, integration, name, data)


def records(admin, file_id):
    return {r["record_number"]: r for r in admin.execute(
        "SELECT record_number, outcome, error, created_entity_id FROM ingest.import_record WHERE import_file_id = %s",
        (file_id,)).fetchall()}


def at(days_ago: float) -> dt.datetime:
    return (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days_ago)).replace(microsecond=0)


def good(site, when, fcnt=1, total=1000):
    wall = when.replace(tzinfo=None) + dt.timedelta(hours=2)
    return envelope(site["eui"], payload(total=total, wall=wall), fcnt=fcnt, gw_time=when, dedup=str(uuid.uuid4()))


def test_every_line_is_accepted_duplicate_or_rejected_with_a_reason(world, site, store, admin):
    t1, t2 = at(3), at(2)
    first = good(site, t1, fcnt=1, total=1000)
    no_device = json.loads(good(site, t2, fcnt=2))
    del no_device["deviceInfo"]
    no_time = json.loads(good(site, t2, fcnt=3))
    no_time.pop("time"), no_time["rxInfo"][0].pop("gwTime")
    stranger = envelope("ABCDEF0123456789", payload(), fcnt=4, gw_time=t2)
    lines = [first, b"", b"not json at all", json.dumps(no_device).encode(), json.dumps(no_time).encode(),
             stranger, first, good(site, t2, fcnt=5, total=1500)]
    data = b"\n".join(lines) + b"\n"
    reg = register(world, store, site["integration"], data)
    assert reg["records_total"] == 7 and not reg["duplicate"]          # the blank line is no record
    assert store.get(admin.execute("SELECT storage_uri FROM ingest.import_file WHERE id = %s",
                                   (reg["id"],)).fetchone()["storage_uri"]) == data

    run = imports.process_file(tx(world), reg["id"], batch=3)
    r = records(admin, reg["id"])
    assert {n: x["outcome"] for n, x in r.items()} == {1: "accepted", 3: "rejected", 4: "rejected", 5: "rejected",
                                                      6: "accepted", 7: "duplicate", 8: "accepted"}
    assert r[3]["error"].startswith("envelope_not_json")
    assert r[4]["error"].startswith("no_device_identity")
    assert r[5]["error"].startswith("no_time_in_envelope")
    assert r[7]["created_entity_id"] == r[1]["created_entity_id"]       # the same envelope delivered once
    assert (run.accepted, run.duplicate, run.rejected, run.resolved, run.unresolved, run.readings) == (3, 1, 3, 2, 1, 2)
    assert run.progress == {"status": "partially_rejected", "total": 7, "pending": 0, "accepted": 3, "rejected": 3,
                            "duplicate": 1}

    # Received time is the gateway time in the envelope, and the delivery keeps the exact line and its record.
    d = admin.execute("SELECT received_at, envelope_raw, import_record_id FROM ingest.integration_delivery WHERE id = %s",
                      (r[1]["created_entity_id"],)).fetchone()
    assert d["received_at"] == t1 and bytes(d["envelope_raw"]) == first
    reading = admin.execute("SELECT value::text AS v, measured_at_basis FROM observation.meter_reading WHERE meter_id = %s "
                            "ORDER BY measured_at", (site["meter_id"],)).fetchall()
    assert [x["v"] for x in reading] == ["1", "1.5"] and reading[0]["measured_at_basis"] == "meter_clock"
    f = admin.execute("SELECT status, records_accepted, records_rejected, records_duplicate, format FROM ingest.import_file "
                      "WHERE id = %s", (reg["id"],)).fetchone()
    assert f == {"status": "partially_rejected", "records_accepted": 3, "records_rejected": 3, "records_duplicate": 1,
                 "format": "chirpstack_v4"}
    assert admin.execute("SELECT count(*) AS n FROM audit.audit_log WHERE entity_id = %s AND action IN "
                         "('import_file.register','import_file.finish')", (reg["id"],)).fetchone()["n"] == 2

    # The same file again is the same import; the same envelope in another file is a duplicate.
    assert register(world, store, site["integration"], data) == {"id": reg["id"], "records_total": 7, "duplicate": True}
    other = register(world, store, site["integration"], first + b"\n" + good(site, at(1), fcnt=9) + b"\n")
    run2 = imports.process_file(tx(world), other["id"])
    assert (run2.duplicate, run2.accepted, run2.progress["status"]) == (1, 1, "complete")


def test_processing_resumes_where_it_stopped(world, site, store, admin):
    data = b"\n".join(good(site, at(5 - i / 10), fcnt=20 + i, total=2000 + i) for i in range(5))
    reg = register(world, store, site["integration"], data)
    calls = []
    run = imports.process_file(tx(world), reg["id"], batch=2, stop=lambda: calls.append(1) or len(calls) > 1)
    assert run.progress["status"] == "processing" and run.progress["pending"] == 3
    run = imports.process_file(tx(world), reg["id"], batch=2)
    assert (run.accepted, run.progress["status"], run.progress["accepted"]) == (3, "complete", 5)
    with pytest.raises(psycopg.errors.IntegrityConstraintViolation, match="final"):
        with as_app(world, world.a.tokens["admin"]) as c:
            c.execute("UPDATE ingest.import_file SET status = 'processing' WHERE id = %s", (reg["id"],))


def test_a_fault_while_processing_rejects_the_record_and_keeps_nothing_of_it(world, site, store, admin, monkeypatch):
    data = good(site, at(4), fcnt=40) + b"\n" + good(site, at(3.9), fcnt=41)
    reg = register(world, store, site["integration"], data)
    real = imports.process

    def flaky(conn, raw_id, received_at, look):
        if conn.execute("SELECT frame_counter FROM ingest.raw_message WHERE id = %s", (raw_id,)).fetchone()["frame_counter"] == 40:
            raise RuntimeError("worker fault")
        return real(conn, raw_id, received_at, look)

    monkeypatch.setattr(imports, "process", flaky)
    imports.process_file(tx(world), reg["id"])
    r = records(admin, reg["id"])
    assert r[1]["outcome"] == "rejected" and r[1]["error"] == "processing_failed: RuntimeError: worker fault"
    assert r[2]["outcome"] == "accepted"
    assert admin.execute("SELECT count(*) AS n FROM ingest.integration_delivery d JOIN ingest.import_record ir "
                         "ON ir.id = d.import_record_id WHERE ir.import_file_id = %s", (reg["id"],)).fetchone()["n"] == 1


def test_import_needs_import_run_and_an_active_integration_of_this_organization(world, site, store, admin):
    with pytest.raises(PermissionError):
        register(world, store, site["integration"], good(site, at(1)), who="author")
    with as_app(world, world.a.tokens["author"]) as c:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("SELECT ingest.register_import_file(%s, 'x.jsonl', %s, 1, 'k')", (site["integration"], b"\x00" * 32))
    other_org = admin.execute("SELECT id FROM ingest.integration WHERE organization_id = %s LIMIT 1", (world.b.org_id,)).fetchone()["id"]
    with pytest.raises(psycopg.errors.NoDataFound):
        register(world, store, other_org, good(site, at(1)))
    for bad, code in ((b"", "empty_file"), (b"\n\n", "empty_file"), (b"\xff\xfe", "not_utf8")):
        with pytest.raises(imports.ImportRefused, match=code):
            register(world, store, site["integration"], bad)
    reg = register(world, store, site["integration"], good(site, at(1), fcnt=77))
    rec = admin.execute("SELECT id FROM ingest.import_record WHERE import_file_id = %s", (reg["id"],)).fetchone()["id"]
    with as_app(world, world.a.tokens["author"]) as c:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("SELECT ingest.import_delivery(%s, now(), NULL, '{}', 'ok', '[]')", (rec,))
    with as_app(world, world.b.tokens["admin"]) as c:
        with pytest.raises(psycopg.errors.NoDataFound):
            c.execute("SELECT ingest.import_delivery(%s, now(), NULL, '{}', 'ok', '[]')", (rec,))
