"""Uplink history import (I3): upload a file of network-server envelopes for an integration, process it in
the background, follow its progress and read its rejected records. Needs import.run.

Processing runs in a worker thread of this API process inside the requester's session, through
`mdms.intake.imports.process_file`, the same path as the command. It is resumable: records it did not reach
stay pending, and Process takes them up again.
"""

from __future__ import annotations

import threading
import uuid

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile

from mdms.api.deps import session_token, tenant_tx
from mdms.intake import imports

router = APIRouter(prefix="/api", tags=["imports"])


def _require(conn) -> None:
    if not conn.execute("SELECT tenancy.has_permission('import.run') AS ok").fetchone()["ok"]:
        raise HTTPException(status_code=403, detail="not_allowed")


def _jobs(request: Request) -> dict:
    return request.app.state.import_jobs


_FILE = """
    SELECT f.id, f.file_name, f.status, f.format, f.byte_size, encode(f.sha256, 'hex') AS sha256, f.uploaded_at,
           u.display_name AS uploaded_by_name, f.integration_id, i.name AS integration_name,
           f.records_total, coalesce(f.records_accepted, 0) AS records_accepted,
           coalesce(f.records_duplicate, 0) AS records_duplicate, coalesce(f.records_rejected, 0) AS records_rejected,
           (SELECT count(*) FROM ingest.import_record r WHERE r.import_file_id = f.id AND r.outcome = 'pending') AS records_pending
      FROM ingest.import_file f
      LEFT JOIN ingest.integration i ON i.id = f.integration_id
      LEFT JOIN tenancy.app_user u ON u.id = f.uploaded_by
     WHERE f.purpose = 'payload_history'"""


@router.post("/imports", status_code=201)
def upload(request: Request, file: UploadFile = File(...), integration_id: uuid.UUID = Form(...),
           conn=Depends(tenant_tx)) -> dict:
    """Register a payload history file (UTF-8, one envelope per line) for an integration. The same file
    again returns the existing import with duplicate=true. Processing starts with Process."""
    _require(conn)
    data = file.file.read(imports.MAX_BYTES + 1)
    try:
        reg = imports.register(conn, request.app.state.store, integration_id, file.filename or "upload.jsonl", data)
    except imports.ImportRefused as exc:
        code = str(exc)
        status = {"file_too_large": 413, "storage_not_configured": 503}.get(code, 422)
        raise HTTPException(status_code=status, detail=code) from None
    return reg


@router.get("/imports")
def list_imports(request: Request, conn=Depends(tenant_tx)) -> dict:
    _require(conn)
    rows = conn.execute(_FILE + " ORDER BY f.uploaded_at DESC LIMIT 200").fetchall()
    jobs = _jobs(request)
    for r in rows:
        r["running"] = _running(jobs, r["id"])
    return {"imports": rows}


def _running(jobs: dict, file_id) -> bool:
    t = jobs.get(str(file_id))
    return bool(t and t.is_alive())


@router.get("/imports/{file_id}")
def get_import(file_id: uuid.UUID, request: Request, conn=Depends(tenant_tx)) -> dict:
    """One import with its counts and what became of its accepted uplinks (resolution and decoding)."""
    _require(conn)
    f = conn.execute(_FILE + " AND f.id = %s", (file_id,)).fetchone()
    if not f:
        raise HTTPException(status_code=404, detail="not_found")
    f["running"] = _running(_jobs(request), file_id)
    outcomes = conn.execute("""
        SELECT coalesce(mr.outcome, 'not_processed') AS resolution, coalesce(dm.outcome, 'not_decoded') AS decoding, count(*) AS messages
          FROM ingest.import_record ir
          JOIN ingest.integration_delivery d ON d.import_record_id = ir.id
          JOIN ingest.raw_message rm ON rm.delivery_id = d.id AND rm.received_at = d.received_at
          LEFT JOIN ingest.message_resolution mr ON mr.raw_message_id = rm.id AND mr.raw_message_received_at = rm.received_at
                                                AND mr.superseded_by IS NULL
          LEFT JOIN decoding.decoded_message dm ON dm.raw_message_id = rm.id AND dm.raw_message_received_at = rm.received_at
                                               AND dm.is_current
         WHERE ir.import_file_id = %s AND ir.outcome = 'accepted'
         GROUP BY 1, 2 ORDER BY 3 DESC""", (file_id,)).fetchall()
    reasons = conn.execute("""
        SELECT split_part(error, ':', 1) AS reason, count(*) AS records FROM ingest.import_record
         WHERE import_file_id = %s AND outcome = 'rejected' GROUP BY 1 ORDER BY 2 DESC""", (file_id,)).fetchall()
    return {"import": f, "message_outcomes": outcomes, "rejection_reasons": reasons}


@router.get("/imports/{file_id}/records")
def import_records(file_id: uuid.UUID, conn=Depends(tenant_tx),
                   outcome: str = Query("rejected", pattern="^(pending|accepted|rejected|duplicate)$"),
                   after: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=500)) -> dict:
    """Records of an import by outcome, in line order (page with after=last record number)."""
    _require(conn)
    if not conn.execute("SELECT 1 FROM ingest.import_file WHERE id = %s", (file_id,)).fetchone():
        raise HTTPException(status_code=404, detail="not_found")
    rows = conn.execute("""
        SELECT r.id, r.record_number, r.outcome, r.error, r.decided_at, r.created_entity_id AS delivery_id,
               octet_length(r.raw_record) AS byte_size, convert_from(substring(r.raw_record FROM 1 FOR 2000), 'UTF8') AS line_start,
               (SELECT rm.id FROM ingest.integration_delivery d JOIN ingest.raw_message rm
                   ON rm.delivery_id = d.id AND rm.received_at = d.received_at
                 WHERE d.id = r.created_entity_id ORDER BY rm.ordinal LIMIT 1) AS raw_message_id
          FROM ingest.import_record r
         WHERE r.import_file_id = %s AND r.outcome = %s AND r.record_number > %s
         ORDER BY r.record_number LIMIT %s""", (file_id, outcome, after, limit)).fetchall()
    return {"records": rows}


@router.post("/imports/{file_id}/process", status_code=202)
def start_processing(file_id: uuid.UUID, request: Request, conn=Depends(tenant_tx),
                     token: str | None = Depends(session_token)) -> dict:
    """Process the import's pending records in the background, in your session."""
    _require(conn)
    f = conn.execute("SELECT id FROM ingest.import_file WHERE id = %s AND purpose = 'payload_history'", (file_id,)).fetchone()
    if not f:
        raise HTTPException(status_code=404, detail="not_found")
    pending = conn.execute("SELECT count(*) AS n FROM ingest.import_record WHERE import_file_id = %s AND outcome = 'pending'",
                           (file_id,)).fetchone()["n"]
    jobs = _jobs(request)
    with request.app.state.import_jobs_lock:
        if _running(jobs, file_id):
            return {"started": False, "running": True, "pending": pending}
        if not pending:
            return {"started": False, "running": False, "pending": 0}
        db = request.app.state.db
        thread = threading.Thread(target=_work, args=(db, token, file_id), name=f"import-{file_id}", daemon=True)
        jobs[str(file_id)] = thread
        thread.start()
    return {"started": True, "running": True, "pending": pending}


def _work(db, token: str, file_id) -> None:
    try:
        imports.process_file(lambda: db.transaction("mdms_app", token), file_id)
    except Exception:  # the session may have ended; pending records wait for the next Process
        import logging
        logging.getLogger("mdms.imports").exception("import %s stopped", file_id)
