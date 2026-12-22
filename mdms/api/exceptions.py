"""Exceptions (W3, D-63..D-68): the worklist, one exception with its evidence and history, people's actions,
and the organization's type settings.

Exceptions are written only by the database: detectors raise, count and auto-resolve them, and the
acknowledge/close functions record what people do (with the person and reason from the session).
This module reads, and calls those functions; it never writes the tables itself.
"""

from __future__ import annotations

import json
import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from mdms.api.deps import tenant_tx

router = APIRouter(prefix="/api", tags=["exceptions"])

SEVERITIES = ("critical", "warning", "information")
CATEGORIES = ("communication", "data_processing", "data_quality", "asset_operations")

_SEVERITY_ORDER = "CASE e.severity WHEN 'critical' THEN 1 WHEN 'warning' THEN 2 ELSE 3 END"

_LIST = f"""
    SELECT e.id, e.type_code, e.category, e.severity, e.subject_kind, e.subject_key, e.status, e.reason,
           e.first_detected_at, e.last_seen_at, e.occurrence_count, e.acknowledged_at, e.closed_at, e.closed_by_kind,
           e.meter_id, cu.meter_number, ms.customer_id, c.name AS customer_name, ms.site_name,
           e.meter_register_id, e.integration_id, i.name AS integration_name, e.external_device_ref, e.fport,
           e.suppress_until, e.previous_exception_id
      FROM ops.exception e
      LEFT JOIN registry.meter_custody cu ON cu.meter_id = e.meter_id AND cu.organization_id = e.organization_id
                                         AND cu.valid_during @> now()
      LEFT JOIN client.meter_summary ms ON ms.meter_id = e.meter_id
      LEFT JOIN client.customer c ON c.id = ms.customer_id
      LEFT JOIN ingest.integration i ON i.id = e.integration_id
"""


def _require(conn, permission: str) -> None:
    if not conn.execute("SELECT tenancy.has_permission(%s) AS ok", (permission,)).fetchone()["ok"]:
        raise HTTPException(status_code=403, detail="not_allowed")


def open_exceptions_for_meter(conn, meter_id) -> list[dict]:
    """Open and acknowledged exceptions about one meter, most severe first (meter overview)."""
    return conn.execute(_LIST + f" WHERE e.meter_id = %s AND e.status IN ('open', 'acknowledged') "
                                f"ORDER BY {_SEVERITY_ORDER}, e.first_detected_at", (meter_id,)).fetchall()


@router.get("/exceptions")
def list_exceptions(status: Literal["active", "open", "acknowledged", "closed", "all"] = "active",
                    category: str | None = None, type: str | None = None,
                    severity: Literal["critical", "warning", "information"] | None = None,
                    meter_id: uuid.UUID | None = None, q: str | None = None,
                    limit: int = Query(200, ge=1, le=1000), offset: int = Query(0, ge=0),
                    conn=Depends(tenant_tx)) -> dict:
    """The worklist: most severe first, then oldest first. `active` is open and acknowledged."""
    where, p = [], {"limit": limit, "offset": offset}
    where.append({"active": "e.status IN ('open', 'acknowledged')", "open": "e.status = 'open'",
                  "acknowledged": "e.status = 'acknowledged'", "closed": "e.status IN ('resolved', 'dismissed')",
                  "all": "true"}[status])
    for col, val in (("category", category), ("type_code", type), ("severity", severity), ("meter_id", meter_id)):
        if val is not None:
            where.append(f"e.{col} = %({col})s")
            p[col] = val
    if q:
        where.append("(cu.meter_number ILIKE %(q)s OR e.external_device_ref ILIKE %(q)s OR c.name ILIKE %(q)s "
                     "OR e.reason ILIKE %(q)s)")
        p["q"] = f"%{q.strip()}%"
    order = (f"{_SEVERITY_ORDER}, e.first_detected_at" if status in ("active", "open", "acknowledged")
             else "e.closed_at DESC NULLS FIRST, e.first_detected_at DESC")
    sql = _LIST + " WHERE " + " AND ".join(where)
    total = conn.execute(f"SELECT count(*) AS n FROM ({sql}) x", p).fetchone()["n"]
    rows = conn.execute(sql + f" ORDER BY {order}, e.id LIMIT %(limit)s OFFSET %(offset)s", p).fetchall()
    return {"items": rows, "total": total}


