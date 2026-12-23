"""Field Operations (R2): jobs on site, from opening to outcome, each with its history.

A finished job records what was reported. It never installs or removes a meter: that is recorded on the site's
layout with its own times. The database numbers jobs, keeps finished ones unchanged and checks permission.
"""

from __future__ import annotations

import datetime as dt
import json
import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from mdms.api.deps import tenant_tx
from mdms.api.layouts import _require

router = APIRouter(prefix="/api/field-jobs", tags=["field operations"])

Kind = Literal["install", "replace", "remove", "inspect", "repair", "read", "other"]
Priority = Literal["normal", "urgent"]

_JOB = """
    SELECT j.id, j.number, j.kind, j.title, j.instructions, j.priority, j.due_on, j.assigned_to, j.status, j.finished_at, j.outcome,
           j.created_at, u.display_name AS created_by, j.site_id, s.name AS site, s.address, c.id AS client_id, c.name AS client,
           j.measurement_point_id AS point_id, mp.name AS point, j.meter_id, cu.meter_number, j.exception_id,
           j.status IN ('open', 'started') AND j.due_on < (now() AT TIME ZONE o.default_time_zone)::date AS overdue
      FROM ops.field_job j
      JOIN tenancy.organization o ON o.id = j.organization_id
      JOIN client.site s ON s.id = j.site_id
      LEFT JOIN client.customer_site cs ON cs.site_id = s.id AND cs.valid_during @> now()
      LEFT JOIN client.customer c ON c.id = cs.customer_id
      LEFT JOIN client.measurement_point mp ON mp.id = j.measurement_point_id
      LEFT JOIN registry.meter_custody cu ON cu.meter_id = j.meter_id AND cu.valid_during @> now()
      LEFT JOIN tenancy.app_user u ON u.id = j.created_by
"""


def _event(conn, job_id, action: str, detail: dict) -> None:
    conn.execute("INSERT INTO ops.field_job_event (organization_id, job_id, action, detail, actor_user_id) "
                 "VALUES (tenancy.current_org(), %s, %s, %s::jsonb, tenancy.current_user_id())",
                 (job_id, action, json.dumps(detail, default=str)))
    conn.execute("SELECT audit.write(%s, 'ops', 'field_job', %s, %s::jsonb)",
                 (f"field_job.{action}", job_id, json.dumps(detail, default=str)))


@router.get("")
def jobs(conn=Depends(tenant_tx), status: Literal["active", "done", "cancelled", "all"] = "active", kind: Kind | None = None,
         meter_id: uuid.UUID | None = None, q: str | None = Query(None, max_length=200), limit: int = Query(200, ge=1, le=500)) -> dict:
    """Jobs: active ones by urgency and due date, finished ones by when they ended."""
    order = "j.finished_at DESC" if status in ("done", "cancelled") else \
        "j.finished_at IS NOT NULL, j.priority = 'urgent' DESC, j.due_on NULLS LAST, j.number"
    rows = conn.execute(f"""{_JOB}
         WHERE (%(status)s = 'all' OR j.status = %(status)s OR (%(status)s = 'active' AND j.status IN ('open', 'started')))
           AND (%(kind)s::text IS NULL OR j.kind = %(kind)s) AND (%(meter)s::uuid IS NULL OR j.meter_id = %(meter)s)
           AND (%(q)s::text IS NULL OR concat_ws(' ', j.number, j.title, j.assigned_to, s.name, s.address, c.name, mp.name, cu.meter_number) ILIKE %(q)s)
         ORDER BY {order} LIMIT %(limit)s""",
                        {"status": status, "kind": kind, "meter": meter_id, "q": f"%{q.strip()}%" if q and q.strip() else None,
                         "limit": limit}).fetchall()
    return {"jobs": rows}


