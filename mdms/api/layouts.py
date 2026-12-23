"""A5 (2026-12-22): sites, metering layouts and installations.

Staff add a client's sites, lay out measurement points (each with a primary meter position), record which
point feeds which (effective-dated, the database refuses loops), and install, remove or correct meters at a
position. Every rule that protects attribution lives in the database (step 1 and 3 migrations): one client per
site at a time, one meter per position and one position per meter at a time, custody for the whole possible
installation span, closed periods are closed once, installations are corrected by superseding rows. This
module translates requests, names the database's refusals in plain codes and writes the audit trail.
"""

from __future__ import annotations

import datetime as dt
import json
import uuid
from decimal import Decimal
from typing import Annotated, Literal

import psycopg
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from mdms.api.deps import tenant_tx

router = APIRouter(prefix="/api", tags=["layouts"])

_LABEL = r"^[a-z0-9][a-z0-9_-]{0,63}$"

# Exclusion and uniqueness constraints that a screen should explain in its own words.
_CONSTRAINTS = {
    "meter_installation_meter_id_occupancy_excl": "meter_already_installed",
    "meter_installation_meter_position_id_occupancy_excl": "position_occupied",
    "customer_site_site_id_valid_during_key": "site_has_client",
    "measurement_point_organization_id_site_id_name_key": "point_name_taken",
    "meter_position_measurement_point_id_channel_key": "channel_taken",
    "installation_location_first": "location_changed",
    "installation_location_replaced_once": "location_changed",
    "point_relationship_upstream_point_id_downstream_point_id_va_key": "relationship_exists",
}


def _require(conn, permission: str) -> None:
    if not conn.execute("SELECT tenancy.has_permission(%s) AS ok", (permission,)).fetchone()["ok"]:
        raise HTTPException(status_code=403, detail="not_allowed")


def _audit(conn, action: str, table: str, row_id, after: dict, reason: str | None = None) -> None:
    conn.execute("SELECT audit.write(%s, 'client', %s, %s, %s::jsonb, %s)",
                 (action, table, row_id, json.dumps(after, default=str), reason))


def _write(conn, sql: str, params) -> dict | None:
    """Run one write and check every deferred rule now, so a refusal is a clear 409 rather than a failed commit."""
    try:
        with conn.transaction():
            row = conn.execute(sql, params).fetchone()
            conn.execute("SET CONSTRAINTS ALL IMMEDIATE")
        return row
    except (psycopg.errors.ExclusionViolation, psycopg.errors.UniqueViolation) as e:
        name = getattr(e.diag, "constraint_name", None)
        if name in _CONSTRAINTS:
            raise HTTPException(status_code=409, detail=_CONSTRAINTS[name]) from None
        raise


def _at(value: dt.datetime | None) -> dt.datetime:
    return value or dt.datetime.now(dt.timezone.utc)


# -- sites ------------------------------------------------------------------------------------------------

