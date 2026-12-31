"""Usage per hour for one meter, from two sources that are never mixed.

``reported``: hourly values the meter sent itself (``interval_series`` outputs of its decoder), read from the
decoded messages. They are placed on a day and hour only when the decoder definition says which period each value
covers (its ``interval`` anchor and order, DF-A3) and the meter's clock convention is known. Otherwise they are
given in the order the meter sent them, with no hour attached: an hour is never guessed.

``calculated``: the rise of the meter's register between hours, for meters that send readings often enough. The
register at a full hour is interpolated between the readings either side when they are at most ``MAX_GAP`` apart
(CV-P5); an hour without that has no value, and neither has one where the register fell.

Nothing here is stored, and nothing here feeds consumption: ``mdms.client.usage`` stays the only source for that.
"""

from __future__ import annotations

import datetime as dt
from bisect import bisect_left
from decimal import Decimal
from fractions import Fraction
from zoneinfo import ZoneInfo

from mdms.client.usage import _conversion, approximate, fraction_to_decimal
from mdms.decoding.timestamps import _fixed_offset, wall_to_utc
from mdms.intake.message_decoder import engine_convention

UTC = dt.timezone.utc
HOUR = dt.timedelta(hours=1)
MAX_GAP = dt.timedelta(hours=2)
_DURATION = {"PT15M": dt.timedelta(minutes=15), "PT30M": dt.timedelta(minutes=30), "PT1H": HOUR}


def local_midnight(day: dt.date, tz: ZoneInfo) -> dt.datetime:
    return dt.datetime.combine(day, dt.time(), tz).astimezone(UTC)


# -- where each value of a series belongs --------------------------------------------------------------------

def midnight_before(at: dt.datetime, convention: dict | None) -> dt.datetime | None:
    """The last midnight on the meter's own clock at or before ``at``; None when its clock convention isn't known."""
    kind = (convention or {}).get("kind")
    if kind not in ("utc", "fixed_offset", "named_zone"):
        return None
    zone = UTC if kind == "utc" else ZoneInfo(convention["value"]) if kind == "named_zone" else _fixed_offset(convention["value"])
    return wall_to_utc(dt.datetime.combine(at.astimezone(zone).date(), dt.time()), convention)[0]


def interval_ends(count: int, interval: dict, time: dict | None, midnight: dt.datetime | None) -> list[dt.datetime] | None:
    """When each value's period ends, in the order sent; None when the definition doesn't place them."""
    step = _DURATION.get(interval.get("duration"))
    anchor, latest_first = interval.get("anchor"), interval.get("order") == "latest_first"
    if step is None or not count or interval.get("evidence_basis") == "unverified":
        return None
    if anchor == "midnight_before_reception":            # the newest value ends at that midnight
        if midnight is None:
            return None
        newest = [midnight - step * i for i in range(count)]
        return newest if latest_first else newest[::-1]
    stamp = (time or {}).get("utc_candidate")
    if stamp is None or anchor not in ("first_element_ends_at_time", "last_element_ends_at_time"):
        return None
    at, sign = dt.datetime.fromisoformat(stamp.replace("Z", "+00:00")), -1 if latest_first else 1
    base = 0 if anchor == "first_element_ends_at_time" else count - 1
    return [at + step * sign * (i - base) for i in range(count)]


