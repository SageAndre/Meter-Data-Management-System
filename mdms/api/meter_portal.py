"""Meter portal: what the full page of one meter needs beyond its profile. Hourly usage, trends of what the meter
measures, photos and documents, moving it in one step, and exports.

Nothing here knows a manufacturer: which measurements, alarms and hourly values a meter has comes from its decoder
definition and catalog. Every endpoint first checks the meter is in the caller's custody (404 otherwise).
"""

from __future__ import annotations

import csv
import datetime as dt
import hashlib
import io
import json
import re
import uuid
from typing import Literal

import psycopg
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import RedirectResponse, Response
from pydantic import BaseModel, Field

from mdms.api.consumption import SERIES_DAYS, _period
from mdms.api.deps import tenant_tx
from mdms.api.layouts import Location, NewInstallation, Removal, _require, install, remove
from mdms.api.meter_profile import _org_zone, _visible
from mdms.api.utility import MAX_BYTES, _store, sniff
from mdms.client.hourly import hourly
from mdms.client.usage import UsageCalculator

router = APIRouter(prefix="/api", tags=["meter portal"])

HOURLY_DAYS = 31


# -- hourly usage and trends --------------------------------------------------------------------------------

@router.get("/meters/{meter_id}/hourly")
def meter_hourly(meter_id: uuid.UUID, conn=Depends(tenant_tx), first: dt.date | None = None, last: dt.date | None = None) -> dict:
    """Usage per hour of each day (by default the last 7), from the hourly values the meter sends and from its
    register readings, each on its own. Values whose hour its definition doesn't establish come back unplaced."""
    _visible(conn, meter_id)
    first, last, _, _, _ = _period(conn, first, last, default_days=7)
    if (last - first).days >= HOURLY_DAYS:
        raise HTTPException(status_code=422, detail="hourly_period_too_long")
    now = conn.execute("SELECT now() AS n").fetchone()["n"]
    return hourly(conn, meter_id, first, last, _org_zone(conn), now)


@router.get("/meters/{meter_id}/trends")
def meter_trends(meter_id: uuid.UUID, conn=Depends(tenant_tx), days: int = Query(30, ge=1, le=92)) -> dict:
    """Everything numeric the meter measured besides its registers (battery, temperature, leak volume: whatever
    its decoder produces), as the last value of each day in the organization's time zone."""
    _visible(conn, meter_id)
    tz = _org_zone(conn)
    rows = conn.execute("""
        SELECT DISTINCT ON (t.code, x.unit, day) t.code AS type, x.unit, x.value_numeric::text AS value, x.measured_at,
               (x.measured_at AT TIME ZONE %(tz)s)::date AS day
          FROM observation.measurement x JOIN catalog.measurement_type t ON t.id = x.measurement_type_id
         WHERE x.meter_id = %(meter)s AND x.superseded_by IS NULL AND x.value_numeric IS NOT NULL
           AND x.measured_at >= ((now() AT TIME ZONE %(tz)s)::date - (%(days)s - 1))::timestamp AT TIME ZONE %(tz)s
           AND x.measured_at <= now() + interval '1 day'
         ORDER BY t.code, x.unit, day, x.measured_at DESC, x.received_at DESC""",
                        {"meter": meter_id, "days": days, "tz": tz.key}).fetchall()
    series: dict = {}
    for r in rows:
        s = series.setdefault((r["type"], r["unit"]), {"type": r["type"], "unit": r["unit"], "points": []})
        s["points"].append({"day": r["day"], "value": r["value"], "measured_at": r["measured_at"]})
    return {"days": days, "series": list(series.values())}


# -- moving a meter -----------------------------------------------------------------------------------------