class NewSite(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    address: str | None = Field(None, max_length=300)
    latitude: float | None = Field(None, ge=-90, le=90)
    longitude: float | None = Field(None, ge=-180, le=180)
    since: dt.datetime | None = Field(None, description="when the client took the site; default now")


@router.post("/clients/{client_id}/sites", status_code=201)
def add_site(client_id: uuid.UUID, body: NewSite, conn=Depends(tenant_tx)) -> dict:
    _require(conn, "client.manage")
    if not conn.execute("SELECT 1 FROM client.customer WHERE id = %s", (client_id,)).fetchone():
        raise HTTPException(status_code=404, detail="not_found")
    site = _write(conn, "INSERT INTO client.site (organization_id, name, address, latitude, longitude) "
                        "VALUES (tenancy.current_org(), %s, %s, %s, %s) RETURNING id",
                  (body.name.strip(), body.address, body.latitude, body.longitude))
    link = _write(conn, "INSERT INTO client.customer_site (organization_id, customer_id, site_id, valid_during) "
                        "VALUES (tenancy.current_org(), %s, %s, tstzrange(%s, NULL, '[)')) RETURNING id",
                  (client_id, site["id"], _at(body.since)))
    _audit(conn, "site.create", "site", site["id"], {**body.model_dump(), "client_id": client_id, "client_site_id": link["id"]})
    return {"id": site["id"], "client_site_id": link["id"]}


Latitude = Annotated[float, Field(ge=-90, le=90)]
Longitude = Annotated[float, Field(ge=-180, le=180)]


class SiteChange(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=200)
    address: str | None = Field(None, max_length=300)
    latitude: Latitude | None = None
    longitude: Longitude | None = None
    boundary: list[tuple[Latitude, Longitude]] | None = Field(
        None, min_length=3, max_length=500, description="the site's corners in order, [latitude, longitude]; null removes it")


@router.patch("/sites/{site_id}")
def change_site(site_id: uuid.UUID, body: SiteChange, conn=Depends(tenant_tx)) -> dict:
    _require(conn, "client.manage")
    changes = body.model_dump(exclude_unset=True)
    if not changes:
        raise HTTPException(status_code=422, detail="nothing_to_change")
    if "name" in changes and changes["name"] is None:
        raise HTTPException(status_code=422, detail="name_required")
    if ("latitude" in changes) != ("longitude" in changes) or (changes.get("latitude") is None) != (changes.get("longitude") is None):
        raise HTTPException(status_code=422, detail="latitude_and_longitude_together")
    params = {**changes, "id": site_id}
    if changes.get("boundary") is not None:
        params["boundary"] = json.dumps(changes["boundary"])
    sets = ", ".join(f"{k} = %({k})s" for k in changes)
    row = conn.execute(f"UPDATE client.site SET {sets} WHERE id = %(id)s RETURNING id", params).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="not_found")
    _audit(conn, "site.change", "site", site_id, changes)
    return {"id": site_id}


class SiteClient(BaseModel):
    client_id: uuid.UUID
    since: dt.datetime | None = None


@router.post("/sites/{site_id}/clients", status_code=201)
def assign_site(site_id: uuid.UUID, body: SiteClient, conn=Depends(tenant_tx)) -> dict:
    """A site passes to a client from a time. The database refuses it while another client still holds the site."""
    _require(conn, "client.manage")
    row = _write(conn, "INSERT INTO client.customer_site (organization_id, customer_id, site_id, valid_during) "
                       "VALUES (tenancy.current_org(), %s, %s, tstzrange(%s, NULL, '[)')) RETURNING id",
                 (body.client_id, site_id, _at(body.since)))
    _audit(conn, "site.assign_client", "customer_site", row["id"], body.model_dump() | {"site_id": site_id})
    return {"id": row["id"]}


class EndPeriod(BaseModel):
    at: dt.datetime | None = Field(None, description="end of the period; default now")
    reason: str | None = Field(None, max_length=500)


@router.post("/client-sites/{link_id}/end")
def end_site_client(link_id: uuid.UUID, body: EndPeriod, conn=Depends(tenant_tx)) -> dict:
    _require(conn, "client.manage")
    row = _write(conn, "UPDATE client.customer_site SET valid_during = tstzrange(lower(valid_during), %s, '[)') "
                       "WHERE id = %s RETURNING id", (_at(body.at), link_id))
    if not row:
        raise HTTPException(status_code=404, detail="not_found")
    _audit(conn, "site.end_client", "customer_site", link_id, {"at": _at(body.at)}, body.reason)
    return {"id": link_id}


