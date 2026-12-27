"""Communication states (W2, OW-P4): reporting profiles, which profile applies, and the state with its evidence.

A meter is Online, Delayed, Offline or Unknown, judged at read time from its last uplink against the reporting
profile that applies (meter override, then meter model default, then organization default). Every answer carries
the last uplink time, its basis and the profile used, never the state alone.

The organization default starts as a provisional platform profile (24 h expected, 72 h offline) until the
product owner answers OW-Q1. Managing profiles and assignments needs catalog.manage and is audited.
"""

from __future__ import annotations

import datetime as dt
import json
import uuid
from collections import Counter
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, model_validator

from mdms.api.deps import tenant_tx

router = APIRouter(prefix="/api", tags=["communication"])

STATES = ("online", "delayed", "offline", "unknown")


def _require(conn, permission: str) -> None:
    if not conn.execute("SELECT tenancy.has_permission(%s) AS ok", (permission,)).fetchone()["ok"]:
        raise HTTPException(status_code=403, detail="not_allowed")


def _seconds(value: dt.timedelta | None) -> int | None:
    return None if value is None else int(value.total_seconds())


def communication_of(row: dict) -> dict:
    """The communication block shared by every screen, from a row of client.meter_communication or
    client.meter_summary. Interval columns become seconds."""
    profile = None
    if row.get("reporting_profile_id"):
        profile = {"id": row["reporting_profile_id"], "name": row.get("reporting_profile_name"),
                   "source": row.get("reporting_profile_source"), "basis": row.get("reporting_profile_basis"),
                   "expected_seconds": _seconds(row.get("expected_interval")),
                   "offline_after_seconds": _seconds(row.get("offline_after"))}
    last = row.get("last_uplink_at")
    expected, offline = row.get("expected_interval"), row.get("offline_after")
    return {"state": row.get("communication_state") or "unknown",
            "last_uplink_at": last, "last_uplink_basis": row.get("last_uplink_basis"),
            "delayed_from": last + expected if last and expected else None,
            "offline_from": last + offline if last and offline else None,
            "profile": profile}


def meter_communication(conn, meter_id) -> dict:
    row = conn.execute("SELECT * FROM client.meter_communication WHERE meter_id = %s", (meter_id,)).fetchone()
    return communication_of(dict(row)) if row else communication_of({})


# -- profiles -------------------------------------------------------------------------------------------

_PROFILES = """
    SELECT p.id, p.organization_id IS NULL AS shared, p.code, p.name,
           extract(epoch FROM p.expected_interval)::bigint AS expected_seconds,
           extract(epoch FROM p.offline_after)::bigint AS offline_after_seconds,
           p.basis, p.note, p.active, p.created_at
      FROM catalog.reporting_profile p
"""


@router.get("/reporting-profiles")
def profiles(conn=Depends(tenant_tx)) -> dict:
    """Profiles this organization can use, and its current assignments (organization default, meter model
    defaults, meter overrides) with how many meters each profile applies to now."""
    rows = conn.execute(_PROFILES + " ORDER BY p.organization_id NULLS FIRST, p.name").fetchall()
    assignments = conn.execute("""
        SELECT a.id, a.scope, a.reporting_profile_id, p.name AS profile_name, a.basis, a.reason,
               lower(a.valid_during) AS valid_from, a.meter_model_id, mm.model_code AS meter_model,
               a.meter_id, cu.meter_number, u.display_name AS set_by
          FROM client.reporting_profile_assignment a
          JOIN catalog.reporting_profile p ON p.id = a.reporting_profile_id
          LEFT JOIN catalog.meter_model mm ON mm.id = a.meter_model_id
          LEFT JOIN registry.meter_custody cu ON cu.meter_id = a.meter_id AND cu.organization_id = a.organization_id
                                             AND cu.valid_during @> now()
          LEFT JOIN tenancy.app_user u ON u.id = a.created_by
         WHERE a.valid_during @> now()
         ORDER BY CASE a.scope WHEN 'organization' THEN 1 WHEN 'meter_model' THEN 2 ELSE 3 END,
                  mm.model_code, cu.meter_number""").fetchall()
    counts, states = Counter(), Counter()
    for r in conn.execute("SELECT reporting_profile_id, communication_state, count(*) AS meters "
                          "FROM client.meter_communication GROUP BY 1, 2"):
        counts[r["reporting_profile_id"]] += r["meters"]
        states[r["communication_state"]] += r["meters"]
    models = conn.execute("""
        SELECT DISTINCT mm.id, mm.model_code, pa.legal_name AS manufacturer
          FROM registry.meter_custody c JOIN registry.meter m ON m.id = c.meter_id
          JOIN catalog.meter_model mm ON mm.id = m.model_id
          JOIN catalog.manufacturer mf ON mf.id = mm.manufacturer_id JOIN tenancy.party pa ON pa.id = mf.party_id
         WHERE c.valid_during @> now() ORDER BY mm.model_code""").fetchall()
    for r in rows:
        r["meters"] = counts.get(r["id"], 0)
    return {"profiles": rows, "assignments": assignments, "meter_models": models,
            "meters_by_state": {s: states.get(s, 0) for s in STATES},
            "meters_without_profile": counts.get(None, 0)}


