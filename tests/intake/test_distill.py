"""Distilling stored uplink histories into network-server envelopes (import step I1). Synthetic data only."""

import base64
import json

import pytest

from mdms.intake.adapters import parse
from mdms.intake.distill import DistillError, Report, distil_directory, distil_record, unwrap

PAYLOAD = base64.b64encode(bytes.fromhex("0102030405")).decode()


def v3_record(fcnt=1, time="2026-03-01T10:00:00.5Z"):
    return {
        "_id": {"$oid": "0123456789abcdef01234567"},
        "applicationID": "7", "applicationName": "app", "deviceName": "meter-1", "devEUI": "AABBCCDDEEFF0011",
        "rxInfo": [{"gatewayID": "0011223344556677", "uplinkID": "u-1", "name": "gw", "time": time,
                    "rssi": {"$numberInt": "-110"}, "loRaSNR": {"$numberDouble": "4.2000000000000001776"},
                    "location": {"latitude": {"$numberDouble": "-1.5"}, "longitude": {"$numberDouble": "2.25"},
                                 "altitude": {"$numberInt": "1000"}}}],
        "txInfo": {"frequency": {"$numberInt": "868100000"}, "dr": {"$numberInt": "5"}},
        "adr": True, "fCnt": {"$numberInt": str(fcnt)}, "fPort": {"$numberInt": "60"}, "data": PAYLOAD,
        "object": {"note": "portal decode"},
    }


def v4_record(fcnt=2, gw_time="2026-03-02T10:00:00.25+00:00"):
    return {
        "_id": {"$oid": "0123456789abcdef01234568"},
        "deduplicationId": "11111111-2222-3333-4444-555555555555", "time": gw_time,
        "deviceInfo": {"tenantId": "t", "tenantName": "tenant", "applicationId": "a", "applicationName": "app",
                       "deviceProfileId": "p", "deviceProfileName": "profile", "deviceName": "meter-1",
                       "devEui": "aabbccddeeff0011", "tags": {}},
        "devAddr": "01020304", "adr": True, "dr": {"$numberInt": "5"}, "fCnt": {"$numberInt": str(fcnt)},
        "fPort": {"$numberInt": "60"}, "confirmed": True, "data": PAYLOAD,
        "rxInfo": [{"gatewayId": "0011223344556677", "uplinkId": {"$numberInt": "42"}, "gwTime": gw_time,
                    "rssi": {"$numberInt": "-100"}, "snr": {"$numberInt": "-3"}, "channel": {"$numberInt": "2"},
                    "location": {}, "context": "AAAA", "crcStatus": "CRC_OK",
                    # Copies a portal added for its own v3-shaped screens:
                    "gatewayID": "0011223344556677", "uplinkID": {"$numberInt": "42"},
                    "loRaSNR": {"$numberInt": "-3"}, "time": "2026-03-02T10:00:01Z"}],
        "txInfo": {"frequency": {"$numberInt": "868500000"},
                   "modulation": {"lora": {"bandwidth": {"$numberInt": "125000"},
                                           "spreadingFactor": {"$numberInt": "7"}, "codeRate": "CR_4_5"}}},
        "regionConfigId": "eu868",
        "applicationID": "7", "applicationName": "app", "deviceName": "meter-1", "devEUI": "aabbccddeeff0011",
        "deviceProfileID": "p", "deviceProfileName": "profile", "tags": {}, "portalEnrichment": {"lat": 1.0},
    }


def test_mongodb_wrappers_become_plain_json_values():
    assert unwrap({"a": {"$numberInt": "5"}, "b": [{"$numberDouble": "4.2000000000000001776"}],
                   "c": {"$oid": "abc"}, "d": {"$numberLong": "9007199254740993"}}) == {
        "a": 5, "b": [4.2], "c": "abc", "d": 9007199254740993}


@pytest.mark.parametrize("bad", [{"$numberDouble": "NaN"}, {"$date": {"$numberLong": "1"}}, {"$regex": "x"},
                                 {"$numberDecimal": "1.5"}])
def test_unknown_or_lossy_wrappers_are_refused_never_guessed(bad):
    with pytest.raises(DistillError):
        unwrap({"x": bad})


def test_v3_record_keeps_every_v3_field_and_drops_only_the_storage_id():
    report = Report()
    fmt, envelope = distil_record(v3_record(), report)
    assert fmt == "chirpstack_v3"
    assert "_id" not in envelope
    assert envelope["object"] == {"note": "portal decode"}  # kept as delivered; the adapter never reads it
    assert envelope["rxInfo"][0]["rssi"] == -110 and envelope["rxInfo"][0]["loRaSNR"] == 4.2
    assert not report.removed_keys


def test_v4_record_loses_only_the_portal_additions():
    report = Report()
    fmt, envelope = distil_record(v4_record(), report)
    assert fmt == "chirpstack_v4"
    for key in ("devEUI", "applicationID", "deviceName", "tags", "portalEnrichment"):
        assert key not in envelope
    rx = envelope["rxInfo"][0]
    assert set(rx) == {"gatewayId", "uplinkId", "gwTime", "rssi", "snr", "channel", "location", "context", "crcStatus"}
    assert report.removed_keys[("chirpstack_v4", "top", "portalEnrichment")] == 1
    assert report.removed_keys[("chirpstack_v4", "rxInfo", "gatewayID")] == 1
    assert not report.copy_differs


def test_a_v4_copy_that_differs_from_its_original_is_reported():
    record = v4_record()
    record["rxInfo"][0]["gatewayID"] = "ffffffffffffffff"
    report = Report()
    distil_record(record, report)
    assert report.copy_differs[("rxInfo", "gatewayID")] == 1


@pytest.mark.parametrize("make,fmt", [(v3_record, "chirpstack_v3"), (v4_record, "chirpstack_v4")])
def test_the_intake_adapter_reads_a_distilled_envelope_like_a_live_one(make, fmt):
    _, envelope = distil_record(make(), Report())
    delivery = parse(fmt, json.dumps(envelope).encode())
    assert delivery.parse_status == "ok"
    message = delivery.messages[0]
    assert message["external_device_ref"] == "AABBCCDDEEFF0011"
    assert message["payload_hex"] == "0102030405" and message["fport"] == 60
    assert message["receptions"][0]["gateway_ref"] == "0011223344556677"


def test_directory_is_split_per_device_and_format_in_time_order(tmp_path):
    source, out = tmp_path / "src", tmp_path / "out"
    source.mkdir()
    records = [v3_record(fcnt=3, time="2026-03-01T12:00:00Z"), v4_record(), v3_record(fcnt=1, time="2026-03-01T08:00:00Z")]
    (source / "aabbccddeeff0011-raw-history.json").write_text(json.dumps(records))
    (source / "broken.json").write_text("{not json")
    report = distil_directory(source, out)
    assert report.records_read == 3 and report.records_written == 3
    assert [p["problem"][:19] for p in report.problems] == ["not readable JSON: "]
    v3_lines = (out / "aabbccddeeff0011.chirpstack_v3.jsonl").read_text().splitlines()
    assert [json.loads(line)["fCnt"] for line in v3_lines] == [1, 3]
    assert len((out / "aabbccddeeff0011.chirpstack_v4.jsonl").read_text().splitlines()) == 1
