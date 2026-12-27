"""Client workspace (2026-12-22): client categories, the client list, and a client with its installed meters.

Monitoring follows installation: the meters shown for a client are the ones installed at measurement points
of its sites now (client.meter_summary), each with usage today and month to date (D-41 boundaries).
Writes go through row-level security (client.manage) and are audited.
"""

from __future__ import annotations

import json
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from mdms.api.communication import communication_of
from mdms.api.deps import tenant_tx
from mdms.client.usage import meter_summary_with_usage

router = APIRouter(prefix="/api", tags=["clients"])


def _require(conn, permission: str) -> None:
    """An update that row-level security filters out would look like 'not found'; say 'not allowed' instead."""
    if not conn.execute("SELECT tenancy.has_permission(%s) AS ok", (permission,)).fetchone()["ok"]:
        raise HTTPException(status_code=403, detail="not_allowed")


# -- categories -----------------------------------------------------------------------------------------

@router.get("/client-categories")
def categories(conn=Depends(tenant_tx)) -> dict:
    rows = conn.execute("""
        SELECT k.id, k.code, k.name, k.display_order, k.active,
               (SELECT count(*) FROM client.customer c WHERE c.category_id = k.id) AS clients
          FROM client.customer_category k ORDER BY k.display_order, k.name""").fetchall()
    return {"categories": rows}


class NewCategory(BaseModel):
    code: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,63}$")
    name: str = Field(min_length=1, max_length=100)
    display_order: int = Field(100, ge=0, le=10000)


@router.post("/client-categories", status_code=201)
def add_category(body: NewCategory, conn=Depends(tenant_tx)) -> dict:
    row = conn.execute("INSERT INTO client.customer_category (organization_id, code, name, display_order) "
                       "VALUES (tenancy.current_org(), %s, %s, %s) RETURNING id",
                       (body.code, body.name.strip(), body.display_order)).fetchone()
    conn.execute("SELECT audit.write('client_category.create', 'client', 'customer_category', %s, %s::jsonb)",
                 (row["id"], json.dumps(body.model_dump())))
    return {"id": row["id"]}


class CategoryChange(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=100)
    display_order: int | None = Field(None, ge=0, le=10000)
    active: bool | None = None


@router.patch("/client-categories/{category_id}")
def change_category(category_id: uuid.UUID, body: CategoryChange, conn=Depends(tenant_tx)) -> dict:
    _require(conn, "client.manage")
    changes = body.model_dump(exclude_none=True)
    if not changes:
        raise HTTPException(status_code=422, detail="nothing_to_change")
    sets = ", ".join(f"{k} = %({k})s" for k in changes)
    row = conn.execute(f"UPDATE client.customer_category SET {sets} WHERE id = %(id)s RETURNING id",
                       {**changes, "id": category_id}).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="not_found")
    conn.execute("SELECT audit.write('client_category.change', 'client', 'customer_category', %s, %s::jsonb)",
                 (category_id, json.dumps(changes)))
    return {"id": category_id}


# -- clients --------------------------------------------------------------------------------------------

@router.get("/clients")
def list_clients(conn=Depends(tenant_tx), category: str | None = Query(None, description="category id, or 'none'"),
                 q: str | None = Query(None, max_length=100), status: str | None = Query(None, pattern="^(active|inactive)$")) -> dict:
    """Clients with sites, installed meters and how many are Online, Delayed, Offline or Unknown (W2)."""
    where, p = ["true"], {}
    if category == "none":
        where.append("c.category_id IS NULL")
    elif category:
        try:
            p["category"] = uuid.UUID(category)
        except ValueError:
            raise HTTPException(status_code=422, detail="invalid_category") from None
        where.append("c.category_id = %(category)s")
    if q and q.strip():
        where.append("(o.name ILIKE %(q)s OR o.reference ILIKE %(q)s OR o.customer_type ILIKE %(q)s)")
        p["q"] = "%" + q.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    if status:
        where.append("o.status = %(status)s"); p["status"] = status
    rows = conn.execute(f"""
        SELECT o.customer_id AS id, o.name, o.customer_type, o.reference, o.status, c.category_id, k.name AS category,
               o.sites, o.meters_installed, o.meters_online, o.meters_delayed, o.meters_offline, o.meters_unknown,
               o.meters_with_alarms
          FROM client.client_overview o
          JOIN client.customer c ON c.id = o.customer_id
          LEFT JOIN client.customer_category k ON k.id = c.category_id
         WHERE {' AND '.join(where)}
         ORDER BY o.name""", p).fetchall()
    return {"clients": rows}


@router.get("/clients/{client_id}")
def client_detail(client_id: uuid.UUID, conn=Depends(tenant_tx)) -> dict:
    """One client: details, its sites now, and its installed meters with the at-a-glance summary."""
    client = conn.execute("""
        SELECT c.id, c.name, c.customer_type, c.reference, c.status, c.created_at, c.category_id, k.name AS category
          FROM client.customer c LEFT JOIN client.customer_category k ON k.id = c.category_id
         WHERE c.id = %s""", (client_id,)).fetchone()
    if not client:
        raise HTTPException(status_code=404, detail="not_found")
    sites = conn.execute("""
        SELECT s.id, s.name, s.address, lower(cs.valid_during) AS since,
               (SELECT count(*) FROM client.measurement_point mp WHERE mp.site_id = s.id) AS measurement_points
          FROM client.customer_site cs JOIN client.site s ON s.id = cs.site_id
         WHERE cs.customer_id = %s AND cs.valid_during @> now() ORDER BY s.name""", (client_id,)).fetchall()
    meters = meter_summary_with_usage(conn, client_id)
    ids = [m["meter_id"] for m in meters]
    latest = _latest_values(conn, ids)
    for m in meters:
        m.update(latest.get(m["meter_id"], {"last_readings": [], "latest_measurements": []}))
        m["snr"] = None if m.get("snr") is None else str(m["snr"])
        m["communication"] = communication_of(m)
        for k in ("expected_interval", "offline_after"):
            m.pop(k, None)
    return {"client": client, "sites": sites, "meters": meters}


