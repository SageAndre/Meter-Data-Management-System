"""Message explorer (A3): every uplink as received, with its evidence chain.

Raw message -> delivery envelope -> gateway receptions -> correlation -> resolution (all versions) ->
decodings (all versions, with byte-level evidence) -> observations. Nothing here changes data.
"""

from __future__ import annotations

import datetime as dt
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query

from mdms.api.deps import tenant_tx

router = APIRouter(prefix="/api", tags=["messages"])


def _hex(b) -> str | None:
    return bytes(b).hex().upper() if b is not None else None


@router.get("/messages")
def list_messages(conn=Depends(tenant_tx),
                  integration_id: uuid.UUID | None = None,
                  meter_id: uuid.UUID | None = None,
                  device_ref: str | None = Query(None, max_length=200),
                  outcome: str | None = Query(None, pattern="^(resolved|ambiguous|unresolved|outside_custody|unprocessed)$"),
                  received_from: dt.datetime | None = None,
                  received_to: dt.datetime | None = None,
                  before: str | None = Query(None, description="cursor from the previous page"),
                  limit: int = Query(50, ge=1, le=200)) -> dict:
    """Uplinks newest first, with resolution and decoding outcome. Keyset pagination with `before`."""
    where, p = ["true"], {"limit": limit + 1}
    if integration_id:
        where.append("m.integration_id = %(integration)s"); p["integration"] = integration_id
    if meter_id:
        where.append("r.meter_id = %(meter)s"); p["meter"] = meter_id
    if device_ref:
        where.append("m.external_device_ref ILIKE %(ref)s"); p["ref"] = f"%{device_ref.strip()}%"
    if outcome == "unprocessed":
        where.append("r.id IS NULL")
    elif outcome:
        where.append("r.outcome = %(outcome)s"); p["outcome"] = outcome
    if received_from:
        where.append("m.received_at >= %(from)s"); p["from"] = received_from
    if received_to:
        where.append("m.received_at < %(to)s"); p["to"] = received_to
    if before:
        try:
            ts, mid = before.split("|", 1)
            p["b_ts"], p["b_id"] = dt.datetime.fromisoformat(ts), uuid.UUID(mid)
        except ValueError:
            raise HTTPException(status_code=422, detail="invalid_cursor") from None
        where.append("(m.received_at, m.id) < (%(b_ts)s, %(b_id)s)")
    # The page is picked first and everything else is looked up for its rows only, so the time does not grow with
    # the history. One meter's messages come from its own resolutions, never by walking everyone's messages.
    of_meter, resolution = "", ""
    if meter_id:
        of_meter = """WITH r AS MATERIALIZED (
            SELECT id, raw_message_id, raw_message_received_at, meter_id, outcome FROM ingest.message_resolution
             WHERE meter_id = %(meter)s AND superseded_by IS NULL)"""
        resolution = "JOIN r ON r.raw_message_id = m.id AND r.raw_message_received_at = m.received_at"
    elif outcome:
        resolution = """LEFT JOIN ingest.message_resolution r
            ON r.raw_message_id = m.id AND r.raw_message_received_at = m.received_at AND r.superseded_by IS NULL"""
    page = f"""({of_meter} SELECT m.* FROM ingest.raw_message m {resolution}
                 WHERE {' AND '.join(where)}
                 ORDER BY m.received_at DESC, m.id DESC LIMIT %(limit)s) m"""
    rows = conn.execute(f"""
        SELECT m.id, m.received_at, m.integration_id, i.name AS integration, m.external_device_ref, m.fport,
               m.payload_status, m.payload_length, m.payload, m.frame_counter,
               (SELECT count(*) FROM ingest.gateway_reception g
                 WHERE g.raw_message_id = m.id AND g.raw_message_received_at = m.received_at) AS gateways,
               (SELECT min(g.gateway_time) FROM ingest.gateway_reception g
                 WHERE g.raw_message_id = m.id AND g.raw_message_received_at = m.received_at) AS first_gateway_time,
               r.outcome AS resolution, r.meter_id, c.meter_number,
               d.outcome AS decoding, o.correlation_status AS correlation
          FROM {page}
          JOIN ingest.integration i ON i.id = m.integration_id
          LEFT JOIN ingest.message_resolution r ON r.raw_message_id = m.id AND r.raw_message_received_at = m.received_at
                                               AND r.superseded_by IS NULL
          LEFT JOIN registry.meter_custody c ON c.meter_id = r.meter_id AND c.valid_during @> m.received_at
          LEFT JOIN decoding.decoded_message d ON d.raw_message_id = m.id AND d.raw_message_received_at = m.received_at
                                              AND d.is_current
          LEFT JOIN ingest.transmission_observation o ON o.raw_message_id = m.id AND o.raw_message_received_at = m.received_at
                                                     AND o.superseded_by IS NULL
         ORDER BY m.received_at DESC, m.id DESC""", p).fetchall()
    more = len(rows) > limit
    rows = rows[:limit]
    for r in rows:
        r["payload_hex"] = _hex(r.pop("payload"))
    cursor = f"{rows[-1]['received_at'].isoformat()}|{rows[-1]['id']}" if more and rows else None
    return {"messages": rows, "next_cursor": cursor}


