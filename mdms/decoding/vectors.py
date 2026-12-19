"""Reproducible test vectors (spec §10): run a suite against a decoder version.

Only the fields a vector lists are asserted. Vectors list experimentally verified, documented
and inferred fields only, so a test cannot freeze a guess.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .engine import ENGINE_VERSION, content_sha256, decode, decoded_values
from .timestamps import normalize


@dataclass
class VectorResult:
    vector_id: str
    revision: int
    passed: bool
    differences: list[dict] = field(default_factory=list)
    actual: dict | None = None

    def as_record(self) -> dict:
        return {
            "vector_id": self.vector_id, "revision": self.revision,
            "result": "pass" if self.passed else "fail", "differences": self.differences,
        }


@dataclass
class SuiteRun:
    suite: str
    suite_revision: int
    definition_key: str
    version: str
    content_sha256: str
    engine_version: str
    results: list[VectorResult]

    @property
    def passed(self) -> bool:
        return all(r.passed for r in self.results)

    def as_record(self) -> dict:
        return {
            "suite": self.suite, "suite_revision": self.suite_revision,
            "definition_key": self.definition_key, "version": self.version,
            "content_sha256": self.content_sha256, "engine_version": self.engine_version,
            "passed": self.passed, "results": [r.as_record() for r in self.results],
        }


def _conventions(context: dict) -> dict:
    """A vector's context names one clock convention: it applies to whatever sets the clock."""
    convention = context.get("clock_convention")
    if convention is None:
        return {}
    by_source = context.get("clock_conventions_by_source")
    if by_source:
        return by_source
    return {"meter": convention, "communication_device": convention, "unknown": convention}


def run_vector(document: dict, vector: dict, *, decoder_meta: dict | None = None) -> VectorResult:
    data = vector["input"]
    context = data.get("context", {})
    decoded = decode(
        document, data["fport"], bytes.fromhex(data["payload_hex"]),
        ref={"vector": vector["id"], "revision": vector["revision"]},
        received_at=vector.get("source", {}).get("received_at"),
        decoder_meta=decoder_meta,
    )
    actual = normalize(decoded, conventions=_conventions(context), reference_time=context.get("reference_time"))
    expected = vector["expected"]
    diffs: list[dict] = []

    def differ(what: str, want: Any, got: Any) -> None:
        if want != got:
            diffs.append({"path": what, "expected": want, "actual": got})

    differ("outcome", expected["outcome"], actual["outcome"])
    if "frame_id" in expected:
        differ("frame_id", expected["frame_id"], actual["selection"]["frame_id"])
    values = decoded_values(actual)
    for name, want in (expected.get("fields") or {}).items():
        differ(f"fields.{name}", want, values.get(name))
    stamps = {t["field"]: t for t in actual.get("timestamps", [])}
    for name, want in (expected.get("timestamps") or {}).items():
        ts = stamps.get(name)
        norm = (ts or {}).get("normalization") or {}
        for key, value in want.items():
            got = ts.get(key) if ts and key in ts else norm.get(key)
            differ(f"timestamps.{name}.{key}", value, got)
    warnings = set(actual["warnings"])
    for f in actual["fields"]:
        warnings.update(f.get("warnings", []))
    for w in expected.get("warnings_include", []):
        if w not in warnings:
            diffs.append({"path": "warnings", "expected": w, "actual": sorted(warnings)})
    return VectorResult(vector["id"], vector["revision"], not diffs, diffs, actual)


def run_suite(document: dict, suite: dict, *, decoder_meta: dict | None = None) -> SuiteRun:
    meta = decoder_meta or {}
    return SuiteRun(
        suite=suite["suite"], suite_revision=suite["suite_revision"],
        definition_key=document["definition"]["key"], version=document["version"],
        content_sha256=meta.get("content_sha256") or content_sha256(document),
        engine_version=ENGINE_VERSION,
        results=[run_vector(document, v, decoder_meta=decoder_meta) for v in suite["vectors"]],
    )
