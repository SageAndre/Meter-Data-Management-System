"""Map (N3 and N4, D-84): where installed meters are, from the coordinates on their installation records.

Every installed meter is returned, with or without coordinates, so none is silently missing from the map.
The screen filters and groups them. Everything is read under the organization's row-level security.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from mdms.api.deps import tenant_tx
from mdms.api.gateways import PLACE, gateways
from mdms.api.layouts import LOCATION_JSON

router = APIRouter(prefix="/api/map", tags=["map"])


def base_map(request: Request) -> dict | None:
    s = request.app.state.settings
    return {"tile_url": s.map_tile_url, "attribution": s.map_attribution, "max_zoom": s.map_max_zoom} if s.map_tile_url else None


@router.get("/meters")
def map_meters(request: Request, conn=Depends(tenant_tx)) -> dict:
    """Meters installed now: identity, customer, place, communication state, open exceptions, coordinates."""
    rows = conn.execute(f"""
        SELECT a.installation_id, a.meter_id, cu.meter_number, m.manufacturer_serial_as_printed AS serial, mm.id AS model_id,
               p.legal_name || ' ' || mm.model_code AS model, a.customer_id AS client_id, c.name AS client,
               a.site_id, s.name AS site, s.address, mp.name AS measurement_point, a.installed_earliest, a.installed_latest,
               coalesce(mc.communication_state, 'unknown') AS communication_state, mc.last_uplink_at,
               coalesce(x.n, 0) AS open_exceptions,
               {LOCATION_JSON.format(installation="a.installation_id")} AS location
          FROM client.meter_assignment a
          JOIN client.customer c ON c.id = a.customer_id
          JOIN client.site s ON s.id = a.site_id
          JOIN client.measurement_point mp ON mp.id = a.measurement_point_id
          JOIN registry.meter m ON m.id = a.meter_id
          JOIN catalog.meter_model mm ON mm.id = m.model_id
          JOIN catalog.manufacturer mf ON mf.id = mm.manufacturer_id
          JOIN tenancy.party p ON p.id = mf.party_id
          LEFT JOIN registry.meter_custody cu ON cu.meter_id = a.meter_id AND cu.organization_id = a.organization_id
                                             AND cu.valid_during @> now()
          LEFT JOIN client.meter_communication mc ON mc.meter_id = a.meter_id
          LEFT JOIN (SELECT meter_id, count(*) AS n FROM ops.exception
                      WHERE status IN ('open', 'acknowledged') GROUP BY meter_id) x ON x.meter_id = a.meter_id
         WHERE a.possible_during @> now() AND a.site_owned_during @> now()
         ORDER BY cu.meter_number, a.meter_id""").fetchall()
    return {"meters": rows, "base_map": base_map(request)}


@router.get("/infrastructure")
def map_infrastructure(conn=Depends(tenant_tx)) -> dict:
    """The other layers: gateways (heard in the last 30 days, or with a recorded place) and sites with their boundary.
    Those without a place or boundary are listed too, so they can be completed."""
    heard = gateways(days=30, q=None, conn=conn)["gateways"]
    silent = conn.execute(f"""
        SELECT p.gateway_ref, 0 AS receptions, 0 AS meters, 0 AS unresolved_receptions, NULL AS last_received_at,
               NULL AS avg_rssi, NULL AS avg_snr, {PLACE.format(ref="p.gateway_ref")} AS place
          FROM client.gateway_current_place p WHERE p.gateway_ref <> ALL(%s) ORDER BY p.gateway_ref""",
                          ([g["gateway_ref"] for g in heard],)).fetchall()
    sites = conn.execute("""
        SELECT s.id, s.name, s.address, s.latitude::text, s.longitude::text, s.boundary, c.id AS client_id, c.name AS client,
               (SELECT count(*) FROM client.meter_assignment a WHERE a.site_id = s.id AND a.possible_during @> now()
                                                                 AND a.site_owned_during @> now()) AS meters
          FROM client.site s
          JOIN client.customer_site cs ON cs.site_id = s.id AND cs.valid_during @> now()
          JOIN client.customer c ON c.id = cs.customer_id
         ORDER BY s.name, s.id""").fetchall()
    return {"gateways": heard + silent, "sites": sites}
