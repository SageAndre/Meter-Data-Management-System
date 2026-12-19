"""Timestamp normalization (spec §7.3, D-35, D-36)."""

from mdms.decoding import decode, normalize

from .helpers import doc, f

PLUS2 = {"kind": "fixed_offset", "value": "+02:00", "source": "meter_model_default", "basis": "inferred"}


def decoded(hexstr, semantics="wall_clock", clock_source="meter", outputs=None, received_at=None):
    d = doc([f("t", "timestamp", offset=0, encoding="bcd_datetime",
               layout=["second", "minute", "hour", "day", "month", "year2"],
               semantics=semantics, clock_source=clock_source),
             f("v", "uint", offset=6, size=1, endian="little")], outputs=outputs)
    return decode(d, 10, bytes.fromhex(hexstr), received_at=received_at)


def norm_of(out):
    return out["timestamps"][0]["normalization"]


def test_fixed_offset_conversion_and_deviation():
    out = normalize(decoded("090023041125" "01"), conventions={"meter": PLUS2},
                    reference_time="2025-11-04T21:00:06.038526Z")
    n = norm_of(out)
    assert n["utc_candidate"] == "2025-11-04T21:00:09Z"
    assert n["conversion_status"] == "converted"
    assert n["deviation_seconds"] == 2.961474
    assert n["quality_flags"] == [] and n["policy_version"] == "clock_validity/v1"
    assert out["timestamps"][0]["parsed_wall_clock"] == "2025-11-04T23:00:09"  # never edited


def test_deviation_beyond_48_hours_is_flagged_not_fixed():
    out = normalize(decoded("000000010925" "01"), conventions={"meter": PLUS2}, reference_time="2025-11-19T09:00:00Z")
    n = norm_of(out)
    assert n["utc_candidate"] == "2025-08-31T22:00:00Z"
    assert "clock_deviation_exceeds_policy" in n["quality_flags"]


def test_no_convention_means_no_utc_candidate():
    out = normalize(decoded("090023041125" "01"), conventions={}, reference_time="2025-11-04T21:00:00Z")
    n = norm_of(out)
    assert n["utc_candidate"] is None and n["conversion_status"] == "convention_unknown"
    assert n["quality_flags"] == ["clock_convention_unknown"]


def test_unknown_semantics_and_utc_instant():
    unknown = normalize(decoded("090023041125" "01", semantics="unknown"), conventions={"meter": PLUS2},
                        reference_time="2025-11-04T21:00:00Z")
    assert norm_of(unknown)["conversion_status"] == "convention_unknown"
    utc = normalize(decoded("090023041125" "01", semantics="utc_instant"), conventions={},
                    reference_time="2025-11-04T23:00:00Z")
    assert norm_of(utc)["utc_candidate"] == "2025-11-04T23:00:09Z"


def test_communication_device_clock_uses_its_own_convention():
    out = normalize(decoded("090023041125" "01", clock_source="communication_device"),
                    conventions={"meter": PLUS2, "communication_device": {"kind": "utc"}},
                    reference_time="2025-11-04T23:00:00Z")
    assert norm_of(out)["utc_candidate"] == "2025-11-04T23:00:09Z"


def test_named_zone_dst_gap_and_overlap_are_recorded_not_guessed():
    berlin = {"kind": "named_zone", "value": "Europe/Berlin"}
    gap = normalize(decoded("003002300325" "01"), conventions={"meter": berlin}, reference_time="2025-03-30T01:00:00Z")
    assert norm_of(gap)["conversion_status"] == "nonexistent_local_time"
    assert norm_of(gap)["utc_candidate"] is None
    overlap = normalize(decoded("003002261025" "01"), conventions={"meter": berlin}, reference_time="2025-10-26T01:00:00Z")
    assert norm_of(overlap)["conversion_status"] == "ambiguous_local_time"
    gaborone = {"kind": "named_zone", "value": "Africa/Gaborone"}
    ok = normalize(decoded("090023041125" "01"), conventions={"meter": gaborone}, reference_time="2025-11-04T21:00:00Z")
    assert norm_of(ok)["utc_candidate"] == "2025-11-04T21:00:09Z"


def test_observation_times_including_derivations():
    outputs = [
        {"from": "v", "kind": "measurement", "measurement_type": "m", "time": {"basis": "timestamp_field", "timestamp": "t"}},
        {"from": "v", "kind": "measurement", "measurement_type": "d",
         "time": {"basis": "derived_from_timestamp", "timestamp": "t", "derivation": "start_of_local_day"}},
        {"from": "v", "kind": "measurement", "measurement_type": "h",
         "time": {"basis": "derived_from_timestamp", "timestamp": "t", "derivation": "floor_hour"}},
        {"from": "v", "kind": "measurement", "measurement_type": "r", "time": {"basis": "reception"}},
    ]
    out = normalize(decoded("090023041125" "01", outputs=outputs, received_at="2025-11-04T21:00:06Z"),
                    conventions={"meter": PLUS2}, reference_time="2025-11-04T21:00:06Z")
    times = [o["time"]["utc_candidate"] for o in out["observations"]]
    assert times == ["2025-11-04T21:00:09Z", "2025-11-03T22:00:00Z", "2025-11-04T21:00:00Z", "2025-11-04T21:00:06Z"]


def test_normalize_does_not_mutate_the_decoded_output():
    out = decoded("090023041125" "01")
    normalize(out, conventions={"meter": PLUS2}, reference_time="2025-11-04T21:00:00Z")
    assert out["timestamps"][0]["normalization"] is None
