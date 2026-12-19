"""Intake end to end: adapter, record_delivery, resolution, correlation, decoding, observations."""

import base64
import datetime as dt
import json
import struct
import uuid

import pytest

from mdms.intake import adapters
from mdms.intake.processing import process

from .conftest import as_app

CITE = [{"kind": "lab_experiment", "ref": "constructed test case"}]


def fld(name, type_, **kw):
    return {"name": name, "type": type_, "evidence_basis": "experimentally_verified", "citations": CITE, **kw}


DOCUMENT = {
    "format_version": "1.0",
    "definition": {"key": "intake.test", "name": "Constructed decoder for intake tests",
                   "payload_protocol": {"key": "intake.proto"}},
    "version": "1.0.0",
    "frames": [{
        "id": "status",
        "match": {"fport": 10, "length": {"exact": 11}},
        "fields": [
            fld("total", "uint", offset=0, size=4, endian="little", transform={"scale": "0.001"}),
            fld("battery", "uint", offset=4, size=2, endian="little", unit="mV"),
            fld("flags", "uint", offset=6, size=1, endian="little"),
            fld("leak", "bits", offset=6, size=1, endian="little", bit_offset=0, bit_length=1),
            fld("device_time", "timestamp", offset=7, size=4, endian="little", encoding="epoch_seconds",
                semantics="wall_clock", clock_source="meter"),
        ],
        "outputs": [
            {"from": "total", "kind": "register_reading", "measurement_type": "volume_forward", "register_code": "fwd",
             "unit": "m3", "unit_evidence_basis": "experimentally_verified",
             "time": {"basis": "timestamp_field", "timestamp": "device_time"}},
            {"from": "battery", "kind": "measurement", "measurement_type": "battery_voltage", "unit": "mV",
             "time": {"basis": "timestamp_field", "timestamp": "device_time"}},
            {"from": "leak", "kind": "device_state", "measurement_type": "leak_alarm",
             "time": {"basis": "timestamp_field", "timestamp": "device_time"}},
        ],
    }],
}


@pytest.fixture(scope="module")
def decoder(world):
    """An approved, qualified tenant-A decoder version assigned to the test meter model on fPort 10,
    and a +02:00 meter clock convention for the model."""
    a = world.a
    key = f"intake-{uuid.uuid4().hex[:8]}"
    with as_app(world, a.tokens["author"]) as c:
        d = c.execute("INSERT INTO catalog.decoder_definition (organization_id, key, name, manufacturer_id, payload_protocol_key) "
                      "VALUES (%s,%s,'Intake test',%s,'intake.proto') RETURNING id",
                      (a.org_id, key, world.platform["manufacturer"])).fetchone()["id"]
        case = c.execute("INSERT INTO catalog.decoder_test_case (decoder_definition_id, vector_id, revision, vector, source_kind, status) "
                         "VALUES (%s,'v1',1,'{}','constructed','frozen') RETURNING id", (d,)).fetchone()["id"]
        suite = c.execute("INSERT INTO catalog.decoder_test_suite (decoder_definition_id, suite_revision) VALUES (%s,1) RETURNING id",
                          (d,)).fetchone()["id"]
        c.execute("INSERT INTO catalog.decoder_test_suite_case VALUES (%s,%s)", (suite, case))
        c.execute("UPDATE catalog.decoder_test_suite SET status='frozen', frozen_at=now() WHERE id=%s", (suite,))
        v = c.execute("INSERT INTO catalog.decoder_version (decoder_definition_id, version, document, authored_by) "
                      "VALUES (%s,'1.0.0',%s,%s) RETURNING id, content_sha256", (d, json.dumps(DOCUMENT), a.author_user)).fetchone()
        run = c.execute("INSERT INTO catalog.decoder_test_run (decoder_version_id, content_sha256, suite_id, suite_revision, "
                        "engine_version, outcome) VALUES (%s,%s,%s,1,'engine-test','passed') RETURNING id",
                        (v["id"], v["content_sha256"], suite)).fetchone()["id"]
        c.execute("SELECT catalog.transition_version(%s,'tested',%s,NULL)", (v["id"], run))
    with as_app(world, a.tokens["approver"]) as c:
        c.execute("SELECT catalog.transition_version(%s,'approved',%s,NULL)", (v["id"], run))
    with as_app(world, a.tokens["admin"]) as c:
        c.execute("INSERT INTO catalog.decoder_assignment (scope, organization_id, meter_model_key, selector_key, "
                  "decoder_version_id, valid_during) VALUES ('tenant',%s,%s,'10',%s,tstzrange(now() - interval '30 days',NULL))",
                  (a.org_id, str(world.platform["meter_model"]), v["id"]))
        c.execute("INSERT INTO catalog.clock_convention (organization_id, scope, meter_model_id, clock_source, convention, "
                  "utc_offset, basis, valid_during) VALUES (%s,'meter_model',%s,'meter','fixed_offset',interval '2 hours',"
                  "'inferred',tstzrange(now() - interval '30 days',NULL))", (a.org_id, world.platform["meter_model"]))
    return v["id"]


