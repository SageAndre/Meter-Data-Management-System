"""Field extraction: the operation catalogue of spec §4.1 and the modifiers of §4.2.

Nothing here knows about any manufacturer, model or fPort. Every operation works on the
payload bytes and the instruction alone, and records where each value came from.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from . import exact
from .limits import Budget, LimitExceeded

DEFAULT_EPOCH = "1970-01-01T00:00:00"


class FrameRejected(Exception):
    """An expect or checksum with on_failure = reject_frame failed."""

    def __init__(self, field_name: str):
        super().__init__(field_name)
        self.field_name = field_name


@dataclass
class FieldResult:
    name: str
    type: str
    presence: str
    evidence_basis: str | None
    value: Any = None
    raw_value: Any = None
    raw_hex: str | None = None
    byte_range: list[int] | None = None
    bit_range: Any = None
    transform: dict | None = None
    unit: str | None = None
    warnings: list[str] = field(default_factory=list)
    # Internal: the value used by conditions (int, Decimal, str or bool), and timestamp details.
    compare: Any = None
    timestamp: dict | None = None

    def as_output(self) -> dict:
        out = {
            "name": self.name,
            "presence": self.presence,
            "value": self.value,
            "byte_range": self.byte_range,
            "bit_range": self.bit_range,
            "raw_hex": self.raw_hex,
            "raw_value": self.raw_value,
            "transform": self.transform,
            "unit": self.unit,
            "evidence_basis": self.evidence_basis or "unverified",
            "warnings": list(self.warnings),
        }
        if out["raw_hex"] is None:
            del out["raw_hex"]
        if out["byte_range"] is None:
            del out["byte_range"]
        return out


# ---------------------------------------------------------------- primitive readers


def _container(payload: bytes, offset: int, size: int, endian: str) -> int:
    return int.from_bytes(payload[offset : offset + size], endian)


def _bit_slice(container: int, bit_offset: int, bit_length: int) -> int:
    return (container >> bit_offset) & ((1 << bit_length) - 1)


def _signed(value: int, bits: int) -> int:
    return value - (1 << bits) if value >= 1 << (bits - 1) else value


def _bcd_digits(data: bytes) -> str | None:
    text = data.hex()
    return text if text.isdigit() else None


# ---------------------------------------------------------------- conditions


def _as_number(value: Any) -> Decimal | None:
    if isinstance(value, bool):
        return Decimal(int(value))
    if isinstance(value, int):
        return Decimal(value)
    if isinstance(value, Decimal):
        return value
    if isinstance(value, str):
        try:
            return Decimal(value)
        except ArithmeticError:
            return None
    return None


def evaluate(condition: dict, results: dict[str, FieldResult]) -> bool:
    if "all" in condition:
        return all(evaluate(c, results) for c in condition["all"])
    if "any" in condition:
        return any(evaluate(c, results) for c in condition["any"])
    ref = results.get(condition["field"])
    op = condition["op"]
    if op == "present":
        return ref is not None and ref.presence == "present"
    if ref is None or ref.presence != "present":
        return False
    actual = ref.compare
    expected = condition.get("value")
    if op in ("bit_set", "bit_clear"):
        if not isinstance(actual, int) or isinstance(actual, bool):
            return False
        is_set = bool((actual >> int(expected)) & 1)
        return is_set if op == "bit_set" else not is_set
    if op == "in":
        return any(_equal(actual, v) for v in expected)
    if op == "eq":
        return _equal(actual, expected)
    if op == "ne":
        return not _equal(actual, expected)
    a, b = _as_number(actual), _as_number(expected)
    if a is None or b is None:
        return False
    return {"lt": a < b, "le": a <= b, "gt": a > b, "ge": a >= b}[op]


def _equal(actual: Any, expected: Any) -> bool:
    if isinstance(actual, str) and isinstance(expected, str):
        return actual == expected
    a, b = _as_number(actual), _as_number(expected)
    if a is not None and b is not None:
        return a == b
    return actual == expected


# ---------------------------------------------------------------- checksums


def _crc8_maxim(data: bytes) -> int:
    crc = 0
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0x8C if crc & 1 else crc >> 1
    return crc


def _crc16_modbus(data: bytes) -> int:
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc


def _crc16_ccitt(data: bytes) -> int:
    """CRC-16/CCITT-FALSE: polynomial 0x1021, initial value 0xFFFF, no reflection."""
    crc = 0xFFFF
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
    return crc


CHECKSUMS = {
    "sum8": (1, lambda d: sum(d) & 0xFF),
    "xor8": (1, lambda d: _xor(d)),
    "crc8_maxim": (1, _crc8_maxim),
    "crc16_modbus": (2, _crc16_modbus),
    "crc16_ccitt": (2, _crc16_ccitt),
}

CHECKSUM_DEFAULT_ENDIAN = {"crc16_modbus": "little", "crc16_ccitt": "big"}


def _xor(data: bytes) -> int:
    value = 0
    for byte in data:
        value ^= byte
    return value


# ---------------------------------------------------------------- extraction


def field_width(spec: dict) -> int | None:
    """Bytes a field occupies at its offset (None for repeat, whose size depends on data)."""
    t = spec["type"]
    if t == "expect":
        return len(spec["hex"]) // 2
    if t == "checksum":
        return spec.get("size", CHECKSUMS[spec["algorithm"]][0])
    if t == "array":
        return (spec["count"] - 1) * spec["stride"] + spec["element"].get("size", 1)
    if t == "timestamp" and spec["encoding"] == "bcd_datetime":
        return spec.get("size", bcd_datetime_size(spec["layout"]))
    if t == "repeat":
        return None
    return spec.get("size")


def bcd_datetime_size(layout: list[str]) -> int:
    return sum(2 if part == "year4" else 1 for part in layout)


class Extractor:
    def __init__(self, payload: bytes, budget: Budget):
        self.payload = payload
        self.budget = budget

    # The value-producing part of a field, at an absolute offset. Returns
    # (presence, value, raw_value, compare, warnings, bit_range, timestamp).
    def _scalar(self, spec: dict, offset: int) -> tuple:
        t = spec["type"]
        size = field_width(spec)
        p = self.payload
        warnings: list[str] = []
        bit_range = None
        stored_hex = p[offset : offset + size].hex()
        for marker in spec.get("missing_values", []):
            if isinstance(marker, str) and stored_hex == marker.lower():
                return ("missing_indicator", None, stored_hex, None, warnings, None, None)
        if t in ("uint", "int"):
            raw = _container(p, offset, size, spec["endian"])
            if t == "int":
                raw = _signed(raw, size * 8)
            value = raw
        elif t == "bits":
            container = _container(p, offset, size, spec["endian"])
            raw = _bit_slice(container, spec["bit_offset"], spec["bit_length"])
            if spec.get("signed"):
                raw = _signed(raw, spec["bit_length"])
            value = raw
            bit_range = [spec["bit_offset"], spec["bit_length"]]
        elif t == "mantissa_exponent":
            container = _container(p, offset, size, spec["endian"])
            mo, ml = spec["mantissa_bits"]
            eo, el = spec["exponent_bits"]
            mantissa = _bit_slice(container, mo, ml)
            exponent = _bit_slice(container, eo, el)
            raw = {"mantissa": mantissa, "exponent": exponent}
            value = exact.power(mantissa, spec["base"], exponent)
            bit_range = [[mo, ml], [eo, el]]
        elif t == "bcd":
            data = p[offset : offset + size]
            if spec.get("digit_order") == "reversed_bytes":
                data = data[::-1]
            digits = _bcd_digits(data)
            if digits is None:
                return ("invalid", None, data.hex(), None, ["invalid_bcd_digit"], None, None)
            raw = digits
            value = digits if "transform" not in spec else int(digits)
        elif t == "bytes":
            data = p[offset : offset + size]
            raw = data.hex()
            if spec["encoding"] == "hex":
                value = raw
            else:
                if any(b > 0x7E or (b < 0x20 and b not in (0x09, 0x0A, 0x0D)) for b in data):
                    warnings.append("non_ascii_bytes")
                value = data.decode("ascii", errors="replace")
        else:  # pragma: no cover - guarded by the caller
            raise ValueError(t)

        # Modifiers, in order: missing values (hex above, integer here), transform, enum.
        for marker in spec.get("missing_values", []):
            if isinstance(marker, int) and isinstance(raw, int) and raw == marker:
                return ("missing_indicator", None, raw, None, warnings, bit_range, None)
        if "transform" in spec:
            tr = spec["transform"]
            try:
                value = exact.affine(value, tr.get("scale"), tr.get("add"))
            except exact.DecimalRejected as rejected:
                warnings.append(rejected.code)
                warnings.append(f"exact_value:{exact.exact_text(rejected.exact)}")
                return ("invalid", None, raw, None, warnings, bit_range, None)
        elif isinstance(value, Decimal):
            try:
                value = exact.checked(value)
            except exact.DecimalRejected as rejected:
                warnings.append(rejected.code)
                warnings.append(f"exact_value:{exact.exact_text(rejected.exact)}")
                return ("invalid", None, raw, None, warnings, bit_range, None)
        compare = value
        if isinstance(value, Decimal):
            value = exact.to_text(value)
        if "enum" in spec:
            label = spec["enum"].get(str(compare))
            if label is None:
                warnings.append("unknown_enum_code")
            value = {"code": compare, "label": label}
        return ("present", value, raw, compare, warnings, bit_range, None)

    def _timestamp(self, spec: dict, offset: int) -> tuple:
        size = field_width(spec)
        data = self.payload[offset : offset + size]
        if spec["encoding"] == "epoch_seconds":
            raw = int.from_bytes(data, spec.get("endian", "little"))
            epoch = dt.datetime.fromisoformat(spec.get("epoch", DEFAULT_EPOCH))
            try:
                wall = epoch + dt.timedelta(seconds=raw)
            except OverflowError:
                return ("invalid", None, raw, None, ["timestamp_out_of_range"], None, None)
        else:
            parts: dict[str, int] = {}
            pos = 0
            for part in spec["layout"]:
                width = 2 if part == "year4" else 1
                digits = _bcd_digits(data[pos : pos + width])
                if digits is None:
                    return ("invalid", None, data.hex(), None, ["invalid_bcd_digit"], None, None)
                parts[part] = int(digits)
                pos += width
            raw = data.hex()
            year = parts["year4"] if "year4" in parts else spec.get("year_base", 2000) + parts["year2"]
            try:
                wall = dt.datetime(
                    year, parts["month"], parts["day"],
                    parts.get("hour", 0), parts.get("minute", 0), parts.get("second", 0),
                )
            except ValueError:
                return ("invalid", None, raw, None, ["invalid_calendar_value"], None, None)
        parsed = wall.isoformat()
        ts = {
            "field": spec["name"],
            "encoding": spec["encoding"],
            "raw_hex": data.hex(),
            "raw_value": raw,
            "parsed_wall_clock": parsed,
            "semantics": spec["semantics"],
            "clock_source": spec["clock_source"],
            "normalization": None,
        }
        return ("present", parsed, raw, parsed, [], None, ts)

    def extract(self, spec: dict, results: dict[str, FieldResult], base: int = 0) -> FieldResult:
        self.budget.op()
        t = spec["type"]
        offset = base + spec.get("offset", 0)
        width = field_width(spec)
        result = FieldResult(
            name=spec["name"], type=t, presence="present",
            evidence_basis=spec.get("evidence_basis"),
            transform=spec.get("transform"), unit=spec.get("unit"),
        )
        if spec.get("evidence_basis", "unverified") == "unverified":
            result.warnings.append("meaning_or_layout_unverified")
        if "when" in spec and not evaluate(spec["when"], results):
            result.presence = "absent_condition_false"
            return result
        if width is not None:
            result.byte_range = [offset, offset + width]
            if offset + width > len(self.payload):
                result.presence = "absent_short_payload"
                return result
            result.raw_hex = self.payload[offset : offset + width].hex()

        if t == "expect":
            ok = result.raw_hex == spec["hex"].lower()
            result.value = result.compare = ok
            result.raw_value = None
            if not ok:
                result.warnings.append("expect_failed")
                if spec.get("on_failure", "warn") == "reject_frame":
                    raise FrameRejected(spec["name"])
            self.budget.values(1)
            return result
        if t == "checksum":
            return self._checksum(spec, result, offset, width)
        if t == "array":
            return self._array(spec, result, offset)
        if t == "repeat":
            return self._repeat(spec, result, offset, results)
        if t == "timestamp":
            presence, value, raw, compare, warnings, bit_range, ts = self._timestamp(spec, offset)
        else:
            presence, value, raw, compare, warnings, bit_range, ts = self._scalar(spec, offset)
        self.budget.values(1)
        result.presence, result.value, result.raw_value, result.compare = presence, value, raw, compare
        result.bit_range, result.timestamp = bit_range, ts
        result.warnings.extend(warnings)
        return result

    def _checksum(self, spec: dict, result: FieldResult, offset: int, width: int) -> FieldResult:
        start, end = spec["range"]
        if end > len(self.payload):
            result.presence = "absent_short_payload"
            return result
        self.budget.op(end - start)
        _, fn = CHECKSUMS[spec["algorithm"]]
        computed = fn(self.payload[start:end])
        endian = spec.get("endian", CHECKSUM_DEFAULT_ENDIAN.get(spec["algorithm"], "little"))
        stored = int.from_bytes(self.payload[offset : offset + width], endian)
        ok = computed == stored
        result.value = result.compare = ok
        result.raw_value = {
            "algorithm": spec["algorithm"], "range": [start, end],
            "stored": format(stored, f"0{width * 2}x"), "computed": format(computed, f"0{width * 2}x"),
        }
        self.budget.values(1)
        if not ok:
            result.warnings.append("checksum_failed")
            if spec.get("on_failure", "warn") == "reject_frame":
                raise FrameRejected(spec["name"])
        return result

    def _array(self, spec: dict, result: FieldResult, offset: int) -> FieldResult:
        element = dict(spec["element"], name=spec["name"], offset=0)
        values, raws, bit_range = [], [], None
        invalid = False
        for i in range(spec["count"]):
            self.budget.op()
            presence, value, raw, _c, warnings, bit_range, _ts = self._scalar(element, offset + i * spec["stride"])
            self.budget.values(1)
            values.append(value if presence == "present" else None)
            raws.append(raw)
            if presence == "invalid":
                invalid = True
            for w in warnings:
                tagged = f"element_{i}:{w}"
                if tagged not in result.warnings:
                    result.warnings.append(tagged)
        result.value, result.raw_value, result.bit_range = values, raws, bit_range
        result.compare = None
        if invalid:
            result.warnings.append("invalid_elements")
        return result

    def _repeat(self, spec: dict, result: FieldResult, offset: int, results: dict[str, FieldResult]) -> FieldResult:
        size = spec["record_size"]
        if "count_field" in spec:
            ref = results.get(spec["count_field"])
            if ref is None or ref.presence != "present" or not isinstance(ref.compare, int):
                result.presence = "invalid"
                result.warnings.append("count_field_unavailable")
                return result
            wanted = ref.compare
        else:
            wanted = spec.get("count")
        available = max(0, (len(self.payload) - offset) // size)
        limit = min(spec["max_records"], self.budget.max_repeat)
        count = available if wanted is None else min(wanted, available)
        if wanted is not None and wanted > available:
            result.warnings.append("records_truncated_by_payload")
        if count > limit:
            result.warnings.append("records_beyond_max_records")
            count = limit
        elif wanted is None and available > limit:
            result.warnings.append("records_beyond_max_records")
        records, raw_records = [], []
        for i in range(count):
            start = offset + i * size
            scope: dict[str, FieldResult] = {}
            record_values: dict[str, Any] = {}
            for sub in spec["record"]:
                r = self.extract(sub, scope, base=start)
                scope[r.name] = r
                record_values[r.name] = r.value if r.presence == "present" else None
                for w in r.warnings:
                    if w != "meaning_or_layout_unverified":
                        result.warnings.append(f"record_{i}.{r.name}:{w}")
            records.append(record_values)
            raw_records.append(self.payload[start : start + size].hex())
        result.value, result.raw_value = records, raw_records
        result.byte_range = [offset, offset + count * size]
        result.raw_hex = self.payload[offset : offset + count * size].hex()
        return result


__all__ = ["Extractor", "FieldResult", "FrameRejected", "LimitExceeded", "evaluate", "field_width"]
