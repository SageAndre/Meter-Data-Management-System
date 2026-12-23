"""Load a client's sites and meters from a list (2026-12-23, CL-P1).

Two steps. Reading a file proposes rows and says what is already known about each meter number; nothing is
recorded. Saving takes the rows as the person left them and, row by row, finds or creates the site, the
measurement point and the meter, and installs the meter there. A row that can't be completed says why and
leaves the others alone, and the same list can be loaded again: what is already in place is left as it is,
so a second load only fills in what was missing.

A listed number is both the meter number and the serial (digits as printed, leading zeros kept). A meter
already in custody under that number or serial is used, never registered twice. Installation, registration
and layout rules stay in the database and in the functions the single-record screens use.
"""

from __future__ import annotations

import datetime as dt
import json
import uuid
from zoneinfo import ZoneInfo

import psycopg
from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from pydantic import BaseModel, Field

from mdms import meter_numbers
from mdms.api import layouts, registry
from mdms.api.deps import tenant_tx
from mdms.api.errors import classify
from mdms.client import site_list

router = APIRouter(prefix="/api", tags=["clients"])

PERMISSIONS = ("client.manage", "meter.register", "installation.manage")


def _check(conn, client_id: uuid.UUID) -> None:
    for p in PERMISSIONS:
        layouts._require(conn, p)
    if not conn.execute("SELECT 1 FROM client.customer WHERE id = %s", (client_id,)).fetchone():
        raise HTTPException(status_code=404, detail="not_found")


def _known(conn, numbers: list[str]) -> dict[str, list[dict]]:
    """The meters in custody now under each number (as meter number or serial), with where they are installed."""
    wanted = [n.upper() for n in numbers]
    rows = conn.execute("""
        SELECT m.id AS meter_id, upper(c.meter_number) AS number, upper(m.manufacturer_serial_normalized) AS serial,
               lower(c.valid_during) AS custody_since, mm.model_code AS model,
               i.meter_position_id, mp.name AS point, s.name AS site, cs.customer_id AS client_id, cu.name AS client,
               EXISTS (SELECT 1 FROM ops.meter_movement x WHERE x.meter_id = m.id AND x.action = 'retired') AS retired
          FROM registry.meter_custody c
          JOIN registry.meter m ON m.id = c.meter_id
          JOIN catalog.meter_model mm ON mm.id = m.model_id
          LEFT JOIN client.meter_installation i ON i.meter_id = m.id AND i.superseded_by IS NULL AND i.occupancy @> now()
          LEFT JOIN client.meter_position p ON p.id = i.meter_position_id
          LEFT JOIN client.measurement_point mp ON mp.id = p.measurement_point_id
          LEFT JOIN client.site s ON s.id = mp.site_id
          LEFT JOIN client.customer_site cs ON cs.site_id = s.id AND cs.valid_during @> now()
          LEFT JOIN client.customer cu ON cu.id = cs.customer_id
         WHERE c.valid_during @> now()
           AND (upper(c.meter_number) = ANY(%(n)s) OR upper(m.manufacturer_serial_normalized) = ANY(%(n)s))""",
                        {"n": wanted}).fetchall()
    out: dict[str, list[dict]] = {}
    for r in rows:
        for key in {r["number"], r["serial"]}:
            out.setdefault(key, []).append(r)
    return out


@router.post("/clients/{client_id}/site-list/read")
def read_list(client_id: uuid.UUID, file: UploadFile = File(...), conn=Depends(tenant_tx)) -> dict:
    """Propose rows from a Word or CSV list. Records nothing."""
    _check(conn, client_id)
    try:
        rows = site_list.read(file.filename or "", file.file.read(site_list.MAX_BYTES + 1))
    except site_list.ListRefused as e:
        raise HTTPException(status_code=422, detail=str(e)) from None
    known = _known(conn, [r["meter_number"] for r in rows if r["meter_number"]])
    for r in rows:
        found = known.get(r["meter_number"].upper(), []) if r["meter_number"] else []
        r["known"] = None if not found else {
            "meter_id": found[0]["meter_id"], "model": found[0]["model"], "client": found[0]["client"],
            "site": found[0]["site"], "point": found[0]["point"], "installed": found[0]["meter_position_id"] is not None}
    return {"file_name": file.filename, "rows": rows}


class ListRow(BaseModel):
    site: str = Field(min_length=1, max_length=200)
    place: str = Field(min_length=1, max_length=200)
    meter_number: str = Field("", max_length=100, pattern=r"^[A-Za-z0-9]*$")
    bulk: bool = False


class SiteList(BaseModel):
    in_place_since: dt.date = Field(description="the meters were in place by this day (organization time zone); their installations start with it")
    model_id: uuid.UUID | None = Field(None, description="model for meters not registered yet")
    bulk_model_id: uuid.UUID | None = Field(None, description="model for bulk meters not registered yet")
    file_name: str | None = Field(None, max_length=300)
    rows: list[ListRow] = Field(min_length=1, max_length=site_list.MAX_ROWS)


