"""History uploads: add exported uplink history files, say once which meter model a kind of device is, and follow
what the files filled in. Adding needs import.run, meter.register and integration.manage.

Files are processed a few at a time in worker threads of this API process, in the requester's session, like the
history imports (`mdms.api.imports`): whatever a run did not reach is taken up by the next one.
"""

from __future__ import annotations

import logging
import uuid
from concurrent.futures import ThreadPoolExecutor
from typing import Literal

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from mdms.api.deps import session_token, tenant_tx
from mdms.intake import uploads

router = APIRouter(prefix="/api", tags=["history uploads"])
WORKERS = 3
log = logging.getLogger("mdms.uploads")


class Queue:
    """The uploads being processed or waiting for a worker, each at most once."""

    def __init__(self):
        self.pool = ThreadPoolExecutor(max_workers=WORKERS, thread_name_prefix="history-upload")
        self.queued: set[str] = set()
        self.running: set[str] = set()

    def add(self, db, token: str, ids) -> None:
        def open_tx():
            return db.transaction("mdms_app", token)

        def meters_first(new):          # so every meter is there within seconds, not when its file's turn comes
            for i in new:
                try:
                    with open_tx() as conn:
                        uploads.prepare(conn, i)
                except Exception:        # its own run tries again and reports
                    log.exception("upload %s could not be prepared", i)

        def work(i):
            self.running.add(str(i))
            try:
                uploads.process_upload(open_tx, i)
            except Exception:            # the session may have ended; what is left waits for the next run
                log.exception("upload %s stopped", i)
            finally:
                self.running.discard(str(i))
                self.queued.discard(str(i))

        new = [i for i in ids if str(i) not in self.queued]
        self.queued.update(str(i) for i in new)
        if len(new) > 1:
            self.pool.submit(meters_first, new)
        for i in new:
            self.pool.submit(work, i)

    def close(self) -> None:
        self.pool.shutdown(wait=False, cancel_futures=True)


def _require(conn) -> None:
    if not uploads.allowed(conn):
        raise HTTPException(status_code=403, detail="not_allowed")


def _queue(request: Request) -> Queue:
    return request.app.state.upload_queue


@router.post("/uploads", status_code=201)
def add_upload(request: Request, file: UploadFile = File(...), conn=Depends(tenant_tx)) -> dict:
    """Keep one exported history file. The same file again returns the earlier upload with duplicate=true.
    Call `POST /uploads/process` afterwards to fill in what the files hold."""
    _require(conn)
    data = file.file.read(uploads.MAX_BYTES + 1)
    try:
        return uploads.store(conn, request.app.state.store, file.filename or "upload.json", data)
    except uploads.UploadRefused as exc:
        code = str(exc)
        raise HTTPException(status_code={"file_too_large": 413, "storage_not_configured": 503}.get(code, 422), detail=code) from None


@router.get("/uploads")
def list_uploads(request: Request, conn=Depends(tenant_tx)) -> dict:
    """The uploaded files with their devices and progress, the kinds of device and their meter model, and totals."""
    _require(conn)
    files = conn.execute("""
        SELECT u.id, u.file_name, u.byte_size, u.uploaded_at, w.display_name AS uploaded_by_name, u.records_total, u.records_unreadable,
               coalesce(p.accepted, 0) AS accepted, coalesce(p.duplicates, 0) AS duplicates, coalesce(p.rejected, 0) AS rejected,
               coalesce(p.total, 0) - coalesce(p.accepted, 0) - coalesce(p.duplicates, 0) - coalesce(p.rejected, 0) AS pending,
               d.devices, d.first_at, d.last_at, d.needs_model
          FROM ingest.history_upload u
          LEFT JOIN tenancy.app_user w ON w.id = u.uploaded_by
          LEFT JOIN LATERAL (
            SELECT sum(f.records_total)::int AS total, sum(coalesce(f.records_accepted, 0))::int AS accepted,
                   sum(coalesce(f.records_duplicate, 0))::int AS duplicates, sum(coalesce(f.records_rejected, 0))::int AS rejected
              FROM ingest.history_upload_part hp JOIN ingest.import_file f ON f.id = hp.import_file_id WHERE hp.upload_id = u.id) p ON true
          JOIN LATERAL (
            SELECT jsonb_agg(jsonb_build_object('ref', x.external_device_ref, 'name', x.device_name, 'kind_id', x.kind_id, 'outcome', x.outcome,
                                                'problem', x.problem, 'meter_id', x.meter_id, 'meter_number', c.meter_number)
                             ORDER BY x.external_device_ref) AS devices,
                   min(x.first_at) AS first_at, max(x.last_at) AS last_at, bool_or(k.meter_model_id IS NULL) AS needs_model
              FROM ingest.history_upload_device x JOIN ingest.device_kind k ON k.id = x.kind_id
              LEFT JOIN registry.meter_custody c ON c.meter_id = x.meter_id AND c.valid_during @> now()
             WHERE x.upload_id = u.id) d ON true
         ORDER BY u.uploaded_at DESC, u.file_name LIMIT 1000""").fetchall()
    queue = _queue(request)
    for f in files:
        key = str(f["id"])
        f["status"] = ("needs_model" if f.pop("needs_model") else "processing" if key in queue.running else "queued" if key in queue.queued else
                       "waiting" if f["pending"] or any(d["outcome"] == "waiting" for d in f["devices"]) else "done")
    kinds = conn.execute("""
        SELECT k.id, k.source_group, k.device_prefix, k.digits_only, k.meter_model_id, mm.model_code AS model, p.legal_name AS manufacturer,
               (SELECT count(DISTINCT x.external_device_ref) FROM ingest.history_upload_device x WHERE x.kind_id = k.id)::int AS devices,
               (SELECT jsonb_agg(s) FROM (SELECT DISTINCT x.device_name AS name, x.external_device_ref AS ref FROM ingest.history_upload_device x
                                           WHERE x.kind_id = k.id ORDER BY 1, 2 LIMIT 3) s) AS samples,
               (SELECT min(x.first_at) FROM ingest.history_upload_device x WHERE x.kind_id = k.id) AS first_at,
               -- Read from when an approved decoder is assigned to the model; null while it has none.
               (SELECT min(lower(a.valid_during)) FROM catalog.decoder_assignment a
                 WHERE a.meter_model_key = k.meter_model_id::text AND a.valid_during @> now()
                   AND (a.organization_id IS NULL OR a.organization_id = k.organization_id)) AS decoded_from
          FROM ingest.device_kind k
          LEFT JOIN catalog.meter_model mm ON mm.id = k.meter_model_id
          LEFT JOIN catalog.manufacturer mf ON mf.id = mm.manufacturer_id
          LEFT JOIN tenancy.party p ON p.id = mf.party_id
         ORDER BY k.meter_model_id IS NOT NULL, k.source_group, k.device_prefix""").fetchall()
    for k in kinds:
        k["samples"] = [{**s, "serial": uploads.serial_of(s["name"], s["ref"], k["digits_only"])} for s in k["samples"] or []]
    totals = conn.execute("""
        SELECT (SELECT count(DISTINCT meter_id) FROM ingest.history_upload_device WHERE meter_id IS NOT NULL)::int AS meters,
               (SELECT count(DISTINCT gateway_ref) FROM ingest.history_upload_gateway)::int AS gateways""").fetchone()
    return {"files": files, "kinds": kinds, "totals": totals}


