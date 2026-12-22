"""Definition validation (spec §5) and the DF-A2 evidence rules (D-45)."""

import copy

import pytest

from mdms.decoding import Catalog, decode, errors, validate_definition

from .helpers import doc, f


def rules(document, catalog=None):
    return sorted({i.rule for i in errors(validate_definition(document, catalog))})


def test_constructed_document_is_valid():
    d = doc([f("a", "uint", offset=0, size=1, endian="little")], length={"exact": 1})
    assert validate_definition(d) == []


def test_structural_errors_reported_from_schema():
    d = doc([f("a", "uint", offset=0, size=1, endian="little")])
    d["frames"][0]["fields"][0]["size"] = 9
    del d["version"]
    assert rules(d) == ["schema"]


def test_evidence_basis_required_with_citations():
    plain = {"name": "a", "type": "uint", "offset": 0, "size": 1, "endian": "little"}
    assert rules(doc([plain], length={"exact": 1})) == ["DF-A2"]
    documented_without_doc = f("a", "uint", offset=0, size=1, endian="little")
    documented_without_doc["evidence_basis"] = "documented"
    assert rules(doc([documented_without_doc], length={"exact": 1})) == ["DF-A2"]
    inferred_uncited = f("a", "uint", offset=0, size=1, endian="little", evidence_basis="inferred")
    inferred_uncited["citations"] = []
    assert rules(doc([inferred_uncited], length={"exact": 1})) == ["DF-A2"]


def _reading(basis, approval=None):
    out = {"from": "total", "kind": "register_reading", "measurement_type": "cumulative_volume", "register_code": "forward"}
    if approval:
        out["inferred_source_approval"] = {"reason": approval}
    return doc([f("total", "uint", offset=0, size=4, endian="little", evidence_basis=basis)],
               length={"exact": 4}, outputs=[out])


@pytest.mark.parametrize("basis", ["documented", "experimentally_verified"])
def test_strong_evidence_feeds_register_readings(basis):
    d = _reading(basis)
    assert rules(d) == []
    obs = decode(d, 10, bytes(4))["observations"]
    assert obs[0]["kind"] == "register_reading" and obs[0]["evidence_basis"] == basis


def test_inferred_needs_per_field_approval_and_unverified_never():
    assert rules(_reading("inferred")) == ["DF-A2"]
    approved = _reading("inferred", approval="Matches the reference meter over 30 days")
    assert rules(approved) == []
    assert decode(approved, 10, bytes(4))["observations"][0]["warnings"] == ["inferred_source_approved"]
    assert rules(_reading("unverified")) == ["12"]


def test_engine_refuses_disallowed_register_readings_even_if_not_validated():
    out = decode(_reading("unverified"), 10, bytes(4))
    assert out["observations"] == []
    assert out["warnings"] == ["register_reading_source_not_permitted:total:unverified"]


def test_unverified_source_for_other_kinds_warns():
    d = doc([f("x", "uint", offset=0, size=1, endian="little", evidence_basis="unverified")], length={"exact": 1},
            outputs=[{"from": "x", "kind": "device_state", "measurement_type": "s"}])
    assert rules(d) == []
    assert [i.rule for i in validate_definition(d)] == ["12"]
    assert decode(d, 10, b"\x00")["observations"][0]["warnings"] == ["unverified_source"]


def test_byte_range_beyond_frame_minimum():
    assert rules(doc([f("a", "uint", offset=1, size=2, endian="little")], length={"exact": 2})) == ["1"]


def test_forward_reference_and_unknown_output_source():
    d = doc([f("a", "uint", offset=0, size=1, endian="little", when={"field": "b", "op": "eq", "value": 1}),
             f("b", "uint", offset=1, size=1, endian="little")], length={"exact": 2},
            outputs=[{"from": "zzz", "kind": "measurement", "measurement_type": "m"}])
    assert rules(d) == ["3"]


