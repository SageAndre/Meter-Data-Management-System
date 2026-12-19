"""Deterministic selection (spec §6): assignments, identification and frame match."""

import datetime as dt

from mdms.decoding import Assignment, choose_assignment, decode

from .helpers import doc, f

T = dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc)
INPUTS = {"meter_model": "M1", "payload_protocol": "P", "communication_model": "R1",
          "protocol_version": "5", "selector": "10", "firmware": None}


def choose(assignments, inputs=INPUTS, org="org-a", meter="meter-1"):
    return choose_assignment(assignments, inputs, event_time=T, organization_id=org, meter_id=meter)


def test_more_specific_assignment_wins():
    r = choose([Assignment("a1", "v1", criteria={"meter_model": "M1"}),
                Assignment("a2", "v2", criteria={"meter_model": "M1", "selector": "10"})])
    assert r.outcome == "selected" and r.assignment.id == "a2"


def test_tenant_override_beats_platform_and_meter_specific_beats_model():
    platform = Assignment("p", "v1", criteria={"meter_model": "M1", "selector": "10", "payload_protocol": "P"})
    tenant = Assignment("t", "v2", scope="tenant", organization_id="org-a", criteria={"meter_model": "M1"})
    other_tenant = Assignment("x", "v3", scope="tenant", organization_id="org-b", criteria={"meter_model": "M1"})
    assert choose([platform, tenant, other_tenant]).assignment.id == "t"
    meter = Assignment("m", "v4", meter_id="meter-1")
    assert choose([platform, meter]).assignment.id == "m"
    assert choose([platform, meter], meter="meter-2").assignment.id == "p"


def test_equal_rank_is_ambiguous_with_all_candidates():
    r = choose([Assignment("a", "v1", criteria={"meter_model": "M1"}),
                Assignment("b", "v2", criteria={"selector": "10"})])
    assert r.outcome == "ambiguous_decoder" and r.candidates == ["a", "b"]


def test_unknown_input_matches_only_wildcard():
    needs_fw = Assignment("fw", "v1", criteria={"firmware": "1.2"})
    assert choose([needs_fw]).outcome == "pending_resolution"
    assert choose([needs_fw, Assignment("any", "v2")]).assignment.id == "any"
    assert choose([]).outcome == "no_decoder"
    assert choose([Assignment("o", "v", criteria={"meter_model": "OTHER"})]).outcome == "no_decoder"


def test_validity_period_uses_event_time():
    old = Assignment("old", "v1", valid_to=T)
    new = Assignment("new", "v2", valid_from=T)
    assert choose([old, new]).assignment.id == "new"


def _two_frames():
    ident = [{"id": "ver", "applies_to": {"fport": [10]},
              "fields": [f("version", "uint", offset=0, size=1, endian="little")]}]
    frames = [
        {"id": "v1", "match": {"fport": 10, "discriminators": {"version": 1}, "length": {"exact": 2}},
         "fields": [f("version", "uint", offset=0, size=1, endian="little")]},
        {"id": "v2", "match": {"fport": [10, 11], "discriminators": {"version": 2}, "length": {"min": 2}},
         "fields": [f("version", "uint", offset=0, size=1, endian="little")]},
        {"id": "generic", "match": {"fport": 10}, "fields": [f("b0", "uint", offset=0, size=1, endian="little")]},
    ]
    return doc([], frames=frames, identification=ident)


def test_frame_selection_by_discriminator_length_and_specificity():
    d = _two_frames()
    assert decode(d, 10, bytes([1, 0]))["selection"]["frame_id"] == "v1"
    assert decode(d, 10, bytes([2, 0, 0]))["selection"]["frame_id"] == "v2"
    out = decode(d, 10, bytes([1, 0, 0]))  # v1 length fails: falls to the generic frame
    assert out["selection"]["frame_id"] == "generic"
    assert out["selection"]["discriminators"] == {"version": 1}
    assert decode(d, 12, bytes([1, 0]))["outcome"] == "no_frame"


def test_runtime_frame_tie_is_ambiguous():
    frames = [{"id": "a", "match": {"fport": 10}, "fields": [f("x", "uint", offset=0, size=1, endian="little")]},
              {"id": "b", "match": {"fport": 10}, "fields": [f("x", "uint", offset=0, size=1, endian="little")]}]
    out = decode(doc([], frames=frames), 10, b"\x01")
    assert out["outcome"] == "ambiguous_frame" and out["selection"]["candidates"] == ["a", "b"]
    assert out["fields"] == []


def test_identification_expect_rejects():
    ident = [{"id": "framing", "applies_to": {"fport": [10]},
              "fields": [f("start", "expect", offset=0, hex="68", on_failure="reject_frame")]}]
    d = doc([f("x", "uint", offset=0, size=1, endian="little")], identification=ident)
    assert decode(d, 10, b"\x68")["outcome"] == "ok"
    out = decode(d, 10, b"\x69")
    assert out["outcome"] == "no_frame" and out["warnings"] == ["identification_rejected:framing.start"]


def test_determinism():
    d = _two_frames()
    assert decode(d, 10, bytes([2, 9])) == decode(d, 10, bytes([2, 9]))


def test_limits():
    big = decode(doc([f("x", "uint", offset=0, size=1, endian="little")], limits={"max_payload_bytes": 4}), 10, bytes(5))
    assert big["outcome"] == "limit_exceeded" and big["warnings"] == ["max_payload_bytes"]
    many = decode(doc([f("v", "array", offset=0, count=200, stride=1,
                         element={"type": "uint", "size": 1, "endian": "little"})], limits={"max_values": 100}),
                  10, bytes(200))
    assert many["outcome"] == "limit_exceeded" and many["fields"] == [] and many["observations"] == []
