"""Observations bound to the authoritative resolution (S-05), current decoding (C-01), partition recovery (R-08)."""

import json

import psycopg
import pytest

from .conftest import as_app
from .test_ingest import deliver, msg
from .test_registration import register

OUTPUT = {"observations": [{"kind": "register", "measurement_type": "volume_forward", "value": "12.345"},
                           {"kind": "measurement", "measurement_type": "battery_voltage", "value": "3600"}]}


@pytest.fixture()
def chain(world, admin):
    """A meter of tenant A, a raw message, a resolved resolution and a current decoding."""
    serial = f"OBS-{admin.execute('SELECT uuidv7() AS u').fetchone()['u']}"
    m = register(world, world.a, serial)
    d = deliver(world, admin, [msg()])
    raw = admin.execute("SELECT id, received_at FROM ingest.raw_message WHERE delivery_id = %s", (d,)).fetchone()
    reg = admin.execute("SELECT id FROM registry.meter_register WHERE meter_id = %s", (m["meter_id"],)).fetchone()["id"]
    with as_app(world, world.a.tokens["admin"]) as c:
        res = c.execute("INSERT INTO ingest.message_resolution (organization_id, raw_message_id, raw_message_received_at, "
                        "resolution_basis, meter_id, outcome, event_time, event_time_basis) VALUES (%s,%s,%s,'own_link',%s,'resolved',%s,'gateway_time') "
                        "RETURNING id", (world.a.org_id, raw["id"], raw["received_at"], m["meter_id"], raw["received_at"])).fetchone()["id"]
        dec = c.execute("INSERT INTO decoding.decoded_message (raw_message_received_at, organization_id, raw_message_id, "
                        "message_resolution_id, engine_version, outcome, output) VALUES (%s,%s,%s,%s,'t','decoded',%s) RETURNING id",
                        (raw["received_at"], world.a.org_id, raw["id"], res, json.dumps(OUTPUT))).fetchone()["id"]
    return {"meter": m["meter_id"], "register": reg, "raw": raw, "resolution": res, "decoded": dec}


def reading(c, world, ch, meter=None, register_id=None, ref="observations/0", value="12.345"):
    return c.execute(
        "INSERT INTO observation.meter_reading (organization_id, meter_id, meter_register_id, message_resolution_id, "
        "decoded_message_id, decoded_received_at, output_ref, measured_at, measured_earliest, measured_latest, "
        "measured_at_basis, clock_quality, received_at, value, unit) VALUES "
        "(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'gateway_time','ok',%s,%s,'m3') RETURNING id",
        (world.a.org_id, meter or ch["meter"], register_id or ch["register"], ch["resolution"], ch["decoded"],
         ch["raw"]["received_at"], ref, ch["raw"]["received_at"], ch["raw"]["received_at"], ch["raw"]["received_at"],
         ch["raw"]["received_at"], value)).fetchone()["id"]


def test_reading_for_resolved_meter(world, chain, admin):
    with as_app(world, world.a.tokens["admin"]) as c:
        reading(c, world, chain)
    v = admin.execute("SELECT value::text AS v FROM observation.meter_reading WHERE message_resolution_id = %s",
                      (chain["resolution"],)).fetchone()["v"]
    assert v == "12.345"


def test_reading_for_other_meter_refused(world, chain):
    other = register(world, world.a, f"OTHER-{chain['resolution']}")
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        with as_app(world, world.a.tokens["admin"]) as c:
            reading(c, world, chain, meter=other["meter_id"])


def test_register_of_other_meter_refused(world, chain, admin):
    other = register(world, world.a, f"OTHERREG-{chain['resolution']}")
    other_reg = admin.execute("SELECT id FROM registry.meter_register WHERE meter_id = %s", (other["meter_id"],)).fetchone()["id"]
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        with as_app(world, world.a.tokens["admin"]) as c:
            reading(c, world, chain, register_id=other_reg)


def test_output_ref_must_exist(world, chain):
    with pytest.raises(psycopg.errors.IntegrityConstraintViolation):
        with as_app(world, world.a.tokens["admin"]) as c:
            reading(c, world, chain, ref="observations/9")


def test_value_never_rounded(world, chain):
    with pytest.raises(psycopg.errors.CheckViolation):
        with as_app(world, world.a.tokens["admin"]) as c:
            reading(c, world, chain, value="1.0123456789")


