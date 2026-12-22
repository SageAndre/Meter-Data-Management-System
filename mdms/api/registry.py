"""Catalog reads, meters and integrations (A3).

Thin over the database: lists are row-level-security filtered; registration goes through
registry.register_meter and the audited ingest functions, which check permissions themselves.
"""

from __future__ import annotations

import datetime as dt
import json
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from mdms.api.deps import tenant_tx

router = APIRouter(prefix="/api", tags=["meters and integrations"])


# -- catalog -------------------------------------------------------------------------------------------

@router.get("/catalog/meter-models")
def meter_models(conn=Depends(tenant_tx)) -> dict:
    """Meter models this organization may register (platform and its own), with registers and radio."""
    rows = conn.execute("""
        SELECT mm.id, mm.model_code, mm.organization_id IS NULL AS platform, p.legal_name AS manufacturer,
               mm.serial_format_pattern, cm.model_code AS comm_model, cm.technology,
               coalesce((SELECT jsonb_agg(jsonb_build_object('code', r.register_code, 'unit', r.unit, 'decimals', r.decimals,
                                                             'measurement_type', mt.code) ORDER BY r.register_code)
                           FROM catalog.meter_model_register r JOIN catalog.measurement_type mt ON mt.id = r.measurement_type_id
                          WHERE r.meter_model_id = mm.id), '[]') AS registers
          FROM catalog.meter_model mm
          JOIN catalog.manufacturer m ON m.id = mm.manufacturer_id
          JOIN tenancy.party p ON p.id = m.party_id
          LEFT JOIN catalog.communication_device_model cm ON cm.id = mm.integrated_comm_model_id
         ORDER BY p.legal_name, mm.model_code""").fetchall()
    return {"meter_models": rows}


@router.get("/catalog/identity-namespaces")
def identity_namespaces(conn=Depends(tenant_tx)) -> dict:
    rows = conn.execute("SELECT code, identity_type, uniqueness_scope, format_pattern, normalization "
                        "FROM catalog.identity_namespace ORDER BY code").fetchall()
    return {"identity_namespaces": rows}


# -- meters --------------------------------------------------------------------------------------------

_METER_LIST = """
    SELECT m.id, c.meter_number, m.manufacturer_serial_as_printed AS serial, mm.model_code AS model,
           p.legal_name AS manufacturer, lower(c.valid_during) AS custody_since,
           u.uplink_at AS last_uplink_at, u.uplink_at_basis AS last_uplink_basis, u.rssi, u.snr::text AS snr, u.gateway_ref AS best_gateway,
           u.gateway_count, coalesce(mc.communication_state, 'unknown') AS communication_state,
           mc.reporting_profile_id, mc.reporting_profile_name, mc.reporting_profile_source, mc.reporting_profile_basis,
           extract(epoch FROM mc.expected_interval)::bigint AS expected_seconds,
           extract(epoch FROM mc.offline_after)::bigint AS offline_after_seconds,
           mc.delayed_from, mc.offline_from,
           coalesce((SELECT jsonb_agg(jsonb_build_object('namespace', ns.code, 'value', di.identity_value) ORDER BY ns.code)
                       FROM registry.meter_communication_link l
                       JOIN registry.device_identity di ON di.communication_device_id = l.communication_device_id
                                                       AND di.valid_during @> now()
                       JOIN catalog.identity_namespace ns ON ns.id = di.namespace_id
                      WHERE l.meter_id = m.id AND l.superseded_by IS NULL AND l.valid_during @> now()), '[]') AS identities
      FROM registry.meter_custody c
      JOIN registry.meter m ON m.id = c.meter_id
      JOIN catalog.meter_model mm ON mm.id = m.model_id
      JOIN catalog.manufacturer mf ON mf.id = mm.manufacturer_id
      JOIN tenancy.party p ON p.id = mf.party_id
      LEFT JOIN client.meter_last_uplink u ON u.meter_id = m.id
      LEFT JOIN client.meter_communication mc ON mc.meter_id = m.id
     WHERE c.valid_during @> now()
"""


@router.get("/meters")
def list_meters(conn=Depends(tenant_tx), q: str | None = Query(None, max_length=100),
                state: str | None = Query(None, pattern="^(online|delayed|offline|unknown)$"),
                limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0)) -> dict:
    """Meters in this organization's custody now, with their communication state (W2). q matches meter number,
    serial or a device identity; state filters by Online, Delayed, Offline or Unknown."""
    sql = _METER_LIST
    if q:
        sql += """ AND (c.meter_number ILIKE %(q)s OR m.manufacturer_serial_normalized ILIKE %(q)s
                   OR EXISTS (SELECT 1 FROM registry.meter_communication_link l
                                JOIN registry.device_identity di ON di.communication_device_id = l.communication_device_id
                               WHERE l.meter_id = m.id AND l.superseded_by IS NULL AND di.identity_value ILIKE %(q)s))"""
    if state:
        sql += " AND coalesce(mc.communication_state, 'unknown') = %(state)s"
    sql += " ORDER BY c.meter_number, m.id LIMIT %(limit)s OFFSET %(offset)s"
    params = {"q": f"%{q.strip()}%" if q else None, "state": state, "limit": limit, "offset": offset}
    return {"meters": conn.execute(sql, params).fetchall()}


