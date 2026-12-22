"""A7 (2026-12-22): utility bills and the figures read from them.

Bills and photos go to private object storage (D-53): PostgreSQL keeps the key, SHA-256, size and type. A file
is accepted only when its first bytes show it is a PDF, JPEG, PNG or WebP, so what is served back is what was
checked. Figures are entered against a measurement point with the bill they came from; the database records the
author from the session, refuses verification by the author (CV-P4) and keeps every corrected figure, superseded.
Reading a document goes through this API, which checks the caller can see it before streaming it or handing out
a presigned link that lives for a minute.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import uuid
from decimal import Decimal, InvalidOperation

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import RedirectResponse, Response
from pydantic import BaseModel, Field, field_validator

from mdms.api.deps import tenant_tx
from mdms.client.utility import utility_usage

router = APIRouter(prefix="/api", tags=["utility"])

MAX_BYTES = 15 * 1024 * 1024
_SIGNATURES = (
    (b"%PDF-", "application/pdf", "pdf"),
    (b"\xff\xd8\xff", "image/jpeg", "jpg"),
    (b"\x89PNG\r\n\x1a\n", "image/png", "png"),
)


def sniff(data: bytes) -> tuple[str, str] | None:
    """The media type and file extension the bytes themselves show, never the name or the browser's claim."""
    for magic, media, ext in _SIGNATURES:
        if data.startswith(magic):
            return media, ext
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp", "webp"
    return None


def _require(conn, permission: str) -> None:
    if not conn.execute("SELECT tenancy.has_permission(%s) AS ok", (permission,)).fetchone()["ok"]:
        raise HTTPException(status_code=403, detail="not_allowed")


def _store(request: Request):
    store = request.app.state.store
    if store is None:
        raise HTTPException(status_code=503, detail="storage_not_configured")
    return store


# -- documents --------------------------------------------------------------------------------------------

_DOC_COLUMNS = """d.id, d.document_kind, d.bill_reference, d.media_type, d.size_bytes, encode(d.sha256, 'hex') AS sha256,
                  d.uploaded_at, u.display_name AS uploaded_by_name,
                  (SELECT count(*) FROM client.utility_figure f WHERE f.document_id = d.id AND f.status <> 'superseded') AS figures"""


@router.post("/utility-documents", status_code=201)
def upload_document(request: Request, file: UploadFile = File(...),
                    document_kind: str = Form("bill", pattern="^(bill|photo|other)$"),
                    bill_reference: str | None = Form(None, max_length=100),
                    conn=Depends(tenant_tx)) -> dict:
    """Keep a bill or photo. The same file uploaded twice is one document: its id comes back with duplicate=true."""
    _require(conn, "utility_figure.enter")
    store = _store(request)
    data = file.file.read(MAX_BYTES + 1)
    if not data:
        raise HTTPException(status_code=422, detail="empty_document")
    if len(data) > MAX_BYTES:
        raise HTTPException(status_code=413, detail="document_too_large")
    kind = sniff(data)
    if kind is None:
        raise HTTPException(status_code=415, detail="unsupported_document_type")
    media, ext = kind
    digest = hashlib.sha256(data).digest()
    existing = conn.execute("SELECT id FROM client.utility_document WHERE sha256 = %s", (digest,)).fetchone()
    if existing:
        return {"id": existing["id"], "duplicate": True}
    org = conn.execute("SELECT tenancy.current_org() AS o").fetchone()["o"]
    key = f"org/{org}/documents/{digest.hex()}.{ext}"
    store.put(key, data, media)
    row = conn.execute("""
        INSERT INTO client.utility_document (organization_id, storage_key, sha256, size_bytes, media_type, document_kind,
               bill_reference, uploaded_by)
        VALUES (tenancy.current_org(), %s, %s, %s, %s, %s, %s, tenancy.current_user_id()) RETURNING id""",
                       (key, digest, len(data), media, document_kind, (bill_reference or "").strip() or None)).fetchone()
    conn.execute("SELECT audit.write('utility_document.upload', 'client', 'utility_document', %s, %s::jsonb)",
                 (row["id"], json.dumps({"sha256": digest.hex(), "size_bytes": len(data), "media_type": media,
                                         "document_kind": document_kind, "bill_reference": bill_reference})))
    return {"id": row["id"], "duplicate": False}