def test_one_current_decoding_per_raw_message(world, chain):
    with pytest.raises(psycopg.errors.UniqueViolation):
        with as_app(world, world.a.tokens["admin"]) as c:
            c.execute("INSERT INTO decoding.decoded_message (raw_message_received_at, organization_id, raw_message_id, "
                      "engine_version, outcome, output) VALUES (%s,%s,%s,'t','decoded','{}')",
                      (chain["raw"]["received_at"], world.a.org_id, chain["raw"]["id"]))


def test_reprocessing_keeps_history(world, chain, admin):
    with as_app(world, world.a.tokens["admin"]) as c:
        new = c.execute("INSERT INTO decoding.decoded_message (raw_message_received_at, organization_id, raw_message_id, "
                        "message_resolution_id, engine_version, outcome, output, is_current) VALUES (%s,%s,%s,%s,'t2','decoded',%s,false) "
                        "RETURNING id", (chain["raw"]["received_at"], world.a.org_id, chain["raw"]["id"], chain["resolution"],
                                         json.dumps(OUTPUT))).fetchone()["id"]
        c.execute("SELECT decoding.make_current(%s,%s)", (new, chain["raw"]["received_at"]))
    rows = admin.execute("SELECT id, is_current FROM decoding.decoded_message WHERE raw_message_id = %s ORDER BY decoded_at, id",
                         (chain["raw"]["id"],)).fetchall()
    assert [(r["id"], r["is_current"]) for r in rows] == [(chain["decoded"], False), (new, True)]


def test_superseding_resolution_with_live_observations_fails_at_commit(world, chain, admin):
    with as_app(world, world.a.tokens["admin"]) as c:
        reading(c, world, chain)
    other = admin.execute("SELECT id FROM ingest.message_resolution WHERE id <> %s LIMIT 1", (chain["resolution"],)).fetchone()
    # Superseding directly, without superseding the derived reading, is refused at commit.
    with pytest.raises(psycopg.errors.IntegrityConstraintViolation):
        with as_app(world, world.a.tokens["admin"]) as c:
            c.execute("UPDATE ingest.message_resolution SET superseded_by = %s WHERE id = %s",
                      (other["id"] if other else chain["resolution"], chain["resolution"]))
    assert admin.execute("SELECT superseded_by FROM ingest.message_resolution WHERE id = %s",
                         (chain["resolution"],)).fetchone()["superseded_by"] is None


def test_supersede_resolution_is_atomic(world, chain, admin):
    with as_app(world, world.a.tokens["admin"]) as c:
        rid = reading(c, world, chain)
    with as_app(world, world.a.tokens["admin"]) as c:
        new = c.execute("SELECT observation.supersede_resolution(%s, %s::jsonb) AS n",
                        (chain["resolution"], json.dumps({"resolution_basis": "manual", "outcome": "unresolved",
                                                          "reason": "link corrected"}))).fetchone()["n"]
    old = admin.execute("SELECT superseded_by FROM ingest.message_resolution WHERE id = %s", (chain["resolution"],)).fetchone()
    assert old["superseded_by"] == new
    r = admin.execute("SELECT superseded_by IS NOT NULL AS s FROM observation.meter_reading WHERE id = %s", (rid,)).fetchone()
    assert r["s"]
    cur = admin.execute("SELECT outcome FROM ingest.message_resolution WHERE raw_message_id = %s AND superseded_by IS NULL",
                        (chain["raw"]["id"],)).fetchone()
    assert cur["outcome"] == "unresolved"


def test_supersede_resolution_other_tenant_refused(world, chain):
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with as_app(world, world.b.tokens["admin"]) as c:
            c.execute("SELECT observation.supersede_resolution(%s, '{}'::jsonb)", (chain["resolution"],))


def test_partition_health_and_default_recovery(world, admin):
    # put a row into the DEFAULT partition of audit_log (far future), then recover it
    admin.execute("INSERT INTO audit.audit_log (recorded_at, actor_kind, action) VALUES ('2031-05-10', 'system', 'test.default')")
    issues = admin.execute("SELECT parent::text AS p, issue FROM ops.partition_health(0)").fetchall()
    assert {"p": "audit.audit_log", "issue": "default_partition_not_empty"} in issues
    with pytest.raises(psycopg.errors.CheckViolation):
        admin.execute("SELECT ops.ensure_monthly_partitions('2031-05-01','2031-06-01')")   # blocked while DEFAULT holds rows
    moved = admin.execute("SELECT ops.recover_default_partition('audit.audit_log', '2031-05-01') AS n").fetchone()["n"]
    assert moved == 1
    part = admin.execute("SELECT tableoid::regclass::text AS p FROM audit.audit_log WHERE action = 'test.default'").fetchone()["p"]
    assert part == "audit.audit_log_203105"