def make_site(world, since="30 days"):
    """A registered meter with a DevEUI (linked since `since` ago), a fresh chirpstack_v4 integration
    with duplicate correlation enabled, and the device's registration."""
    a = world.a
    eui = uuid.uuid4().hex[:16].upper()
    with as_app(world, a.tokens["admin"]) as c:
        m = c.execute(
            "SELECT registry.register_meter(%s, %s, %s, now() - %s::interval, 'manual', NULL, NULL, NULL, %s::jsonb) AS r",
            (world.platform["meter_model"], f"INTAKE-{eui}", f"N-{eui}", since,
             json.dumps([{"namespace": "lorawan_dev_eui", "value": eui}]))).fetchone()["r"]
    assert m["outcome"] == "registered"
    with as_app(world, a.tokens["admin"]) as c:
        integ = c.execute("INSERT INTO ingest.integration (organization_id, integration_type, name, config) "
                          "VALUES (%s,'chirpstack_v4',%s,%s) RETURNING id",
                          (a.org_id, f"ns-{eui}", json.dumps({"duplicate_correlation": True}))).fetchone()["id"]
        ident = c.execute("SELECT id FROM registry.device_identity WHERE communication_device_id = %s",
                          (m["device_id"],)).fetchone()["id"]
        c.execute("INSERT INTO ingest.integration_registration (organization_id, integration_id, device_identity_id, "
                  "external_device_ref, valid_during) VALUES (%s,%s,%s,%s,tstzrange(now() - interval '30 days',NULL))",
                  (a.org_id, integ, ident, eui))
    return {"eui": eui, "integration": integ, **m}


@pytest.fixture()
def site(world, decoder):
    return make_site(world)


def payload(total=12345, battery=3600, leak=1, wall=None):
    wall = wall or (dt.datetime.now(dt.timezone.utc).replace(tzinfo=None, microsecond=0) + dt.timedelta(hours=2))
    epoch = int((wall - dt.datetime(1970, 1, 1)).total_seconds())
    return struct.pack("<IHBI", total, battery, leak, epoch)


def envelope(eui, data: bytes, fport=10, fcnt=7, gw_time=None, dedup=None):
    gw_time = gw_time or dt.datetime.now(dt.timezone.utc)
    body = {"deduplicationId": dedup or str(uuid.uuid4()), "time": gw_time.isoformat(),
            "deviceInfo": {"devEui": eui.lower(), "deviceName": "x"}, "fCnt": fcnt, "fPort": fport,
            "data": base64.b64encode(data).decode(), "object": {"ignored": "network-server codec output"},
            "rxInfo": [{"gatewayId": "gw-test", "gwTime": gw_time.isoformat(), "rssi": -100, "snr": 5.5, "channel": 2}],
            "txInfo": {"frequency": 868100000, "modulation": {"lora": {"bandwidth": 125000, "spreadingFactor": 7}}}}
    return json.dumps(body).encode()


def ingest(world, integration, raw_envelope, received=None):
    received = received or dt.datetime.now(dt.timezone.utc)
    delivery = adapters.parse("chirpstack_v4", raw_envelope)
    with as_app(world, None, role="mdms_ingest") as c:
        d = adapters.record(c, integration, received, delivery)
    with as_app(world, world.a.tokens["admin"]) as c:
        raw = c.execute("SELECT id, received_at FROM ingest.raw_message WHERE delivery_id = %s", (d,)).fetchone()
        return process(c, raw["id"], raw["received_at"])


def test_end_to_end_reading_measurement_event(world, site, admin):
    r = ingest(world, site["integration"], envelope(site["eui"], payload()))
    assert r.resolution_outcome == "resolved"
    assert r.correlation == "first"
    assert r.decode_outcome in ("decoded", "decoded_with_warnings")
    assert (r.readings, r.measurements, r.events) == (1, 1, 1), r.notes
    row = admin.execute("SELECT value::text AS v, unit, quality_status, measured_at_basis, clock_quality "
                        "FROM observation.meter_reading WHERE meter_id = %s", (site["meter_id"],)).fetchone()
    assert row == {"v": "12.345", "unit": "m3", "quality_status": "accepted",
                   "measured_at_basis": "meter_clock", "clock_quality": "ok"}
    dm = admin.execute("SELECT output, decoder_version_id IS NOT NULL AS has_version FROM decoding.decoded_message "
                       "WHERE id = %s", (r.decoded_message_id,)).fetchone()
    assert dm["has_version"]
    assert dm["output"]["timestamps"][0]["normalization"]["convention"]["value"] == "+02:00"
    # The network server's own decoded object is kept in the envelope but never used.
    assert "ignored" not in json.dumps(dm["output"])


