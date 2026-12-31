"""Readings & Consumption (R1): consumption per measurement point over a period, and the readings behind it.

Consumption is calculated on demand by `mdms.client.usage`; nothing here stores or estimates a value. There is
deliberately no grand total: a bulk meter and the meters it feeds measure the same water twice.
Periods are calendar days in the organization's time zone.
"""

from __future__ import annotations

import datetime as dt
import uuid
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query

from mdms.api.deps import tenant_tx
from mdms.client.usage import UsageCalculator, approximate

router = APIRouter(prefix="/api", tags=["readings and consumption"])

MAX_DAYS = 366
SERIES_DAYS = 92      # a daily series is one calculation per day
PAGE = 25


def _period(conn, first: dt.date | None, last: dt.date | None, default_days: int | None = None):
    """(first, last, start, end) for calendar days `first` to `last` inclusive; the end is never in the future.
    By default the month so far, or the last `default_days` days."""
    tz = ZoneInfo(conn.execute("SELECT default_time_zone AS tz FROM tenancy.organization "
                               "WHERE id = tenancy.current_org()").fetchone()["tz"])
    now = conn.execute("SELECT now() AS n").fetchone()["n"]
    today = now.astimezone(tz).date()
    last = last or today
    first = first or (last - dt.timedelta(days=default_days - 1) if default_days else last.replace(day=1))
    if first > last or first > today:
        raise HTTPException(status_code=422, detail="period_invalid")
    if (last - first).days >= MAX_DAYS:
        raise HTTPException(status_code=422, detail="period_too_long")
    midnight = lambda d: dt.datetime.combine(d, dt.time(), tz)  # noqa: E731
    return first, last, midnight(first), min(now, midnight(last + dt.timedelta(days=1))), midnight


def _value(u) -> dict:
    d = u.as_dict()
    return {**{k: d[k] for k in ("value", "unit", "status", "lower_bound", "coverage", "flags", "readings_used")},
            "approximate": u.approximate}


# The points with a meter in the period, with the customer who held the site last in it.
_POINTS = """
    SELECT DISTINCT ON (a.measurement_point_id) a.measurement_point_id AS id, mp.name, mp.purpose, mp.is_third_party,
           s.id AS site_id, s.name AS site, c.id AS client_id, c.name AS client
      FROM client.meter_assignment a
      JOIN client.measurement_point mp ON mp.id = a.measurement_point_id
      JOIN client.site s ON s.id = a.site_id
      JOIN client.customer c ON c.id = a.customer_id
     WHERE a.possible_during && tstzrange(%(start)s, %(end)s) AND a.site_owned_during && tstzrange(%(start)s, %(end)s)
"""


@router.get("/consumption")
def consumption(conn=Depends(tenant_tx), first: dt.date | None = None, last: dt.date | None = None,
                client_id: uuid.UUID | None = None, q: str | None = Query(None, max_length=200),
                page: int = Query(1, ge=1)) -> dict:
    """Consumption of each measurement point in the period, beside the same length of time just before it."""
    first, last, start, end, _ = _period(conn, first, last)
    p = {"start": start, "end": end, "client": client_id, "q": f"%{q.strip()}%" if q and q.strip() else None,
         "limit": PAGE, "skip": (page - 1) * PAGE}
    rows = conn.execute(f"""
        SELECT p.*, count(*) OVER () AS total FROM (
          {_POINTS} AND (%(client)s::uuid IS NULL OR a.customer_id = %(client)s)
          ORDER BY a.measurement_point_id, lower(a.site_owned_during) DESC, a.customer_id) p
         WHERE %(q)s::text IS NULL OR concat_ws(' ', p.name, p.site, p.client) ILIKE %(q)s
            OR EXISTS (SELECT 1 FROM client.meter_assignment x JOIN registry.meter_custody cu ON cu.meter_id = x.meter_id
                        WHERE x.measurement_point_id = p.id AND x.possible_during && tstzrange(%(start)s, %(end)s)
                          AND cu.valid_during && tstzrange(%(start)s, %(end)s) AND cu.meter_number ILIKE %(q)s)
         ORDER BY p.client, p.site, p.name, p.id LIMIT %(limit)s OFFSET %(skip)s""", p).fetchall()
    before = start - (end - start)
    worked_out = iter(UsageCalculator(conn).calculate([(r["id"], *period) for r in rows for period in ((start, end), (before, start))]))
    points = []
    for r in rows:
        r = dict(r)
        total = r.pop("total")
        points.append({**r, "usage": _value(next(worked_out)), "previous": _value(next(worked_out))})
    return {"first": first, "last": last, "start": start, "end": end, "previous_start": before, "points": points,
            "total": total if rows else 0, "page": page, "page_size": PAGE}