@router.get("/sites/{site_id}")
def site_layout(site_id: uuid.UUID, at: dt.datetime | None = Query(None, description="show the layout as it was then"),
                conn=Depends(tenant_tx)) -> dict:
    """A site's metering layout at a time: its points, positions with the meter there, and who feeds whom."""
    when = _at(at)
    site = conn.execute("SELECT id, name, address, latitude::text, longitude::text, boundary, created_at FROM client.site WHERE id = %s",
                        (site_id,)).fetchone()
    if not site:
        raise HTTPException(status_code=404, detail="not_found")
    clients = conn.execute("""
        SELECT cs.id, cs.customer_id AS client_id, c.name AS client, lower(cs.valid_during) AS since,
               upper(cs.valid_during) AS until, cs.valid_during @> %s::timestamptz AS current
          FROM client.customer_site cs JOIN client.customer c ON c.id = cs.customer_id
         WHERE cs.site_id = %s ORDER BY lower(cs.valid_during) DESC""", (when, site_id)).fetchall()
    points = conn.execute("""
        SELECT id, name, purpose, is_third_party, created_at FROM client.measurement_point
         WHERE site_id = %s ORDER BY name""", (site_id,)).fetchall()
    ids = [p["id"] for p in points]
    positions = conn.execute("""
        SELECT id, measurement_point_id, channel, description FROM client.meter_position
         WHERE measurement_point_id = ANY(%s) ORDER BY channel <> 'primary', channel""", (ids,)).fetchall()
    installs = conn.execute(f"""
        SELECT i.id, i.meter_position_id, i.meter_id, c.meter_number, m.manufacturer_serial_as_printed AS serial,
               i.installed_earliest, i.installed_latest, i.removed_earliest, i.removed_latest,
               i.reported_installed, i.reported_removed, i.removal_reason, i.corrects_id, i.recorded_at,
               {LOCATION_JSON.format(installation="i.id")} AS location,
               i.occupancy @> %(at)s::timestamptz AS possibly_there,
               tstzrange(i.installed_latest, i.removed_earliest, '[)') @> %(at)s::timestamptz AS definitely_there
          FROM client.meter_installation i
          JOIN registry.meter m ON m.id = i.meter_id
          LEFT JOIN registry.meter_custody c ON c.meter_id = i.meter_id AND c.valid_during @> least(%(at)s::timestamptz, i.installed_latest)
         WHERE i.superseded_by IS NULL AND i.meter_position_id = ANY(%(pos)s)
         ORDER BY i.installed_earliest DESC""", {"at": when, "pos": [p["id"] for p in positions]}).fetchall()
    rels = conn.execute("""
        SELECT r.id, r.upstream_point_id, u.name AS upstream, u.site_id <> %(site)s AS upstream_elsewhere,
               r.downstream_point_id, d.name AS downstream, d.site_id <> %(site)s AS downstream_elsewhere,
               lower(r.valid_during) AS since, upper(r.valid_during) AS until, r.relationship, r.flow_direction,
               r.basis, r.basis_reference, r.cycle_exception_ref
          FROM client.point_relationship r
          JOIN client.measurement_point u ON u.id = r.upstream_point_id
          JOIN client.measurement_point d ON d.id = r.downstream_point_id
         WHERE (r.upstream_point_id = ANY(%(ids)s) OR r.downstream_point_id = ANY(%(ids)s))
           AND r.valid_during @> %(at)s::timestamptz
         ORDER BY u.name, d.name""", {"site": site_id, "ids": ids, "at": when}).fetchall()
    by_pos: dict = {}
    for i in installs:
        by_pos.setdefault(i["meter_position_id"], []).append(i)
    by_point: dict = {}
    for p in positions:
        hist = by_pos.get(p["id"], [])
        p["installation"] = next((i for i in hist if i["possibly_there"]), None)
        p["history"] = hist
        by_point.setdefault(p.pop("measurement_point_id"), []).append(p)
    for p in points:
        p["positions"] = by_point.get(p["id"], [])
    return {"site": site, "at": when, "clients": clients, "points": points, "relationships": rels}


# -- measurement points and positions ---------------------------------------------------------------------