@router.get("/utility-documents")
def list_documents(q: str | None = Query(None, max_length=100), conn=Depends(tenant_tx)) -> dict:
    like = f"%{q.strip()}%" if q and q.strip() else "%"
    rows = conn.execute(f"""
        SELECT {_DOC_COLUMNS} FROM client.utility_document d LEFT JOIN tenancy.app_user u ON u.id = d.uploaded_by
         WHERE coalesce(d.bill_reference, '') ILIKE %s ORDER BY d.uploaded_at DESC LIMIT 50""", (like,)).fetchall()
    return {"documents": rows}


@router.get("/utility-documents/{document_id}/content")
def document_content(document_id: uuid.UUID, request: Request, conn=Depends(tenant_tx)):
    """The file itself, for someone in the organization that holds it."""
    d = conn.execute("SELECT storage_key, media_type, bill_reference, sha256 FROM client.utility_document WHERE id = %s",
                     (document_id,)).fetchone()
    if not d:
        raise HTTPException(status_code=404, detail="not_found")
    store = _store(request)
    ext = d["storage_key"].rsplit(".", 1)[-1]
    name = f"{(d['bill_reference'] or 'document')}.{ext}".replace('"', "").replace("\\", "")
    url = store.download_url(d["storage_key"], d["media_type"], name)
    if url:
        return RedirectResponse(url, status_code=307, headers={"Cache-Control": "no-store"})
    data = store.get(d["storage_key"])
    if hashlib.sha256(data).digest() != bytes(d["sha256"]):
        raise HTTPException(status_code=500, detail="document_hash_mismatch")
    return Response(data, media_type=d["media_type"], headers={
        "Content-Disposition": f'inline; filename="{name}"', "Cache-Control": "private, no-store",
        "X-Content-Type-Options": "nosniff"})


# -- figures ----------------------------------------------------------------------------------------------

def _decimal(v: str) -> str:
    try:
        d = Decimal(v.strip())
    except (InvalidOperation, AttributeError):
        raise ValueError("not a decimal number") from None
    if not d.is_finite() or d < 0:
        raise ValueError("must be a number of zero or more")
    return str(d)


class NewFigure(BaseModel):
    measurement_point_id: uuid.UUID
    kind: str = Field(pattern="^(billed_reading|billed_volume|manual_reading)$")
    value: str = Field(description="exactly as printed, e.g. 1234.5; never rounded")
    unit: str = Field("m3", min_length=1, max_length=20)
    reading_at: dt.datetime | None = Field(None, description="for a reading")
    period_start: dt.datetime | None = Field(None, description="for a billed volume")
    period_end: dt.datetime | None = None
    document_id: uuid.UUID | None = Field(None, description="the bill or photo it was read from; not for a manual reading")
    meter_identifier_as_printed: str | None = Field(None, max_length=100)
    note: str | None = Field(None, max_length=500)

    @field_validator("value")
    @classmethod
    def _exact(cls, v: str) -> str:
        return _decimal(v)


def _source(conn, kind: str, document_id) -> str:
    if kind != "manual_reading":
        if not document_id:
            raise HTTPException(status_code=422, detail="bill_required")
        return "bill"
    if not document_id:
        return "manual"
    d = conn.execute("SELECT document_kind FROM client.utility_document WHERE id = %s", (document_id,)).fetchone()
    if not d:
        raise HTTPException(status_code=404, detail="document_not_found")
    return "photo" if d["document_kind"] == "photo" else "bill"