def test_processing_twice_changes_nothing(world, site):
    first = ingest(world, site["integration"], envelope(site["eui"], payload()))
    with as_app(world, world.a.tokens["admin"]) as c:
        raw = c.execute("SELECT raw_message_id, raw_message_received_at FROM decoding.decoded_message WHERE id = %s",
                        (first.decoded_message_id,)).fetchone()
        again = process(c, raw["raw_message_id"], raw["raw_message_received_at"])
    assert again.notes == ["already_processed"] and again.readings == 0


def test_unknown_device_stays_unresolved(world, site, admin):
    r = ingest(world, site["integration"], envelope("ABCDEF0123456789", payload()))
    assert r.resolution_outcome == "unresolved"
    assert r.decode_outcome == "pending_resolution"
    assert r.readings == 0


def test_identical_reception_within_60s_is_a_confirmed_duplicate(world, site, admin):
    t = dt.datetime.now(dt.timezone.utc)
    data = payload()
    first = ingest(world, site["integration"], envelope(site["eui"], data, fcnt=21, gw_time=t))
    second = ingest(world, site["integration"], envelope(site["eui"], data, fcnt=21, gw_time=t + dt.timedelta(seconds=20)))
    assert first.correlation == "first" and second.correlation == "confirmed"
    assert second.readings == 0 and "confirmed_duplicate_reception_no_new_observations" in second.notes
    # Both arrivals and their decodings are kept.
    assert second.decoded_message_id is not None


def test_identical_packet_beyond_60s_is_probable_and_linked(world, site, admin):
    t = dt.datetime.now(dt.timezone.utc)
    data = payload()
    ingest(world, site["integration"], envelope(site["eui"], data, fcnt=33, gw_time=t))
    later = ingest(world, site["integration"], envelope(site["eui"], data, fcnt=33, gw_time=t + dt.timedelta(minutes=5)))
    assert later.correlation == "probable" and later.readings == 1
    n = admin.execute("SELECT count(*) AS n FROM observation.measurement_repeat r JOIN observation.meter_reading m "
                      "ON m.id = r.meter_reading_id WHERE m.meter_id = %s AND r.status = 'probable'",
                      (site["meter_id"],)).fetchone()["n"]
    assert n == 1


def test_clock_beyond_48h_falls_back_to_gateway_time_and_is_marked(world, site, admin):
    wall = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None, microsecond=0) - dt.timedelta(days=10)
    r = ingest(world, site["integration"], envelope(site["eui"], payload(wall=wall), fcnt=40))
    assert r.readings == 1
    row = admin.execute("SELECT measured_at_basis, clock_quality FROM observation.meter_reading "
                        "WHERE decoded_message_id = %s", (r.decoded_message_id,)).fetchone()
    assert row == {"measured_at_basis": "gateway_time", "clock_quality": "deviation_exceeds_policy"}


def test_no_assignment_means_nothing_decoded_yet(world, site):
    r = ingest(world, site["integration"], envelope(site["eui"], payload(), fport=99, fcnt=50))
    assert r.resolution_outcome == "resolved"
    assert r.decode_outcome == "no_decoder" and r.decoded_message_id is None


def test_no_gateway_or_network_time_widens_window_and_link_change_is_ambiguous(world, decoder, admin):
    site = make_site(world, since="1 hour")
    body = json.loads(envelope(site["eui"], payload(), fcnt=60))
    body.pop("time")
    for rx in body["rxInfo"]:
        rx.pop("gwTime")
    r = ingest(world, site["integration"], json.dumps(body).encode())
    assert r.resolution_outcome == "ambiguous"
    assert r.readings == 0
    res = admin.execute("SELECT event_time, event_time_basis, reason FROM ingest.message_resolution WHERE id = %s",
                        (r.resolution_id,)).fetchone()
    assert res["event_time"] is None and res["event_time_basis"] == "received_time_widened"
    assert res["reason"] == "meter_link_changes_within_delivery_window"


def test_malformed_envelope_is_still_stored(world, site, admin):
    delivery = adapters.parse("chirpstack_v4", b"not json at all")
    with as_app(world, None, role="mdms_ingest") as c:
        d = adapters.record(c, site["integration"], dt.datetime.now(dt.timezone.utc), delivery)
    row = admin.execute("SELECT parse_status, envelope_raw FROM ingest.integration_delivery WHERE id = %s", (d,)).fetchone()
    assert row["parse_status"] == "not_json" and bytes(row["envelope_raw"]) == b"not json at all"
