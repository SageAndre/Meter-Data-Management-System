"""Inventory & Supplies (R3): places, the meters kept there one by one, and supplies by quantity.

Whether a meter is installed comes from its installation record, never from here. Movements are only added; the
database refuses impossible ones (an installed or retired meter, more than a place holds) and checks permission.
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
from mdms.api.layouts import _require

router = APIRouter(prefix="/api/stock", tags=["inventory and supplies"])

PERMISSION = "meter.register"
State = Literal["in_stock", "unplaced", "installed", "retired"]


def _audit(conn, action: str, table: str, row_id, after: dict) -> None:
    conn.execute("SELECT audit.write(%s, 'ops', %s, %s, %s::jsonb)", (action, table, row_id, json.dumps(after, default=str)))


def _clean(text: str | None) -> str | None:
    return (text or "").strip() or None


def _name(text: str) -> str:
    name = _clean(text)
    if not name:
        raise HTTPException(status_code=422, detail="name_required")
    return name


def _named(conn, sql: str, params) -> dict | None:
    try:
        with conn.transaction():
            return conn.execute(sql, params).fetchone()
    except psycopg.errors.UniqueViolation:
        raise HTTPException(status_code=409, detail="name_taken") from None


# -- places -----------------------------------------------------------------------------------------------

@router.get("/locations")
def locations(conn=Depends(tenant_tx)) -> dict:
    rows = conn.execute("""
        SELECT l.id, l.name, l.kind, l.active,
               (SELECT count(*) FROM ops.meter_stock s WHERE s.location_id = l.id AND s.state = 'in_stock') AS meters,
               (SELECT count(*) FROM (SELECT 1 FROM ops.supply_movement m WHERE m.location_id = l.id
                                       GROUP BY m.item_id HAVING sum(m.quantity) > 0) x) AS supplies
          FROM ops.stock_location l ORDER BY l.active DESC, l.name""").fetchall()
    return {"locations": rows}


class NewLocation(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    kind: Literal["store", "vehicle", "person", "other"] = "store"


@router.post("/locations", status_code=201)
def add_location(body: NewLocation, conn=Depends(tenant_tx)) -> dict:
    _require(conn, PERMISSION)
    row = _named(conn, "INSERT INTO ops.stock_location (organization_id, name, kind) VALUES (tenancy.current_org(), %s, %s) RETURNING id",
                 (_name(body.name), body.kind))
    _audit(conn, "stock_location.create", "stock_location", row["id"], body.model_dump())
    return row


class LocationChange(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=200)
    active: bool | None = None


@router.patch("/locations/{location_id}")
def change_location(location_id: uuid.UUID, body: LocationChange, conn=Depends(tenant_tx)) -> dict:
    _require(conn, PERMISSION)
    changes = body.model_dump(exclude_none=True)
    if not changes:
        raise HTTPException(status_code=422, detail="nothing_to_change")
    if "name" in changes:
        changes["name"] = _name(changes["name"])
    if changes.get("active") is False:
        held = next((x for x in locations(conn)["locations"] if x["id"] == location_id), None)
        if held and (held["meters"] or held["supplies"]):
            raise HTTPException(status_code=409, detail="location_not_empty")
    sets = ", ".join(f"{k} = %({k})s" for k in changes)
    row = _named(conn, f"UPDATE ops.stock_location SET {sets} WHERE id = %(id)s RETURNING id", {**changes, "id": location_id})
    if not row:
        raise HTTPException(status_code=404, detail="not_found")
    _audit(conn, "stock_location.change", "stock_location", location_id, changes)
    return row


# -- meters -----------------------------------------------------------------------------------------------

@router.get("/meters")
def meters(conn=Depends(tenant_tx), state: State = "in_stock", location_id: uuid.UUID | None = None,
           q: str | None = Query(None, max_length=200), limit: int = Query(200, ge=1, le=500)) -> dict:
    """The organization's meters by where they are now, with how many there are in each state."""
    counts = {k: 0 for k in ("in_stock", "unplaced", "installed", "retired")}
    counts.update({r["state"]: r["n"] for r in conn.execute("SELECT state, count(*) AS n FROM ops.meter_stock GROUP BY state")})
    rows = conn.execute("""
        SELECT s.meter_id, s.meter_number, m.manufacturer_serial_as_printed AS serial, p.legal_name || ' ' || mm.model_code AS model,
               s.state, s.location_id, l.name AS location, s.moved_at, s.removed_at, s.reference, s.note, count(*) OVER () AS total
          FROM ops.meter_stock s
          JOIN registry.meter m ON m.id = s.meter_id
          JOIN catalog.meter_model mm ON mm.id = m.model_id
          JOIN catalog.manufacturer mf ON mf.id = mm.manufacturer_id
          JOIN tenancy.party p ON p.id = mf.party_id
          LEFT JOIN ops.stock_location l ON l.id = s.location_id
         WHERE s.state = %(state)s AND (%(location)s::uuid IS NULL OR s.location_id = %(location)s)
           AND (%(q)s::text IS NULL OR concat_ws(' ', s.meter_number, m.manufacturer_serial_as_printed, p.legal_name, mm.model_code, s.reference) ILIKE %(q)s)
         ORDER BY s.meter_number LIMIT %(limit)s""",
                        {"state": state, "location": location_id, "q": f"%{q.strip()}%" if q and q.strip() else None, "limit": limit}).fetchall()
    total = rows[0]["total"] if rows else 0
    return {"counts": counts, "total": total, "meters": [{k: v for k, v in r.items() if k != "total"} for r in rows]}


