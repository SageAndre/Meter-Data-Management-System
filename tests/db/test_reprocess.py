"""D-92 reprocessing: stored messages decoded again with the version assigned now. Constructed data."""

from __future__ import annotations

import copy
import json
import uuid

import psycopg
import pytest

from mdms.intake.reprocess import reprocess

from .conftest import DOCUMENT, as_app
from .test_intake import envelope, ingest, payload


def _model(world) -> str:
    """A meter model of tenant A's own, so its decoder assignments touch no other test."""
    with psycopg.connect(world.dsn, autocommit=True) as c:
        code = f"REPRO-{uuid.uuid4().hex[:6]}"
        mm = c.execute("INSERT INTO catalog.meter_model (organization_id, manufacturer_id, model_code, integrated_comm_model_id) "
                       "VALUES (%s,%s,%s,%s) RETURNING id", (world.a.org_id, world.platform["manufacturer"], code,
                                                             world.platform["comm_model"])).fetchone()[0]
        c.execute("INSERT INTO catalog.meter_model_register (meter_model_id, register_code, measurement_type_id, unit, decimals) "
                  "VALUES (%s,'fwd',%s,'m3',3)", (mm, world.platform["mt_volume"]))
    return str(mm)


def _version(world, model: str, document: dict, version: str, key: str) -> str:
    """An approved, qualified version of definition `key`, assigned to `model` on fPort 10 from now (ending the
    open assignment of the model, as a person would)."""
    a = world.a
    doc = dict(document, version=version)
    with as_app(world, a.tokens["author"]) as c:
        d = c.execute("SELECT id FROM catalog.decoder_definition WHERE organization_id = %s AND key = %s", (a.org_id, key)).fetchone()
        if d is None:
            d = c.execute("INSERT INTO catalog.decoder_definition (organization_id, key, name, manufacturer_id, payload_protocol_key) "
                          "VALUES (%s,%s,'Reprocessing test',%s,'intake.proto') RETURNING id",
                          (a.org_id, key, world.platform["manufacturer"])).fetchone()
            case = c.execute("INSERT INTO catalog.decoder_test_case (decoder_definition_id, vector_id, revision, vector, source_kind, status) "
                             "VALUES (%s,'v1',1,'{}','constructed','frozen') RETURNING id", (d["id"],)).fetchone()["id"]
            suite = c.execute("INSERT INTO catalog.decoder_test_suite (decoder_definition_id, suite_revision) VALUES (%s,1) RETURNING id",
                              (d["id"],)).fetchone()["id"]
            c.execute("INSERT INTO catalog.decoder_test_suite_case VALUES (%s,%s)", (suite, case))
            c.execute("UPDATE catalog.decoder_test_suite SET status='frozen', frozen_at=now() WHERE id=%s", (suite,))
        suite = c.execute("SELECT id FROM catalog.decoder_test_suite WHERE decoder_definition_id = %s", (d["id"],)).fetchone()["id"]
        v = c.execute("INSERT INTO catalog.decoder_version (decoder_definition_id, version, document, authored_by) "
                      "VALUES (%s,%s,%s,%s) RETURNING id, content_sha256", (d["id"], version, json.dumps(doc), a.author_user)).fetchone()
        run = c.execute("INSERT INTO catalog.decoder_test_run (decoder_version_id, content_sha256, suite_id, suite_revision, "
                        "engine_version, outcome) VALUES (%s,%s,%s,1,'engine-test','passed') RETURNING id",
                        (v["id"], v["content_sha256"], suite)).fetchone()["id"]
        c.execute("SELECT catalog.transition_version(%s,'tested',%s,NULL)", (v["id"], run))
    with as_app(world, a.tokens["approver"]) as c:
        c.execute("SELECT catalog.transition_version(%s,'approved',%s,NULL)", (v["id"], run))
    with as_app(world, a.tokens["admin"]) as c:
        c.execute("UPDATE catalog.decoder_assignment SET valid_during = tstzrange(lower(valid_during), now()) "
                  "WHERE meter_model_key = %s AND upper_inf(valid_during)", (model,))
        start = "now() - interval '30 days'" if version == "1.0.0" else "now()"
        c.execute("INSERT INTO catalog.decoder_assignment (scope, organization_id, meter_model_key, selector_key, "
                  f"decoder_version_id, valid_during) VALUES ('tenant',%s,%s,'10',%s,tstzrange({start},NULL))",
                  (a.org_id, model, v["id"]))
    return str(v["id"])


def _site(world, model: str) -> dict:
    a = world.a
    eui = uuid.uuid4().hex[:16].upper()
    with as_app(world, a.tokens["admin"]) as c:
        m = c.execute("SELECT registry.register_meter(%s, %s, %s, now() - interval '30 days', 'manual', NULL, NULL, NULL, %s::jsonb) AS r",
                      (model, f"REPRO-{eui}", f"R-{eui}", json.dumps([{"namespace": "lorawan_dev_eui", "value": eui}]))).fetchone()["r"]
        integ = c.execute("INSERT INTO ingest.integration (organization_id, integration_type, name, config) VALUES (%s,'chirpstack_v4',%s,%s) "
                          "RETURNING id", (a.org_id, f"ns-{eui}", json.dumps({"duplicate_correlation": True}))).fetchone()["id"]
        ident = c.execute("SELECT id FROM registry.device_identity WHERE communication_device_id = %s", (m["device_id"],)).fetchone()["id"]
        c.execute("INSERT INTO ingest.integration_registration (organization_id, integration_id, device_identity_id, external_device_ref, "
                  "valid_during) VALUES (%s,%s,%s,%s,tstzrange(now() - interval '30 days',NULL))", (a.org_id, integ, ident, eui))
    return {"eui": eui, "integration": integ, **m}


