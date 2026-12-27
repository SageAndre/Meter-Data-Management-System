"""Usage for a measurement point over a period (client view design v0.1 §6.1, §6.3).

Computed on demand from register readings, never stored as an editable value. Runs as mdms_app
inside a verified session, so row-level security limits it to the caller's organization.

Rules, in order:

1. Each current installation at the point that overlaps the period is a segment. A replacement
   splits the period; readings of two different meters are never subtracted from each other.
2. Only readings inside an installation's definite span ``[installed_latest, removed_earliest)``
   are used (v0.3.1: readings inside uncertainty never get definite attribution). Rejected
   readings are never used; suspect ones follow the ``include_suspect`` policy (CV-Q1).
   Readings placed by a fallback time (not the meter clock) are used and marked.
3. Boundary values (CV-P5): the reading nearest the boundary within ``boundary_tolerance``;
   otherwise linear interpolation between the readings either side; otherwise the segment is
   ``open`` on that side and its usage is a lower bound.
4. Register values are unwrapped across rollovers. A decrease is a rollover only when the
   register has a ``rollover_value`` and the implied consumption is under half of it; any other
   decrease flags ``register_decreased`` and the segment is excluded from the total.
5. Multipliers apply exactly; units convert with exact factors from ``catalog.unit_conversion``.
   A unit with no factor is refused, never approximated.
6. Arithmetic is exact (``Fraction``). A result that is not a finite decimal of at most nine
   places (possible only after interpolation) is reported as an exact fraction, with no decimal
   value and the ``inexact_decimal`` flag: nothing is rounded (DF-A1).

Screens work out many usages at once: every meter of a client, or every day of a month. ``Evidence`` reads what
they need together (installations, registers and readings), so the number of queries doesn't grow with the
number of meters or days. The rules above are the same with or without it.

Nothing here knows any manufacturer, meter model or client type.
"""

from __future__ import annotations

import datetime as dt
import re
from bisect import bisect_left
from dataclasses import dataclass, field
from decimal import Decimal
from fractions import Fraction
from typing import Any

DEFAULT_MINIMUM_COVERAGE = Fraction(9, 10)   # policy key minimum_coverage; implementation default
SEARCH_BEYOND_PERIOD = dt.timedelta(days=40)  # how far outside a segment to look for boundary readings
MAX_SCALE = 9

FLAG_ORDER = (
    "clock_fallback", "suspect_input", "interpolated", "open_boundary", "rollover", "replacement",
    "unit_converted", "installation_uncertain", "register_decreased", "conflicting_readings",
    "unit_not_convertible", "register_ambiguous", "multiplier_changed", "coverage_below_policy",
    "no_installation", "inexact_decimal",
)


@dataclass
class Segment:
    installation_id: Any
    meter_id: Any
    start: dt.datetime
    end: dt.datetime
    start_method: str | None = None   # nearest | interpolated | open
    end_method: str | None = None
    value: Fraction | None = None     # in the requested unit; None when excluded or no readings
    readings_used: int = 0
    covered: dt.timedelta = dt.timedelta(0)
    flags: set[str] = field(default_factory=set)


@dataclass
class Usage:
    measurement_point_id: Any
    start: dt.datetime
    end: dt.datetime
    unit: str
    value: Fraction | None
    status: str                       # complete | complete_with_flags | partial | insufficient
    coverage: Fraction
    readings_used: int
    flags: list[str]
    segments: list[Segment]
    policy: dict

    @property
    def is_lower_bound(self) -> bool:
        return "open_boundary" in self.flags or any(s.value is None for s in self.segments)

    @property
    def value_decimal(self) -> str | None:
        return fraction_to_decimal(self.value)

    @property
    def approximate(self) -> str | None:
        """For screens only: the value to three places when it has no exact decimal. Never stored or added up."""
        return approximate(self.value) if self.value_decimal is None else None

    def as_dict(self) -> dict:
        return {
            "measurement_point_id": str(self.measurement_point_id), "start": self.start.isoformat(),
            "end": self.end.isoformat(), "unit": self.unit, "value": self.value_decimal,
            "value_fraction": None if self.value is None else f"{self.value.numerator}/{self.value.denominator}",
            "lower_bound": self.is_lower_bound, "status": self.status, "coverage": fraction_to_decimal(self.coverage)
            or str(self.coverage), "readings_used": self.readings_used, "flags": self.flags,
            "segments": [{"installation_id": str(s.installation_id), "meter_id": str(s.meter_id),
                          "start": s.start.isoformat(), "end": s.end.isoformat(), "start_method": s.start_method,
                          "end_method": s.end_method, "value": fraction_to_decimal(s.value),
                          "readings_used": s.readings_used, "flags": sorted(s.flags)} for s in self.segments],
        }