def _latest_values(conn, meter_ids: list) -> dict:
    """For each meter: the latest current reading per register, and the latest diagnostic, status or
    signal measurement per type (battery, temperature, ...: whatever its decoder produces)."""
    out: dict = {m: {"last_readings": [], "latest_measurements": []} for m in meter_ids}
    if not meter_ids:
        return out
    # One index lookup per meter and register (or type), so the time doesn't grow with the history.
    for r in conn.execute("""
        SELECT reg.meter_id, mr.register_code AS register, r.value::text AS value, r.unit, r.measured_at, r.quality_status,
               (SELECT d.raw_message_id FROM decoding.decoded_message d
                 WHERE d.id = r.decoded_message_id AND d.raw_message_received_at = r.decoded_received_at) AS raw_message_id
          FROM registry.meter_register reg
          JOIN catalog.meter_model_register mr ON mr.id = reg.meter_model_register_id
          CROSS JOIN LATERAL (
            SELECT x.value, x.unit, x.measured_at, x.quality_status, x.decoded_message_id, x.decoded_received_at
              FROM observation.meter_reading x
             WHERE x.organization_id = (SELECT tenancy.current_org()) AND x.meter_register_id = reg.id AND x.superseded_by IS NULL
             ORDER BY x.measured_at DESC, x.received_at DESC LIMIT 1) r
         WHERE reg.meter_id = ANY(%s)
         ORDER BY reg.meter_id, reg.id""", (meter_ids,)):
        out[r.pop("meter_id")]["last_readings"].append(r)
    for r in conn.execute("""
        SELECT m.id AS meter_id, t.code AS type, t.category,
               coalesce(x.value_numeric::text, x.value_text, x.value_bool::text) AS value, x.unit, x.measured_at,
               (SELECT d.raw_message_id FROM decoding.decoded_message d
                 WHERE d.id = x.decoded_message_id AND d.raw_message_received_at = x.decoded_received_at) AS raw_message_id
          FROM unnest(%s::uuid[]) AS m(id)
          JOIN catalog.measurement_type t ON t.category IN ('diagnostic','status','signal')
          CROSS JOIN LATERAL (
            SELECT v.* FROM observation.measurement v
             WHERE v.organization_id = (SELECT tenancy.current_org()) AND v.meter_id = m.id
               AND v.measurement_type_id = t.id AND v.superseded_by IS NULL
             ORDER BY v.measured_at DESC, v.received_at DESC LIMIT 1) x
         ORDER BY m.id, t.id""", (meter_ids,)):
        out[r.pop("meter_id")]["latest_measurements"].append(r)
    return out


class NewClient(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    customer_type: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,63}$", description="free label, e.g. school, mall, house")
    category_id: uuid.UUID | None = None
    reference: str | None = Field(None, max_length=100)


@router.post("/clients", status_code=201)
def add_client(body: NewClient, conn=Depends(tenant_tx)) -> dict:
    row = conn.execute("INSERT INTO client.customer (organization_id, name, customer_type, category_id, reference, created_by) "
                       "VALUES (tenancy.current_org(), %s, %s, %s, %s, tenancy.current_user_id()) RETURNING id",
                       (body.name.strip(), body.customer_type, body.category_id, body.reference)).fetchone()
    conn.execute("SELECT audit.write('client.create', 'client', 'customer', %s, %s::jsonb)",
                 (row["id"], body.model_dump_json()))
    return {"id": row["id"]}


class ClientChange(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=200)
    customer_type: str | None = Field(None, pattern=r"^[a-z0-9][a-z0-9_-]{0,63}$")
    category_id: uuid.UUID | None = None
    clear_category: bool = False
    reference: str | None = Field(None, max_length=100)
    status: str | None = Field(None, pattern="^(active|inactive)$")


@router.patch("/clients/{client_id}")
def change_client(client_id: uuid.UUID, body: ClientChange, conn=Depends(tenant_tx)) -> dict:
    _require(conn, "client.manage")
    changes = body.model_dump(exclude_none=True, exclude={"clear_category"})
    if body.clear_category:
        changes["category_id"] = None
    if not changes:
        raise HTTPException(status_code=422, detail="nothing_to_change")
    sets = ", ".join(f"{k} = %({k})s" for k in changes)
    row = conn.execute(f"UPDATE client.customer SET {sets} WHERE id = %(id)s RETURNING id",
                       {**changes, "id": client_id}).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="not_found")
    conn.execute("SELECT audit.write('client.change', 'client', 'customer', %s, %s::jsonb)",
                 (client_id, json.dumps({k: (str(v) if isinstance(v, uuid.UUID) else v) for k, v in changes.items()})))
    return {"id": client_id}