@router.post("/uploads/process", status_code=202)
def process_uploads(request: Request, conn=Depends(tenant_tx), token: str = Depends(session_token)) -> dict:
    """Take up every file with something left to do: new files, files that stopped part way, and messages that
    had no decoder when they came in and whose meter model has one now."""
    _require(conn)
    ids = [r["id"] for r in conn.execute("""
        SELECT u.id FROM ingest.history_upload u
         WHERE NOT EXISTS (SELECT 1 FROM ingest.history_upload_device d JOIN ingest.device_kind k ON k.id = d.kind_id
                            WHERE d.upload_id = u.id AND k.meter_model_id IS NULL)
           AND (EXISTS (SELECT 1 FROM ingest.history_upload_device d WHERE d.upload_id = u.id AND d.outcome IN ('waiting', 'problem'))
                OR EXISTS (SELECT 1 FROM ingest.history_upload_part p JOIN ingest.import_file f ON f.id = p.import_file_id
                            WHERE p.upload_id = u.id AND f.status IN ('registered', 'processing'))
                OR EXISTS (SELECT 1""" + uploads.UNDECODED.replace("%s", "u.id") + """))
         ORDER BY u.uploaded_at, u.id""")]
    _queue(request).add(request.app.state.db, token, ids)
    return {"started": len(ids)}


class KindBody(BaseModel):
    meter_model_id: uuid.UUID
    digits_only: bool = True


@router.put("/uploads/kinds/{kind_id}")
def set_kind(kind_id: uuid.UUID, body: KindBody, conn=Depends(tenant_tx)) -> dict:
    """Say which meter model a kind of device is. It counts for meters added from now on; meters already here keep
    their model."""
    _require(conn)
    if not conn.execute("SELECT 1 FROM catalog.meter_model WHERE id = %s", (body.meter_model_id,)).fetchone():
        raise HTTPException(status_code=404, detail="not_found")
    row = conn.execute("UPDATE ingest.device_kind SET meter_model_id = %s, digits_only = %s, decided_by = tenancy.current_user_id(), "
                       "decided_at = now() WHERE id = %s RETURNING id", (body.meter_model_id, body.digits_only, kind_id)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="not_found")
    conn.execute("SELECT audit.write('device_kind.model', 'ingest', 'device_kind', %s, %s)",
                 (kind_id, Jsonb({"meter_model_id": str(body.meter_model_id), "digits_only": body.digits_only})))
    return {"id": kind_id}


class ModelBody(BaseModel):
    manufacturer: str = Field(min_length=1, max_length=200)
    model: str = Field(min_length=1, max_length=100)
    unit: Literal["L", "m3"]
    decimals: int = Field(0, ge=0, le=9)
    technology: Literal["lorawan", "nb_iot", "lte_m", "wmbus", "other"] = "lorawan"


@router.post("/catalog/meter-models", status_code=201)
def create_model(body: ModelBody, conn=Depends(tenant_tx)) -> dict:
    """Add a meter model of this organization (catalog.manage): its maker, radio and volume register."""
    return conn.execute("SELECT catalog.create_meter_model(%s, %s, %s, %s, %s) AS id",
                        (body.manufacturer, body.model, body.technology, body.unit, body.decimals)).fetchone()