@router.post("/utility-figures", status_code=201)
def enter_figure(body: NewFigure, conn=Depends(tenant_tx)) -> dict:
    _require(conn, "utility_figure.enter")
    if body.kind == "billed_volume":
        if not (body.period_start and body.period_end) or body.reading_at:
            raise HTTPException(status_code=422, detail="period_required")
        if body.period_end <= body.period_start:
            raise HTTPException(status_code=422, detail="period_end_before_start")
    elif not body.reading_at or body.period_start or body.period_end:
        raise HTTPException(status_code=422, detail="reading_time_required")
    source = _source(conn, body.kind, body.document_id)
    period = None if body.kind != "billed_volume" else (body.period_start, body.period_end)
    row = conn.execute("""
        INSERT INTO client.utility_figure (organization_id, measurement_point_id, kind, meter_identifier_as_printed, value,
               unit, reading_at, period, source, document_id, note, entered_by)
        VALUES (tenancy.current_org(), %s, %s, %s, %s::numeric, %s, %s,
                CASE WHEN %s::timestamptz IS NULL THEN NULL ELSE tstzrange(%s, %s, '[)') END,
                %s, %s, %s, tenancy.current_user_id()) RETURNING id""",
                       (body.measurement_point_id, body.kind, body.meter_identifier_as_printed, body.value, body.unit.strip(),
                        body.reading_at, period and period[0], period and period[0], period and period[1],
                        source, body.document_id, body.note)).fetchone()
    conn.execute("SELECT audit.write('utility_figure.enter', 'client', 'utility_figure', %s, %s::jsonb)",
                 (row["id"], body.model_dump_json()))
    return {"id": row["id"]}


@router.post("/utility-figures/{figure_id}/verify")
def verify_figure(figure_id: uuid.UUID, conn=Depends(tenant_tx)) -> dict:
    """A second person confirms the figure against the bill. The database refuses the person who entered it."""
    _require(conn, "utility_figure.verify")
    cur = conn.execute("SELECT status FROM client.utility_figure WHERE id = %s", (figure_id,)).fetchone()
    if not cur:
        raise HTTPException(status_code=404, detail="not_found")
    if cur["status"] != "entered":
        raise HTTPException(status_code=409, detail=f"figure_{cur['status']}")
    conn.execute("UPDATE client.utility_figure SET status = 'verified' WHERE id = %s", (figure_id,))
    conn.execute("SELECT audit.write('utility_figure.verify', 'client', 'utility_figure', %s, '{}'::jsonb)", (figure_id,))
    return {"id": figure_id}


class FigureCorrection(BaseModel):
    value: str | None = None
    unit: str | None = Field(None, min_length=1, max_length=20)
    reading_at: dt.datetime | None = None
    period_start: dt.datetime | None = None
    period_end: dt.datetime | None = None
    document_id: uuid.UUID | None = None
    meter_identifier_as_printed: str | None = Field(None, max_length=100)
    note: str | None = Field(None, max_length=500)
    reason: str = Field(min_length=3, max_length=500)

    @field_validator("value")
    @classmethod
    def _exact(cls, v: str | None) -> str | None:
        return None if v is None else _decimal(v)


@router.post("/utility-figures/{figure_id}/correct", status_code=201)
def correct_figure(figure_id: uuid.UUID, body: FigureCorrection, conn=Depends(tenant_tx)) -> dict:
    """A corrected figure replaces this one and names it; the original stays, superseded. It needs checking again."""
    _require(conn, "utility_figure.enter")
    cur = conn.execute("SELECT kind, lower(period) AS ps, upper(period) AS pe FROM client.utility_figure WHERE id = %s",
                       (figure_id,)).fetchone()
    if not cur:
        raise HTTPException(status_code=404, detail="not_found")
    changes = body.model_dump(exclude_none=True, exclude={"reason", "period_start", "period_end"}, mode="json")
    if body.period_start or body.period_end:
        if cur["kind"] != "billed_volume":
            raise HTTPException(status_code=422, detail="reading_time_required")
        ps, pe = body.period_start or cur["ps"], body.period_end or cur["pe"]
        if pe <= ps:
            raise HTTPException(status_code=422, detail="period_end_before_start")
        changes["period"] = f"[{ps.isoformat()},{pe.isoformat()})"
    if "reading_at" in changes and cur["kind"] == "billed_volume":
        raise HTTPException(status_code=422, detail="period_required")
    if not changes:
        raise HTTPException(status_code=422, detail="nothing_to_change")
    with conn.transaction():
        row = conn.execute("SELECT client.correct_utility_figure(%s, %s::jsonb, %s) AS id",
                           (figure_id, json.dumps(changes), body.reason.strip())).fetchone()
        conn.execute("SET CONSTRAINTS ALL IMMEDIATE")
    conn.execute("SELECT audit.write('utility_figure.correct', 'client', 'utility_figure', %s, %s::jsonb, %s)",
                 (row["id"], json.dumps({"corrects": str(figure_id), **changes}), body.reason.strip()))
    return {"id": row["id"], "corrects": figure_id}


