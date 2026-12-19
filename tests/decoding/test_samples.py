"""Optional: decode every record of the real sample histories.

The sample files hold gateway names and locations, so they are never committed. Set
MDMS_SAMPLE_DIR to a folder holding the *-raw-history.json files to run this test.
"""

import base64
import collections
import json
import os
import pathlib

import pytest
from jsonschema import Draft202012Validator

from mdms.decoding import decode, normalize
from mdms.decoding.validation import load_schema

SAMPLES = os.environ.get("MDMS_SAMPLE_DIR")
DOCS = pathlib.Path(__file__).resolve().parents[2] / "docs" / "decoding" / "examples"
pytestmark = pytest.mark.skipif(not SAMPLES, reason="MDMS_SAMPLE_DIR not set (sample payloads are not in the repository)")


def _unwrap(o):
    if isinstance(o, dict):
        if len(o) == 1:
            key = next(iter(o))
            if key in ("$numberInt", "$numberLong"):
                return int(o[key])
            if key in ("$oid", "$date"):
                return o[key]
        return {k: _unwrap(v) for k, v in o.items()}
    if isinstance(o, list):
        return [_unwrap(x) for x in o]
    return o


def test_every_sample_record_decodes_without_engine_failure():
    definitions = [json.loads((DOCS / f"family-{x}.example-definition.json").read_text()) for x in "ab"]
    schema = Draft202012Validator(load_schema("decoded-output"))
    convention = {"kind": "fixed_offset", "value": "+02:00", "source": "test"}
    outcomes = collections.Counter()
    for path in sorted(pathlib.Path(SAMPLES).glob("*-raw-history.json")):
        records = _unwrap(json.loads(path.read_text()))
        for n, record in enumerate(records):
            payload = base64.b64decode(record.get("data") or "")
            if not payload:
                outcomes["empty"] += 1
                continue
            results = [decode(d, record["fPort"], payload) for d in definitions]
            best = next((r for r in results if r["outcome"] in ("ok", "partial")), results[0])
            best = normalize(best, conventions={"meter": convention, "unknown": convention},
                             reference_time=None)
            if n % 50 == 0:
                assert list(schema.iter_errors(best)) == []
            outcomes[best["outcome"]] += 1
    assert outcomes["failed"] == outcomes["limit_exceeded"] == outcomes["partial"] == 0
    assert outcomes["ok"] > 0