def reported(conn, meter_id, start: dt.datetime, end: dt.datetime) -> list[dict]:
    """The hourly series received from ``start`` until a day after ``end`` (they report what is past), newest
    first. A repeated reception of the same transmission is left out."""
    rows = conn.execute("""
        SELECT d.raw_message_id, d.raw_message_received_at AS received_at, r.meter_id, r.communication_device_id,
               coalesce(r.event_time, d.raw_message_received_at) AS sent_at, x.o AS series
          FROM ingest.message_resolution r
          JOIN decoding.decoded_message d ON d.raw_message_id = r.raw_message_id AND d.raw_message_received_at = r.raw_message_received_at
                                         AND d.is_current AND d.outcome IN ('decoded', 'decoded_with_warnings')
          CROSS JOIN LATERAL jsonb_array_elements(d.output -> 'observations') x(o)
         WHERE r.meter_id = %s AND r.superseded_by IS NULL AND x.o ->> 'kind' = 'interval_series'
           AND r.raw_message_received_at >= %s AND r.raw_message_received_at < %s
           AND NOT EXISTS (SELECT 1 FROM ingest.transmission_observation t
                            WHERE t.raw_message_id = r.raw_message_id AND t.raw_message_received_at = r.raw_message_received_at
                              AND t.superseded_by IS NULL AND NOT t.is_representative AND t.correlation_status IN ('confirmed', 'probable'))
         ORDER BY d.raw_message_received_at DESC, d.raw_message_id""", (meter_id, start, end + dt.timedelta(days=1))).fetchall()
    out, conventions = [], {}
    for r in rows:
        s, interval = r["series"], r["series"].get("interval") or {}
        midnight = None
        if interval.get("anchor") == "midnight_before_reception":
            key = (r["communication_device_id"], r["sent_at"].date())
            if key not in conventions:
                conventions[key] = engine_convention(conn.execute(
                    "SELECT * FROM catalog.resolve_clock_convention(tenancy.current_org(), 'meter', %s, %s, %s)",
                    (r["meter_id"], r["communication_device_id"], r["sent_at"])).fetchone())
            midnight = midnight_before(r["sent_at"], conventions[key])
        values = s["value"] if isinstance(s.get("value"), list) else []
        out.append({"raw_message_id": r["raw_message_id"], "received_at": r["received_at"], "values": values, "unit": s.get("unit"),
                    "duration": interval.get("duration"), "evidence_basis": s.get("evidence_basis"),
                    "ends": interval_ends(len(values), interval, s.get("time"), midnight)})
    return out


# -- from the register ------------------------------------------------------------------------------------------