@router.get("/meters/{meter_id}")
def meter_detail(meter_id: uuid.UUID, conn=Depends(tenant_tx)) -> dict:
    """One meter: identity, registers, custody, communication devices with identities, recent readings."""
    meter = conn.execute(_METER_LIST + " AND m.id = %(id)s", {"id": meter_id}).fetchone()
    if not meter:
        raise HTTPException(status_code=404, detail="not_found")
    registers = conn.execute("""
        SELECT mr.id, r.register_code AS code, r.unit, r.decimals, mt.code AS measurement_type, mr.multiplier::text AS multiplier,
               lower(mr.valid_during) AS valid_from, upper(mr.valid_during) AS valid_until
          FROM registry.meter_register mr
          JOIN catalog.meter_model_register r ON r.id = mr.meter_model_register_id
          JOIN catalog.measurement_type mt ON mt.id = r.measurement_type_id
         WHERE mr.meter_id = %s ORDER BY r.register_code, lower(mr.valid_during)""", (meter_id,)).fetchall()
    custody = conn.execute("SELECT meter_number, lower(valid_during) AS valid_from, upper(valid_during) AS valid_until "
                           "FROM registry.meter_custody WHERE meter_id = %s ORDER BY lower(valid_during)", (meter_id,)).fetchall()
    devices = conn.execute("""
        SELECT l.id AS link_id, l.channel, l.link_basis, lower(l.valid_during) AS valid_from, upper(l.valid_during) AS valid_until,
               d.id AS device_id, cm.model_code AS comm_model, cm.technology,
               coalesce((SELECT jsonb_agg(jsonb_build_object('id', di.id, 'namespace', ns.code, 'value', di.identity_value,
                                                             'valid_from', lower(di.valid_during), 'valid_until', upper(di.valid_during))
                                          ORDER BY ns.code, lower(di.valid_during))
                           FROM registry.device_identity di JOIN catalog.identity_namespace ns ON ns.id = di.namespace_id
                          WHERE di.communication_device_id = d.id), '[]') AS identities
          FROM registry.meter_communication_link l
          JOIN registry.communication_device d ON d.id = l.communication_device_id
          JOIN catalog.communication_device_model cm ON cm.id = d.comm_model_id
         WHERE l.meter_id = %s AND l.superseded_by IS NULL
         ORDER BY lower(l.valid_during) DESC""", (meter_id,)).fetchall()
    readings = conn.execute("""
        SELECT r.measured_at, r.measured_at_basis, r.clock_quality, r.received_at, r.value::text AS value, r.unit,
               r.quality_status, mr.register_code AS register, dm.raw_message_id, dm.raw_message_received_at
          FROM observation.meter_reading r
          JOIN registry.meter_register reg ON reg.id = r.meter_register_id
          JOIN catalog.meter_model_register mr ON mr.id = reg.meter_model_register_id
          JOIN decoding.decoded_message dm ON dm.id = r.decoded_message_id AND dm.raw_message_received_at = r.decoded_received_at
         WHERE r.meter_id = %s AND r.superseded_by IS NULL
         ORDER BY r.measured_at DESC LIMIT 50""", (meter_id,)).fetchall()
    return {"meter": meter, "registers": registers, "custody": custody, "devices": devices, "recent_readings": readings}


class Identity(BaseModel):
    namespace: str
    value: str = Field(min_length=1, max_length=200)


class RegisterMeter(BaseModel):
    model_id: uuid.UUID
    serial: str = Field(min_length=1, max_length=100)
    meter_number: str = Field(min_length=1, max_length=100)
    custody_from: dt.datetime | None = None
    device_serial: str | None = Field(None, max_length=100)
    identities: list[Identity] = Field(default_factory=list)
    registration_reference: str | None = Field(None, max_length=200)