@router.get("/exceptions/summary")
def summary(conn=Depends(tenant_tx)) -> dict:
    """Active exceptions by severity and by category, and when detection last ran."""
    rows = conn.execute("""
        SELECT category, severity, count(*) AS n FROM ops.exception
         WHERE status IN ('open', 'acknowledged') GROUP BY category, severity""").fetchall()
    by_severity = {s: sum(r["n"] for r in rows if r["severity"] == s) for s in SEVERITIES}
    by_category = {c: sum(r["n"] for r in rows if r["category"] == c) for c in CATEGORIES}
    last = conn.execute("SELECT max(finished_at) AS at FROM ops.detector_run WHERE error IS NULL").fetchone()["at"]
    errors = conn.execute("""
        SELECT DISTINCT ON (type_code) type_code, error, started_at FROM ops.detector_run
         ORDER BY type_code, started_at DESC""").fetchall()
    return {"active": sum(by_severity.values()), "by_severity": by_severity, "by_category": by_category,
            "last_detection_at": last, "detector_errors": [r for r in errors if r["error"]]}


@router.get("/exceptions/{exception_id}")
def get_exception(exception_id: uuid.UUID, conn=Depends(tenant_tx)) -> dict:
    row = conn.execute(_LIST.replace("SELECT e.id,", "SELECT e.evidence, e.clearing_evidence, e.close_reason, "
                                     "e.detector_run_id, ua.display_name AS acknowledged_by, "
                                     "uc.display_name AS closed_by, e.id,")
                       .replace("FROM ops.exception e", "FROM ops.exception e "
                                "LEFT JOIN tenancy.app_user ua ON ua.id = e.acknowledged_by "
                                "LEFT JOIN tenancy.app_user uc ON uc.id = e.closed_by_user_id")
                       + " WHERE e.id = %s", (exception_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="not_found")
    history = conn.execute("""
        SELECT ev.at, ev.action, ev.actor_kind, u.display_name AS actor, ev.reason, ev.evidence
          FROM ops.exception_event ev LEFT JOIN tenancy.app_user u ON u.id = ev.actor_user_id
         WHERE ev.exception_id = %s ORDER BY ev.at, ev.id""", (exception_id,)).fetchall()
    occurrences = conn.execute("""
        SELECT o.id, o.evidence_key, o.ref_kind, o.ref_id, o.ref_received_at, o.observed_at, o.detail, o.recorded_at
          FROM ops.exception_occurrence o WHERE o.exception_id = %s ORDER BY o.recorded_at DESC, o.id LIMIT 100""",
                               (exception_id,)).fetchall()
    earlier = conn.execute("""
        SELECT id, status, first_detected_at, closed_at FROM ops.exception
         WHERE type_code = %s AND subject_key = %s AND id <> %s ORDER BY first_detected_at DESC LIMIT 10""",
                           (row["type_code"], row["subject_key"], exception_id)).fetchall()
    return {**row, "history": history, "occurrences": occurrences, "earlier": earlier}


class Acknowledge(BaseModel):
    note: str | None = Field(None, max_length=2000)


class Close(BaseModel):
    reason: str = Field(..., min_length=1, max_length=2000)
    suppress_days: int | None = Field(None, ge=1, le=365)


@router.post("/exceptions/{exception_id}/acknowledge")
def acknowledge(exception_id: uuid.UUID, body: Acknowledge, conn=Depends(tenant_tx)) -> dict:
    _require(conn, "exception.manage")
    conn.execute("SELECT ops.acknowledge_exception(%s, %s)", (exception_id, body.note))
    return {"id": exception_id, "status": "acknowledged"}


@router.post("/exceptions/{exception_id}/resolve")
def resolve(exception_id: uuid.UUID, body: Close, conn=Depends(tenant_tx)) -> dict:
    _require(conn, "exception.manage")
    if body.suppress_days:
        raise HTTPException(status_code=422, detail="suppression_only_when_dismissing")
    conn.execute("SELECT ops.close_exception(%s, 'resolved', %s)", (exception_id, body.reason.strip()))
    return {"id": exception_id, "status": "resolved"}


@router.post("/exceptions/{exception_id}/dismiss")
def dismiss(exception_id: uuid.UUID, body: Close, conn=Depends(tenant_tx)) -> dict:
    """Dismiss with a reason. With suppress_days, new evidence for the same type and subject is noted on this
    exception until then instead of raising a new one (D-65: no suppression unless asked)."""
    _require(conn, "exception.manage")
    conn.execute("SELECT ops.close_exception(%s, 'dismissed', %s, "
                 "CASE WHEN %s::int IS NULL THEN NULL ELSE now() + make_interval(days => %s::int) END)",
                 (exception_id, body.reason.strip(), body.suppress_days, body.suppress_days))
    return {"id": exception_id, "status": "dismissed"}


@router.post("/exceptions/detect")
def detect_now(conn=Depends(tenant_tx)) -> dict:
    """Run every enabled detector for this organization now (the scheduled command does the same)."""
    _require(conn, "exception.manage")
    rows = conn.execute("SELECT * FROM ops.detect_now()").fetchall()
    return {"runs": rows}


# -- types and organization settings ---------------------------------------------------------------------

@router.get("/exception-types")
def exception_types(conn=Depends(tenant_tx)) -> dict:
    """Every type with the platform default and this organization's current setting."""
    rows = conn.execute("""
        SELECT t.code, t.category, t.kind, t.subject_kind, t.description, t.default_severity, t.auto_resolve_default,
               t.parameters_default, s.enabled, s.severity, s.auto_resolve, s.parameters,
               lower(s.valid_during) AS set_from, u.display_name AS set_by,
               (SELECT count(*) FROM ops.exception e WHERE e.type_code = t.code
                   AND e.status IN ('open', 'acknowledged')) AS active
          FROM catalog.exception_type t
          LEFT JOIN ops.exception_type_setting s ON s.type_code = t.code AND s.valid_during @> now()
          LEFT JOIN tenancy.app_user u ON u.id = s.created_by
         ORDER BY t.display_order""").fetchall()
    items = []
    for r in rows:
        items.append({**r, "effective": {
            "enabled": True if r["enabled"] is None else r["enabled"],
            "severity": r["severity"] or r["default_severity"],
            "auto_resolve": r["auto_resolve_default"] if r["auto_resolve"] is None else r["auto_resolve"],
            "parameters": {**(r["parameters_default"] or {}), **(r["parameters"] or {})}}})
    return {"items": items}


class TypeSetting(BaseModel):
    enabled: bool = True
    severity: Literal["information", "warning", "critical"] | None = None
    auto_resolve: bool | None = None
    grace_days: int | None = Field(None, ge=0, le=365)


@router.put("/exception-types/{code}")
def set_type(code: str, body: TypeSetting, conn=Depends(tenant_tx)) -> dict:
    """From now on: earlier exceptions keep the severity they were detected with."""
    _require(conn, "organization.manage")
    params = {"grace_days": body.grace_days} if body.grace_days is not None else {}
    row = conn.execute("SELECT ops.set_exception_type_setting(%s, %s, %s, %s, %s::jsonb) AS id",
                       (code, body.enabled, body.severity, body.auto_resolve, json.dumps(params))).fetchone()
    return {"id": row["id"]}