def _at(points: list[tuple[dt.datetime, Fraction]], times: list[dt.datetime], t: dt.datetime) -> Fraction | None:
    i = bisect_left(times, t)
    if i < len(times) and times[i] == t:
        return points[i][1]
    if i == 0 or i == len(times) or times[i] - times[i - 1] > MAX_GAP or points[i][1] < points[i - 1][1]:
        return None
    (t0, v0), (t1, v1) = points[i - 1], points[i]
    return v0 + (v1 - v0) * Fraction((t - t0) // dt.timedelta(microseconds=1), (t1 - t0) // dt.timedelta(microseconds=1))


def calculated(conn, meter_id, start: dt.datetime, end: dt.datetime, unit: str = "m3") -> dict[dt.datetime, Fraction]:
    """Usage of each full hour from ``start`` that the register readings can show, by the hour's start."""
    registers = conn.execute("""
        SELECT mr.id, mr.multiplier::text AS multiplier, r.id AS model_register_id FROM registry.meter_register mr
          JOIN catalog.meter_model_register r ON r.id = mr.meter_model_register_id
         WHERE mr.meter_id = %s AND r.flow_direction = 'forward' AND mr.valid_during && tstzrange(%s, %s, '[)')""",
                             (meter_id, start, end)).fetchall()
    if len({r["model_register_id"] for r in registers}) != 1 or len({r["multiplier"] for r in registers}) != 1:
        return {}
    policy = conn.execute("SELECT client.policy_parameters('usage', %s) AS p", (end,)).fetchone()["p"]
    rows = conn.execute("""
        SELECT measured_at, value::text AS value, unit FROM observation.meter_reading
         WHERE meter_id = %s AND meter_register_id = ANY(%s) AND superseded_by IS NULL
           AND (quality_status = 'accepted' OR (%s AND quality_status = 'suspect'))
           AND measured_at >= %s AND measured_at <= %s ORDER BY measured_at, received_at""",
                        (meter_id, [r["id"] for r in registers], bool(policy.get("include_suspect", True)), start - MAX_GAP, end + MAX_GAP)).fetchall()
    cache: dict = {}
    points: dict[dt.datetime, Fraction] = {}
    for r in rows:
        factor = _conversion(conn, cache, r["unit"], unit)
        if factor is None:
            return {}
        points.setdefault(r["measured_at"], Fraction(Decimal(r["value"])) * factor * Fraction(Decimal(registers[0]["multiplier"])))
    line = list(points.items())
    times = [t for t, _ in line]
    falls = [times[i] for i in range(1, len(line)) if line[i][1] < line[i - 1][1]]
    out, hour = {}, start
    while hour + HOUR <= end:
        a, b = _at(line, times, hour), _at(line, times, hour + HOUR)
        i, j = bisect_left(times, hour), bisect_left(times, hour + HOUR)
        used = times[i if i < len(times) and times[i] == hour else max(i - 1, 0):j + 1]       # from the reading at or before the hour
        gap = any(y - x > MAX_GAP for x, y in zip(used, used[1:]))
        if a is not None and b is not None and not gap and not any(hour < f <= hour + HOUR for f in falls):
            out[hour] = b - a
        hour += HOUR
    return out


# -- one table of days and hours -----------------------------------------------------------------------------

def _grid(cells: dict[tuple[dt.date, int], list[Fraction | None]], days: list[dt.date]) -> list[dict]:
    out = []
    for d in days:
        hours = []
        for h in range(24):
            parts = cells.get((d, h)) or [None]
            v = None if None in parts else sum(parts, Fraction(0))
            hours.append(None if v is None else fraction_to_decimal(v) or approximate(v))
        out.append({"day": d, "hours": hours})
    return out


def hourly(conn, meter_id, first: dt.date, last: dt.date, tz: ZoneInfo, now: dt.datetime) -> dict:
    """The hours of the days ``first`` to ``last`` in the organization's time zone, per source."""
    days = [first + dt.timedelta(days=i) for i in range((last - first).days + 1)]
    start, end = local_midnight(first, tz), min(now, local_midnight(last + dt.timedelta(days=1), tz))

    def cell(period_start: dt.datetime) -> tuple[dt.date, int]:
        local = period_start.astimezone(tz)
        return local.date(), local.hour

    placed: dict[tuple[dt.date, int], dict[dt.datetime, tuple[Fraction, dt.timedelta]]] = {}
    unplaced, units, evidence = [], set(), set()
    for s in reported(conn, meter_id, start, end):
        if s["ends"] is None:
            if s["received_at"] < end:
                unplaced.append({k: s[k] for k in ("raw_message_id", "received_at", "values", "unit", "duration", "evidence_basis")})
            continue
        step = _DURATION[s["duration"]]
        for value, until in zip(s["values"], s["ends"]):
            begin = until - step
            if value is not None and start <= begin < end:
                placed.setdefault(cell(begin), {}).setdefault(begin, (Fraction(Decimal(str(value))), step))   # the newest report wins
                units.add(s["unit"])
                evidence.add(s["evidence_basis"])
    from_meter = None
    if placed and len(units) == 1:
        # An hour made of quarter-hours counts only when all of it was reported.
        whole = {k: [x for x, _ in v.values()] if sum((d for _, d in v.values()), dt.timedelta()) >= HOUR else [None] for k, v in placed.items()}
        from_meter = {"unit": units.pop(), "evidence": sorted(e for e in evidence if e), "days": _grid(whole, days)}
    cells: dict[tuple[dt.date, int], list[Fraction | None]] = {}
    known = calculated(conn, meter_id, start, end)
    if known:
        hour = start
        while hour + HOUR <= end:                       # an hour that occurs twice (clocks going back) needs both
            cells.setdefault(cell(hour), []).append(known.get(hour))
            hour += HOUR
    return {"first": first, "last": last, "reported": from_meter, "unplaced": unplaced,
            "calculated": {"unit": "m3", "days": _grid(cells, days)} if known else None}