@router.get("/messages/{message_id}")
def message_detail(message_id: uuid.UUID, conn=Depends(tenant_tx)) -> dict:
    """The whole evidence chain of one uplink."""
    m = conn.execute("""
        SELECT m.id, m.received_at, m.ordinal, m.integration_id, i.name AS integration, i.integration_type,
               m.external_device_ref, m.fport, m.payload_status, m.payload_length, m.payload, m.payload_sha256,
               m.frame_counter, m.network_time, m.confirmed_uplink, m.adapter_version, m.adapter_note,
               d.id AS delivery_id, d.envelope_format, d.parse_status, d.envelope_json, d.envelope_sha256,
               d.transport_message_id, d.import_record_id
          FROM ingest.raw_message m
          JOIN ingest.integration i ON i.id = m.integration_id
          JOIN ingest.integration_delivery d ON d.id = m.delivery_id AND d.received_at = m.received_at
         WHERE m.id = %s""", (message_id,)).fetchone()
    if not m:
        raise HTTPException(status_code=404, detail="not_found")
    key = (m["id"], m["received_at"])
    m["payload_hex"] = _hex(m.pop("payload"))
    m["payload_sha256"] = _hex(m["payload_sha256"])
    m["envelope_sha256"] = _hex(m["envelope_sha256"])
    receptions = conn.execute("""
        SELECT gateway_ref, gateway_time, rssi, snr::text AS snr, frequency_hz, data_rate, channel
          FROM ingest.gateway_reception WHERE raw_message_id = %s AND raw_message_received_at = %s
         ORDER BY gateway_time NULLS LAST, gateway_ref""", key).fetchall()
    correlation = conn.execute("""
        SELECT o.physical_transmission_id, o.correlation_status, o.rule_code, o.evidence, o.is_representative,
               o.decided_by, o.recorded_at, o.superseded_by IS NOT NULL AS superseded,
               (SELECT count(*) FROM ingest.transmission_observation x
                 WHERE x.physical_transmission_id = o.physical_transmission_id AND x.superseded_by IS NULL) AS members
          FROM ingest.transmission_observation o
         WHERE o.raw_message_id = %s AND o.raw_message_received_at = %s ORDER BY o.recorded_at""", key).fetchall()
    resolutions = conn.execute("""
        SELECT r.id, r.outcome, r.reason, r.resolution_basis, r.meter_id, c.meter_number, r.communication_device_id,
               r.event_time, r.event_time_earliest, r.event_time_latest, r.event_time_basis, r.recorded_at,
               r.superseded_by IS NOT NULL AS superseded
          FROM ingest.message_resolution r
          LEFT JOIN registry.meter_custody c ON c.meter_id = r.meter_id AND c.valid_during @> r.raw_message_received_at
         WHERE r.raw_message_id = %s AND r.raw_message_received_at = %s ORDER BY r.recorded_at""", key).fetchall()
    decodings = conn.execute("""
        SELECT d.id, d.outcome, d.is_current, d.decoded_at, d.engine_version, d.frame_id, d.output, d.selection,
               d.decoder_version_id, v.version AS decoder_version, def.key AS decoder_key, def.name AS decoder_name
          FROM decoding.decoded_message d
          LEFT JOIN catalog.decoder_version v ON v.id = d.decoder_version_id
          LEFT JOIN catalog.decoder_definition def ON def.id = v.decoder_definition_id
         WHERE d.raw_message_id = %s AND d.raw_message_received_at = %s ORDER BY d.decoded_at""", key).fetchall()
    ids = [d["id"] for d in decodings] or [uuid.UUID(int=0)]
    readings = conn.execute("""
        SELECT r.output_ref, r.decoded_message_id, mr.register_code AS register, r.value::text AS value, r.unit,
               r.measured_at, r.measured_at_basis, r.clock_quality, r.quality_status, r.superseded_by IS NOT NULL AS superseded
          FROM observation.meter_reading r
          JOIN registry.meter_register reg ON reg.id = r.meter_register_id
          JOIN catalog.meter_model_register mr ON mr.id = reg.meter_model_register_id
         WHERE r.decoded_message_id = ANY(%s) ORDER BY r.output_ref""", (ids,)).fetchall()
    measurements = conn.execute("""
        SELECT x.output_ref, x.decoded_message_id, mt.code AS measurement_type, x.value_kind,
               coalesce(x.value_numeric::text, x.value_text, x.value_bool::text) AS value, x.unit,
               x.measured_at, x.measured_at_basis, x.clock_quality, x.superseded_by IS NOT NULL AS superseded
          FROM observation.measurement x JOIN catalog.measurement_type mt ON mt.id = x.measurement_type_id
         WHERE x.decoded_message_id = ANY(%s) ORDER BY x.output_ref""", (ids,)).fetchall()
    events = conn.execute("""
        SELECT e.output_ref, e.decoded_message_id, mt.code AS event_type, e.state, e.occurred_at, e.occurred_at_basis,
               e.superseded_by IS NOT NULL AS superseded
          FROM observation.meter_event e JOIN catalog.measurement_type mt ON mt.id = e.event_type_id
         WHERE e.decoded_message_id = ANY(%s) ORDER BY e.output_ref""", (ids,)).fetchall()
    return {"message": m, "receptions": receptions, "correlation": correlation, "resolutions": resolutions,
            "decodings": decodings, "observations": {"readings": readings, "measurements": measurements, "events": events}}
