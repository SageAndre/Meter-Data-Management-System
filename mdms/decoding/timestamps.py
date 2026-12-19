"""Timestamp normalization (spec layer 2b, §7.3). A separate, generic step after decoding.

It applies the configured clock convention to each extracted timestamp and records the UTC
candidate, conversion status, deviation from the reference time and quality flags. It never
edits the extracted value, and it never fixes an implausible clock: it flags it.

Clock conventions are configured per meter model, meter or communication device (D-35);
there is no universal zone. The clock check threshold is 48 hours (D-36).
"""

from __future__ import annotations

import copy
import datetime as dt
from dataclasses import dataclass
from typing import Callable, Mapping
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

UTC = dt.timezone.utc

ConventionResolver = Callable[[str], "Mapping | None"]


@dataclass(frozen=True)
class ClockPolicy:
    version: str = "clock_validity/v1"
    max_deviation: dt.timedelta = dt.timedelta(hours=48)  # D-36


DEFAULT_POLICY = ClockPolicy()


def parse_instant(text: str | None) -> dt.datetime | None:
    if not text:
        return None
    value = dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
    if value.tzinfo is None:
        raise ValueError(f"reference time without zone: {text}")
    return value.astimezone(UTC)


def format_instant(value: dt.datetime | None) -> str | None:
    if value is None:
        return None
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _fixed_offset(text: str) -> dt.timezone:
    sign = -1 if text.startswith("-") else 1
    hours, minutes = text.lstrip("+-").split(":")
    return dt.timezone(sign * dt.timedelta(hours=int(hours), minutes=int(minutes)))


def wall_to_utc(wall: dt.datetime, convention: Mapping | None) -> tuple[dt.datetime | None, str]:
    """Convert a naive wall-clock time. Returns (utc or None, conversion_status)."""
    kind = (convention or {}).get("kind", "unknown_unverified")
    if kind == "utc":
        return wall.replace(tzinfo=UTC), "converted"
    if kind == "fixed_offset":
        return wall.replace(tzinfo=_fixed_offset(convention["value"])).astimezone(UTC), "converted"
    if kind == "named_zone":
        try:
            zone = ZoneInfo(convention["value"])
        except (ZoneInfoNotFoundError, ValueError):
            return None, "convention_unknown"
        early = wall.replace(tzinfo=zone, fold=0).astimezone(UTC)
        late = wall.replace(tzinfo=zone, fold=1).astimezone(UTC)
        if early.astimezone(zone).replace(tzinfo=None) != wall:
            return None, "nonexistent_local_time"
        if early != late:
            return None, "ambiguous_local_time"
        return early, "converted"
    return None, "convention_unknown"


def _resolver(conventions: ConventionResolver | Mapping | None) -> ConventionResolver:
    if conventions is None:
        return lambda source: None
    if callable(conventions):
        return conventions
    return lambda source: conventions.get(source)


def _deviation_seconds(candidate: dt.datetime, reference: dt.datetime) -> float | int:
    micros = (candidate - reference) // dt.timedelta(microseconds=1)
    whole, rest = divmod(abs(micros), 1_000_000)
    value = whole + rest / 1_000_000 if rest else whole
    return -value if micros < 0 else value


def normalize(
    decoded: dict,
    *,
    conventions: ConventionResolver | Mapping | None,
    reference_time: str | None,
    policy: ClockPolicy = DEFAULT_POLICY,
) -> dict:
    """Return a copy of a decoded output with every timestamp's normalization block filled
    and observation times given their UTC candidates.

    conventions maps a clock source ('meter', 'communication_device') to its configured
    convention, for example {"kind": "fixed_offset", "value": "+02:00", "source": "...",
    "basis": "inferred"}. reference_time is the earliest gateway time, else the received time.
    """
    out = copy.deepcopy(decoded)
    resolve = _resolver(conventions)
    reference = parse_instant(reference_time)
    applied: dict[str, tuple[dt.datetime | None, str, Mapping | None]] = {}

    for ts in out.get("timestamps", []):
        flags: list[str] = []
        wall = dt.datetime.fromisoformat(ts["parsed_wall_clock"])
        if ts["semantics"] == "utc_instant":
            convention = {"kind": "utc", "source": "definition semantics utc_instant"}
            candidate, status = wall.replace(tzinfo=UTC), "converted"
        elif ts["semantics"] == "unknown":
            convention = {"kind": "unknown", "source": "definition semantics unknown"}
            candidate, status = None, "convention_unknown"
        else:
            # The resolver decides what applies to each clock source, including 'unknown'
            # (the configuration may give one convention for a payload whatever sets its clock).
            convention = resolve(ts["clock_source"])
            candidate, status = wall_to_utc(wall, convention)
            if convention is None:
                convention = {"kind": "unknown_unverified", "source": "no convention configured"}
        if status == "convention_unknown":
            flags.append("clock_convention_unknown")
        elif status != "converted":
            flags.append(status)
        deviation = None
        if candidate is not None:
            if reference is None:
                flags.append("reference_time_unavailable")
            else:
                deviation = _deviation_seconds(candidate, reference)
                if abs(candidate - reference) > policy.max_deviation:
                    flags.append("clock_deviation_exceeds_policy")
        ts["normalization"] = {
            "convention": dict(convention),
            "utc_candidate": format_instant(candidate),
            "conversion_status": status,
            "reference_time": format_instant(reference),
            "deviation_seconds": deviation,
            "quality_flags": flags,
            "policy_version": policy.version if candidate is not None else None,
        }
        applied[ts["field"]] = (candidate, status, convention)

    received = parse_instant(out.get("raw_message", {}).get("received_at"))
    by_field = {ts["field"]: ts for ts in out.get("timestamps", [])}
    for obs in out.get("observations", []):
        time = obs.get("time")
        if not time:
            continue
        basis = time["basis"]
        if basis == "reception":
            time["utc_candidate"] = format_instant(received)
            time["conversion_status"] = "converted" if received else "not_applicable"
        elif basis == "none" or time.get("timestamp_field") not in applied:
            time["utc_candidate"] = None
            time["conversion_status"] = "not_applicable"
        elif basis == "timestamp_field":
            candidate, status, _ = applied[time["timestamp_field"]]
            time["utc_candidate"] = format_instant(candidate)
            time["conversion_status"] = status
        else:  # derived_from_timestamp
            ts = by_field[time["timestamp_field"]]
            wall = dt.datetime.fromisoformat(ts["parsed_wall_clock"])
            if time.get("derivation") == "start_of_local_day":
                wall = wall.replace(hour=0, minute=0, second=0, microsecond=0)
            elif time.get("derivation") == "floor_hour":
                wall = wall.replace(minute=0, second=0, microsecond=0)
            _, status, convention = applied[time["timestamp_field"]]
            if status in ("converted", "ambiguous_local_time", "nonexistent_local_time"):
                candidate, status = (
                    (wall.replace(tzinfo=UTC), "converted")
                    if convention.get("kind") == "utc" else wall_to_utc(wall, convention)
                )
            else:
                candidate = None
            time["derived_wall_clock"] = wall.isoformat()
            time["utc_candidate"] = format_instant(candidate)
            time["conversion_status"] = status
    return out
