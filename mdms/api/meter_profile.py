"""Meter profile (OW-P7..P9): overview, history, message timeline and gateway view for one meter.

Every endpoint first checks the meter is in the caller's custody now (row-level security on registry.meter);
otherwise it answers 404, the same as for a meter that does not exist.
"""

from __future__ import annotations

import datetime as dt
import uuid
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from mdms.api.clients import _latest_values
from mdms.api.communication import meter_communication
from mdms.api.exceptions import open_exceptions_for_meter
from mdms.api.gateways import meter_reception_history
from mdms.api.deps import tenant_tx
from mdms.api.geo import base_map
from mdms.api.layouts import LOCATION_JSON
from mdms.api.registry import _METER_LIST
from mdms.client.usage import Evidence, usage

router = APIRouter(prefix="/api/meters/{meter_id}", tags=["meter profile"])


def _visible(conn, meter_id: uuid.UUID) -> None:
    if not conn.execute("SELECT 1 FROM registry.meter WHERE id = %s", (meter_id,)).fetchone():
        raise HTTPException(status_code=404, detail="not_found")


def _org_zone(conn) -> ZoneInfo:
    return ZoneInfo(conn.execute("SELECT default_time_zone FROM tenancy.organization "
                                 "WHERE id = tenancy.current_org()").fetchone()["default_time_zone"])


# -- overview -------------------------------------------------------------------------------------------