@router.post("/meters")
def register_meter(body: RegisterMeter, conn=Depends(tenant_tx)) -> dict:
    """Register a meter (manual). Outcome: registered, duplicate_own or refused (with a plain message).

    A refusal is a normal answer, not an error, so the database keeps its audit entry and support alert.
    """
    result = conn.execute(
        "SELECT registry.register_meter(%s, %s, %s, %s, 'manual', %s, NULL, %s, %s::jsonb) AS r",
        (body.model_id, body.serial, body.meter_number.strip(), body.custody_from or dt.datetime.now(dt.timezone.utc),
         body.registration_reference, body.device_serial,
         json.dumps([i.model_dump() for i in body.identities]))).fetchone()["r"]
    return result


# -- integrations --------------------------------------------------------------------------------------

@router.get("/integrations")
def list_integrations(conn=Depends(tenant_tx)) -> dict:
    rows = conn.execute("""
        SELECT i.id, i.name, i.integration_type, i.status, i.config, i.secret_ref IS NOT NULL AS has_secret,
               extract(epoch FROM i.max_delivery_delay)::int AS max_delivery_delay_seconds,
               (SELECT count(*) FROM ingest.integration_registration r
                 WHERE r.integration_id = i.id AND upper_inf(r.valid_during)) AS open_registrations,
               (SELECT max(d.received_at) FROM ingest.integration_delivery d WHERE d.integration_id = i.id) AS last_delivery_at
          FROM ingest.integration i ORDER BY i.name""").fetchall()
    return {"integrations": rows}


class NewIntegration(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    integration_type: str
    config: dict = Field(default_factory=dict)
    max_delivery_delay_seconds: int = Field(7200, ge=0, le=7 * 86400)


@router.post("/integrations", status_code=201)
def create_integration(body: NewIntegration, conn=Depends(tenant_tx)) -> dict:
    iid = conn.execute("SELECT ingest.create_integration(%s, %s, %s::jsonb, %s) AS id",
                       (body.integration_type, body.name, json.dumps(body.config),
                        dt.timedelta(seconds=body.max_delivery_delay_seconds))).fetchone()["id"]
    return {"id": str(iid)}


class IntegrationStatus(BaseModel):
    status: str = Field(pattern="^(active|paused|retired)$")
    reason: str = Field(min_length=1, max_length=500)


@router.post("/integrations/{integration_id}/status")
def set_integration_status(integration_id: uuid.UUID, body: IntegrationStatus, conn=Depends(tenant_tx)) -> dict:
    conn.execute("SELECT ingest.set_integration_status(%s, %s, %s)", (integration_id, body.status, body.reason))
    return {"id": str(integration_id), "status": body.status}


@router.get("/integrations/{integration_id}/registrations")
def list_registrations(integration_id: uuid.UUID, conn=Depends(tenant_tx), include_closed: bool = False) -> dict:
    sql = """
        SELECT r.id, r.external_device_ref, lower(r.valid_during) AS valid_from, upper(r.valid_during) AS valid_until,
               r.closed_reason, ns.code AS namespace, di.identity_value, di.communication_device_id AS device_id,
               (SELECT c.meter_number FROM registry.meter_communication_link l
                  JOIN registry.meter_custody c ON c.meter_id = l.meter_id AND c.valid_during @> now()
                 WHERE l.communication_device_id = di.communication_device_id AND l.superseded_by IS NULL
                   AND l.valid_during @> now() LIMIT 1) AS meter_number
          FROM ingest.integration_registration r
          JOIN registry.device_identity di ON di.id = r.device_identity_id
          JOIN catalog.identity_namespace ns ON ns.id = di.namespace_id
         WHERE r.integration_id = %s"""
    if not include_closed:
        sql += " AND upper_inf(r.valid_during)"
    return {"registrations": conn.execute(sql + " ORDER BY r.external_device_ref, lower(r.valid_during)",
                                          (integration_id,)).fetchall()}


class NewRegistration(BaseModel):
    device_identity_id: uuid.UUID
    external_device_ref: str = Field(min_length=1, max_length=200)
    valid_from: dt.datetime | None = None


@router.post("/integrations/{integration_id}/registrations", status_code=201)
def register_device(integration_id: uuid.UUID, body: NewRegistration, conn=Depends(tenant_tx)) -> dict:
    rid = conn.execute("SELECT ingest.register_device(%s, %s, %s, %s) AS id",
                       (integration_id, body.device_identity_id, body.external_device_ref, body.valid_from)).fetchone()["id"]
    return {"id": str(rid)}


class CloseRegistration(BaseModel):
    reason: str = Field(min_length=1, max_length=500)
    at: dt.datetime | None = None


@router.post("/registrations/{registration_id}/close")
def close_registration(registration_id: uuid.UUID, body: CloseRegistration, conn=Depends(tenant_tx)) -> dict:
    conn.execute("SELECT ingest.close_registration(%s, %s, %s)", (registration_id, body.at, body.reason))
    return {"id": str(registration_id), "closed": True}