class NewProfile(BaseModel):
    code: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,63}$")
    name: str = Field(min_length=1, max_length=120)
    expected_minutes: int = Field(ge=1, le=60 * 24 * 90)
    offline_after_minutes: int = Field(ge=1, le=60 * 24 * 365)
    basis: Literal["configured", "inferred", "manufacturer_documented", "experimentally_verified"] = "configured"
    note: str | None = Field(None, max_length=1000)

    @model_validator(mode="after")
    def offline_not_before_expected(self):
        if self.offline_after_minutes < self.expected_minutes:
            raise ValueError("offline_after must be at least the expected interval")
        return self


@router.post("/reporting-profiles", status_code=201)
def add_profile(body: NewProfile, conn=Depends(tenant_tx)) -> dict:
    _require(conn, "catalog.manage")
    row = conn.execute("""
        INSERT INTO catalog.reporting_profile (organization_id, code, name, expected_interval, offline_after, basis, note)
        VALUES (tenancy.current_org(), %s, %s, make_interval(mins => %s), make_interval(mins => %s), %s, %s)
        RETURNING id""", (body.code, body.name.strip(), body.expected_minutes, body.offline_after_minutes,
                          body.basis, body.note)).fetchone()
    conn.execute("SELECT audit.write('reporting_profile.create', 'catalog', 'reporting_profile', %s, %s::jsonb)",
                 (row["id"], json.dumps(body.model_dump())))
    return {"id": row["id"]}


class ProfileChange(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=120)
    note: str | None = Field(None, max_length=1000)
    active: bool | None = None


@router.patch("/reporting-profiles/{profile_id}")
def change_profile(profile_id: uuid.UUID, body: ProfileChange, conn=Depends(tenant_tx)) -> dict:
    """Name, note and whether it can be chosen. The intervals never change: make a new profile instead."""
    _require(conn, "catalog.manage")
    changes = body.model_dump(exclude_none=True)
    if not changes:
        raise HTTPException(status_code=422, detail="nothing_to_change")
    sets = ", ".join(f"{k} = %({k})s" for k in changes)
    row = conn.execute(f"UPDATE catalog.reporting_profile SET {sets} WHERE id = %(id)s "
                       "AND organization_id = tenancy.current_org() RETURNING id", {**changes, "id": profile_id}).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="not_found")
    conn.execute("SELECT audit.write('reporting_profile.change', 'catalog', 'reporting_profile', %s, %s::jsonb)",
                 (profile_id, json.dumps(changes)))
    return {"id": profile_id}


class Assignment(BaseModel):
    scope: Literal["organization", "meter_model", "meter"]
    target_id: uuid.UUID | None = Field(None, description="meter model id or meter id; empty for the organization")
    reporting_profile_id: uuid.UUID | None = Field(None, description="empty removes the assignment")
    reason: str | None = Field(None, max_length=500)

    @model_validator(mode="after")
    def target_matches_scope(self):
        if (self.scope == "organization") != (self.target_id is None):
            raise ValueError("target_id is required for meter_model and meter, and empty for organization")
        return self


@router.put("/reporting-profiles/assignment")
def assign(body: Assignment, conn=Depends(tenant_tx)) -> dict:
    """Set or remove the profile for the organization, a meter model or a meter, from now on. The current
    assignment is closed, never rewritten, so earlier states stay explainable."""
    _require(conn, "catalog.manage")
    target = {"organization": "organization_id = tenancy.current_org()",
              "meter_model": "meter_model_id = %(target)s", "meter": "meter_id = %(target)s"}[body.scope]
    p = {"scope": body.scope, "target": body.target_id, "profile": body.reporting_profile_id, "reason": body.reason}
    closed = conn.execute(f"""
        UPDATE client.reporting_profile_assignment SET valid_during = tstzrange(lower(valid_during), now())
         WHERE scope = %(scope)s AND {target} AND valid_during @> now() AND lower(valid_during) < now()
        RETURNING id""", p).fetchall()
    created = None
    if not closed and not body.reporting_profile_id:
        return {"id": None, "closed": []}
    if body.reporting_profile_id:
        created = conn.execute("""
            INSERT INTO client.reporting_profile_assignment
                   (organization_id, scope, meter_model_id, meter_id, reporting_profile_id, reason, created_by)
            VALUES (tenancy.current_org(), %(scope)s,
                    CASE WHEN %(scope)s = 'meter_model' THEN %(target)s::uuid END,
                    CASE WHEN %(scope)s = 'meter' THEN %(target)s::uuid END,
                    %(profile)s, %(reason)s, tenancy.current_user_id())
            RETURNING id""", p).fetchone()["id"]
    conn.execute("SELECT audit.write('reporting_profile.assign', 'client', 'reporting_profile_assignment', %s, %s::jsonb)",
                 (created or (closed[0]["id"] if closed else None),
                  json.dumps({**{k: str(v) if isinstance(v, uuid.UUID) else v for k, v in p.items()},
                              "closed": [str(c["id"]) for c in closed]})))
    return {"id": created, "closed": [c["id"] for c in closed]}