@router.get("/overview")
def overview(meter_id: uuid.UUID, request: Request, conn=Depends(tenant_tx), days: int = Query(14, ge=1, le=62)) -> dict:
    """Health at a glance, where the meter is installed now, latest values, alarms and daily usage."""
    meter = conn.execute(_METER_LIST + " AND m.id = %(id)s", {"id": meter_id}).fetchone()
    if not meter:
        raise HTTPException(status_code=404, detail="not_found")
    comm = conn.execute("""
        SELECT u.received_at AS last_received_at, u.uplink_at, u.uplink_at_basis, u.gateway_ref, u.rssi, u.snr::text AS snr,
               u.gateway_count, u.raw_message_id, u.fport,
               (SELECT g.frequency_hz FROM ingest.gateway_reception g WHERE g.raw_message_id = u.raw_message_id
                   AND g.raw_message_received_at = u.received_at AND g.gateway_ref = u.gateway_ref LIMIT 1) AS frequency_hz
          FROM client.meter_last_uplink u WHERE u.meter_id = %s""", (meter_id,)).fetchone()
    comm = {**(comm or {}), **meter_communication(conn, meter_id)}
    installation = conn.execute(f"""
        SELECT a.installation_id, {LOCATION_JSON.format(installation="a.installation_id")} AS location, a.measurement_point_id, mp.name AS measurement_point, mp.purpose, s.id AS site_id,
               s.name AS site, s.address, c.id AS client_id, c.name AS client, a.installed_earliest, a.installed_latest,
               NOT (a.definite_during @> now()) AS uncertain
          FROM client.meter_assignment a
          JOIN client.measurement_point mp ON mp.id = a.measurement_point_id
          JOIN client.site s ON s.id = a.site_id
          JOIN client.customer c ON c.id = a.customer_id
         WHERE a.meter_id = %s AND a.possible_during @> now() AND a.site_owned_during @> now()""", (meter_id,)).fetchone()
    alarms = conn.execute("""
        SELECT code, occurred_at FROM (
          SELECT DISTINCT ON (e.event_type_id) e.state, t.code, e.occurred_at
            FROM observation.meter_event e JOIN catalog.measurement_type t ON t.id = e.event_type_id
           WHERE e.meter_id = %s AND e.superseded_by IS NULL AND e.state IN ('raised','cleared')
           ORDER BY e.event_type_id, e.occurred_at DESC, e.received_at DESC) s
         WHERE state = 'raised' ORDER BY code""", (meter_id,)).fetchall()
    # Every alarm or state this meter has ever reported, as it stands now. A raised one has stood since the first
    # report after it was last clear.
    events = conn.execute("""
        SELECT DISTINCT ON (t.code) t.code, e.state, e.occurred_at,
               CASE WHEN e.state = 'raised' THEN (
                 SELECT min(f.occurred_at) FROM observation.meter_event f
                  WHERE f.meter_id = e.meter_id AND f.event_type_id = e.event_type_id AND f.superseded_by IS NULL AND f.state = 'raised'
                    AND f.occurred_at > coalesce((SELECT max(c.occurred_at) FROM observation.meter_event c
                          WHERE c.meter_id = e.meter_id AND c.event_type_id = e.event_type_id AND c.superseded_by IS NULL
                            AND c.state = 'cleared' AND c.occurred_at < e.occurred_at), '-infinity')) END AS since
          FROM observation.meter_event e JOIN catalog.measurement_type t ON t.id = e.event_type_id
         WHERE e.meter_id = %s AND e.superseded_by IS NULL
         ORDER BY t.code, e.occurred_at DESC, e.received_at DESC""", (meter_id,)).fetchall()
    latest = _latest_values(conn, [meter_id])[meter_id]

    daily, month = [], None
    if installation:
        tz = _org_zone(conn)
        now = conn.execute("SELECT now() AS n").fetchone()["n"]
        today = now.astimezone(tz).replace(hour=0, minute=0, second=0, microsecond=0)
        point, first = installation["measurement_point_id"], min(today.replace(day=1), today - dt.timedelta(days=days - 1))
        evidence = Evidence(conn, [point], first, now) if first < now else None
        if today.replace(day=1) < now:
            u = usage(conn, point, today.replace(day=1), now, evidence=evidence)
            month = {"value": u.value_decimal, "approximate": u.approximate, "unit": u.unit, "status": u.status, "lower_bound": u.is_lower_bound}
        for i in range(days - 1, -1, -1):
            start = today - dt.timedelta(days=i)
            # A local calendar day, built on the date so daylight-saving changes give 23 or 25 hours.
            end = min(now, (start.replace(tzinfo=None) + dt.timedelta(days=1)).replace(tzinfo=tz))
            u = usage(conn, point, start, end, evidence=evidence)
            daily.append({"day": start.date().isoformat(), "value": u.value_decimal, "approximate": u.approximate, "unit": u.unit, "status": u.status,
                          "lower_bound": u.is_lower_bound, "flags": u.flags, "partial_day": end == now})
    stock = conn.execute("""SELECT s.state, l.name AS location, s.note FROM ops.meter_stock s LEFT JOIN ops.stock_location l ON l.id = s.location_id
                             WHERE s.meter_id = %s""", (meter_id,)).fetchone()
    return {"stock": stock, "meter": meter, "communication": comm, "installation": installation, "alarms": alarms, "events": events,
            "usage_month": month, "base_map": base_map(request),
            "last_readings": latest["last_readings"], "latest_measurements": latest["latest_measurements"],
            "daily_usage": daily, "exceptions": open_exceptions_for_meter(conn, meter_id)}


# -- history --------------------------------------------------------------------------------------------