class NewPoint(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    purpose: str = Field(pattern=_LABEL, description="free label, e.g. utility_supply, bulk_supply, zone, unit, check")
    is_third_party: bool = Field(False, description="for example the utility's own supply meter")


@router.post("/sites/{site_id}/points", status_code=201)
def add_point(site_id: uuid.UUID, body: NewPoint, conn=Depends(tenant_tx)) -> dict:
    """A measurement point with its primary meter position, ready for a meter."""
    _require(conn, "client.manage")
    if not conn.execute("SELECT 1 FROM client.site WHERE id = %s", (site_id,)).fetchone():
        raise HTTPException(status_code=404, detail="not_found")
    point = _write(conn, "INSERT INTO client.measurement_point (organization_id, site_id, name, purpose, is_third_party) "
                         "VALUES (tenancy.current_org(), %s, %s, %s, %s) RETURNING id",
                   (site_id, body.name.strip(), body.purpose, body.is_third_party))
    pos = _write(conn, "INSERT INTO client.meter_position (organization_id, measurement_point_id) "
                       "VALUES (tenancy.current_org(), %s) RETURNING id", (point["id"],))
    _audit(conn, "measurement_point.create", "measurement_point", point["id"],
           {**body.model_dump(), "site_id": site_id, "position_id": pos["id"]})
    return {"id": point["id"], "position_id": pos["id"]}


class PointChange(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=200)
    purpose: str | None = Field(None, pattern=_LABEL)


@router.patch("/points/{point_id}")
def change_point(point_id: uuid.UUID, body: PointChange, conn=Depends(tenant_tx)) -> dict:
    _require(conn, "client.manage")
    changes = body.model_dump(exclude_none=True)
    if not changes:
        raise HTTPException(status_code=422, detail="nothing_to_change")
    sets = ", ".join(f"{k} = %({k})s" for k in changes)
    row = _write(conn, f"UPDATE client.measurement_point SET {sets} WHERE id = %(id)s RETURNING id", {**changes, "id": point_id})
    if not row:
        raise HTTPException(status_code=404, detail="not_found")
    _audit(conn, "measurement_point.change", "measurement_point", point_id, changes)
    return {"id": point_id}


class NewPosition(BaseModel):
    channel: str = Field(pattern=_LABEL, description="e.g. secondary, bypass")
    description: str | None = Field(None, max_length=300)


@router.post("/points/{point_id}/positions", status_code=201)
def add_position(point_id: uuid.UUID, body: NewPosition, conn=Depends(tenant_tx)) -> dict:
    _require(conn, "client.manage")
    if not conn.execute("SELECT 1 FROM client.measurement_point WHERE id = %s", (point_id,)).fetchone():
        raise HTTPException(status_code=404, detail="not_found")
    row = _write(conn, "INSERT INTO client.meter_position (organization_id, measurement_point_id, channel, description) "
                       "VALUES (tenancy.current_org(), %s, %s, %s) RETURNING id", (point_id, body.channel, body.description))
    _audit(conn, "meter_position.create", "meter_position", row["id"], {**body.model_dump(), "point_id": point_id})
    return {"id": row["id"]}


# -- feeds hierarchy ---------------------------------------------------------------------------------------

class NewRelationship(BaseModel):
    upstream_point_id: uuid.UUID
    downstream_point_id: uuid.UUID
    since: dt.datetime | None = None
    relationship: str = Field("supplies", pattern="^(supplies|partial)$")
    flow_direction: str = Field("forward", pattern="^(forward|bidirectional)$")
    basis: str = Field(pattern=_LABEL, description="how it is known, e.g. site_survey, drawing, installer_statement")
    basis_reference: str | None = Field(None, max_length=300)
    cycle_exception_ref: str | None = Field(None, max_length=300, description="only for a documented loop")


@router.post("/point-relationships", status_code=201)
def add_relationship(body: NewRelationship, conn=Depends(tenant_tx)) -> dict:
    """One point feeds another from a time. The database refuses a loop unless every link in it is documented."""
    _require(conn, "client.manage")
    if body.upstream_point_id == body.downstream_point_id:
        raise HTTPException(status_code=422, detail="same_point")
    row = _write(conn, """
        INSERT INTO client.point_relationship (organization_id, upstream_point_id, downstream_point_id, valid_during,
               relationship, flow_direction, basis, basis_reference, documented_by, cycle_exception_ref)
        VALUES (tenancy.current_org(), %s, %s, tstzrange(%s, NULL, '[)'), %s, %s, %s, %s, tenancy.current_user_id(), %s)
        RETURNING id""",
                 (body.upstream_point_id, body.downstream_point_id, _at(body.since), body.relationship, body.flow_direction,
                  body.basis, body.basis_reference, body.cycle_exception_ref or None))
    _audit(conn, "point_relationship.create", "point_relationship", row["id"], body.model_dump())
    return {"id": row["id"]}


@router.post("/point-relationships/{rel_id}/end")
def end_relationship(rel_id: uuid.UUID, body: EndPeriod, conn=Depends(tenant_tx)) -> dict:
    _require(conn, "client.manage")
    row = _write(conn, "UPDATE client.point_relationship SET valid_during = tstzrange(lower(valid_during), %s, '[)') "
                       "WHERE id = %s RETURNING id", (_at(body.at), rel_id))
    if not row:
        raise HTTPException(status_code=404, detail="not_found")
    _audit(conn, "point_relationship.end", "point_relationship", rel_id, {"at": _at(body.at)}, body.reason)
    return {"id": rel_id}


# -- installations -----------------------------------------------------------------------------------------

@router.get("/installable-meters")
def installable_meters(q: str | None = Query(None, max_length=100), conn=Depends(tenant_tx)) -> dict:
    """Meters in this organization's custody now and not installed anywhere now."""
    like = f"%{q.strip()}%" if q and q.strip() else "%"
    rows = conn.execute("""
        SELECT m.id AS meter_id, c.meter_number, m.manufacturer_serial_as_printed AS serial, mm.model_code AS model,
               lower(c.valid_during) AS custody_since,
               (SELECT max(coalesce(i.removed_latest, i.installed_latest)) FROM client.meter_installation i
                 WHERE i.meter_id = m.id AND i.superseded_by IS NULL) AS last_installation_end
          FROM registry.meter_custody c
          JOIN registry.meter m ON m.id = c.meter_id
          JOIN catalog.meter_model mm ON mm.id = m.model_id
         WHERE c.valid_during @> now()
           AND NOT EXISTS (SELECT 1 FROM client.meter_installation i WHERE i.meter_id = m.id AND i.superseded_by IS NULL
                            AND upper_inf(i.occupancy))
           AND NOT EXISTS (SELECT 1 FROM ops.meter_movement x WHERE x.meter_id = m.id AND x.action = 'retired')
           AND (c.meter_number ILIKE %s OR m.manufacturer_serial_as_printed ILIKE %s)
         ORDER BY c.meter_number LIMIT 50""", (like, like)).fetchall()
    return {"meters": rows}


# The location that stands for an installation, as JSON (null when none was captured).
LOCATION_JSON = """(SELECT jsonb_build_object('id', l.id, 'latitude', l.latitude::text, 'longitude', l.longitude::text,
      'captured_at', l.captured_at, 'captured_by', l.captured_by, 'capture_method', l.capture_method,
      'accuracy_m', l.accuracy_m::text)
   FROM client.installation_current_location l WHERE l.installation_id = {installation})"""


class Location(BaseModel):
    """Where the meter physically is, captured at the installation (D-83)."""
    latitude: Decimal = Field(ge=-90, le=90, decimal_places=6)
    longitude: Decimal = Field(ge=-180, le=180, decimal_places=6)
    captured_at: dt.datetime
    captured_by: str = Field(min_length=1, max_length=200, description="the technician who captured it")
    capture_method: Literal["device", "manual"] = Field(description="read from a device's position, or typed in")
    accuracy_m: Decimal | None = Field(None, ge=0, lt=1000000, description="radius in metres, when known")


def check_capture(loc: Location) -> None:
    if loc.captured_at.tzinfo is None:
        raise HTTPException(status_code=422, detail="time_zone_required")
    if loc.captured_at > dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=5):
        raise HTTPException(status_code=422, detail="captured_in_future")
    if loc.latitude == 0 and loc.longitude == 0:
        raise HTTPException(status_code=422, detail="location_is_zero")