def fraction_to_decimal(x: Fraction | None) -> str | None:
    """The exact decimal text of x, or None if x has no finite decimal of at most MAX_SCALE places."""
    if x is None:
        return None
    d = x.denominator
    twos = fives = 0
    while d % 2 == 0:
        d //= 2
        twos += 1
    while d % 5 == 0:
        d //= 5
        fives += 1
    if d != 1 or max(twos, fives) > MAX_SCALE:
        return None
    scale = max(twos, fives)
    q = Decimal(x.numerator * (10 ** scale) // x.denominator).scaleb(-scale)
    text = format(q.normalize(), "f")
    return text


def approximate(x: Fraction | None) -> str | None:
    return None if x is None else format(Decimal(round(x * 1000)) / 1000, "f")


def _duration(text: str | None, default: dt.timedelta) -> dt.timedelta:
    """ISO-8601 durations of the form PnDTnHnMnS used in policies."""
    if not text:
        return default
    m = re.fullmatch(r"P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?", text)
    if not m or not any(m.groups()):
        raise ValueError(f"unsupported duration {text!r}")
    d, h, mi, s = (int(g or 0) for g in m.groups())
    return dt.timedelta(days=d, hours=h, minutes=mi, seconds=s)


def _conversion(conn, cache: dict, from_unit: str, to_unit: str) -> Fraction | None:
    if from_unit == to_unit:
        return Fraction(1)
    key = (from_unit, to_unit)
    if key not in cache:
        rows = conn.execute(
            "SELECT factor::text AS f FROM catalog.unit_conversion WHERE from_unit = %s AND to_unit = %s "
            "ORDER BY organization_id NULLS LAST", key).fetchall()
        cache[key] = Fraction(Decimal(rows[0]["f"])) if rows else None
    return cache[key]


def _boundary(points, t, tolerance):
    """(value, method, used_times) for boundary t from unwrapped (time, value) points."""
    if not points:
        return None, "open", []
    near = min(points, key=lambda p: abs(p[0] - t))
    if abs(near[0] - t) <= tolerance:
        return near[1], "nearest", [near[0]]
    before = [p for p in points if p[0] < t]
    after = [p for p in points if p[0] > t]
    if before and after:
        (t0, v0), (t1, v1) = before[-1], after[0]
        frac = Fraction(_us(t - t0), _us(t1 - t0))
        return v0 + (v1 - v0) * frac, "interpolated", [t0, t1]
    return None, "open", []


def _us(delta: dt.timedelta) -> int:
    return (delta.days * 86400 + delta.seconds) * 1_000_000 + delta.microseconds


def _covered(times, start, end, tolerance) -> dt.timedelta:
    """Time in [start, end) lying between consecutive readings no further apart than tolerance."""
    total = dt.timedelta(0)
    for a, b in zip(times, times[1:]):
        if b - a <= tolerance:
            lo, hi = max(a, start), min(b, end)
            if hi > lo:
                total += hi - lo
    return total


def _overlaps(period, start: dt.datetime, end: dt.datetime) -> bool:
    """Whether a half-open period (as every one stored here is) shares time with [start, end)."""
    return (period.lower is None or period.lower < end) and (period.upper is None or period.upper > start)


class Evidence:
    """What usage is worked out from, for some measurement points between two times, read in one go: the
    installations, the forward registers of their meters, and the register readings in the period and
    ``SEARCH_BEYOND_PERIOD`` either side. It decides nothing; ``usage`` applies the rules."""

    def __init__(self, conn, measurement_point_ids, start: dt.datetime, end: dt.datetime):
        self.conn, self.points, self.start, self.end = conn, set(measurement_point_ids), start, end
        self.conversions: dict = {}
        self._policies: dict = {}
        self._installations: dict = {}
        self._registers: dict = {}
        self._readings: dict = {}
        for r in conn.execute(
                "SELECT p.measurement_point_id, i.id, i.meter_id, i.installed_earliest, i.installed_latest, i.removed_earliest, "
                "i.removed_latest, i.occupancy FROM client.meter_installation i JOIN client.meter_position p ON p.id = i.meter_position_id "
                "WHERE p.measurement_point_id = ANY(%s) AND i.superseded_by IS NULL "
                "AND i.occupancy && tstzrange(%s, %s, '[)') ORDER BY i.installed_earliest",
                (list(self.points), start, end)):
            self._installations.setdefault(r["measurement_point_id"], []).append(r)
        meters = list({i["meter_id"] for rows in self._installations.values() for i in rows})
        if not meters:
            return
        for r in conn.execute(
                "SELECT mr.id, mr.meter_id, mr.valid_during, mr.multiplier::text AS multiplier, mmr.id AS model_register_id, mmr.unit, "
                "mmr.rollover_value::text AS rollover FROM registry.meter_register mr "
                "JOIN catalog.meter_model_register mmr ON mmr.id = mr.meter_model_register_id "
                "WHERE mr.meter_id = ANY(%s) AND mmr.flow_direction = 'forward' "
                "AND mr.valid_during && tstzrange(%s, %s, '[)')", (meters, start, end)):
            self._registers.setdefault(r["meter_id"], []).append(r)
        registers = [r["id"] for rows in self._registers.values() for r in rows]
        for r in conn.execute(
                "SELECT meter_id, meter_register_id, measured_at, value::text AS value, unit, quality_status, measured_at_basis "
                "FROM observation.meter_reading WHERE meter_id = ANY(%s) AND meter_register_id = ANY(%s) "
                "AND superseded_by IS NULL AND quality_status <> 'rejected' "
                "AND measured_at >= %s AND measured_at < %s ORDER BY measured_at, received_at",
                (meters, registers, start - SEARCH_BEYOND_PERIOD, end + SEARCH_BEYOND_PERIOD)):
            r["value"] = Fraction(Decimal(r["value"]))
            self._readings.setdefault(r["meter_id"], []).append(r)

    def covers(self, measurement_point_id, start: dt.datetime, end: dt.datetime) -> bool:
        return measurement_point_id in self.points and self.start <= start and end <= self.end

    def policy(self, at: dt.datetime) -> dict:
        if at not in self._policies:
            self._policies[at] = self.conn.execute("SELECT client.policy_parameters('usage', %s) AS p", (at,)).fetchone()["p"]
        return self._policies[at]

    def installations(self, measurement_point_id, start: dt.datetime, end: dt.datetime) -> list[dict]:
        return [i for i in self._installations.get(measurement_point_id, []) if _overlaps(i["occupancy"], start, end)]

    def registers(self, meter_id, start: dt.datetime, end: dt.datetime) -> list[dict]:
        return [r for r in self._registers.get(meter_id, []) if _overlaps(r["valid_during"], start, end)]

    def readings(self, meter_id, registers: list[dict], start: dt.datetime, end: dt.datetime) -> list[dict]:
        rows, ids = self._readings.get(meter_id, []), {r["id"] for r in registers}
        at = lambda r: r["measured_at"]  # noqa: E731
        return [r for r in rows[bisect_left(rows, start, key=at):bisect_left(rows, end, key=at)] if r["meter_register_id"] in ids]


def usage(conn, measurement_point_id, start: dt.datetime, end: dt.datetime, unit: str = "m3",
          evidence: Evidence | None = None) -> Usage:
    """Usage at one point over [start, end). Give ``evidence`` when working out several: it must cover them all."""
    if not (start.tzinfo and end.tzinfo) or end <= start:
        raise ValueError("start and end must be aware datetimes with start < end")
    if evidence is None:
        evidence = Evidence(conn, [measurement_point_id], start, end)
    elif not evidence.covers(measurement_point_id, start, end):
        raise ValueError("the evidence given was not read for this point and period")
    policy = evidence.policy(end)
    include_suspect = bool(policy.get("include_suspect", True))
    boundary_tol = _duration(policy.get("boundary_tolerance"), dt.timedelta(hours=2))
    gap_tol = _duration(policy.get("missing_uplink_tolerance"), dt.timedelta(hours=26))
    min_cov = Fraction(Decimal(str(policy["minimum_coverage"]))) if "minimum_coverage" in policy else DEFAULT_MINIMUM_COVERAGE
    installations = evidence.installations(measurement_point_id, start, end)

    flags: set[str] = set()
    segments: list[Segment] = []
    if not installations:
        flags.add("no_installation")
    if len(installations) > 1:
        flags.add("replacement")

    for inst in installations:
        seg = Segment(inst["id"], inst["meter_id"], max(start, inst["installed_latest"]),
                      min(end, inst["removed_earliest"] or end))
        if inst["installed_earliest"] < inst["installed_latest"] and inst["installed_latest"] > start:
            seg.flags.add("installation_uncertain")
        if inst["removed_earliest"] and inst["removed_earliest"] < inst["removed_latest"] and inst["removed_earliest"] < end:
            seg.flags.add("installation_uncertain")
        segments.append(seg)
        if seg.end <= seg.start:
            continue
        _segment_usage(evidence, seg, inst, unit, include_suspect, boundary_tol, gap_tol)

    covered = sum((s.covered for s in segments), dt.timedelta(0))
    coverage = Fraction(_us(covered), _us(end - start))
    for s in segments:
        flags |= s.flags
    valued = [s for s in segments if s.value is not None]
    value = sum((s.value for s in valued), Fraction(0)) if valued else None
    if value is not None and fraction_to_decimal(value) is None:
        flags.add("inexact_decimal")
    if coverage < min_cov:
        flags.add("coverage_below_policy")

    if value is None:
        status = "insufficient"
    elif ("open_boundary" in flags or "coverage_below_policy" in flags or len(valued) < len(segments)
          or "no_installation" in flags):
        status = "partial"
    elif flags:
        status = "complete_with_flags"
    else:
        status = "complete"
    ordered = [f for f in FLAG_ORDER if f in flags] + sorted(flags - set(FLAG_ORDER))
    return Usage(measurement_point_id, start, end, unit, value, status, coverage,
                 sum(s.readings_used for s in segments), ordered, segments, policy)


def _segment_usage(evidence: Evidence, seg: Segment, inst, unit, include_suspect, boundary_tol, gap_tol) -> None:
    conn, conv_cache = evidence.conn, evidence.conversions
    registers = evidence.registers(inst["meter_id"], seg.start, seg.end)
    if not registers or len({r["model_register_id"] for r in registers}) != 1:
        seg.flags.add("register_ambiguous")
        return
    if len({r["multiplier"] for r in registers}) != 1:
        seg.flags.add("multiplier_changed")
        return
    reg = registers[0]
    multiplier = Fraction(Decimal(reg["multiplier"]))
    rollover = Fraction(Decimal(reg["rollover"])) if reg["rollover"] is not None else None
    to_target = _conversion(conn, conv_cache, reg["unit"], unit)
    if to_target is None:
        seg.flags.add("unit_not_convertible")
        return
    if reg["unit"] != unit:
        seg.flags.add("unit_converted")

    lo = max(inst["installed_latest"], seg.start - SEARCH_BEYOND_PERIOD)
    hi = min(inst["removed_earliest"] or dt.datetime.max.replace(tzinfo=dt.timezone.utc), seg.end + SEARCH_BEYOND_PERIOD)
    rows = evidence.readings(inst["meter_id"], registers, lo, hi)

    # One value per instant (repeats of the same measurement carry the same value).
    points: list[tuple[dt.datetime, Fraction, dict]] = []
    for r in rows:
        if r["quality_status"] == "suspect" and not include_suspect:
            continue
        to_reg = _conversion(conn, conv_cache, r["unit"], reg["unit"])
        if to_reg is None:
            seg.flags.add("unit_not_convertible")
            return
        v = r["value"] * to_reg
        if points and points[-1][0] == r["measured_at"]:
            if points[-1][1] != v:
                seg.flags.add("conflicting_readings")
                return
            continue
        points.append((r["measured_at"], v, r))

    # Unwrap rollovers; an unexplained decrease anywhere in the used range excludes the segment.
    unwrapped: list[tuple[dt.datetime, Fraction]] = []
    offset = Fraction(0)
    decreases: list[dt.datetime] = []
    for i, (t, v, _) in enumerate(points):
        if i and v < points[i - 1][1]:
            step = rollover - points[i - 1][1] + v if rollover is not None else None
            if step is not None and 0 <= step < rollover / 2:
                offset += rollover
                if points[i - 1][0] < seg.end and t > seg.start:
                    seg.flags.add("rollover")
            else:
                decreases.append(t)
        unwrapped.append((t, v + offset))

    if not unwrapped:
        return
    v_start, seg.start_method, used_s = _boundary(unwrapped, seg.start, boundary_tol)
    v_end, seg.end_method, used_e = _boundary(unwrapped, seg.end, boundary_tol)
    inside = [(t, v) for t, v in unwrapped if seg.start <= t <= seg.end]
    if seg.start_method == "open":
        if not inside:
            return
        v_start, first_t = inside[0][1], inside[0][0]
        seg.flags.add("open_boundary")
    else:
        first_t = min(used_s)
    if seg.end_method == "open":
        if not inside:
            return
        v_end, last_t = inside[-1][1], inside[-1][0]
        seg.flags.add("open_boundary")
    else:
        last_t = max(used_e)
    if "interpolated" in (seg.start_method, seg.end_method):
        seg.flags.add("interpolated")

    used = [(t, v, r) for t, v, r in points if first_t <= t <= last_t]
    seg.readings_used = len(used)
    if any(first_t < t <= last_t for t in decreases):
        seg.flags.add("register_decreased")
        return
    if any(r["measured_at_basis"] != "meter_clock" for _, _, r in used):
        seg.flags.add("clock_fallback")
    if any(r["quality_status"] == "suspect" for _, _, r in used):
        seg.flags.add("suspect_input")

    times = [t for t, _, _ in used]
    if seg.start_method == "nearest" and times and times[0] > seg.start:
        times = [seg.start] + times
    if seg.end_method == "nearest" and times and times[-1] < seg.end:
        times = times + [seg.end]
    seg.covered = _covered(times, seg.start, seg.end, gap_tol)
    seg.value = (v_end - v_start) * multiplier * to_target


def meter_summary_with_usage(conn, customer_id, unit: str = "m3", now: dt.datetime | None = None) -> list[dict]:
    """The client's meter summary rows, each with usage today and month to date (D-41): calendar
    boundaries in the organization's time zone, which is never used for meter clocks."""
    from zoneinfo import ZoneInfo

    now = now or conn.execute("SELECT now() AS n").fetchone()["n"]
    tz = ZoneInfo(conn.execute("SELECT default_time_zone FROM tenancy.organization").fetchone()["default_time_zone"])
    local = now.astimezone(tz)
    today = local.replace(hour=0, minute=0, second=0, microsecond=0)
    month = today.replace(day=1)
    rows = conn.execute("SELECT * FROM client.meter_summary WHERE customer_id = %s ORDER BY site_name, measurement_point_name",
                        (customer_id,)).fetchall()
    evidence = Evidence(conn, {r["measurement_point_id"] for r in rows}, month, now) if month < now else None
    out = []
    for r in rows:
        r = dict(r)
        for key, start in (("usage_today", today), ("usage_month_to_date", month)):
            r[key] = usage(conn, r["measurement_point_id"], start, now, unit, evidence).as_dict() if start < now else None
        out.append(r)
    return out
