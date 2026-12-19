"""Delivery evidence (C-03), payload states (C-04), redelivery, partition-key enforcement (C-01)."""

import hashlib
import json

import psycopg
import pytest

from .conftest import as_app


def integration_id(admin, org):
    return admin.execute("SELECT id FROM ingest.integration WHERE organization_id = %s AND name = 'ns'", (org,)).fetchone()["id"]


def deliver(world, admin, messages, raw=b'{"a": 1,  "b":2}', transport=None, received="2026-11-19T09:00:53Z", parse="ok"):
    integ = integration_id(admin, world.a.org_id)
    with as_app(world, None, role="mdms_ingest") as c:
        return c.execute(
            "SELECT ingest.record_delivery(%s, %s, %s, %s, 'chirpstack_v4_json', %s::jsonb, %s, %s::jsonb) AS d",
            (integ, received, transport, raw, raw.decode() if parse == "ok" else None, parse, json.dumps(messages)),
        ).fetchone()["d"]


def msg(ordinal=0, status="normal", hex_="0501020304", **kw):
    m = {"ordinal": ordinal, "external_device_ref": "AA00000000000001", "fport": 119, "payload_status": status,
         "payload_hex": hex_, "frame_counter": 10, "adapter_version": "test-0",
         "receptions": [{"gateway_ref": "gw-1", "gateway_time": "2026-11-19T09:00:52Z", "rssi": -101, "snr": 7.5}]}
    m.update(kw)
    return m


def test_envelope_bytes_kept_exactly(world, admin):
    raw = b'{"value": 100,\n  "device": "ABC"}'
    d = deliver(world, admin, [msg()], raw=raw)
    row = admin.execute("SELECT envelope_raw, envelope_sha256, envelope_json FROM ingest.integration_delivery WHERE id = %s",
                        (d,)).fetchone()
    assert bytes(row["envelope_raw"]) == raw
    assert bytes(row["envelope_sha256"]) == hashlib.sha256(raw).digest()
    assert row["envelope_json"] == {"value": 100, "device": "ABC"}


def test_envelope_hash_is_over_raw_bytes(admin, world):
    integ = integration_id(admin, world.a.org_id)
    with pytest.raises(psycopg.errors.CheckViolation):
        admin.execute("INSERT INTO ingest.integration_delivery (received_at, organization_id, integration_id, envelope_raw, "
                      "envelope_sha256, envelope_format, envelope_json, parse_status) VALUES "
                      "(now(), %s, %s, '\\x7b7d', sha256(convert_to('{ }','UTF8')), 'json', '{}', 'ok')",
                      (world.a.org_id, integ))


def test_malformed_envelope_still_stored(world, admin):
    d = deliver(world, admin, [], raw=b"{not json", parse="malformed")
    assert admin.execute("SELECT parse_status FROM ingest.integration_delivery WHERE id = %s", (d,)).fetchone()["parse_status"] == "malformed"


def test_payload_states(world, admin):
    big_sha = hashlib.sha256(b"x" * 600).hexdigest()
    d = deliver(world, admin, [
        msg(0),
        msg(1, status="empty", hex_=""),
        msg(2, status="oversize", hex_=None, payload_length=600, payload_sha256_hex=big_sha),
        msg(3, status="unavailable", hex_=None),
    ])
    rows = admin.execute("SELECT ordinal, payload_status, payload, payload_length, payload_sha256 FROM ingest.raw_message "
                         "WHERE delivery_id = %s ORDER BY ordinal", (d,)).fetchall()
    assert [r["payload_status"] for r in rows] == ["normal", "empty", "oversize", "unavailable"]
    assert bytes(rows[1]["payload"]) == b"" and rows[1]["payload_length"] == 0
    assert bytes(rows[1]["payload_sha256"]) == hashlib.sha256(b"").digest()
    assert rows[2]["payload"] is None and rows[2]["payload_length"] == 600
    receptions = admin.execute("SELECT count(*) AS n FROM ingest.gateway_reception g JOIN ingest.raw_message r "
                               "ON r.id = g.raw_message_id WHERE r.delivery_id = %s", (d,)).fetchone()["n"]
    assert receptions == 4


def test_oversize_payload_never_truncated(world, admin):
    with pytest.raises(psycopg.errors.CheckViolation):
        deliver(world, admin, [msg(0, hex_="00" * 513)])


def test_redelivery_linked_not_merged(world, admin):
    d1 = deliver(world, admin, [msg()], transport="tm-42")
    d2 = deliver(world, admin, [msg()], transport="tm-42", received="2026-11-19T09:05:00Z")
    r = admin.execute("SELECT redelivery_of_delivery_id FROM ingest.integration_delivery WHERE id = %s", (d2,)).fetchone()
    assert r["redelivery_of_delivery_id"] == d1
    assert admin.execute("SELECT count(*) AS n FROM ingest.raw_message WHERE delivery_id IN (%s,%s)", (d1, d2)).fetchone()["n"] == 2


def test_raw_message_time_must_equal_delivery_time(world, admin):
    d = deliver(world, admin, [])
    integ = integration_id(admin, world.a.org_id)
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        admin.execute("INSERT INTO ingest.raw_message (received_at, organization_id, delivery_id, ordinal, integration_id, "
                      "external_device_ref, payload_status, adapter_version) VALUES "
                      "('2026-11-19T10:00:00Z', %s, %s, 0, %s, 'x', 'unavailable', 't')", (world.a.org_id, d, integ))


def test_evidence_immutable(world, admin):
    d = deliver(world, admin, [msg()])
    with pytest.raises(psycopg.errors.IntegrityConstraintViolation):
        admin.execute("UPDATE ingest.raw_message SET fport = 1 WHERE delivery_id = %s", (d,))


def test_evidence_lands_in_monthly_partition(world, admin):
    d = deliver(world, admin, [msg()], received="2026-03-15T00:00:00Z")
    part = admin.execute("SELECT tableoid::regclass::text AS p FROM ingest.raw_message WHERE delivery_id = %s", (d,)).fetchone()["p"]
    assert part == "ingest.raw_message_202603"


def test_tenant_sees_only_own_deliveries(world, admin):
    deliver(world, admin, [msg()])
    with as_app(world, world.b.tokens["admin"]) as c:
        assert c.execute("SELECT count(*) AS n FROM ingest.raw_message WHERE organization_id = %s",
                         (world.a.org_id,)).fetchone()["n"] == 0