def _add_location(conn, installation_id, loc: Location, replaces=None, reason: str | None = None) -> dict:
    check_capture(loc)
    row = _write(conn, """
        INSERT INTO client.installation_location (organization_id, installation_id, latitude, longitude, captured_at,
               captured_by, capture_method, accuracy_m, replaces_id, replace_reason, recorded_by)
        VALUES (tenancy.current_org(), %s, %s, %s, %s, %s, %s, %s, %s, %s, tenancy.current_user_id()) RETURNING id""",
                 (installation_id, loc.latitude, loc.longitude, loc.captured_at, loc.captured_by.strip(), loc.capture_method,
                  loc.accuracy_m, replaces, reason))
    _audit(conn, "installation.location", "installation_location", row["id"],
           {**loc.model_dump(), "installation_id": installation_id, "replaces": replaces}, reason)
    return row


class NewInstallation(BaseModel):
    meter_id: uuid.UUID
    meter_position_id: uuid.UUID
    installed_earliest: dt.datetime
    installed_latest: dt.datetime | None = Field(None, description="when the time is not known exactly; default = earliest")
    reported_installed: str | None = Field(None, max_length=200, description="the date as reported, kept as reported")
    location: Location | None = Field(None, description="coordinates captured at the installation")


@router.post("/installations", status_code=201)
def install(body: NewInstallation, conn=Depends(tenant_tx)) -> dict:
    _require(conn, "installation.manage")
    latest = body.installed_latest or body.installed_earliest
    if latest < body.installed_earliest:
        raise HTTPException(status_code=422, detail="latest_before_earliest")
    row = _write(conn, """
        INSERT INTO client.meter_installation (organization_id, meter_id, meter_position_id, installed_earliest,
               installed_latest, reported_installed, recorded_by)
        VALUES (tenancy.current_org(), %s, %s, %s, %s, %s, tenancy.current_user_id()) RETURNING id""",
                 (body.meter_id, body.meter_position_id, body.installed_earliest, latest, body.reported_installed))
    _audit(conn, "installation.create", "meter_installation", row["id"], {**body.model_dump(exclude={"location"}), "installed_latest": latest})
    if body.location:
        _add_location(conn, row["id"], body.location)
    return {"id": row["id"]}


