"""A4 decoder workbench: definitions, versions, tests, lifecycle, per-field approval (D-48), assignments."""

from __future__ import annotations

import copy
import uuid

from mdms.decoding.engine import decode, decoded_values
from tests.db.conftest import DOCUMENT, as_app
from tests.db.test_intake import envelope, ingest, make_site, payload

from .test_communication import _as, csrf


def _doc(key: str, version: str = "1.0.0", inferred: bool = False) -> dict:
    d = copy.deepcopy(DOCUMENT)
    d["definition"]["key"] = key
    d["version"] = version
    if inferred:
        total = d["frames"][0]["fields"][0]
        total["evidence_basis"] = "inferred"
        total["citations"] = [{"kind": "sample_analysis", "ref": "synthetic packets in the test suite"}]
        d["frames"][0]["outputs"][0]["inferred_source_approval"] = {"reason": "consistent with the register over 30 days"}
    return d


def _vector(document: dict, vid: str = "v1") -> dict:
    data = payload(total=4321, leak=0)
    got = decoded_values(decode(document, 10, data))
    return {"id": vid, "revision": 1, "description": "constructed status frame",
            "source": {"kind": "constructed"},
            "input": {"fport": 10, "payload_hex": data.hex(), "context": {}},
            "expected": {"outcome": "ok", "frame_id": "status", "fields": {"total": got["total"], "battery": got["battery"]}}}


def _definition(client, world, key: str) -> str:
    r = client.post("/api/decoders", json={"key": key, "name": "Workbench test", "manufacturer_id": str(world.platform["manufacturer"]),
                                           "payload_protocol_key": "intake.proto"}, headers=csrf(client))
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _tested_version(client, world, inferred=False):
    """As the author: a definition, a draft version, a frozen one-case suite, a passing run, tested."""
    key = f"wb-{uuid.uuid4().hex[:8]}"
    did = _definition(client, world, key)
    doc = _doc(key, inferred=inferred)
    vid = client.post(f"/api/decoders/{did}/versions", json={"document": doc}, headers=csrf(client)).json()["id"]
    case = client.post(f"/api/decoders/{did}/test-cases", json={"vector": _vector(doc), "source_kind": "constructed"},
                       headers=csrf(client)).json()["id"]
    assert client.post(f"/api/decoder-test-cases/{case}/freeze", headers=csrf(client)).status_code == 200
    assert client.post(f"/api/decoders/{did}/suites", json={"case_ids": [case]}, headers=csrf(client)).status_code == 201
    run = client.post(f"/api/decoder-versions/{vid}/runs", json={}, headers=csrf(client)).json()
    assert run["outcome"] == "passed", run
    r = client.post(f"/api/decoder-versions/{vid}/transition", json={"to": "tested"}, headers=csrf(client))
    assert r.status_code == 200, r.text
    return did, vid, doc


def test_author_writes_validates_tries_and_tests_a_version(client, world, decoder):
    with _as(client, world.a.tokens["author"]):
        key = f"wb-{uuid.uuid4().hex[:8]}"
        did = _definition(client, world, key)
        bad = _doc(key)
        del bad["frames"][0]["fields"][0]["offset"]
        r = client.post(f"/api/decoders/{did}/versions", json={"document": bad}, headers=csrf(client))
        assert r.status_code == 422 and r.json()["issues"]
        vr = client.post("/api/decoders/validate", json={"document": bad}, headers=csrf(client)); assert vr.json()["valid"] is False, vr.text
        doc = _doc(key)
        vid = client.post(f"/api/decoders/{did}/versions", json={"document": doc}, headers=csrf(client)).json()["id"]
        doc["frames"][0]["outputs"][1]["unit"] = "mV"
        assert client.put(f"/api/decoder-versions/{vid}", json={"document": doc}, headers=csrf(client)).status_code == 200
        tried = client.post(f"/api/decoder-versions/{vid}/try", json={"fport": 10, "payload_hex": payload(total=5000).hex()},
                            headers=csrf(client)).json()
        assert tried["output"]["outcome"] == "ok"
        total = [f for f in tried["output"]["fields"] if f["name"] == "total"][0]
        assert total["byte_range"] == [0, 4] and total["evidence_basis"] == "experimentally_verified"
        v = client.get(f"/api/decoder-versions/{vid}").json()
        assert v["version"]["status"] == "draft" and v["you_are_author"] and v["issues"] == [] or all(
            i["severity"] == "warning" for i in v["issues"])
        # no suite yet: cannot be marked tested
        assert client.post(f"/api/decoder-versions/{vid}/transition", json={"to": "tested"}, headers=csrf(client)).status_code in (409, 422)
    # a stored raw message can be decoded with a version too
    s = make_site(world)
    ingest(world, s["integration"], envelope(s["eui"], payload(total=777), fcnt=3))
    with as_app(world, world.a.tokens["admin"]) as c:
        raw = c.execute("SELECT id FROM ingest.raw_message WHERE external_device_ref = %s ORDER BY received_at DESC LIMIT 1",
                        (s["eui"].upper(),)).fetchone()["id"]
    with _as(client, world.a.tokens["author"]):
        tried = client.post(f"/api/decoder-versions/{vid}/try", json={"raw_message_id": str(raw)}, headers=csrf(client)).json()
        assert tried["source"] == "raw_message" and tried["output"]["outcome"] == "ok"
    with _as(client, world.b.tokens["admin"]):
        assert client.get(f"/api/decoders/{did}").status_code == 404           # another tenant's definition is invisible