@router.post("/clients/{client_id}/site-list")
def save_list(client_id: uuid.UUID, body: SiteList, conn=Depends(tenant_tx)) -> dict:
    """Record a checked list. Each row answers for itself: installed, already_there, place_only or refused."""
    _check(conn, client_id)
    zone = conn.execute("SELECT default_time_zone FROM tenancy.organization WHERE id = tenancy.current_org()").fetchone()["default_time_zone"]
    since = dt.datetime.combine(body.in_place_since, dt.time(), ZoneInfo(zone))
    if since > dt.datetime.now(dt.timezone.utc):
        raise HTTPException(status_code=422, detail="in_place_in_future")
    places = _places(conn, client_id)
    site_ids: dict[str, uuid.UUID] = {r["name"].casefold(): r["id"] for r in conn.execute("""
        SELECT s.id, s.name FROM client.customer_site cs JOIN client.site s ON s.id = cs.site_id
         WHERE cs.customer_id = %s AND cs.valid_during @> now() ORDER BY s.created_at DESC""", (client_id,))}
    known = _known(conn, [meter_numbers.meter_number(r.meter_number) for r in body.rows if r.meter_number])
    results, counts = [], {"sites_added": 0, "places_added": 0, "meters_registered": 0, "installed": 0,
                           "already_there": 0, "place_only": 0, "refused": 0}
    for row in body.rows:
        site, place, number = row.site.strip(), row.place.strip(), row.meter_number
        result = {"site": site, "place": place, "meter_number": number, "outcome": "refused", "reason": None, "at": None}
        results.append(result)
        try:
            with conn.transaction():
                if site.casefold() not in site_ids:
                    site_ids[site.casefold()] = layouts.add_site(client_id, layouts.NewSite(name=site, since=since), conn)["id"]
                    counts["sites_added"] += 1
            site_id = site_ids[site.casefold()]
            here = places.setdefault(site_id, {})
            with conn.transaction():
                if place.casefold() not in here:
                    here[place.casefold()] = layouts.add_point(site_id, layouts.NewPoint(
                        name=place, purpose="bulk_supply" if row.bulk else "zone"), conn)["position_id"]
                    counts["places_added"] += 1
            with conn.transaction():
                _meter(conn, body, since, row, here[place.casefold()], known, result, counts)
        except HTTPException as e:
            result["reason"] = str(e.detail)
        except psycopg.Error as e:
            status, code = classify(e)
            if status == 500:
                raise
            result["reason"] = code
        counts[result["outcome"]] += 1
    conn.execute("SELECT audit.write('client.site_list', 'client', 'customer', %s, %s::jsonb)",
                 (client_id, json.dumps({"file_name": body.file_name, "in_place_since": body.in_place_since.isoformat(), **counts})))
    return {"counts": counts, "rows": results}


def _places(conn, client_id) -> dict:
    """The primary position of every measurement point at the client's sites, by site and point name."""
    out: dict = {}
    for r in conn.execute("""
        SELECT mp.site_id, mp.name, p.id FROM client.customer_site cs
          JOIN client.measurement_point mp ON mp.site_id = cs.site_id
          JOIN client.meter_position p ON p.measurement_point_id = mp.id AND p.channel = 'primary'
         WHERE cs.customer_id = %s AND cs.valid_during @> now()""", (client_id,)):
        out.setdefault(r["site_id"], {})[r["name"].casefold()] = r["id"]
    return out


def _meter(conn, body: SiteList, start: dt.datetime, row: ListRow, position_id, known: dict, result: dict, counts: dict) -> None:
    number = meter_numbers.meter_number(row.meter_number)    # D-91: letters in front are not the number
    if not number:
        result.update(outcome="place_only", reason="no_number")
        return
    found = known.get(number.upper(), [])
    if len(found) > 1:
        result["reason"] = "several_meters_match"
        return
    registered = False
    if found:
        m = found[0]
        if m["meter_position_id"] == position_id:
            result["outcome"] = "already_there"
            return
        if m["meter_position_id"]:
            result.update(reason="meter_installed_elsewhere", at=" · ".join(x for x in (m["client"], m["site"], m["point"]) if x))
            return
        if m["retired"]:
            result["reason"] = "meter_retired"
            return
        meter_id = m["meter_id"]
        start = max(start, m["custody_since"])                 # custody must cover the whole installation
    else:
        model_id = body.bulk_model_id if row.bulk else body.model_id
        if model_id is None:
            result.update(outcome="place_only", reason="no_model")
            return
        r = registry.register_meter(registry.RegisterMeter(
            model_id=model_id, serial=number, meter_number=number, custody_from=start,
            registration_reference=body.file_name and body.file_name[:200]), conn)
        if r["outcome"] != "registered":                       # a normal answer: its audit entry must be kept
            result["reason"] = "serial_registered_elsewhere"
            return
        meter_id, registered = r["meter_id"], True
    layouts.install(layouts.NewInstallation(
        meter_id=meter_id, meter_position_id=position_id, installed_earliest=start,
        reported_installed=f"in place by {body.in_place_since.isoformat()}, from a client list; exact date not known"), conn)
    result["outcome"] = "installed"
    counts["meters_registered"] += registered
    known.setdefault(number.upper(), []).append({"meter_id": meter_id, "meter_position_id": position_id, "client": None,
                                                 "site": row.site, "point": row.place, "retired": False, "custody_since": start})