@router.get("/history")
def history(meter_id: uuid.UUID, conn=Depends(tenant_tx)) -> dict:
    """One chronological timeline: custody, device links and identities, installations (with uncertainty
    bounds and dates as reported), and the audit trail with who recorded each change. Newest first."""
    _visible(conn, meter_id)
    audit = conn.execute("SELECT * FROM client.meter_audit(%s)", (meter_id,)).fetchall()
    by_entity: dict = {}
    for a in audit:
        by_entity.setdefault(a["entity_id"], []).append(a)
    used: set = set()

    def actor(entity_id, actions: tuple[str, ...]):
        for a in by_entity.get(entity_id, []):
            if a["action"] in actions:
                used.add((a["entity_id"], a["action"], a["recorded_at"]))
                return {"name": a["actor_name"], "kind": a["actor_kind"], "recorded_at": a["recorded_at"]}
        return None

    events: list[dict] = []
    custody = conn.execute("SELECT meter_number, lower(valid_during) AS since, upper(valid_during) AS until "
                           "FROM registry.meter_custody WHERE meter_id = %s ORDER BY lower(valid_during)", (meter_id,)).fetchall()
    for n, c in enumerate(custody):
        events.append({"at": c["since"], "kind": "custody_start", "meter_number": c["meter_number"],
                       "by": actor(meter_id, ("meter.register",)) if n == 0 else None})
        if c["until"]:
            events.append({"at": c["until"], "kind": "custody_end", "meter_number": c["meter_number"]})

    links = conn.execute("""
        SELECT l.id, l.communication_device_id AS device_id, l.link_basis, l.channel, lower(l.valid_during) AS since,
               upper(l.valid_during) AS until, l.superseded_by, cm.model_code AS comm_model, cm.technology
          FROM registry.meter_communication_link l
          JOIN registry.communication_device d ON d.id = l.communication_device_id
          JOIN catalog.communication_device_model cm ON cm.id = d.comm_model_id
         WHERE l.meter_id = %s ORDER BY lower(l.valid_during)""", (meter_id,)).fetchall()
    for x in links:
        base = {"comm_model": x["comm_model"], "technology": x["technology"], "link_basis": x["link_basis"],
                "superseded": x["superseded_by"] is not None}
        events.append({"at": x["since"], "kind": "device_linked", **base, "by": actor(x["id"], ("link.create",))})
        if x["until"]:
            events.append({"at": x["until"], "kind": "device_unlinked", **base})
        for i in conn.execute("""
            SELECT di.id, ns.code AS namespace, di.identity_value AS value, lower(di.valid_during) AS since,
                   upper(di.valid_during) AS until
              FROM registry.device_identity di JOIN catalog.identity_namespace ns ON ns.id = di.namespace_id
             WHERE di.communication_device_id = %s ORDER BY lower(di.valid_during)""", (x["device_id"],)):
            events.append({"at": i["since"], "kind": "identity_start", "namespace": i["namespace"], "value": i["value"]})
            if i["until"]:
                events.append({"at": i["until"], "kind": "identity_end", "namespace": i["namespace"], "value": i["value"]})

    for i in conn.execute("""
        SELECT i.id, i.installed_earliest, i.installed_latest, i.removed_earliest, i.removed_latest, i.reported_installed,
               i.reported_removed, i.removal_reason, i.recorded_at, i.corrects_id, i.superseded_by,
               u.display_name AS recorded_by, mp.name AS measurement_point, s.name AS site,
               (SELECT c.id FROM client.customer_site cs JOIN client.customer c ON c.id = cs.customer_id
                 WHERE cs.site_id = s.id AND cs.valid_during && i.occupancy ORDER BY lower(cs.valid_during) DESC LIMIT 1) AS client_id,
               (SELECT c.name FROM client.customer_site cs JOIN client.customer c ON c.id = cs.customer_id
                 WHERE cs.site_id = s.id AND cs.valid_during && i.occupancy ORDER BY lower(cs.valid_during) DESC LIMIT 1) AS client
          FROM client.meter_installation i
          JOIN client.meter_position p ON p.id = i.meter_position_id
          JOIN client.measurement_point mp ON mp.id = p.measurement_point_id
          JOIN client.site s ON s.id = mp.site_id
          LEFT JOIN tenancy.app_user u ON u.id = i.recorded_by
         WHERE i.meter_id = %s ORDER BY i.installed_earliest""", (meter_id,)):
        place = {"client": i["client"], "client_id": i["client_id"], "site": i["site"], "measurement_point": i["measurement_point"],
                 "superseded": i["superseded_by"] is not None, "correction": i["corrects_id"] is not None}
        by = {"name": i["recorded_by"], "kind": "user" if i["recorded_by"] else "system", "recorded_at": i["recorded_at"]}
        actor(i["id"], ("installation.record", "installation.correct", "installation.remove"))
        events.append({"at": i["installed_latest"], "kind": "installed", **place, "earliest": i["installed_earliest"],
                       "latest": i["installed_latest"], "reported": i["reported_installed"], "by": by})
        if i["removed_earliest"]:
            events.append({"at": i["removed_earliest"], "kind": "removed", **place, "earliest": i["removed_earliest"],
                           "latest": i["removed_latest"], "reported": i["reported_removed"], "reason": i["removal_reason"],
                           "by": by})

    # Coordinates captured for its installations (D-83). One carried over by a correction is not a new capture.
    for x in conn.execute("""
        SELECT l.latitude::text AS latitude, l.longitude::text AS longitude, l.captured_at, l.captured_by, l.capture_method,
               l.accuracy_m::text AS accuracy_m, l.replace_reason, l.recorded_at, u.display_name AS recorded_by,
               EXISTS (SELECT 1 FROM client.installation_location n WHERE n.replaces_id = l.id) AS replaced
          FROM client.installation_location l
          JOIN client.meter_installation i ON i.id = l.installation_id
          LEFT JOIN tenancy.app_user u ON u.id = l.recorded_by
         WHERE i.meter_id = %s AND l.carried_from_id IS NULL""", (meter_id,)):
        events.append({"at": x["captured_at"], "kind": "located", "latitude": x["latitude"], "longitude": x["longitude"],
                       "captured_by": x["captured_by"], "capture_method": x["capture_method"], "accuracy_m": x["accuracy_m"],
                       "superseded": x["replaced"], "correction": x["replace_reason"] is not None, "reason": x["replace_reason"],
                       "by": {"name": x["recorded_by"], "kind": "user" if x["recorded_by"] else "system", "recorded_at": x["recorded_at"]}})

    # Where the meter was kept while it was not installed, and its retirement (R3).
    for x in conn.execute("""
        SELECT m.action, m.moved_at, l.name AS place, m.reference, m.note, u.display_name AS recorded_by, m.recorded_at
          FROM ops.meter_movement m LEFT JOIN ops.stock_location l ON l.id = m.location_id LEFT JOIN tenancy.app_user u ON u.id = m.recorded_by
         WHERE m.meter_id = %s""", (meter_id,)):
        events.append({"at": x["moved_at"], "kind": x["action"], "place": x["place"], "reason": " · ".join(filter(None, (x["reference"], x["note"]))) or None,
                       "by": {"name": x["recorded_by"], "kind": "user" if x["recorded_by"] else "system", "recorded_at": x["recorded_at"]}})

    # Photos and documents added to the meter, and taken off it (0029).
    for f in conn.execute("""
        SELECT f.title, f.uploaded_at, u.display_name AS uploaded_by, f.removed_at, r.display_name AS removed_by, f.removal_reason
          FROM ops.meter_file f LEFT JOIN tenancy.app_user u ON u.id = f.uploaded_by LEFT JOIN tenancy.app_user r ON r.id = f.removed_by
         WHERE f.meter_id = %s""", (meter_id,)):
        events.append({"at": f["uploaded_at"], "kind": "file_added", "title": f["title"],
                       "by": {"name": f["uploaded_by"], "kind": "user", "recorded_at": f["uploaded_at"]}})
        if f["removed_at"]:
            events.append({"at": f["removed_at"], "kind": "file_removed", "title": f["title"], "reason": f["removal_reason"],
                           "by": {"name": f["removed_by"], "kind": "user", "recorded_at": f["removed_at"]}})

    # Exceptions about this meter (W3): when each was detected and how it was closed. Each opens its record.
    for x in conn.execute("""
        SELECT e.id, e.type_code, e.severity, e.status, e.reason, e.first_detected_at, e.closed_at, e.closed_by_kind,
               e.close_reason, u.display_name AS closed_by
          FROM ops.exception e LEFT JOIN tenancy.app_user u ON u.id = e.closed_by_user_id
         WHERE e.meter_id = %s""", (meter_id,)):
        ex = {"exception_id": x["id"], "exception_type": x["type_code"], "severity": x["severity"]}
        events.append({"at": x["first_detected_at"], "kind": "exception_detected", **ex, "reason": x["reason"],
                       "by": {"name": None, "kind": "system", "recorded_at": x["first_detected_at"]}})
        if x["closed_at"]:
            events.append({"at": x["closed_at"], "kind": f"exception_{x['status']}", **ex, "reason": x["close_reason"],
                           "by": {"name": x["closed_by"], "kind": x["closed_by_kind"], "recorded_at": x["closed_at"]}})

    for a in audit:   # recorded changes not already shown as one of the facts above
        if (a["entity_id"], a["action"], a["recorded_at"]) in used:
            continue
        events.append({"at": a["occurred_at"], "kind": "audit", "action": a["action"], "entity": a["entity_table"],
                       "reason": a["reason"], "by": {"name": a["actor_name"], "kind": a["actor_kind"],
                                                     "recorded_at": a["recorded_at"]}})

    events.sort(key=lambda e: e["at"], reverse=True)
    return {"events": events}