class MeterMovement(BaseModel):
    meter_ids: list[uuid.UUID] = Field(min_length=1, max_length=500)
    action: Literal["placed", "retired"]
    location_id: uuid.UUID | None = Field(None, description="the place the meters are put, when placed")
    moved_at: dt.datetime | None = Field(None, description="default now")
    reference: str | None = Field(None, max_length=200, description="delivery note, order or job number")
    note: str | None = Field(None, max_length=1000, description="required when retired: why")


@router.post("/meter-movements", status_code=201)
def move_meters(body: MeterMovement, conn=Depends(tenant_tx)) -> dict:
    """Put meters in a place, or retire them for good. All of them are recorded, or none."""
    _require(conn, PERMISSION)
    if (body.action == "placed") != (body.location_id is not None):
        raise HTTPException(status_code=422, detail="location_required")
    if body.action == "retired" and not _clean(body.note):
        raise HTTPException(status_code=422, detail="reason_required")
    at = body.moved_at or dt.datetime.now(dt.timezone.utc)
    if at.tzinfo is None:
        raise HTTPException(status_code=422, detail="time_zone_required")
    for meter_id in sorted(set(body.meter_ids)):
        row = conn.execute("""
            INSERT INTO ops.meter_movement (organization_id, meter_id, action, location_id, moved_at, reference, note, recorded_by)
            VALUES (tenancy.current_org(), %s, %s, %s, %s, %s, %s, tenancy.current_user_id()) RETURNING id""",
                           (meter_id, body.action, body.location_id, at, _clean(body.reference), _clean(body.note))).fetchone()
        _audit(conn, f"meter.{body.action}", "meter_movement", row["id"],
               {"meter_id": meter_id, "location_id": body.location_id, "moved_at": at, "reference": body.reference, "note": body.note})
    return {"moved": len(set(body.meter_ids))}


# -- supplies ---------------------------------------------------------------------------------------------

_ITEMS = """
    SELECT i.id, i.name, i.unit, i.reorder_at::text AS reorder_at, i.active, coalesce(t.n, 0)::text AS on_hand,
           i.active AND i.reorder_at IS NOT NULL AND coalesce(t.n, 0) <= i.reorder_at AS low
      FROM ops.supply_item i
      LEFT JOIN (SELECT item_id, sum(quantity) AS n FROM ops.supply_movement GROUP BY item_id) t ON t.item_id = i.id
"""


@router.get("/supplies")
def supplies(conn=Depends(tenant_tx)) -> dict:
    return {"supplies": conn.execute(f"{_ITEMS} ORDER BY i.active DESC, i.name").fetchall()}


@router.get("/supplies/{item_id}")
def supply(item_id: uuid.UUID, conn=Depends(tenant_tx)) -> dict:
    """One supply: what each place holds, and its latest movements."""
    item = conn.execute(f"{_ITEMS} WHERE i.id = %s", (item_id,)).fetchone()
    if not item:
        raise HTTPException(status_code=404, detail="not_found")
    places = conn.execute("""
        SELECT l.id, l.name, sum(m.quantity)::text AS on_hand FROM ops.supply_movement m JOIN ops.stock_location l ON l.id = m.location_id
         WHERE m.item_id = %s GROUP BY l.id, l.name HAVING sum(m.quantity) <> 0 ORDER BY l.name""", (item_id,)).fetchall()
    movements = conn.execute("""
        SELECT m.id, m.action, m.quantity::text AS quantity, l.name AS location, m.reference, m.note, m.recorded_at, u.display_name AS recorded_by
          FROM ops.supply_movement m JOIN ops.stock_location l ON l.id = m.location_id LEFT JOIN tenancy.app_user u ON u.id = m.recorded_by
         WHERE m.item_id = %s ORDER BY m.recorded_at DESC, m.id DESC LIMIT 100""", (item_id,)).fetchall()
    return {**item, "places": places, "movements": movements}