@router.get("/{job_id}")
def job(job_id: uuid.UUID, conn=Depends(tenant_tx)) -> dict:
    row = conn.execute(f"{_JOB} WHERE j.id = %s", (job_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="not_found")
    history = conn.execute("SELECT e.id, e.at, e.action, e.detail, u.display_name AS actor FROM ops.field_job_event e "
                           "LEFT JOIN tenancy.app_user u ON u.id = e.actor_user_id WHERE e.job_id = %s ORDER BY e.at, e.id", (job_id,)).fetchall()
    return {**row, "history": history}


class NewJob(BaseModel):
    kind: Kind
    title: str = Field(min_length=1, max_length=200)
    site_id: uuid.UUID
    point_id: uuid.UUID | None = Field(None, description="the meter installed there now is noted on the job")
    exception_id: uuid.UUID | None = None
    instructions: str | None = Field(None, max_length=4000)
    priority: Priority = "normal"
    due_on: dt.date | None = None
    assigned_to: str | None = Field(None, max_length=200, description="a name; no sign-in is needed")


def _clean(text: str | None) -> str | None:
    return (text or "").strip() or None


@router.post("", status_code=201)
def add_job(body: NewJob, conn=Depends(tenant_tx)) -> dict:
    _require(conn, "installation.manage")
    title = _clean(body.title)
    if not title:
        raise HTTPException(status_code=422, detail="title_required")
    here = conn.execute("SELECT meter_id FROM client.meter_assignment WHERE measurement_point_id = %s AND definite_during @> now() "
                        "ORDER BY installed_latest DESC LIMIT 1", (body.point_id,)).fetchone() if body.point_id else None
    row = conn.execute("""
        INSERT INTO ops.field_job (organization_id, number, kind, title, instructions, priority, due_on, assigned_to, site_id,
                                   measurement_point_id, meter_id, exception_id, created_by)
        VALUES (tenancy.current_org(), 0, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, tenancy.current_user_id()) RETURNING id, number""",
                       (body.kind, title, _clean(body.instructions), body.priority, body.due_on, _clean(body.assigned_to), body.site_id,
                        body.point_id, here and here["meter_id"], body.exception_id)).fetchone()
    _event(conn, row["id"], "created", {"title": title, "assigned_to": _clean(body.assigned_to), "due_on": body.due_on})
    return row


class JobChange(BaseModel):
    title: str | None = Field(None, min_length=1, max_length=200)
    instructions: str | None = Field(None, max_length=4000)
    priority: Priority | None = None
    due_on: dt.date | None = None
    assigned_to: str | None = Field(None, max_length=200)


def _update(conn, job_id, changes: dict) -> None:
    _require(conn, "installation.manage")
    sets = ", ".join(f"{k} = %({k})s" for k in changes)
    if not conn.execute(f"UPDATE ops.field_job SET {sets} WHERE id = %(id)s RETURNING id", {**changes, "id": job_id}).fetchone():
        raise HTTPException(status_code=404, detail="not_found")


@router.patch("/{job_id}")
def change_job(job_id: uuid.UUID, body: JobChange, conn=Depends(tenant_tx)) -> dict:
    changes = {k: _clean(v) if isinstance(v, str) else v for k, v in body.model_dump(exclude_unset=True).items()}
    if not changes:
        raise HTTPException(status_code=422, detail="nothing_to_change")
    if any(k in changes and changes[k] is None for k in ("title", "priority")):
        raise HTTPException(status_code=422, detail="title_required")
    _update(conn, job_id, changes)
    _event(conn, job_id, "changed", changes)
    return {"id": job_id}


@router.post("/{job_id}/start")
def start_job(job_id: uuid.UUID, conn=Depends(tenant_tx)) -> dict:
    _update(conn, job_id, {"status": "started"})
    _event(conn, job_id, "started", {})
    return {"id": job_id}


class Note(BaseModel):
    text: str = Field(min_length=1, max_length=4000)


@router.post("/{job_id}/notes", status_code=201)
def add_note(job_id: uuid.UUID, body: Note, conn=Depends(tenant_tx)) -> dict:
    """A note can be added to any job, finished ones too."""
    _require(conn, "installation.manage")
    if not _clean(body.text):
        raise HTTPException(status_code=422, detail="text_required")
    if not conn.execute("SELECT 1 FROM ops.field_job WHERE id = %s", (job_id,)).fetchone():
        raise HTTPException(status_code=404, detail="not_found")
    _event(conn, job_id, "note", {"text": _clean(body.text)})
    return {"id": job_id}


class Finish(BaseModel):
    result: Literal["done", "cancelled"]
    outcome: str = Field(min_length=1, max_length=4000, description="what was done or found, or why it was cancelled")
    finished_at: dt.datetime | None = Field(None, description="when the work ended; default now")


@router.post("/{job_id}/finish")
def finish_job(job_id: uuid.UUID, body: Finish, conn=Depends(tenant_tx)) -> dict:
    at = body.finished_at or dt.datetime.now(dt.timezone.utc)
    if at.tzinfo is None:
        raise HTTPException(status_code=422, detail="time_zone_required")
    if not _clean(body.outcome):
        raise HTTPException(status_code=422, detail="text_required")
    _update(conn, job_id, {"status": body.result, "outcome": _clean(body.outcome), "finished_at": at})
    _event(conn, job_id, body.result, {"text": _clean(body.outcome), "finished_at": at})
    return {"id": job_id}