# -- message timeline -----------------------------------------------------------------------------------

@router.get("/timeline")
def timeline(meter_id: uuid.UUID, conn=Depends(tenant_tx), before: str | None = Query(None),
             limit: int = Query(100, ge=1, le=500), detail: bool = Query(False, description="with the payload and every decoded field")) -> dict:
    """This meter's uplinks newest first, each with what its current decoding produced. The client groups
    them by day in the organization's time zone."""
    _visible(conn, meter_id)
    p: dict = {"meter": meter_id, "limit": limit + 1}
    where = ""
    if before:
        try:
            ts, mid = before.split("|", 1)
            p["b_ts"], p["b_id"] = dt.datetime.fromisoformat(ts), uuid.UUID(mid)
        except ValueError:
            raise HTTPException(status_code=422, detail="invalid_cursor") from None
        where = "AND (m.received_at, m.id) < (%(b_ts)s, %(b_id)s)"
    rows = conn.execute(f"""
        SELECT m.id, m.received_at, m.fport, m.frame_counter, m.payload_status, m.payload_length,
               m.payload, d.output -> 'fields' AS fields, d.id AS decoded_id, d.raw_message_received_at AS decoded_received_at, d.outcome AS decoding,
               o.correlation_status AS correlation, o.is_representative,
               (SELECT count(*) FROM ingest.gateway_reception g
                 WHERE g.raw_message_id = m.id AND g.raw_message_received_at = m.received_at) AS gateways
          FROM ingest.message_resolution r
          JOIN ingest.raw_message m ON m.id = r.raw_message_id AND m.received_at = r.raw_message_received_at
          LEFT JOIN decoding.decoded_message d ON d.raw_message_id = m.id AND d.raw_message_received_at = m.received_at
                                              AND d.is_current
          LEFT JOIN ingest.transmission_observation o ON o.raw_message_id = m.id
                                                     AND o.raw_message_received_at = m.received_at AND o.superseded_by IS NULL
         WHERE r.meter_id = %(meter)s AND r.superseded_by IS NULL {where}
         ORDER BY m.received_at DESC, m.id DESC LIMIT %(limit)s""", p).fetchall()
    more = len(rows) > limit
    rows = rows[:limit]
    ids = [r["decoded_id"] for r in rows if r["decoded_id"]]
    values: dict = {i: [] for i in ids}
    if ids:
        for v in conn.execute("""
            SELECT r.decoded_message_id AS d, 'reading' AS kind, mr.register_code AS name, r.value::text AS value, r.unit,
                   r.quality_status AS quality
              FROM observation.meter_reading r
              JOIN registry.meter_register reg ON reg.id = r.meter_register_id
              JOIN catalog.meter_model_register mr ON mr.id = reg.meter_model_register_id
             WHERE r.decoded_message_id = ANY(%(ids)s) AND r.superseded_by IS NULL
            UNION ALL
            SELECT x.decoded_message_id, 'measurement', t.code, coalesce(x.value_numeric::text, x.value_text, x.value_bool::text),
                   x.unit, NULL
              FROM observation.measurement x JOIN catalog.measurement_type t ON t.id = x.measurement_type_id
             WHERE x.decoded_message_id = ANY(%(ids)s) AND x.superseded_by IS NULL
            UNION ALL
            SELECT e.decoded_message_id, 'event', t.code, e.state, NULL, NULL
              FROM observation.meter_event e JOIN catalog.measurement_type t ON t.id = e.event_type_id
             WHERE e.decoded_message_id = ANY(%(ids)s) AND e.superseded_by IS NULL
            ORDER BY 1, 2, 3""", {"ids": ids}):
            values[v.pop("d")].append(v)
    for r in rows:
        r["values"] = values.get(r.pop("decoded_id"), [])
        r.pop("decoded_received_at")
        payload, fields = r.pop("payload"), r.pop("fields")
        if detail:
            r["payload_hex"] = None if payload is None else bytes(payload).hex()
            r["fields"] = [{k: f.get(k) for k in ("name", "value", "unit", "evidence_basis")} for f in fields or [] if f.get("presence") == "present"]
    cursor = f"{rows[-1]['received_at'].isoformat()}|{rows[-1]['id']}" if more and rows else None
    return {"messages": rows, "next_cursor": cursor}


