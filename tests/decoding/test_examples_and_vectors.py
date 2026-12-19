"""The committed example definitions and their test-vector suites (spec §10, §11)."""

import json
import pathlib

import pytest
from jsonschema import Draft202012Validator

from mdms.decoding import normalize, run_suite, validate_definition
from mdms.decoding.validation import load_schema

ROOT = pathlib.Path(__file__).resolve().parents[2]
DOCS = ROOT / "docs" / "decoding"
FAMILIES = ["a", "b"]


def load(path):
    return json.loads(path.read_text("utf-8"))


@pytest.mark.parametrize("name", ["decoder-definition", "decoded-output", "test-vector"])
def test_packaged_schemas_match_the_specification(name):
    assert load_schema(name) == load(DOCS / "schema" / f"{name}.schema.json")


@pytest.mark.parametrize("family", FAMILIES)
def test_example_definitions_validate(family):
    issues = validate_definition(load(DOCS / "examples" / f"family-{family}.example-definition.json"))
    assert [str(i) for i in issues] == []


@pytest.mark.parametrize("family", FAMILIES)
def test_vector_suites_pass(family):
    definition = load(DOCS / "examples" / f"family-{family}.example-definition.json")
    suite = load(DOCS / "test-vectors" / f"family-{family}.vectors.json")
    vector_schema = Draft202012Validator(load_schema("test-vector"))
    for vector in suite["vectors"]:
        assert list(vector_schema.iter_errors(vector)) == []
    run = run_suite(definition, suite)
    failures = {r.vector_id: r.differences for r in run.results if not r.passed}
    assert failures == {}
    assert run.as_record()["passed"] is True


def test_worked_outputs_are_reproduced_by_the_engine():
    """Each worked example was produced by this engine; re-running it gives the same document."""
    from mdms.decoding import decode

    output_schema = Draft202012Validator(load_schema("decoded-output"))
    vectors = {}
    for family in FAMILIES:
        for v in load(DOCS / "test-vectors" / f"family-{family}.vectors.json")["vectors"]:
            vectors[v["id"]] = (family, v)
    worked = sorted((DOCS / "examples" / "worked").glob("*.decoded.json"))
    assert worked
    for path in worked:
        expected = load(path)
        assert list(output_schema.iter_errors(expected)) == [], path.name
        family, vector = vectors[path.name.removesuffix(".decoded.json")]
        definition = load(DOCS / "examples" / f"family-{family}.example-definition.json")
        context = vector["input"]["context"]
        conv = context["clock_convention"]
        actual = decode(definition, expected["raw_message"]["fport"], bytes.fromhex(expected["raw_message"]["payload_hex"]),
                        ref=expected["raw_message"]["ref"], received_at=expected["raw_message"]["received_at"])
        actual = normalize(actual, conventions={"meter": conv, "communication_device": conv, "unknown": conv},
                           reference_time=context["reference_time"])
        assert actual == expected, path.name


def test_engine_contains_no_supplier_specific_code():
    """Vendor independence: nothing in the engine names a supplier family, model or example key."""
    source = "\n".join(p.read_text("utf-8").lower() for p in (ROOT / "mdms" / "decoding").glob("*.py"))
    for word in ("family", "chirpstack", "lorawan"):
        assert word not in source