@router.get("/free-positions")
def free_positions(conn=Depends(tenant_tx), q: str | None = Query(None, max_length=100)) -> dict:
    """Positions at customers' sites where no meter is installed now, so one can be put there."""
    p = {"q": f"%{q.strip()}%" if q and q.strip() else None}
    rows = conn.execute("""
        SELECT p.id AS position_id, p.channel, mp.id AS point_id, mp.name AS point, s.id AS site_id, s.name AS site, s.address,
               c.id AS client_id, c.name AS client
          FROM client.meter_position p
          JOIN client.measurement_point mp ON mp.id = p.measurement_point_id
          JOIN client.site s ON s.id = mp.site_id
          JOIN client.customer_site cs ON cs.site_id = s.id AND cs.valid_during @> now()
          JOIN client.customer c ON c.id = cs.customer_id
         WHERE NOT EXISTS (SELECT 1 FROM client.meter_installation i WHERE i.meter_position_id = p.id AND i.superseded_by IS NULL
                              AND (upper_inf(i.occupancy) OR upper(i.occupancy) > now()))
           AND NOT mp.is_third_party
           AND (%(q)s::text IS NULL OR concat_ws(' ', c.name, s.name, s.address, mp.name) ILIKE %(q)s)
         ORDER BY c.name, s.name, mp.name, p.channel LIMIT 50""", p).fetchall()
    return {"positions": rows}


class Move(BaseModel):
    removed_at: dt.datetime
    removal_reason: str = Field(min_length=1, max_length=300)
    meter_position_id: uuid.UUID
    installed_at: dt.datetime
    location: Location | None = Field(None, description="coordinates at the new place; the old ones stay with the old installation")


@router.post("/meters/{meter_id}/move", status_code=201)
def move(meter_id: uuid.UUID, body: Move, conn=Depends(tenant_tx)) -> dict:
    """Remove the meter where it is and install it elsewhere, both or neither. Two records, as if done apart."""
    _visible(conn, meter_id)
    _require(conn, "installation.manage")
    if body.installed_at < body.removed_at:
        raise HTTPException(status_code=422, detail="installed_before_removed")
    cur = conn.execute("SELECT id FROM client.meter_installation WHERE meter_id = %s AND superseded_by IS NULL AND removed_earliest IS NULL",
                       (meter_id,)).fetchone()
    if not cur:
        raise HTTPException(status_code=409, detail="meter_not_installed")
    remove(cur["id"], Removal(removed_earliest=body.removed_at, removal_reason=body.removal_reason), conn)
    new = install(NewInstallation(meter_id=meter_id, meter_position_id=body.meter_position_id, installed_earliest=body.installed_at,
                                  location=body.location), conn)
    return {"removed": cur["id"], "installed": new["id"]}


# -- photos and documents --------------------------------------------------------------------------------------

@router.get("/meters/{meter_id}/files")
def meter_files(meter_id: uuid.UUID, conn=Depends(tenant_tx)) -> dict:
    _visible(conn, meter_id)
    rows = conn.execute("""
        SELECT f.id, f.title, f.media_type, f.size_bytes, f.uploaded_at, u.display_name AS uploaded_by, s.name AS site, mp.name AS measurement_point
          FROM ops.meter_file f
          LEFT JOIN tenancy.app_user u ON u.id = f.uploaded_by
          LEFT JOIN client.meter_installation i ON i.id = f.installation_id
          LEFT JOIN client.meter_position p ON p.id = i.meter_position_id
          LEFT JOIN client.measurement_point mp ON mp.id = p.measurement_point_id
          LEFT JOIN client.site s ON s.id = mp.site_id
         WHERE f.meter_id = %s AND f.removed_at IS NULL ORDER BY f.uploaded_at DESC, f.id""", (meter_id,)).fetchall()
    return {"files": rows}


@router.post("/meters/{meter_id}/files", status_code=201)
def add_file(meter_id: uuid.UUID, request: Request, file: UploadFile = File(...), title: str = Form(min_length=1, max_length=200),
             conn=Depends(tenant_tx)) -> dict:
    """Keep a photo or document with the meter, under the same rules as bills (D-79): checked by content, 15 MB."""
    _visible(conn, meter_id)
    _require(conn, "installation.manage")
    if not title.strip():
        raise HTTPException(status_code=422, detail="file_title_required")
    store = _store(request)
    data = file.file.read(MAX_BYTES + 1)
    if not data:
        raise HTTPException(status_code=422, detail="empty_document")
    if len(data) > MAX_BYTES:
        raise HTTPException(status_code=413, detail="document_too_large")
    kind = sniff(data)
    if kind is None:
        raise HTTPException(status_code=415, detail="unsupported_document_type")
    media, ext = kind
    digest = hashlib.sha256(data)
    org = conn.execute("SELECT tenancy.current_org() AS o").fetchone()["o"]
    key = f"org/{org}/meters/{digest.hexdigest()}.{ext}"
    store.put(key, data, media)
    try:
        with conn.transaction():
            row = conn.execute("""
                INSERT INTO ops.meter_file (organization_id, meter_id, installation_id, title, storage_key, sha256, size_bytes, media_type, uploaded_by)
                VALUES (tenancy.current_org(), %(m)s, (SELECT i.id FROM client.meter_installation i WHERE i.meter_id = %(m)s
                          AND i.superseded_by IS NULL AND i.occupancy @> now() ORDER BY i.installed_earliest DESC LIMIT 1),
                        %(t)s, %(k)s, %(h)s, %(n)s, %(type)s, tenancy.current_user_id()) RETURNING id""",
                               {"m": meter_id, "t": title.strip(), "k": key, "h": digest.digest(), "n": len(data), "type": media}).fetchone()
    except psycopg.errors.UniqueViolation:
        raise HTTPException(status_code=409, detail="file_already_there") from None
    conn.execute("SELECT audit.write('meter_file.add', 'ops', 'meter_file', %s, %s::jsonb)",
                 (row["id"], json.dumps({"meter_id": str(meter_id), "title": title.strip(), "sha256": digest.hexdigest(), "size_bytes": len(data)})))
    return {"id": row["id"]}