@router.get("/points/{point_id}/utility-figures")
def point_figures(point_id: uuid.UUID, conn=Depends(tenant_tx)) -> dict:
    """A measurement point's utility figures, newest first, corrected ones included (marked superseded)."""
    point = conn.execute("""
        SELECT mp.id, mp.name, mp.purpose, mp.is_third_party, s.id AS site_id, s.name AS site,
               c.id AS client_id, c.name AS client
          FROM client.measurement_point mp JOIN client.site s ON s.id = mp.site_id
          LEFT JOIN client.customer_site cs ON cs.site_id = s.id AND cs.valid_during @> now()
          LEFT JOIN client.customer c ON c.id = cs.customer_id
         WHERE mp.id = %s""", (point_id,)).fetchone()
    if not point:
        raise HTTPException(status_code=404, detail="not_found")
    me = conn.execute("SELECT tenancy.current_user_id() AS u, tenancy.has_permission('utility_figure.verify') AS v, "
                      "tenancy.has_permission('utility_figure.enter') AS e").fetchone()
    figures = conn.execute("""
        SELECT f.id, f.kind, f.value::text AS value, f.unit, f.reading_at, lower(f.period) AS period_start,
               upper(f.period) AS period_end, f.source, f.document_id, d.bill_reference, d.document_kind, d.media_type,
               f.meter_identifier_as_printed, f.note, f.status, f.entered_at, eu.display_name AS entered_by_name,
               f.entered_by = %(me)s AS entered_by_me, f.verified_at, vu.display_name AS verified_by_name,
               f.corrects_id, f.correction_reason, f.superseded_by
          FROM client.utility_figure f
          LEFT JOIN client.utility_document d ON d.id = f.document_id
          LEFT JOIN tenancy.app_user eu ON eu.id = f.entered_by
          LEFT JOIN tenancy.app_user vu ON vu.id = f.verified_by
         WHERE f.measurement_point_id = %(p)s
         ORDER BY coalesce(f.reading_at, upper(f.period)) DESC, f.entered_at DESC""", {"me": me["u"], "p": point_id}).fetchall()
    for f in figures:
        f["can_verify"] = bool(me["v"]) and f["status"] == "entered" and not f["entered_by_me"]
    return {"point": point, "figures": figures, "can_enter": bool(me["e"]), "can_verify": bool(me["v"])}


@router.get("/points/{point_id}/utility-usage")
def point_utility_usage(point_id: uuid.UUID, start: dt.datetime, end: dt.datetime,
                        unit: str = Query("m3", max_length=20), conn=Depends(tenant_tx)) -> dict:
    """Usage over a period worked out from the point's utility figures, with how it was worked out."""
    if not conn.execute("SELECT 1 FROM client.measurement_point WHERE id = %s", (point_id,)).fetchone():
        raise HTTPException(status_code=404, detail="not_found")
    if start.tzinfo is None or end.tzinfo is None or end <= start:
        raise HTTPException(status_code=422, detail="period_end_before_start")
    return utility_usage(conn, point_id, start, end, unit).as_dict()