def test_overlaps_only_for_shared_containers():
    shared = doc([f("word", "uint", offset=0, size=2, endian="little"),
                  f("bit", "bits", offset=0, size=2, endian="little", bit_offset=3, bit_length=1)], length={"exact": 2})
    assert rules(shared) == []
    clash = doc([f("a", "uint", offset=0, size=2, endian="little"),
                 f("b", "uint", offset=1, size=1, endian="little")], length={"exact": 2})
    assert rules(clash) == ["8"]


def test_ambiguous_frames_and_missing_discriminator_source():
    fr = {"id": "a", "match": {"fport": [1, 2], "length": {"min": 1}},
          "fields": [f("x", "uint", offset=0, size=1, endian="little")]}
    fr2 = copy.deepcopy(fr)
    fr2["id"], fr2["match"] = "b", {"fport": 2, "length": {"exact": 3}}
    assert rules(doc([], frames=[fr, fr2])) == ["4"]
    fr3 = copy.deepcopy(fr)
    fr3["match"]["discriminators"] = {"version": 1}
    assert rules(doc([], frames=[fr3])) == ["5"]


def test_enum_missing_values_and_transform_precision():
    d = doc([f("a", "uint", offset=0, size=1, endian="little", enum={"300": "x"}),
             f("b", "uint", offset=1, size=1, endian="little", missing_values=[256, "ffff"]),
             f("c", "uint", offset=2, size=1, endian="little", transform={"scale": "0.0000000001"})],
            length={"exact": 3})
    assert rules(d) == ["6", "9"]


def test_timestamp_rules():
    d = doc([f("t", "timestamp", offset=0, encoding="epoch_seconds", semantics="wall_clock", clock_source="meter"),
             f("u", "timestamp", offset=4, encoding="bcd_datetime", layout=["second", "minute", "hour"],
               semantics="wall_clock", clock_source="meter")], length={"exact": 8},
            outputs=[{"from": "t", "kind": "measurement", "measurement_type": "m",
                      "time": {"basis": "timestamp_field", "timestamp": "nope"}}])
    assert rules(d) == ["10"]


def test_catalog_rule_7():
    catalog = Catalog(measurement_types={"cumulative_volume": "numeric"}, register_codes=frozenset({"forward"}),
                      units=frozenset({"m3", "L"}))
    d = _reading("documented")
    assert rules(d, catalog) == []
    d["frames"][0]["outputs"][0].update(measurement_type="nope", register_code="leak", unit="gallonz")
    assert rules(d, catalog) == ["7"]


def test_codec_agreement_supports_inferred_only():
    """D-48: agreement with a network-server codec is implementation agreement, not verification."""
    codec = [{"kind": "codec_comparison", "ref": "network-server codec output"}]
    as_verified = f("a", "uint", offset=0, size=1, endian="little")
    as_verified["citations"] = codec
    assert rules(doc([as_verified], length={"exact": 1})) == ["DF-A2"]
    as_inferred = f("a", "uint", offset=0, size=1, endian="little", evidence_basis="inferred")
    as_inferred["citations"] = codec
    assert rules(doc([as_inferred], length={"exact": 1})) == []


def test_example_definitions_feed_register_readings_only_from_documented_or_approved_fields():
    """DF-A2 / D-48: a register reading comes from a documented or experimentally verified field, or from an
    inferred field whose output carries an explicit approval. Codec agreement alone never feeds one."""
    import json
    import pathlib

    root = pathlib.Path(__file__).resolve().parents[2] / "docs" / "decoding" / "examples"
    for name in ("family-a", "family-b"):
        d = json.loads((root / f"{name}.example-definition.json").read_text("utf-8"))
        for frame in d["frames"]:
            basis = {f["name"]: f["evidence_basis"] for f in frame["fields"]}
            for output in frame.get("outputs", []):
                if output["kind"] != "register_reading":
                    continue
                source = basis[output["from"]]
                assert source in ("documented", "experimentally_verified") or (
                    source == "inferred" and output.get("inferred_source_approval")), (name, frame["id"], output["from"])