def _counts(admin, meter_id) -> dict:
    q = lambda sql: admin.execute(sql, (meter_id,)).fetchone()  # noqa: E731
    return {
        "readings": q("SELECT count(*) AS n FROM observation.meter_reading WHERE meter_id = %s AND superseded_by IS NULL")["n"],
        "measurements": q("SELECT count(*) AS n FROM observation.measurement WHERE meter_id = %s AND superseded_by IS NULL")["n"],
        "superseded": q("SELECT (SELECT count(*) FROM observation.measurement WHERE meter_id = %s AND superseded_by IS NOT NULL) AS n")["n"],
    }


@pytest.fixture()
def setup(world):
    model = _model(world)
    key = f"repro-{uuid.uuid4().hex[:8]}"
    # 1.0.0: the total is only a measurement; 1.1.0: it is the register reading (like D-86).
    before = copy.deepcopy(DOCUMENT)
    before["frames"][0]["outputs"][0] = {"from": "total", "kind": "measurement", "measurement_type": "volume_forward",
                                         "unit": "m3", "time": {"basis": "timestamp_field", "timestamp": "device_time"}}
    v1 = _version(world, model, before, "1.0.0", key)
    return {"model": model, "key": key, "v1": v1, "site": _site(world, model)}


def _run(world, token, model):
    return reprocess(lambda: as_app(world, token), [model])


def test_reprocessing_decodes_with_the_version_assigned_now_and_keeps_the_earlier_results(world, setup, admin):
    s = setup["site"]
    first = ingest(world, s["integration"], envelope(s["eui"], payload(total=1000), fcnt=1))
    frame = payload(total=2000)
    ingest(world, s["integration"], envelope(s["eui"], frame, fcnt=2))
    dup = ingest(world, s["integration"], envelope(s["eui"], frame, fcnt=2))   # the same frame received again
    assert dup.correlation == "confirmed"
    assert _counts(admin, s["meter_id"]) == {"readings": 0, "measurements": 4, "superseded": 0}

    # Nothing to do while the version assigned now is the one already used.
    unchanged = _run(world, world.a.tokens["admin"], setup["model"])
    assert (unchanged.examined, unchanged.reprocessed, unchanged.unchanged) == (3, 0, 3)

    v2 = _version(world, setup["model"], DOCUMENT, "1.1.0", setup["key"])
    run = _run(world, world.a.tokens["admin"], setup["model"])
    assert (run.examined, run.reprocessed, run.failed) == (3, 3, 0), run.failures
    assert run.readings == 2                  # the confirmed duplicate reception gives no observations, as live
    assert run.versions == {v2: 3}
    assert _counts(admin, s["meter_id"]) == {"readings": 2, "measurements": 2, "superseded": 4}

    rows = admin.execute("SELECT decoder_version_id::text AS v, is_current, reprocess_batch_id, selection "
                         "FROM decoding.decoded_message WHERE raw_message_id = (SELECT raw_message_id FROM decoding.decoded_message "
                         "WHERE id = %s) ORDER BY decoded_at", (first.decoded_message_id,)).fetchall()
    assert [(r["v"], r["is_current"]) for r in rows] == [(setup["v1"], False), (v2, True)]
    assert rows[0]["reprocess_batch_id"] is None and rows[1]["reprocess_batch_id"] == run.batch_id
    assert rows[1]["selection"]["assignment_chosen_at"] == run.chosen_at.isoformat()
    values = admin.execute("SELECT value::text AS v, quality_status FROM observation.meter_reading WHERE meter_id = %s "
                           "AND superseded_by IS NULL ORDER BY value", (s["meter_id"],)).fetchall()
    assert values == [{"v": "1", "quality_status": "accepted"}, {"v": "2", "quality_status": "accepted"}]
    audit = [r["action"] for r in admin.execute("SELECT action FROM audit.audit_log WHERE entity_id = %s ORDER BY occurred_at",
                                                (run.batch_id,))]
    assert audit == ["decoding.reprocess.start", "decoding.reprocess.finish"]

    # A second run finds every message on the version assigned now.
    again = _run(world, world.a.tokens["admin"], setup["model"])
    assert (again.reprocessed, again.unchanged) == (0, 3)


def test_reprocessing_needs_decoder_assign_and_never_supersedes_a_current_decoding(world, setup):
    s = setup["site"]
    r = ingest(world, s["integration"], envelope(s["eui"], payload(total=1000), fcnt=1))
    with pytest.raises(PermissionError):
        _run(world, world.a.tokens["author"], setup["model"])
    with pytest.raises(psycopg.errors.IntegrityConstraintViolation, match="decoding_is_current"):
        with as_app(world, world.a.tokens["admin"]) as c:
            c.execute("SELECT observation.supersede_decoding(id, raw_message_received_at) FROM decoding.decoded_message WHERE id = %s",
                      (r.decoded_message_id,))
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with as_app(world, world.a.tokens["author"]) as c:
            c.execute("SELECT observation.supersede_decoding(id, raw_message_received_at) FROM decoding.decoded_message WHERE id = %s",
                      (r.decoded_message_id,))