@router.get("/meters/{meter_id}/files/{file_id}/content")
def file_content(meter_id: uuid.UUID, file_id: uuid.UUID, request: Request, conn=Depends(tenant_tx)):
    _visible(conn, meter_id)
    f = conn.execute("SELECT storage_key, media_type, title, sha256 FROM ops.meter_file WHERE id = %s AND meter_id = %s AND removed_at IS NULL",
                     (file_id, meter_id)).fetchone()
    if not f:
        raise HTTPException(status_code=404, detail="not_found")
    store = _store(request)
    name = (re.sub(r"[^A-Za-z0-9 ._-]", "_", f["title"]).strip() or "file") + "." + f["storage_key"].rsplit(".", 1)[-1]
    url = store.download_url(f["storage_key"], f["media_type"], name)
    if url:
        return RedirectResponse(url, status_code=307, headers={"Cache-Control": "no-store"})
    data = store.get(f["storage_key"])
    if hashlib.sha256(data).digest() != bytes(f["sha256"]):
        raise HTTPException(status_code=500, detail="document_hash_mismatch")
    return Response(data, media_type=f["media_type"], headers={"Content-Disposition": f'inline; filename="{name}"',
                                                               "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})


class FileRemoval(BaseModel):
    reason: str = Field(min_length=3, max_length=300)


@router.post("/meters/{meter_id}/files/{file_id}/remove")
def remove_file(meter_id: uuid.UUID, file_id: uuid.UUID, body: FileRemoval, conn=Depends(tenant_tx)) -> dict:
    """Take a file off the meter's page. The file itself and who removed it are kept."""
    _visible(conn, meter_id)
    _require(conn, "installation.manage")
    if len(body.reason.strip()) < 3:
        raise HTTPException(status_code=422, detail="reason_required")
    row = conn.execute("UPDATE ops.meter_file SET removed_at = now(), removed_by = tenancy.current_user_id(), removal_reason = %s "
                       "WHERE id = %s AND meter_id = %s AND removed_at IS NULL RETURNING id", (body.reason.strip(), file_id, meter_id)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="not_found")
    conn.execute("SELECT audit.write('meter_file.remove', 'ops', 'meter_file', %s, NULL, %s)", (file_id, body.reason.strip()))
    return {"id": file_id}


# -- export ---------------------------------------------------------------------------------------------------

def _cell(v) -> str:
    """Text a spreadsheet would run as a formula is kept as text; numbers stay numbers."""
    if v is None:
        return ""
    s = v.isoformat() if isinstance(v, (dt.datetime, dt.date)) else str(v)
    return "'" + s if s[:1] in "=+-@\t\r" and not re.fullmatch(r"[+-]?\d+(\.\d+)?", s) else s


_EXPORTS = {
    "readings": """
        SELECT r.measured_at, r.received_at, mmr.register_code AS register, r.value::text AS value, r.unit, r.quality_status AS quality,
               r.measured_at_basis AS time_from, d.raw_message_id AS message_id
          FROM observation.meter_reading r
          JOIN registry.meter_register mr ON mr.id = r.meter_register_id JOIN catalog.meter_model_register mmr ON mmr.id = mr.meter_model_register_id
          JOIN decoding.decoded_message d ON d.id = r.decoded_message_id AND d.raw_message_received_at = r.decoded_received_at
         WHERE r.meter_id = %(meter)s AND r.superseded_by IS NULL AND r.measured_at >= %(start)s AND r.measured_at < %(end)s
         ORDER BY r.measured_at, r.id""",
    "measurements": """
        SELECT x.measured_at, x.received_at, t.code AS measurement, coalesce(x.value_numeric::text, x.value_text, x.value_bool::text) AS value,
               x.unit, x.measured_at_basis AS time_from
          FROM observation.measurement x JOIN catalog.measurement_type t ON t.id = x.measurement_type_id
         WHERE x.meter_id = %(meter)s AND x.superseded_by IS NULL AND x.measured_at >= %(start)s AND x.measured_at < %(end)s
         ORDER BY x.measured_at, t.code, x.id""",
    "messages": """
        SELECT m.received_at, m.fport, m.frame_counter, encode(m.payload, 'hex') AS payload_hex, d.outcome AS decoding, m.id AS message_id
          FROM ingest.message_resolution r
          JOIN ingest.raw_message m ON m.id = r.raw_message_id AND m.received_at = r.raw_message_received_at
          LEFT JOIN decoding.decoded_message d ON d.raw_message_id = m.id AND d.raw_message_received_at = m.received_at AND d.is_current
         WHERE r.meter_id = %(meter)s AND r.superseded_by IS NULL AND m.received_at >= %(start)s AND m.received_at < %(end)s
         ORDER BY m.received_at, m.id""",
}
_COLUMNS = {
    "readings": ["measured_at", "received_at", "register", "value", "unit", "quality", "time_from", "message_id"],
    "measurements": ["measured_at", "received_at", "measurement", "value", "unit", "time_from"],
    "messages": ["received_at", "fport", "frame_counter", "payload_hex", "decoding", "message_id"],
    "daily-usage": ["day", "usage", "unit", "status", "at_least", "approximate"],
}


@router.get("/meters/{meter_id}/export", response_class=Response)
def export(meter_id: uuid.UUID, conn=Depends(tenant_tx), kind: Literal["readings", "measurements", "messages", "daily-usage"] = "readings",
           first: dt.date | None = None, last: dt.date | None = None) -> Response:
    """A CSV file of what the meter reported in a period (up to a year; daily usage up to 92 days). Values are exact, times carry their zone."""
    _visible(conn, meter_id)
    first, last, start, end, midnight = _period(conn, first, last, default_days=30)
    if kind == "daily-usage":
        if (last - first).days >= SERIES_DAYS:
            raise HTTPException(status_code=422, detail="daily_period_too_long")
        rows = []
        point = conn.execute("SELECT measurement_point_id AS id FROM client.meter_assignment WHERE meter_id = %s AND possible_during @> now() "
                             "AND site_owned_during @> now()", (meter_id,)).fetchone()
        days, day = [], first
        while point and midnight(day) < end:
            days.append(day)
            day += dt.timedelta(days=1)
        for day, u in zip(days, UsageCalculator(conn).calculate(
                [(point["id"], midnight(d), min(end, midnight(d + dt.timedelta(days=1)))) for d in days])):
            rows.append({"day": day, "usage": u.value_decimal or u.approximate, "unit": u.unit, "status": u.status,
                         "at_least": u.is_lower_bound, "approximate": u.approximate is not None})
    else:
        rows = conn.execute(_EXPORTS[kind], {"meter": meter_id, "start": start, "end": midnight(last + dt.timedelta(days=1))})
    tz, out = _org_zone(conn), io.StringIO()
    w = csv.writer(out)
    w.writerow(_COLUMNS[kind])
    for r in rows:
        w.writerow([_cell(v.astimezone(tz) if isinstance(v := r[c], dt.datetime) else v) for c in _COLUMNS[kind]])
    number = conn.execute("SELECT meter_number FROM registry.meter_custody WHERE meter_id = %s AND valid_during @> now()", (meter_id,)).fetchone()
    name = re.sub(r"[^A-Za-z0-9._-]", "_", (number or {}).get("meter_number") or "meter")
    return Response(out.getvalue(), media_type="text/csv; charset=utf-8", headers={
        "Content-Disposition": f'attachment; filename="{name}-{kind}-{first}-{last}.csv"'})
