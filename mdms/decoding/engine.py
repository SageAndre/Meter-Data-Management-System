"""The generic decoding engine (spec layer 2).

decode() turns one raw message (fPort and payload bytes) into the standardized decoded output
(spec §8) using one decoder version document. It contains no knowledge of any manufacturer,
model or fPort, it never corrects values or clocks, and it decides nothing operationally.
Timestamp normalization is a separate step (timestamps.normalize).
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from .fields import Extractor, FieldResult, FrameRejected
from .limits import Budget, LimitExceeded, max_payload
from .selection import match_frame

ENGINE_VERSION = "mdms-decoding-engine/1.0.0"
OUTPUT_SCHEMA = "mdms.decoded-output/1.0"

# DF-A2 (D-45): evidence bases that may feed register readings without per-field approval.
REGISTER_READING_BASES = ("documented", "experimentally_verified")


def content_sha256(document: dict) -> str:
    """SHA-256 of the canonical JSON form (sorted keys, no whitespace).

    The database stores its own hash of the stored document; callers that decode a stored
    version pass that hash through decoder_meta so outputs name exactly what was run.
    """
    canonical = json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _base_output(document, fport, payload, ref, received_at, decoder_meta, assignment_basis) -> dict:
    meta = decoder_meta or {}
    return {
        "schema": OUTPUT_SCHEMA,
        "raw_message": {
            "ref": ref or {},
            "fport": fport,
            "payload_hex": payload.hex(),
            "payload_length": len(payload),
            "received_at": received_at,
        },
        "decoder": None if document is None else {
            "definition_key": document["definition"]["key"],
            "version": document["version"],
            "content_sha256": meta.get("content_sha256") or content_sha256(document),
        },
        "engine_version": ENGINE_VERSION,
        "selection": {
            "assignment_basis": assignment_basis,
            "frame_id": None,
            "discriminators": {},
            "candidates": [],
        },
        "outcome": "failed",
        "fields": [],
        "timestamps": [],
        "observations": [],
        "unmapped_fields": [],
        "warnings": [],
    }


def selection_outcome(outcome: str, *, fport: int, payload: bytes, ref=None, received_at=None,
                      candidates: list[str] | None = None) -> dict:
    """Output for a message that Stage A could not give a decoder (no_decoder, ambiguous_decoder,
    pending_resolution). Nothing is decoded."""
    out = _base_output(None, fport, payload, ref, received_at, None, None)
    out["outcome"] = outcome
    out["selection"]["candidates"] = sorted(candidates or [])
    return out


def decode(
    document: dict,
    fport: int,
    payload: bytes,
    *,
    ref: dict | None = None,
    received_at: str | None = None,
    decoder_meta: dict | None = None,
    assignment_basis: str | None = None,
) -> dict:
    """Decode one payload with one decoder version document (already validated)."""
    out = _base_output(document, fport, payload, ref, received_at, decoder_meta, assignment_basis)
    if len(payload) > max_payload(document):
        out["outcome"] = "limit_exceeded"
        out["warnings"].append("max_payload_bytes")
        return out

    budget = Budget.for_definition(document)
    try:
        selection = match_frame(document, fport, payload, budget)
        out["selection"]["discriminators"] = selection.discriminators
        out["selection"]["candidates"] = selection.candidates
        out["warnings"].extend(selection.warnings)
        if selection.outcome != "selected":
            out["outcome"] = selection.outcome
            return out
        frame = selection.frame
        out["selection"]["frame_id"] = frame["id"]

        extractor = Extractor(payload, budget)
        results: dict[str, FieldResult] = {}
        try:
            for spec in frame["fields"]:
                result = extractor.extract(spec, results)
                results[result.name] = result
        except FrameRejected as rejected:
            out["outcome"] = "no_frame"
            out["warnings"].append(f"frame_rejected:{frame['id']}.{rejected.field_name}")
            out["fields"] = [r.as_output() for r in results.values()]
            return out
    except LimitExceeded as exceeded:
        out["outcome"] = "limit_exceeded"
        out["fields"] = []
        out["warnings"].append(exceeded.limit)
        return out

    out["fields"] = [r.as_output() for r in results.values()]
    out["timestamps"] = [r.timestamp for r in results.values() if r.timestamp is not None]
    out["observations"], used, output_warnings = _observations(frame, results)
    out["warnings"].extend(output_warnings)
    out["unmapped_fields"] = [
        name for name, r in results.items() if name not in used and r.presence == "present"
    ]
    degraded = any(r.presence in ("invalid", "absent_short_payload") for r in results.values())
    out["outcome"] = "partial" if degraded else "ok"
    return out


def _observations(frame: dict, results: dict[str, FieldResult]) -> tuple[list[dict], set[str], list[str]]:
    observations: list[dict] = []
    used: set[str] = set()
    warnings: list[str] = []
    for output in frame.get("outputs", []):
        source = results.get(output["from"])
        used.add(output["from"])
        time_spec = output.get("time")
        if time_spec and time_spec.get("timestamp"):
            used.add(time_spec["timestamp"])
        if source is None or source.presence != "present":
            presence = source.presence if source else "unknown_field"
            warnings.append(f"output_source_not_present:{output['from']}:{presence}")
            continue
        basis = source.evidence_basis or "unverified"
        obs_warnings: list[str] = []
        if output["kind"] == "register_reading" and basis not in REGISTER_READING_BASES:
            approved = basis == "inferred" and output.get("inferred_source_approval")
            if not approved:
                # Validation refuses such definitions; the engine refuses them again at run time.
                warnings.append(f"register_reading_source_not_permitted:{output['from']}:{basis}")
                continue
            obs_warnings.append("inferred_source_approved")
        if basis == "unverified":
            obs_warnings.append("unverified_source")
        if output.get("evidence_basis") == "unverified":
            obs_warnings.append("mapping_unverified")
        unit_basis = output.get("unit_evidence_basis")
        if unit_basis == "unverified":
            obs_warnings.append("unit_unverified")
        time_block = None
        if time_spec:
            time_block = {
                "basis": time_spec["basis"],
                "timestamp_field": time_spec.get("timestamp"),
                "derivation": time_spec.get("derivation"),
                "evidence_basis": time_spec.get("evidence_basis"),
                "utc_candidate": None,
            }
            if time_spec.get("evidence_basis") == "unverified":
                obs_warnings.append("time_semantics_unverified")
            if time_spec.get("timestamp"):
                ts_source = results.get(time_spec["timestamp"])
                if ts_source is None or ts_source.presence != "present":
                    obs_warnings.append("time_source_not_present")
        interval = output.get("interval")
        if interval and interval.get("evidence_basis") == "unverified" and "time_semantics_unverified" not in obs_warnings:
            obs_warnings.append("time_semantics_unverified")
        observations.append({
            "kind": output["kind"],
            "measurement_type": output["measurement_type"],
            "register_code": output.get("register_code"),
            "value": source.value,
            "unit": output.get("unit", source.unit),
            "unit_evidence_basis": unit_basis,
            "source_field": output["from"],
            "time": time_block,
            "interval": dict(interval) if interval else None,
            "evidence_basis": basis,
            "warnings": obs_warnings,
        })
    return observations, used, warnings


def decoded_values(output: dict) -> dict[str, Any]:
    """Convenience: field name to value for present fields."""
    return {f["name"]: f["value"] for f in output["fields"] if f["presence"] == "present"}


__all__ = ["ENGINE_VERSION", "decode", "selection_outcome", "content_sha256", "decoded_values"]
