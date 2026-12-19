"""Builders for constructed (synthetic) decoder documents used by the engine tests."""

from __future__ import annotations

import copy

CITE = [{"kind": "lab_experiment", "ref": "constructed test case"}]


def f(name: str, type_: str, **kw) -> dict:
    spec = {"name": name, "type": type_, "evidence_basis": "experimentally_verified", "citations": CITE}
    spec.update(kw)
    if spec["evidence_basis"] in ("unverified",):
        spec.pop("citations", None)
    if spec["evidence_basis"] == "inferred":
        spec["citations"] = [{"kind": "sample_analysis", "ref": "constructed test case"}]
    if spec["evidence_basis"] == "documented":
        spec["citations"] = [{"kind": "manufacturer_document", "ref": "constructed document", "locator": "table 1"}]
    return spec


def doc(fields: list[dict], *, fport=10, length=None, outputs=None, frames=None, identification=None, limits=None) -> dict:
    frame = {"id": "f1", "match": {"fport": fport}, "fields": fields}
    if length is not None:
        frame["match"]["length"] = length
    if outputs is not None:
        frame["outputs"] = outputs
    d = {
        "format_version": "1.0",
        "definition": {"key": "test.decoder", "name": "Constructed test decoder", "payload_protocol": {"key": "test.proto"}},
        "version": "1.0.0",
        "frames": frames if frames is not None else [frame],
    }
    if identification is not None:
        d["identification"] = identification
    if limits is not None:
        d["limits"] = limits
    return copy.deepcopy(d)


def field_of(output: dict, name: str) -> dict:
    return next(x for x in output["fields"] if x["name"] == name)