class LocationChange(Location):
    reason: str | None = Field(None, min_length=3, max_length=500, description="needed when a location is already recorded")


@router.post("/installations/{installation_id}/location", status_code=201)
def set_location(installation_id: uuid.UUID, body: LocationChange, conn=Depends(tenant_tx)) -> dict:
    """Record an installation's coordinates, or replace them with better ones. Earlier ones are kept."""
    _require(conn, "installation.manage")
    inst = conn.execute("SELECT superseded_by FROM client.meter_installation WHERE id = %s", (installation_id,)).fetchone()
    if not inst:
        raise HTTPException(status_code=404, detail="not_found")
    if inst["superseded_by"]:
        raise HTTPException(status_code=409, detail="installation_not_current")
    cur = conn.execute("SELECT id FROM client.installation_current_location WHERE installation_id = %s",
                       (installation_id,)).fetchone()
    reason = body.reason.strip() if body.reason else None
    if cur and not reason:
        raise HTTPException(status_code=422, detail="location_reason_required")
    row = _add_location(conn, installation_id, body, cur and cur["id"], reason if cur else None)
    return {"id": row["id"], "replaces": cur and cur["id"]}


class Removal(BaseModel):
    removed_earliest: dt.datetime
    removed_latest: dt.datetime | None = None
    reported_removed: str | None = Field(None, max_length=200)
    removal_reason: str = Field(min_length=1, max_length=300)


