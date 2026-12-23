"""Validation of decoder version documents (spec §5), run before a version may leave draft.

Structural validation uses the JSON Schema. Semantic validation applies the numbered rules of
§5 and the evidence rules of DF-A2 (D-45). Errors block the version; warnings are shown to the
author and approver.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from decimal import Decimal
from importlib import resources
from typing import Iterable, Mapping

from jsonschema import Draft202012Validator

from . import exact
from .fields import CHECKSUMS, bcd_datetime_size, field_width
from .limits import MAX_CONDITION_DEPTH, MAX_NESTING

STRONG_CITATIONS = {
    "documented": {"manufacturer_document"},
    # D-48: agreement with a network-server codec is implementation agreement only, so it supports
    # `inferred`, never `experimentally_verified`.
    "experimentally_verified": {"field_experiment", "lab_experiment"},
}
INTEGER_TYPES = {"uint", "int", "bits"}


@dataclass(frozen=True)
class Issue:
    severity: str  # error | warning
    rule: str
    path: str
    message: str

    def __str__(self) -> str:
        return f"{self.severity} [{self.rule}] {self.path}: {self.message}"


@dataclass(frozen=True)
class Catalog:
    """What rule 7 checks against: measurement types with their value kinds, register codes
    and accepted unit codes. Optional: validation without a catalog skips rule 7."""

    measurement_types: Mapping[str, str]
    register_codes: frozenset[str] = frozenset()
    units: frozenset[str] | None = None


def load_schema(name: str = "decoder-definition") -> dict:
    text = resources.files("mdms.decoding").joinpath(f"schema/{name}.schema.json").read_text("utf-8")
    return json.loads(text)


_VALIDATOR = None


def _structural(document: dict) -> list[Issue]:
    global _VALIDATOR
    if _VALIDATOR is None:
        _VALIDATOR = Draft202012Validator(load_schema())
    issues = []
    for err in sorted(_VALIDATOR.iter_errors(document), key=lambda e: list(e.absolute_path)):
        path = "/".join(str(p) for p in err.absolute_path) or "(document)"
        issues.append(Issue("error", "schema", path, err.message))
    return issues


def validate_definition(document: dict, catalog: Catalog | None = None) -> list[Issue]:
    issues = _structural(document)
    if issues:
        return issues  # semantic rules assume a structurally valid document
    v = _Semantic(document, catalog)
    v.run()
    return v.issues


def errors(issues: Iterable[Issue]) -> list[Issue]:
    return [i for i in issues if i.severity == "error"]


def _length_bounds(rule: dict) -> tuple[int, int]:
    if "exact" in rule:
        return rule["exact"], rule["exact"]
    return rule.get("min", 0), rule.get("max", 512)


def _fports(match: dict) -> list[int]:
    value = match["fport"]
    return value if isinstance(value, list) else [value]


def _bits_of(spec: dict) -> int | None:
    t = spec["type"]
    if t in ("uint", "int"):
        return spec["size"] * 8
    if t == "bits":
        return spec["bit_length"]
    return None


def _condition_depth(cond: dict) -> int:
    inner = cond.get("all") or cond.get("any") or []
    return 1 + max((_condition_depth(c) for c in inner), default=0)


def _condition_fields(cond: dict) -> list[str]:
    if "all" in cond or "any" in cond:
        return [f for c in cond.get("all", []) + cond.get("any", []) for f in _condition_fields(c)]
    return [cond["field"]] if "field" in cond else []


class _Semantic:
    def __init__(self, document: dict, catalog: Catalog | None):
        self.doc = document
        self.catalog = catalog
        self.issues: list[Issue] = []

    def err(self, rule: str, path: str, message: str) -> None:
        self.issues.append(Issue("error", rule, path, message))

    def warn(self, rule: str, path: str, message: str) -> None:
        self.issues.append(Issue("warning", rule, path, message))

    def run(self) -> None:
        frames = self.doc["frames"]
        ids = [f["id"] for f in frames]
        for dup in sorted({i for i in ids if ids.count(i) > 1}):
            self.err("2", f"frames/{dup}", "frame id is not unique")
        for n, entry in enumerate(self.doc.get("identification", [])):
            self.check_identification(n, entry)
        for frame in frames:
            self.check_frame(frame)
        self.check_frame_ambiguity(frames)

    # ------------------------------------------------------------ identification

    def check_identification(self, n: int, entry: dict) -> None:
        path = f"identification/{entry['id']}"
        applies = set(entry["applies_to"].get("fport", []))
        frames = [f for f in self.doc["frames"] if applies & set(_fports(f["match"]))]
        shortest = min((_length_bounds(f["match"].get("length", {}))[0] for f in frames), default=0)
        for spec in entry["fields"]:
            if spec["type"] not in ("uint", "int", "bits", "bytes", "expect"):
                self.err("6.3", f"{path}/{spec['name']}", "identification may only use uint, int, bits, bytes or expect")
                continue
            if "when" in spec:
                self.err("6.3", f"{path}/{spec['name']}", "identification fields are unconditional")
            end = spec["offset"] + field_width(spec)
            if end > shortest:
                self.err("1", f"{path}/{spec['name']}",
                         f"ends at byte {end}, beyond the shortest frame it applies to ({shortest} bytes)")
            self.check_evidence(f"{path}/{spec['name']}", spec)

    # ------------------------------------------------------------ frames

    def check_frame(self, frame: dict) -> None:
        path = f"frames/{frame['id']}"
        match = frame["match"]
        min_len, _ = _length_bounds(match.get("length", {}))
        if "length" not in match or ("exact" not in match["length"] and "min" not in match["length"]):
            self.warn("1", path, "no minimum length: fields beyond a short payload will be absent_short_payload")

        # Rule 5: discriminators come from identification that applies to every fPort of the frame.
        for key in match.get("discriminators", {}):
            for port in _fports(match):
                produced = any(
                    port in e["applies_to"].get("fport", [])
                    and any(f["name"] == key and f["type"] != "expect" for f in e["fields"])
                    for e in self.doc.get("identification", [])
                )
                if not produced:
                    self.err("5", path, f"discriminator {key!r} is not produced by identification for fPort {port}")

        seen: dict[str, dict] = {}
        for spec in frame["fields"]:
            self.check_field(f"{path}/{spec['name']}", spec, seen, min_len, depth=0)
            if spec["name"] in seen:
                self.err("2", f"{path}/{spec['name']}", "field name is not unique within the frame")
            seen[spec["name"]] = spec
        self.check_overlaps(path, frame["fields"])
        for n, output in enumerate(frame.get("outputs", [])):
            self.check_output(f"{path}/outputs/{n}", output, seen)

    def check_field(self, path: str, spec: dict, earlier: dict[str, dict], min_len: int, depth: int) -> None:
        t = spec["type"]
        self.check_evidence(path, spec)
        width = field_width(spec)
        if width is not None and spec.get("offset", 0) + width > min_len and depth == 0:
            self.err("1", path, f"ends at byte {spec.get('offset', 0) + width}, beyond the frame minimum length {min_len}")
        if "when" in spec:
            if _condition_depth(spec["when"]) > MAX_CONDITION_DEPTH:
                self.err("4.3", path, f"condition nesting deeper than {MAX_CONDITION_DEPTH}")
            for name in _condition_fields(spec["when"]):
                if name not in earlier:
                    self.err("3", path, f"condition references {name!r}, which is not an earlier field")
        if t == "bits":
            if spec["bit_offset"] + spec["bit_length"] > spec["size"] * 8:
                self.err("4.1", path, "bit range exceeds the container")
        if t == "mantissa_exponent":
            for label in ("mantissa_bits", "exponent_bits"):
                o, n = spec[label]
                if o + n > spec["size"] * 8:
                    self.err("4.1", path, f"{label} exceed the container")
        if t == "timestamp":
            if spec["encoding"] == "epoch_seconds":
                if "size" not in spec or spec["size"] > 8 or "endian" not in spec:
                    self.err("10", path, "epoch_seconds needs size (1-8) and endian")
            else:
                layout = spec.get("layout") or []
                if not {"day", "month"} <= set(layout) or not ({"year2", "year4"} & set(layout)):
                    self.err("10", path, "bcd_datetime layout needs day, month and a year")
                if len(set(layout)) != len(layout):
                    self.err("10", path, "bcd_datetime layout repeats a component")
                if "size" in spec and spec["size"] != bcd_datetime_size(layout):
                    self.err("10", path, "size does not match the layout")
        if t == "checksum":
            start, end = spec["range"]
            if start >= end:
                self.err("4.1", path, "checksum range is empty")
            if end > min_len and depth == 0:
                self.err("1", path, "checksum range extends beyond the frame minimum length")
            if spec.get("size", CHECKSUMS[spec["algorithm"]][0]) != CHECKSUMS[spec["algorithm"]][0]:
                self.err("4.1", path, "checksum size does not match the algorithm")
        if t == "array":
            el = spec["element"]
            el_size = el.get("size", 1)
            if spec["stride"] < el_size:
                self.err("4.1", path, "stride is smaller than the element size")
            if el["type"] == "bits" and el.get("bit_offset", 0) + el.get("bit_length", 0) > el_size * 8:
                self.err("4.1", path, "element bit range exceeds the element")
            if el["type"] in ("uint", "int", "bits", "mantissa_exponent") and "endian" not in el:
                self.err("4.1", path, "element needs endian")
            if el["type"] == "bits" and ("bit_offset" not in el or "bit_length" not in el):
                self.err("4.1", path, "bits element needs bit_offset and bit_length")
            if el["type"] == "mantissa_exponent" and not {"mantissa_bits", "exponent_bits", "base"} <= set(el):
                self.err("4.1", path, "mantissa_exponent element needs mantissa_bits, exponent_bits and base")
            if el["type"] == "bcd" and "digit_order" not in el:
                self.err("4.1", path, "bcd element needs digit_order")
            self.check_transform(path, el)
            self.check_missing(path, dict(el, name=spec["name"]))
        if t == "repeat":
            if depth + 1 > MAX_NESTING:
                self.err("4.3", path, f"repeat nesting deeper than {MAX_NESTING}")
            if ("count" in spec) == ("count_field" in spec):
                self.err("4.1", path, "repeat needs exactly one of count or count_field")
            if "count_field" in spec:
                ref = earlier.get(spec["count_field"])
                if ref is None or ref["type"] not in INTEGER_TYPES or "transform" in ref or "enum" in ref:
                    self.err("3", path, "count_field must be an earlier plain integer field")
            scope: dict[str, dict] = {}
            for sub in spec["record"]:
                sub_path = f"{path}/{sub['name']}"
                sub_width = field_width(sub)
                if sub_width is None:
                    if depth + 2 > MAX_NESTING:
                        self.err("4.3", sub_path, f"nesting deeper than {MAX_NESTING}")
                elif sub.get("offset", 0) + sub_width > spec["record_size"]:
                    self.err("1", sub_path, "field extends beyond the record")
                self.check_field(sub_path, sub, scope, spec["record_size"], depth + 1)
                scope[sub["name"]] = sub
        self.check_transform(path, spec)
        self.check_enum(path, spec)
        self.check_missing(path, spec)

    def check_transform(self, path: str, spec: dict) -> None:
        tr = spec.get("transform")
        if not tr:
            return
        if spec.get("type") in ("bytes", "expect", "checksum", "timestamp", "array", "repeat"):
            self.err("9", path, "transform applies only to numeric values")
            return
        for key in ("scale", "add"):
            if key in tr:
                frac = -Decimal(tr[key]).normalize().as_tuple().exponent
                if frac > exact.MAX_FRACTIONAL_DIGITS:
                    self.err("9", path, f"{key} has more than {exact.MAX_FRACTIONAL_DIGITS} fractional digits")
        bits = _bits_of(spec)
        if bits is not None:
            largest = (1 << bits) - 1
            try:
                exact.affine(largest, tr.get("scale"), tr.get("add"))
            except exact.DecimalRejected as rejected:
                self.warn("9", path, f"the largest raw value would be rejected ({rejected.code})")

    def check_enum(self, path: str, spec: dict) -> None:
        if "enum" not in spec:
            return
        bits = _bits_of(spec)
        signed = spec["type"] == "int" or spec.get("signed")
        for key in spec["enum"]:
            try:
                code = int(key)
            except ValueError:
                self.err("6", path, f"enum key {key!r} is not an integer")
                continue
            if bits is not None:
                lo, hi = (-(1 << (bits - 1)), (1 << (bits - 1)) - 1) if signed else (0, (1 << bits) - 1)
                if not lo <= code <= hi:
                    self.err("6", path, f"enum key {key} does not fit the field width")
        if "transform" in spec:
            self.err("6", path, "enum and transform cannot be combined")

    def check_missing(self, path: str, spec: dict) -> None:
        width = field_width(spec) if "name" in spec and spec["type"] != "array" else spec.get("size")
        bits = _bits_of(spec)
        for marker in spec.get("missing_values", []):
            if isinstance(marker, int):
                if bits is not None and not 0 <= marker < (1 << bits) and not (
                    spec["type"] == "int" and -(1 << (bits - 1)) <= marker < 0
                ):
                    self.err("6", path, f"missing value {marker} does not fit the field width")
            else:
                text = marker.lower()
                if len(text) % 2 or any(c not in "0123456789abcdef" for c in text):
                    self.err("6", path, f"missing value {marker!r} is not hex")
                elif width is not None and len(text) != width * 2:
                    self.err("6", path, f"missing value {marker!r} is not {width} bytes")

    def check_overlaps(self, path: str, fields: list[dict]) -> None:
        spans = []
        for spec in fields:
            width = field_width(spec)
            if width is None or "offset" not in spec:
                continue
            spans.append((spec["offset"], spec["offset"] + width, spec))
        for i, (a0, a1, a) in enumerate(spans):
            for b0, b1, b in spans[i + 1 :]:
                if a0 >= b1 or b0 >= a1:
                    continue
                if {"expect", "checksum"} & {a["type"], b["type"]}:
                    continue
                shared = (a0, a1) == (b0, b1) and {a["type"], b["type"]} & {"bits", "mantissa_exponent"}
                if shared:
                    continue
                self.err("8", path, f"{a['name']} and {b['name']} overlap without sharing a container")

    def check_frame_ambiguity(self, frames: list[dict]) -> None:
        for i, a in enumerate(frames):
            for b in frames[i + 1 :]:
                ma, mb = a["match"], b["match"]
                if not set(_fports(ma)) & set(_fports(mb)):
                    continue
                if ma.get("discriminators", {}) != mb.get("discriminators", {}):
                    continue
                a0, a1 = _length_bounds(ma.get("length", {}))
                b0, b1 = _length_bounds(mb.get("length", {}))
                if a0 <= b1 and b0 <= a1:
                    self.err("4", f"frames/{a['id']}", f"may match the same payloads as {b['id']}")

    # ------------------------------------------------------------ outputs

    def check_output(self, path: str, output: dict, fields: dict[str, dict]) -> None:
        source = fields.get(output["from"])
        if source is None:
            self.err("3", path, f"from {output['from']!r} is not a field of the frame")
            return
        basis = source.get("evidence_basis", "unverified")
        kind = output["kind"]
        if kind == "register_reading":
            if not output.get("register_code"):
                self.err("7", path, "register_reading needs register_code")
            if basis == "unverified":
                self.err("12", path, "an unverified field cannot feed a register reading")
            elif basis == "inferred" and not output.get("inferred_source_approval"):
                self.err("DF-A2", path,
                         "an inferred field feeds a register reading only with inferred_source_approval")
        elif basis == "unverified":
            self.warn("12", path, "mapped from an unverified field (warning unverified_source)")
        time = output.get("time")
        if time:
            if time["basis"] in ("timestamp_field", "derived_from_timestamp"):
                ts = fields.get(time.get("timestamp", ""))
                if ts is None or ts["type"] != "timestamp":
                    self.err("10", path, "time.timestamp must name a timestamp field of the frame")
                if time["basis"] == "derived_from_timestamp" and not time.get("derivation"):
                    self.err("10", path, "derived_from_timestamp needs a derivation")
            elif time.get("timestamp") or time.get("derivation"):
                self.err("10", path, f"time basis {time['basis']} takes no timestamp or derivation")
        if kind == "interval_series":
            if source["type"] != "array" or not output.get("interval"):
                self.err("7", path, "interval_series maps an array field and needs interval")
            # DF-A3: a series without a clock of its own is placed by its reception, and must say so.
            elif output["interval"]["anchor"] == "midnight_before_reception" and (output.get("time") or {}).get("basis") != "reception":
                self.err("DF-A3", path, "anchor midnight_before_reception needs time.basis reception")
        if self.catalog is not None:
            mt = output["measurement_type"]
            if mt not in self.catalog.measurement_types:
                self.err("7", path, f"measurement type {mt!r} is not in the catalog")
            if output.get("register_code") and output["register_code"] not in self.catalog.register_codes:
                self.err("7", path, f"register code {output['register_code']!r} is not in the catalog")
            unit = output.get("unit")
            if unit is not None and self.catalog.units is not None and unit not in self.catalog.units:
                self.err("7", path, f"unit {unit!r} is not an accepted code")

    # ------------------------------------------------------------ DF-A2 evidence

    def check_evidence(self, path: str, spec: dict) -> None:
        basis = spec.get("evidence_basis")
        if basis is None:
            self.err("DF-A2", path, "evidence_basis is required")
            return
        kinds = {c["kind"] for c in spec.get("citations", [])}
        if basis in STRONG_CITATIONS and not kinds & STRONG_CITATIONS[basis]:
            wanted = " or ".join(sorted(STRONG_CITATIONS[basis]))
            self.err("DF-A2", path, f"{basis} needs a citation of kind {wanted}")
        if basis == "inferred" and not kinds:
            self.err("DF-A2", path, "inferred needs a citation of the packets it was inferred from")