Quantity = Annotated[Decimal, Field(ge=0, lt=Decimal("1e12"), decimal_places=3)]


class NewSupply(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    unit: str = Field(min_length=1, max_length=50)
    reorder_at: Quantity | None = None


@router.post("/supplies", status_code=201)
def add_supply(body: NewSupply, conn=Depends(tenant_tx)) -> dict:
    _require(conn, PERMISSION)
    row = _named(conn, "INSERT INTO ops.supply_item (organization_id, name, unit, reorder_at) "
                 "VALUES (tenancy.current_org(), %s, %s, %s) RETURNING id", (_name(body.name), _name(body.unit), body.reorder_at))
    _audit(conn, "supply.create", "supply_item", row["id"], body.model_dump())
    return row


class SupplyChange(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=200)
    reorder_at: Quantity | None = None
    active: bool | None = None


@router.patch("/supplies/{item_id}")
def change_supply(item_id: uuid.UUID, body: SupplyChange, conn=Depends(tenant_tx)) -> dict:
    _require(conn, PERMISSION)
    changes = {k: v for k, v in body.model_dump(exclude_unset=True).items() if v is not None or k == "reorder_at"}
    if not changes:
        raise HTTPException(status_code=422, detail="nothing_to_change")
    if "name" in changes:
        changes["name"] = _name(changes["name"])
    sets = ", ".join(f"{k} = %({k})s" for k in changes)
    row = _named(conn, f"UPDATE ops.supply_item SET {sets} WHERE id = %(id)s RETURNING id", {**changes, "id": item_id})
    if not row:
        raise HTTPException(status_code=404, detail="not_found")
    _audit(conn, "supply.change", "supply_item", item_id, changes)
    return row


class SupplyMovement(BaseModel):
    action: Literal["received", "used", "moved", "counted"]
    location_id: uuid.UUID
    to_location_id: uuid.UUID | None = Field(None, description="where it goes, when moved")
    quantity: Quantity = Field(description="how many; for 'counted', how many are there")
    reference: str | None = Field(None, max_length=200)
    note: str | None = Field(None, max_length=1000)


@router.post("/supplies/{item_id}/movements", status_code=201)
def move_supply(item_id: uuid.UUID, body: SupplyMovement, conn=Depends(tenant_tx)) -> dict:
    """Receive, use, move or count a supply. A count records the difference from what the books say."""
    _require(conn, PERMISSION)
    if not conn.execute("SELECT 1 FROM ops.supply_item WHERE id = %s", (item_id,)).fetchone():
        raise HTTPException(status_code=404, detail="not_found")
    if body.action != "counted" and body.quantity == 0:
        raise HTTPException(status_code=422, detail="quantity_required")
    if (body.action == "moved") != (body.to_location_id is not None) or body.to_location_id == body.location_id:
        raise HTTPException(status_code=422, detail="location_required")
    transfer = None
    if body.action == "counted":
        held = conn.execute("SELECT ops.supply_on_hand(%s, %s) AS n", (item_id, body.location_id)).fetchone()["n"]
        lines = [(body.location_id, body.quantity - held)]
    elif body.action == "moved":
        transfer = uuid.uuid4()
        lines = [(body.location_id, -body.quantity), (body.to_location_id, body.quantity)]
    else:
        lines = [(body.location_id, body.quantity if body.action == "received" else -body.quantity)]
    for place, quantity in lines:
        row = conn.execute("""
            INSERT INTO ops.supply_movement (organization_id, item_id, location_id, action, quantity, transfer_id, reference, note, recorded_by)
            VALUES (tenancy.current_org(), %s, %s, %s, %s, %s, %s, %s, tenancy.current_user_id()) RETURNING id""",
                           (item_id, place, body.action, quantity, transfer, _clean(body.reference), _clean(body.note))).fetchone()
        _audit(conn, f"supply.{body.action}", "supply_movement", row["id"], {"item_id": item_id, "location_id": place, "quantity": quantity})
    return {"id": item_id}