# -- gateway view ---------------------------------------------------------------------------------------

@router.get("/network")
def network(meter_id: uuid.UUID, conn=Depends(tenant_tx), days: int = Query(30, ge=1, le=366),
            uplinks: int = Query(50, ge=1, le=200)) -> dict:
    """Which gateways heard this meter in the period: receptions, last reception, average and latest signal.
    And the latest uplinks, each with every gateway that heard it (duplicates grouped by transmission)."""
    _visible(conn, meter_id)
    p = {"meter": meter_id, "days": days, "n": uplinks}
    gateways = conn.execute("""
        WITH rx AS (
          SELECT g.gateway_ref, g.rssi, g.snr, coalesce(g.gateway_time, g.raw_message_received_at) AS at,
                 g.raw_message_received_at AS received_at
            FROM ingest.message_resolution r
            JOIN ingest.gateway_reception g ON g.raw_message_id = r.raw_message_id
                                           AND g.raw_message_received_at = r.raw_message_received_at
           WHERE r.meter_id = %(meter)s AND r.superseded_by IS NULL
             AND r.raw_message_received_at >= now() - make_interval(days => %(days)s))
        SELECT gateway_ref, count(*) AS receptions, max(received_at) AS last_received_at,
               round(avg(rssi), 1)::text AS avg_rssi, round(avg(snr), 1)::text AS avg_snr,
               (array_agg(rssi ORDER BY received_at DESC))[1] AS latest_rssi,
               (array_agg(snr::text ORDER BY received_at DESC))[1] AS latest_snr,
               min(rssi) AS min_rssi, max(rssi) AS max_rssi
          FROM rx GROUP BY gateway_ref ORDER BY count(*) DESC, gateway_ref""", p).fetchall()
    recent = conn.execute("""
        SELECT m.id, m.received_at, m.fport, m.frame_counter, pt.id AS transmission_id, o.correlation_status AS correlation,
               o.is_representative,
               coalesce((SELECT jsonb_agg(jsonb_build_object('gateway_ref', g.gateway_ref, 'rssi', g.rssi, 'snr', g.snr::text,
                                                             'frequency_hz', g.frequency_hz, 'gateway_time', g.gateway_time,
                                                             'channel', g.channel) ORDER BY g.rssi DESC NULLS LAST)
                           FROM ingest.gateway_reception g
                          WHERE g.raw_message_id = m.id AND g.raw_message_received_at = m.received_at), '[]') AS receptions
          FROM ingest.message_resolution r
          JOIN ingest.raw_message m ON m.id = r.raw_message_id AND m.received_at = r.raw_message_received_at
          LEFT JOIN ingest.transmission_observation o ON o.raw_message_id = m.id
                                                     AND o.raw_message_received_at = m.received_at AND o.superseded_by IS NULL
          LEFT JOIN ingest.physical_transmission pt ON pt.id = o.physical_transmission_id
         WHERE r.meter_id = %(meter)s AND r.superseded_by IS NULL
         ORDER BY m.received_at DESC, m.id DESC LIMIT %(n)s""", p).fetchall()
    return {"days": days, "gateways": gateways, "uplinks": recent, "daily": meter_reception_history(conn, meter_id, days)}
