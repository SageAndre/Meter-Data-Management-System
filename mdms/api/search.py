"""Unified search (W1, OW-P3): one query, typed results.

Every result names its entity type and what it matched on, so a number that is both a meter number and
part of a device ID shows up under both types instead of being silently picked. Row-level security keeps
results inside the organization: this module adds no tenant filter of its own and needs none.
"""

from __future__ import annotations

import re

from fastapi import APIRouter, Depends, Query

from mdms import meter_numbers
from mdms.api.deps import tenant_tx

router = APIRouter(prefix="/api", tags=["search"])

PER_TYPE = 10
_HEX = re.compile(r"^[0-9A-Fa-f:\-\s]+$")


def _like(text: str) -> str:
    """A contains pattern with the user's own % and _ taken literally."""
    return "%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


@router.get("/search")
def search(conn=Depends(tenant_tx), q: str = Query(..., min_length=2, max_length=100)) -> dict:
    """Meters, device identities, clients, sites, network-server registrations and gateways matching q."""
    text = q.strip()
    if len(text) < 2:
        return {"query": text, "results": []}
    query = text
    # D-91: letters in front of a meter's printed number are not part of it; search for the number itself.
    text = meter_numbers.digits_of(text) or text
    hex_digits = re.sub(r"[^0-9A-Fa-f]", "", text).upper() if _HEX.match(text) else None
    p = {
        "raw": _like(text),
        # Serials are stored normalized (trim, no spaces, upper case): compare like with like.
        "serial": _like(re.sub(r"\s+", "", text).upper()),
        # Hex identities are stored as upper-case digits without separators (normalization upper_hex).
        "hex": _like(hex_digits) if hex_digits and len(hex_digits) >= 2 else None,
        "n": PER_TYPE,
    }
    results: list[dict] = []

    results += conn.execute("""
        SELECT 'meter' AS type, m.id, c.meter_number AS label,
               p.legal_name || ' ' || mm.model_code || ' · ' || m.manufacturer_serial_as_printed AS detail,
               array_remove(ARRAY[CASE WHEN c.meter_number ILIKE %(raw)s THEN 'meter_number' END,
                                  CASE WHEN m.manufacturer_serial_normalized ILIKE %(serial)s THEN 'serial' END], NULL) AS matched_on,
               m.id AS meter_id, NULL::uuid AS integration_id
          FROM registry.meter_custody c
          JOIN registry.meter m ON m.id = c.meter_id
          JOIN catalog.meter_model mm ON mm.id = m.model_id
          JOIN catalog.manufacturer mf ON mf.id = mm.manufacturer_id
          JOIN tenancy.party p ON p.id = mf.party_id
         WHERE c.valid_during @> now()
           AND (c.meter_number ILIKE %(raw)s OR m.manufacturer_serial_normalized ILIKE %(serial)s)
         ORDER BY c.meter_number LIMIT %(n)s""", p).fetchall()

    results += conn.execute("""
        SELECT 'device_identity' AS type, di.id, di.identity_value AS label,
               ns.code || CASE WHEN upper_inf(di.valid_during) THEN '' ELSE ' (ended)' END
                       || coalesce(' · ' || cu.meter_number, '') AS detail,
               ARRAY['identity'] AS matched_on, l.meter_id, NULL::uuid AS integration_id
          FROM registry.device_identity di
          JOIN catalog.identity_namespace ns ON ns.id = di.namespace_id
          LEFT JOIN registry.meter_communication_link l
                 ON l.communication_device_id = di.communication_device_id AND l.superseded_by IS NULL
                AND l.valid_during @> now()
          LEFT JOIN registry.meter_custody cu ON cu.meter_id = l.meter_id AND cu.valid_during @> now()
         WHERE di.identity_value ILIKE %(raw)s OR (%(hex)s::text IS NOT NULL AND di.identity_value ILIKE %(hex)s)
         ORDER BY upper_inf(di.valid_during) DESC, di.identity_value LIMIT %(n)s""", p).fetchall()

    results += conn.execute("""
        SELECT 'client' AS type, cu.id, cu.name AS label,
               cu.customer_type || coalesce(' · ' || cu.reference, '') AS detail,
               array_remove(ARRAY[CASE WHEN cu.name ILIKE %(raw)s THEN 'name' END,
                                  CASE WHEN cu.reference ILIKE %(raw)s THEN 'reference' END], NULL) AS matched_on,
               NULL::uuid AS meter_id, NULL::uuid AS integration_id
          FROM client.customer cu
         WHERE cu.name ILIKE %(raw)s OR cu.reference ILIKE %(raw)s
         ORDER BY cu.name LIMIT %(n)s""", p).fetchall()

    results += conn.execute("""
        SELECT 'site' AS type, s.id, s.name AS label,
               concat_ws(' · ', s.address, (SELECT cu.name FROM client.customer_site cs JOIN client.customer cu ON cu.id = cs.customer_id
                                              WHERE cs.site_id = s.id AND cs.valid_during @> now() LIMIT 1)) AS detail,
               array_remove(ARRAY[CASE WHEN s.name ILIKE %(raw)s THEN 'name' END,
                                  CASE WHEN s.address ILIKE %(raw)s THEN 'address' END], NULL) AS matched_on,
               NULL::uuid AS meter_id, NULL::uuid AS integration_id
          FROM client.site s
         WHERE s.name ILIKE %(raw)s OR s.address ILIKE %(raw)s
         ORDER BY s.name LIMIT %(n)s""", p).fetchall()

    results += conn.execute("""
        SELECT 'registration' AS type, r.id, r.external_device_ref AS label,
               i.name || CASE WHEN upper_inf(r.valid_during) THEN '' ELSE ' (closed)' END AS detail,
               ARRAY['network_reference'] AS matched_on, NULL::uuid AS meter_id, r.integration_id
          FROM ingest.integration_registration r
          JOIN ingest.integration i ON i.id = r.integration_id
         WHERE r.external_device_ref ILIKE %(raw)s OR (%(hex)s::text IS NOT NULL AND upper(r.external_device_ref) ILIKE %(hex)s)
         ORDER BY upper_inf(r.valid_during) DESC, r.external_device_ref LIMIT %(n)s""", p).fetchall()

    # Gateways by their network-server reference (W5); the id is derived from the reference, which is the key.
    results += conn.execute("""
        SELECT 'gateway' AS type, md5(g.gateway_ref)::uuid AS id, g.gateway_ref AS label,
               count(*) || ' receptions in 30 days' AS detail, ARRAY['gateway_reference'] AS matched_on,
               NULL::uuid AS meter_id, NULL::uuid AS integration_id
          FROM ingest.gateway_reception g
         WHERE g.gateway_ref ILIKE %(raw)s AND g.raw_message_received_at >= now() - interval '30 days'
         GROUP BY g.gateway_ref ORDER BY g.gateway_ref LIMIT %(n)s""", p).fetchall()

    return {"query": query, "results": results}
