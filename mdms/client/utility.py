"""Usage at a measurement point from utility figures (client view design v0.1 §6.2, D-40).

Used for points whose meter is not on our network, typically the utility's supply meter. Figures are
entered by people from bills, manual readings or photographs; OCR suggestions are never used.

1. Billed volumes overlapping the period are used first. A bill period inside the requested period
   counts in full; one that crosses a boundary is prorated by time (exactly, marked ``prorated``) when
   the ``allow_proration`` policy permits (CV-Q2), otherwise it is left out and marked
   ``period_mismatch``.
2. Without billed volumes, the readings (billed or manual) nearest each boundary are subtracted. The
   actual reading dates are reported, and ``period_differs`` marks dates further from the boundaries
   than the usage ``boundary_tolerance``. A decrease is ``register_decreased`` (no value).
3. Figures not yet verified by a second person are used and marked ``unverified`` (a finalized
   reconciliation will require verification, CV-P4).
4. Units convert with exact factors only; arithmetic is exact (``Fraction``), never rounded.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from decimal import Decimal
from fractions import Fraction
from typing import Any

from mdms.client.usage import DEFAULT_MINIMUM_COVERAGE, _conversion, _duration, _us, fraction_to_decimal


@dataclass
class UtilityUsage:
    measurement_point_id: Any
    start: dt.datetime
    end: dt.datetime
    unit: str
    value: Fraction | None
    status: str
    coverage: Fraction
    method: str | None                 # billed_volume | readings
    actual_start: dt.datetime | None = None
    actual_end: dt.datetime | None = None
    figures_used: list = field(default_factory=list)
    flags: list[str] = field(default_factory=list)

    @property
    def value_decimal(self) -> str | None:
        return fraction_to_decimal(self.value)

    def as_dict(self) -> dict:
        return {"measurement_point_id": str(self.measurement_point_id), "start": self.start.isoformat(),
                "end": self.end.isoformat(), "unit": self.unit, "value": self.value_decimal,
                "value_fraction": None if self.value is None else f"{self.value.numerator}/{self.value.denominator}",
                "status": self.status, "coverage": fraction_to_decimal(self.coverage) or str(self.coverage),
                "method": self.method,
                "actual_start": self.actual_start.isoformat() if self.actual_start else None,
                "actual_end": self.actual_end.isoformat() if self.actual_end else None,
                "figures_used": [str(f) for f in self.figures_used], "flags": self.flags}


def utility_usage(conn, measurement_point_id, start: dt.datetime, end: dt.datetime, unit: str = "m3") -> UtilityUsage:
    if not (start.tzinfo and end.tzinfo) or end <= start:
        raise ValueError("start and end must be aware datetimes with start < end")
    rec = conn.execute("SELECT client.policy_parameters('reconciliation', %s) AS r, "
                       "client.policy_parameters('usage', %s) AS u", (end, end)).fetchone()
    allow_proration = bool(rec["r"].get("allow_proration", True))
    tolerance = _duration(rec["u"].get("boundary_tolerance"), dt.timedelta(hours=2))
    min_cov = (Fraction(Decimal(str(rec["u"]["minimum_coverage"]))) if "minimum_coverage" in rec["u"]
               else DEFAULT_MINIMUM_COVERAGE)
    cache: dict = {}
    flags: set[str] = set()
    total = _us(end - start)

    volumes = conn.execute(
        "SELECT id, value::text AS value, unit, lower(period) AS ps, upper(period) AS pe, status FROM client.utility_figure "
        "WHERE measurement_point_id = %s AND kind = 'billed_volume' AND status <> 'superseded' "
        "AND period && tstzrange(%s, %s, '[)') ORDER BY lower(period)", (measurement_point_id, start, end)).fetchall()
    if volumes:
        value, covered, used = Fraction(0), 0, []
        for f in volumes:
            factor = _conversion(conn, cache, f["unit"], unit)
            if factor is None:
                flags.add("unit_not_convertible")
                continue
            lo, hi = max(f["ps"], start), min(f["pe"], end)
            share = Fraction(_us(hi - lo), _us(f["pe"] - f["ps"]))
            if share != 1:
                if not allow_proration:
                    flags.add("period_mismatch")
                    continue
                flags.add("prorated")
            value += Fraction(Decimal(f["value"])) * factor * share
            covered += _us(hi - lo)
            used.append(f)
        if f_unverified(used):
            flags.add("unverified")
        if any(f["unit"] != unit for f in used):
            flags.add("unit_converted")
        coverage = Fraction(covered, total)
        return _finish(measurement_point_id, start, end, unit, value if used else None, coverage, min_cov,
                       "billed_volume", None, None, [f["id"] for f in used], flags)

    readings = conn.execute(
        "SELECT id, kind, value::text AS value, unit, reading_at, status FROM client.utility_figure "
        "WHERE measurement_point_id = %s AND kind IN ('billed_reading','manual_reading') AND status <> 'superseded' "
        "ORDER BY reading_at", (measurement_point_id,)).fetchall()
    if len(readings) < 2:
        return _finish(measurement_point_id, start, end, unit, None, Fraction(0), min_cov, None, None, None, [], flags)
    first = min(readings, key=lambda r: abs(r["reading_at"] - start))
    last = min(readings, key=lambda r: abs(r["reading_at"] - end))
    if first["reading_at"] >= last["reading_at"]:
        return _finish(measurement_point_id, start, end, unit, None, Fraction(0), min_cov, "readings", None, None, [], flags)
    values = []
    for r in (first, last):
        factor = _conversion(conn, cache, r["unit"], unit)
        if factor is None:
            flags.add("unit_not_convertible")
            return _finish(measurement_point_id, start, end, unit, None, Fraction(0), min_cov, "readings", None, None, [], flags)
        if r["unit"] != unit:
            flags.add("unit_converted")
        values.append(Fraction(Decimal(r["value"])) * factor)
    if any(r["kind"] == "manual_reading" for r in (first, last)):
        flags.add("manual_reading")
    if f_unverified((first, last)):
        flags.add("unverified")
    a, b = first["reading_at"], last["reading_at"]
    if abs(a - start) > tolerance or abs(b - end) > tolerance:
        flags.add("period_differs")
    overlap = max(dt.timedelta(0), min(b, end) - max(a, start))
    coverage = Fraction(_us(overlap), total)
    value = values[1] - values[0]
    if value < 0:
        flags.add("register_decreased")
        value = None
    return _finish(measurement_point_id, start, end, unit, value, coverage, min_cov, "readings", a, b,
                   [first["id"], last["id"]], flags)


def f_unverified(figures) -> bool:
    return any(f["status"] != "verified" for f in figures)


def _finish(point, start, end, unit, value, coverage, min_cov, method, a, b, used, flags) -> UtilityUsage:
    if value is not None and fraction_to_decimal(value) is None:
        flags.add("inexact_decimal")
    if coverage < min_cov:
        flags.add("coverage_below_policy")
    if value is None:
        status = "insufficient"
    elif {"coverage_below_policy", "period_mismatch", "period_differs"} & flags:
        status = "partial"
    elif flags:
        status = "complete_with_flags"
    else:
        status = "complete"
    return UtilityUsage(point, start, end, unit, value, status, coverage, method, a, b, used, sorted(flags))