@router.post("/installations/{installation_id}/remove")
def remove(installation_id: uuid.UUID, body: Removal, conn=Depends(tenant_tx)) -> dict:
    """Record a removal once. A wrong removal is corrected with a superseding row, never edited."""
    _require(conn, "installation.manage")
    latest = body.removed_latest or body.removed_earliest
    if latest < body.removed_earliest:
        raise HTTPException(status_code=422, detail="latest_before_earliest")
    cur = conn.execute("SELECT superseded_by, removed_earliest, installed_latest FROM client.meter_installation WHERE id = %s",
                       (installation_id,)).fetchone()
    if not cur:
        raise HTTPException(status_code=404, detail="not_found")
    if cur["superseded_by"]:
        raise HTTPException(status_code=409, detail="installation_not_current")
    if cur["removed_earliest"]:
        raise HTTPException(status_code=409, detail="removal_set_once")
    if body.removed_earliest < cur["installed_latest"]:
        raise HTTPException(status_code=422, detail="removed_before_installed")
    _write(conn, """UPDATE client.meter_installation SET removed_earliest = %s, removed_latest = %s, reported_removed = %s,
                    removal_reason = %s WHERE id = %s RETURNING id""",
           (body.removed_earliest, latest, body.reported_removed, body.removal_reason.strip(), installation_id))
    _audit(conn, "installation.remove", "meter_installation", installation_id, {**body.model_dump(), "removed_latest": latest})
    return {"id": installation_id}


class Correction(BaseModel):
    installed_earliest: dt.datetime | None = None
    installed_latest: dt.datetime | None = None
    removed_earliest: dt.datetime | None = None
    removed_latest: dt.datetime | None = None
    clear_removal: bool = Field(False, description="the meter was never removed: the removal was recorded by mistake")
    reported_installed: str | None = Field(None, max_length=200)
    reported_removed: str | None = Field(None, max_length=200)
    removal_reason: str | None = Field(None, max_length=300)
    meter_id: uuid.UUID | None = Field(None, description="the wrong meter was recorded")
    reason: str = Field(min_length=3, max_length=500, description="why the record was wrong")


@router.post("/installations/{installation_id}/correct", status_code=201)
def correct(installation_id: uuid.UUID, body: Correction, conn=Depends(tenant_tx)) -> dict:
    """Correct an installation: a new row replaces it and names it; the old row is kept, superseded."""
    _require(conn, "installation.manage")
    new: dict = body.model_dump(exclude_none=True, exclude={"reason", "clear_removal"}, mode="json")
    if body.clear_removal:
        if any(k in new for k in ("removed_earliest", "removed_latest", "reported_removed", "removal_reason")):
            raise HTTPException(status_code=422, detail="clear_removal_with_removal")
        new |= {"removed_earliest": None, "removed_latest": None, "reported_removed": None, "removal_reason": None}
    elif "removed_earliest" in new and "removed_latest" not in new:
        new["removed_latest"] = new["removed_earliest"]
    if "installed_earliest" in new and "installed_latest" not in new:
        new["installed_latest"] = new["installed_earliest"]
    if not new:
        raise HTTPException(status_code=422, detail="nothing_to_change")
    row = _write(conn, "SELECT client.correct_installation(%s, %s::jsonb) AS id", (installation_id, json.dumps(new)))
    _audit(conn, "installation.correct", "meter_installation", row["id"], {"corrects": installation_id, **new}, body.reason)
    return {"id": row["id"], "corrects": installation_id}
