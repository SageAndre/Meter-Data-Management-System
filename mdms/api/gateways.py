"""Gateway view (W5, OW-P9): what each gateway heard, from the receptions already stored with every message.

A gateway is identified by its network-server reference (`ingest.gateway_reception.gateway_ref`). Its name and
place are what the organization recorded (N4, `client.gateway_place`, append-only); nothing here invents them.
Everything is read under the organization's row-level security, so a gateway shared by several
organizations shows each one only its own receptions.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import Field

from mdms.api.deps import tenant_tx
from mdms.api.layouts import LocationChange, _audit, _require, _write, check_capture

router = APIRouter(prefix="/api", tags=["gateways"])

# Receptions with the meter their message resolves to now (if any).
_RX = """
    SELECT g.gateway_ref, g.rssi, g.snr, g.raw_message_id, g.raw_message_received_at AS received_at,
           coalesce(g.gateway_time, g.raw_message_received_at) AS heard_at, r.meter_id
      FROM ingest.gateway_reception g
      LEFT JOIN ingest.message_resolution r ON r.raw_message_id = g.raw_message_id
                                           AND r.raw_message_received_at = g.raw_message_received_at
                                           AND r.superseded_by IS NULL AND r.outcome = 'resolved'
     WHERE g.raw_message_received_at >= now() - make_interval(days => %(days)s)
"""


PLACE = """(SELECT jsonb_build_object('name', g.name, 'latitude', g.latitude::text, 'longitude', g.longitude::text,
      'captured_at', g.captured_at, 'captured_by', g.captured_by, 'capture_method', g.capture_method, 'accuracy_m', g.accuracy_m::text)
   FROM client.gateway_current_place g WHERE g.gateway_ref = {ref})"""


@router.get("/gateways")
def gateways(days: int = Query(30, ge=1, le=366), q: str | None = None, conn=Depends(tenant_tx)) -> dict:
    """Every gateway that heard this organization's messages in the period: meters heard, receptions,
    messages that resolved to no meter, last reception, and average signal."""
    p = {"days": days, "q": f"%{q.strip()}%" if q else None}
    rows = conn.execute(f"""
        WITH rx AS ({_RX})
        SELECT gateway_ref, count(*) AS receptions, count(DISTINCT meter_id) AS meters,
               count(*) FILTER (WHERE meter_id IS NULL) AS unresolved_receptions,
               max(received_at) AS last_received_at,
               round(avg(rssi), 1)::text AS avg_rssi, round(avg(snr), 1)::text AS avg_snr,
               {PLACE.format(ref="rx.gateway_ref")} AS place
          FROM rx
         WHERE %(q)s::text IS NULL OR gateway_ref ILIKE %(q)s
            OR EXISTS (SELECT 1 FROM client.gateway_current_place n WHERE n.gateway_ref = rx.gateway_ref AND n.name ILIKE %(q)s)
         GROUP BY gateway_ref ORDER BY max(received_at) DESC, gateway_ref""", p).fetchall()
    return {"days": days, "gateways": rows}


@router.get("/gateways/{gateway_ref}")
def gateway(gateway_ref: str, days: int = Query(30, ge=1, le=366), conn=Depends(tenant_tx)) -> dict:
    """One gateway: the meters it hears (receptions, last heard, average and latest signal), its daily
    reception counts and signal, and its latest receptions, each linked to the message."""
    p = {"days": days, "gw": gateway_ref}
    meters = conn.execute(f"""
        WITH rx AS ({_RX} AND g.gateway_ref = %(gw)s)
        SELECT rx.meter_id, cu.meter_number, ms.customer_id, c.name AS customer_name, count(*) AS receptions,
               max(rx.received_at) AS last_received_at, round(avg(rx.rssi), 1)::text AS avg_rssi,
               round(avg(rx.snr), 1)::text AS avg_snr,
               (array_agg(rx.rssi ORDER BY rx.received_at DESC))[1] AS latest_rssi,
               (array_agg(rx.snr::text ORDER BY rx.received_at DESC))[1] AS latest_snr
          FROM rx
          LEFT JOIN registry.meter_custody cu ON cu.meter_id = rx.meter_id AND cu.valid_during @> now()
          LEFT JOIN client.meter_summary ms ON ms.meter_id = rx.meter_id
          LEFT JOIN client.customer c ON c.id = ms.customer_id
         GROUP BY rx.meter_id, cu.meter_number, ms.customer_id, c.name
         ORDER BY rx.meter_id IS NULL, count(*) DESC, cu.meter_number""", p).fetchall()
    places = conn.execute("""
        SELECT g.id, g.name, g.latitude::text, g.longitude::text, g.captured_at, g.captured_by, g.capture_method,
               g.accuracy_m::text, g.replace_reason, g.recorded_at,
               NOT EXISTS (SELECT 1 FROM client.gateway_place n WHERE n.replaces_id = g.id) AS current
          FROM client.gateway_place g WHERE g.gateway_ref = %(gw)s ORDER BY g.recorded_at DESC, g.id DESC""", p).fetchall()
    if not meters and not places:
        raise HTTPException(status_code=404, detail="not_found")
    tz = conn.execute("SELECT default_time_zone AS tz FROM tenancy.organization WHERE id = tenancy.current_org()").fetchone()["tz"]
    daily = conn.execute(f"""
        WITH rx AS ({_RX} AND g.gateway_ref = %(gw)s)
        SELECT (heard_at AT TIME ZONE %(tz)s)::date::text AS day, count(*) AS receptions,
               count(DISTINCT meter_id) AS meters, round(avg(rssi), 1)::text AS avg_rssi, round(avg(snr), 1)::text AS avg_snr
          FROM rx GROUP BY 1 ORDER BY 1""", {**p, "tz": tz or "UTC"}).fetchall()
    recent = conn.execute(f"""
        WITH rx AS ({_RX} AND g.gateway_ref = %(gw)s)
        SELECT rx.raw_message_id, rx.received_at, rx.rssi, rx.snr::text AS snr, rx.meter_id, cu.meter_number,
               m.external_device_ref, m.fport
          FROM rx
          JOIN ingest.raw_message m ON m.id = rx.raw_message_id AND m.received_at = rx.received_at
          LEFT JOIN registry.meter_custody cu ON cu.meter_id = rx.meter_id AND cu.valid_during @> now()
         ORDER BY rx.received_at DESC LIMIT 50""", p).fetchall()
    return {"gateway_ref": gateway_ref, "days": days, "meters": meters, "daily": daily, "recent": recent,
            "receptions": sum(m["receptions"] for m in meters),
            "place": next((x for x in places if x["current"]), None), "earlier_places": [x for x in places if not x["current"]]}


class GatewayPlace(LocationChange):
    """Where a gateway is installed: its own record, never a meter's position."""
    name: str | None = Field(None, max_length=200, description="the organization's own name for the gateway")