def test_second_person_approves_assigns_and_retires(client, world, decoder):
    with _as(client, world.a.tokens["author"]):
        did, vid, _ = _tested_version(client, world)
        assert client.put(f"/api/decoder-versions/{vid}", json={"document": _doc("x")}, headers=csrf(client)).status_code == 409
        assert client.post(f"/api/decoder-versions/{vid}/transition", json={"to": "approved"}, headers=csrf(client)).status_code == 403
    with _as(client, world.a.tokens["approver"]):
        r = client.post(f"/api/decoder-versions/{vid}/transition", json={"to": "approved", "reason": "reviewed"}, headers=csrf(client))
        assert r.status_code == 200, r.text
    with _as(client, world.a.tokens["admin"]):
        r = client.post(f"/api/decoder-versions/{vid}/assignments",
                        json={"meter_model_id": str(world.platform["meter_model"]), "selector_key": "77", "reason": "pilot"},
                        headers=csrf(client))
        assert r.status_code == 201, r.text
        aid = r.json()["id"]
        detail = client.get(f"/api/decoders/{did}").json()
        assert [a["selector_key"] for a in detail["assignments"]] == ["77"] and detail["versions"][0]["status"] == "approved"
        assert client.get("/api/decoders").json()["decoders"]
    with _as(client, world.a.tokens["approver"]):
        assert client.post(f"/api/decoder-versions/{vid}/transition", json={"to": "retired"}, headers=csrf(client)).status_code == 409
    with _as(client, world.a.tokens["admin"]):
        e = client.post(f"/api/decoder-assignments/{aid}/end", json={"reason": "pilot over"}, headers=csrf(client)); assert e.status_code == 200, e.text
    with _as(client, world.a.tokens["approver"]):
        assert client.post(f"/api/decoder-versions/{vid}/transition", json={"to": "retired"}, headers=csrf(client)).status_code == 200


def test_inferred_register_output_needs_its_own_approval(client, world, decoder):
    with _as(client, world.a.tokens["author"]):
        _, vid, _ = _tested_version(client, world, inferred=True)
        v = client.get(f"/api/decoder-versions/{vid}").json()
        assert [(o["frame_id"], o["output_from"], o["reason"]) for o in v["inferred_register_outputs"]] == [("status", "total", None)]
        r = client.post(f"/api/decoder-versions/{vid}/field-approvals", json={"frame_id": "status", "output_from": "total",
                                                                            "reason": "mine"}, headers=csrf(client))
        assert r.status_code == 403                                              # the author cannot approve fields
    with _as(client, world.a.tokens["approver"]):
        r = client.post(f"/api/decoder-versions/{vid}/transition", json={"to": "approved"}, headers=csrf(client))
        assert r.status_code == 422 and "inferred_fields_not_approved" in r.text
        bad = client.post(f"/api/decoder-versions/{vid}/field-approvals", json={"frame_id": "status", "output_from": "battery",
                                                                              "reason": "x"}, headers=csrf(client))
        assert bad.status_code == 422                                            # not an inferred register output
        ok = client.post(f"/api/decoder-versions/{vid}/field-approvals", json={"frame_id": "status", "output_from": "total",
                                                                             "reason": "matches 30 days of site readings"},
                         headers=csrf(client))
        assert ok.status_code == 201, ok.text
        assert client.post(f"/api/decoder-versions/{vid}/transition", json={"to": "approved"}, headers=csrf(client)).status_code == 200
        v = client.get(f"/api/decoder-versions/{vid}").json()
        assert v["inferred_register_outputs"][0]["approved_by_name"] == "approver"


def test_field_approvals_are_written_only_through_the_function(world):
    import psycopg
    import pytest
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with as_app(world, world.a.tokens["approver"]) as c:
            c.execute("INSERT INTO catalog.decoder_field_approval (decoder_version_id, content_sha256, frame_id, output_from, "
                      "reason, approved_by) SELECT id, content_sha256, 'status', 'total', 'x', tenancy.current_user_id() "
                      "FROM catalog.decoder_version LIMIT 1")
