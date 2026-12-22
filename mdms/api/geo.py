"""Map (N3, D-84): where installed meters are, from the coordinates on their installation records.

Every installed meter is returned, with or without coordinates, so none is silently missing from the map.
The screen filters and groups them. Everything is read under the organization's row-level security.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from mdms.api.deps import tenant_tx
from mdms.api.layouts import LOCATION_JSON

router = APIRouter(prefix="/api/map", tags=["map"])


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
    s = request.app.state.settings
    base = {"tile_url": s.map_tile_url, "attribution": s.map_attribution, "max_zoom": s.map_max_zoom} if s.map_tile_url else None
    return {"meters": rows, "base_map": base}