@router.get("/consumption/{point_id}")
def point_consumption(point_id: uuid.UUID, conn=Depends(tenant_tx), first: dt.date | None = None,
                      last: dt.date | None = None) -> dict:
    """One measurement point: its consumption, how it was worked out per meter, and each day of the period."""
    first, last, start, end, midnight = _period(conn, first, last)
    point = conn.execute(f"{_POINTS} AND a.measurement_point_id = %(id)s "
                         "ORDER BY a.measurement_point_id, lower(a.site_owned_during) DESC, a.customer_id",
                         {"start": start, "end": end, "id": point_id}).fetchone()
    if not point:
        raise HTTPException(status_code=404, detail="not_found")
    days = []
    if (last - first).days < SERIES_DAYS:
        day = first
        while midnight(day) < end:
            days.append((day, min(end, midnight(day + dt.timedelta(days=1)))))
            day += dt.timedelta(days=1)
    u, *each_day = UsageCalculator(conn).calculate(
        [(point_id, start, end)] + [(point_id, midnight(day), stop) for day, stop in days])
    numbers = {r["meter_id"]: r["meter_number"] for r in conn.execute(
        "SELECT DISTINCT ON (meter_id) meter_id, meter_number FROM registry.meter_custody WHERE meter_id = ANY(%s) "
        "ORDER BY meter_id, lower(valid_during) DESC", ([s.meter_id for s in u.segments],))}
    segments = [{**d, "meter_number": numbers.get(s.meter_id), "approximate": approximate(s.value) if d["value"] is None else None}
                for s, d in zip(u.segments, u.as_dict()["segments"])]
    daily = None
    if (last - first).days < SERIES_DAYS:
        daily = [{"day": day, "partial_day": stop < midnight(day + dt.timedelta(days=1)), **_value(d)}
                 for (day, stop), d in zip(days, each_day)]
    return {"point": point, "first": first, "last": last, "start": start, "end": end, "usage": _value(u),
            "segments": segments, "daily": daily}


@router.get("/readings")
def readings(conn=Depends(tenant_tx), first: dt.date | None = None, last: dt.date | None = None,
             client_id: uuid.UUID | None = None, q: str | None = Query(None, max_length=200),
             quality: str | None = Query(None, pattern="^(accepted|suspect|rejected)$"),
             before: str | None = Query(None, description="cursor from the previous page"),
             limit: int = Query(50, ge=1, le=200)) -> dict:
    """Register readings by the time they were measured, newest first, whatever their quality. The customer is
    the one the meter was definitely installed at when it measured; none when that is uncertain."""
    first, last, start, end, midnight = _period(conn, first, last, default_days=7)
    p = {"start": start, "end": midnight(last + dt.timedelta(days=1)), "client": client_id, "quality": quality,
         "q": f"%{q.strip()}%" if q and q.strip() else None, "limit": limit + 1, "b_ts": None, "b_id": None}
    if before:
        try:
            ts, rid = before.split("|", 1)
            p["b_ts"], p["b_id"] = dt.datetime.fromisoformat(ts), uuid.UUID(rid)
        except ValueError:
            raise HTTPException(status_code=422, detail="invalid_cursor") from None
    rows = conn.execute("""
        SELECT r.id, r.measured_at, r.measured_at_basis, r.clock_quality, r.received_at, r.value::text AS value, r.unit,
               r.quality_status, r.meter_id, cu.meter_number, m.manufacturer_serial_as_printed AS serial,
               mmr.register_code AS register, d.raw_message_id, a.customer_id AS client_id, a.client, a.site, a.point
          FROM observation.meter_reading r
          JOIN registry.meter m ON m.id = r.meter_id
          JOIN registry.meter_register mr ON mr.id = r.meter_register_id
          JOIN catalog.meter_model_register mmr ON mmr.id = mr.meter_model_register_id
          JOIN decoding.decoded_message d ON d.id = r.decoded_message_id AND d.raw_message_received_at = r.decoded_received_at
          LEFT JOIN registry.meter_custody cu ON cu.meter_id = r.meter_id AND cu.valid_during @> r.received_at
          LEFT JOIN LATERAL (
            SELECT x.customer_id, c.name AS client, s.name AS site, mp.name AS point
              FROM client.meter_assignment x JOIN client.customer c ON c.id = x.customer_id JOIN client.site s ON s.id = x.site_id
              JOIN client.measurement_point mp ON mp.id = x.measurement_point_id
             WHERE x.meter_id = r.meter_id AND x.definite_during @> r.measured_at AND x.site_owned_during @> r.measured_at LIMIT 1) a ON true
         WHERE r.superseded_by IS NULL AND r.measured_at >= %(start)s AND r.measured_at < %(end)s
           AND (%(quality)s::text IS NULL OR r.quality_status = %(quality)s)
           AND (%(client)s::uuid IS NULL OR a.customer_id = %(client)s)
           AND (%(q)s::text IS NULL OR concat_ws(' ', cu.meter_number, m.manufacturer_serial_as_printed, a.client, a.site, a.point) ILIKE %(q)s)
           AND (%(b_ts)s::timestamptz IS NULL OR (r.measured_at, r.id) < (%(b_ts)s, %(b_id)s::uuid))
         ORDER BY r.measured_at DESC, r.id DESC LIMIT %(limit)s""", p).fetchall()
    more = len(rows) > limit
    rows = rows[:limit]
    return {"first": first, "last": last, "readings": rows,
            "next_cursor": f"{rows[-1]['measured_at'].isoformat()}|{rows[-1]['id']}" if more else None}