@router.post("/gateways/{gateway_ref}/place", status_code=201)
def set_gateway_place(gateway_ref: str, body: GatewayPlace, conn=Depends(tenant_tx)) -> dict:
    """Record where a gateway is, or replace that with a reason. Earlier places are kept."""
    _require(conn, "integration.manage")
    check_capture(body)
    cur = conn.execute("SELECT id FROM client.gateway_current_place WHERE gateway_ref = %s", (gateway_ref,)).fetchone()
    # Only a gateway that heard this organization's messages: a mistyped reference would never match anything.
    if not cur and not conn.execute("SELECT 1 FROM ingest.gateway_reception WHERE gateway_ref = %s LIMIT 1", (gateway_ref,)).fetchone():
        raise HTTPException(status_code=404, detail="not_found")
    reason = body.reason.strip() if body.reason else None
    if cur and not reason:
        raise HTTPException(status_code=422, detail="location_reason_required")
    row = _write(conn, """
        INSERT INTO client.gateway_place (organization_id, gateway_ref, name, latitude, longitude, captured_at, captured_by,
               capture_method, accuracy_m, replaces_id, replace_reason, recorded_by)
        VALUES (tenancy.current_org(), %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, tenancy.current_user_id()) RETURNING id""",
                 (gateway_ref, (body.name or "").strip() or None, body.latitude, body.longitude, body.captured_at,
                  body.captured_by.strip(), body.capture_method, body.accuracy_m, cur and cur["id"], reason if cur else None))
    _audit(conn, "gateway.place", "gateway_place", row["id"],
           {**body.model_dump(), "gateway_ref": gateway_ref, "replaces": cur and cur["id"]}, reason)
    return {"id": row["id"], "replaces": cur and cur["id"]}


def meter_reception_history(conn, meter_id: uuid.UUID, days: int) -> list[dict]:
    """Per day in the organization's time zone (by gateway time, else received time): receptions, gateways and the best signal of each uplink,
    averaged (for the meter's network tab)."""
    tz = conn.execute("SELECT default_time_zone AS tz FROM tenancy.organization WHERE id = tenancy.current_org()").fetchone()["tz"]
    return conn.execute("""
        WITH rx AS (
          SELECT g.raw_message_id, g.raw_message_received_at AS received_at, g.gateway_ref, g.rssi, g.snr,
                 (coalesce(g.gateway_time, g.raw_message_received_at) AT TIME ZONE %(tz)s)::date AS day
            FROM ingest.message_resolution r
            JOIN ingest.gateway_reception g ON g.raw_message_id = r.raw_message_id
                                           AND g.raw_message_received_at = r.raw_message_received_at
           WHERE r.meter_id = %(meter)s AND r.superseded_by IS NULL
             AND r.raw_message_received_at >= now() - make_interval(days => %(days)s)),
        up AS (SELECT day, raw_message_id, max(rssi) AS best_rssi, max(snr) AS best_snr FROM rx GROUP BY 1, 2)
        SELECT d.day::text AS day, d.uplinks, x.receptions, x.gateways, d.avg_best_rssi, d.avg_best_snr
          FROM (SELECT day, count(*) AS uplinks, round(avg(best_rssi), 1)::text AS avg_best_rssi,
                       round(avg(best_snr), 1)::text AS avg_best_snr FROM up GROUP BY day) d
          JOIN (SELECT day, count(*) AS receptions, count(DISTINCT gateway_ref) AS gateways FROM rx GROUP BY day) x
            ON x.day = d.day
         ORDER BY d.day""", {"meter": meter_id, "days": days, "tz": tz or "UTC"}).fetchall()
