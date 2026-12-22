"""Decoder workbench (A4+U3): definitions, versions, test cases and suites, test runs, the lifecycle,
per-field approval of inferred register outputs (D-48) and assignments.

Decoder definitions are data: every version document is validated by the generic engine
(`mdms.decoding`), and nothing here branches on a manufacturer, model or fPort. The database keeps the
rules: content is frozen from tested, approval needs a passing run of that exact content and a second
person, an inferred register output needs its own approval by that person, assignments need an
approved, qualified version. Test runs are recorded only by this API after the engine has run them.
"""

from __future__ import annotations

import datetime as dt
import json
import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from mdms.api.deps import tenant_tx
from mdms.decoding import validation
from mdms.decoding.engine import ENGINE_VERSION, decode
from mdms.decoding.timestamps import normalize
from mdms.decoding.vectors import run_vector

router = APIRouter(prefix="/api", tags=["decoders"])


def _require(conn, permission: str) -> None:
    if not conn.execute("SELECT tenancy.has_permission(%s) AS ok", (permission,)).fetchone()["ok"]:
        raise HTTPException(status_code=403, detail="not_allowed")


def _catalog(conn) -> validation.Catalog:
    """Rule 7 checks outputs against the measurement types, register codes and units we know."""
    types = {r["code"]: r["value_kind"] for r in conn.execute("SELECT code, value_kind FROM catalog.measurement_type")}
    registers = frozenset(r["register_code"] for r in conn.execute(
        "SELECT DISTINCT register_code FROM catalog.meter_model_register"))
    return validation.Catalog(measurement_types=types, register_codes=registers)


def _issues(conn, document: Any) -> list[dict]:
    if not isinstance(document, dict):
        return [{"severity": "error", "rule": "schema", "path": "(document)", "message": "the document must be a JSON object"}]
    return [{"severity": i.severity, "rule": i.rule, "path": i.path, "message": i.message}
            for i in validation.validate_definition(document, _catalog(conn))]


def _definition(conn, definition_id) -> dict:
    d = conn.execute("""
        SELECT d.id, d.key, d.name, d.organization_id IS NULL AS platform, d.payload_protocol_key, d.description,
               d.manufacturer_id, p.legal_name AS manufacturer
          FROM catalog.decoder_definition d
          JOIN catalog.manufacturer m ON m.id = d.manufacturer_id JOIN tenancy.party p ON p.id = m.party_id
         WHERE d.id = %s""", (definition_id,)).fetchone()
    if not d:
        raise HTTPException(status_code=404, detail="not_found")
    return d


def _version(conn, version_id) -> dict:
    v = conn.execute("""
        SELECT v.id, v.decoder_definition_id, v.version, v.status, v.document, encode(v.content_sha256, 'hex') AS content_sha256,
               v.authored_by, ua.display_name AS authored_by_name, v.tested_at, v.approved_by,
               ub.display_name AS approved_by_name, v.approved_at, v.approved_run_id, v.retired_at, v.status_reason
          FROM catalog.decoder_version v
          LEFT JOIN tenancy.app_user ua ON ua.id = v.authored_by
          LEFT JOIN tenancy.app_user ub ON ub.id = v.approved_by
         WHERE v.id = %s""", (version_id,)).fetchone()
    if not v:
        raise HTTPException(status_code=404, detail="not_found")
    return v


# -- definitions ----------------------------------------------------------------------------------------

@router.get("/decoders")
def list_definitions(conn=Depends(tenant_tx)) -> dict:
    """Decoder definitions this organization can see (platform and its own), with their newest version."""
    rows = conn.execute("""
        SELECT d.id, d.key, d.name, d.organization_id IS NULL AS platform, d.payload_protocol_key,
               p.legal_name AS manufacturer,
               (SELECT count(*) FROM catalog.decoder_version v WHERE v.decoder_definition_id = d.id) AS versions,
               lv.version AS latest_version, lv.status AS latest_status,
               (SELECT count(*) FROM catalog.decoder_assignment a JOIN catalog.decoder_version v ON v.id = a.decoder_version_id
                 WHERE v.decoder_definition_id = d.id AND a.valid_during @> now()) AS active_assignments
          FROM catalog.decoder_definition d
          JOIN catalog.manufacturer m ON m.id = d.manufacturer_id JOIN tenancy.party p ON p.id = m.party_id
          LEFT JOIN LATERAL (SELECT version, status FROM catalog.decoder_version v WHERE v.decoder_definition_id = d.id
                              ORDER BY string_to_array(v.version, '.')::int[] DESC LIMIT 1) lv ON true
         ORDER BY d.name""").fetchall()
    return {"decoders": rows}


class NewDefinition(BaseModel):
    key: str = Field(pattern=r"^[a-z0-9][a-z0-9._-]{0,63}$")
    name: str = Field(min_length=1, max_length=200)
    manufacturer_id: uuid.UUID
    payload_protocol_key: str = Field(pattern=r"^[a-z0-9][a-z0-9._-]{0,63}$")
    description: str | None = Field(None, max_length=2000)


@router.post("/decoders", status_code=201)
def add_definition(body: NewDefinition, conn=Depends(tenant_tx)) -> dict:
    """A new decoder definition owned by this organization. Needs decoder.author."""
    _require(conn, "decoder.author")
    row = conn.execute("""
        INSERT INTO catalog.decoder_definition (organization_id, key, name, manufacturer_id, payload_protocol_key,
                                                description, created_by)
        VALUES (tenancy.current_org(), %s, %s, %s, %s, %s, tenancy.current_user_id()) RETURNING id""",
                       (body.key, body.name.strip(), body.manufacturer_id, body.payload_protocol_key, body.description)).fetchone()
    return {"id": row["id"]}


@router.get("/decoders/{definition_id}")
def get_definition(definition_id: uuid.UUID, conn=Depends(tenant_tx)) -> dict:
    """A definition with its versions, test cases, suites and current assignments."""
    d = _definition(conn, definition_id)
    versions = conn.execute("""
        SELECT v.id, v.version, v.status, encode(v.content_sha256, 'hex') AS content_sha256, ua.display_name AS authored_by_name,
               v.tested_at, ub.display_name AS approved_by_name, v.approved_at, v.retired_at
          FROM catalog.decoder_version v
          LEFT JOIN tenancy.app_user ua ON ua.id = v.authored_by LEFT JOIN tenancy.app_user ub ON ub.id = v.approved_by
         WHERE v.decoder_definition_id = %s ORDER BY string_to_array(v.version, '.')::int[] DESC""", (definition_id,)).fetchall()
    cases = conn.execute("""
        SELECT id, vector_id, revision, source_kind, status, vector->>'description' AS description,
               (vector->'input'->>'fport')::int AS fport, vector->'input'->>'payload_hex' AS payload_hex
          FROM catalog.decoder_test_case WHERE decoder_definition_id = %s ORDER BY vector_id, revision""", (definition_id,)).fetchall()
    suites = conn.execute("""
        SELECT s.id, s.suite_revision, s.status, s.frozen_at,
               coalesce(array_agg(sc.test_case_id) FILTER (WHERE sc.test_case_id IS NOT NULL), '{}') AS case_ids
          FROM catalog.decoder_test_suite s LEFT JOIN catalog.decoder_test_suite_case sc ON sc.suite_id = s.id
         WHERE s.decoder_definition_id = %s GROUP BY s.id ORDER BY s.suite_revision DESC""", (definition_id,)).fetchall()
    assignments = conn.execute("""
        SELECT a.id, a.scope, v.version, a.decoder_version_id, a.meter_model_key, mm.model_code AS meter_model,
               a.selector_key, a.valid_during, lower(a.valid_during) AS valid_from, upper(a.valid_during) AS valid_to, a.reason
          FROM catalog.decoder_assignment a JOIN catalog.decoder_version v ON v.id = a.decoder_version_id
          LEFT JOIN catalog.meter_model mm ON mm.id::text = a.meter_model_key
         WHERE v.decoder_definition_id = %s ORDER BY lower(a.valid_during) DESC""", (definition_id,)).fetchall()
    for a in assignments:
        a.pop("valid_during", None)
    newest = conn.execute("SELECT catalog.newest_frozen_suite(%s) AS s", (definition_id,)).fetchone()["s"]
    return {"definition": d, "versions": versions, "test_cases": cases, "suites": suites,
            "newest_frozen_suite_id": newest, "assignments": assignments}


# -- documents -------------------------------------------------------------------------------------------

class Document(BaseModel):
    document: dict


@router.post("/decoders/validate")
def validate(body: Document, conn=Depends(tenant_tx)) -> dict:
    """Validate a definition document without storing it."""
    issues = _issues(conn, body.document)
    return {"valid": not any(i["severity"] == "error" for i in issues), "issues": issues}


class NewVersion(BaseModel):
    document: dict


def _check_document(conn, definition: dict, document: dict) -> str:
    issues = _issues(conn, document)
    if any(i["severity"] == "error" for i in issues):
        raise HTTPException(status_code=422, detail={"error": "invalid_document", "issues": issues})
    if document.get("definition", {}).get("payload_protocol", {}).get("key") not in (None, definition["payload_protocol_key"]):
        raise HTTPException(status_code=422, detail={"error": "payload_protocol_mismatch"})
    return document["version"]


@router.post("/decoders/{definition_id}/versions", status_code=201)
def add_version(definition_id: uuid.UUID, body: NewVersion, conn=Depends(tenant_tx)) -> dict:
    """A new draft version. The version number comes from the document. Needs decoder.author."""
    _require(conn, "decoder.author")
    d = _definition(conn, definition_id)
    version = _check_document(conn, d, body.document)
    row = conn.execute("""
        INSERT INTO catalog.decoder_version (decoder_definition_id, version, document, authored_by)
        VALUES (%s, %s, %s, tenancy.current_user_id()) RETURNING id""",
                       (definition_id, version, json.dumps(body.document))).fetchone()
    conn.execute("SELECT audit.write('decoder_version.create', 'catalog', 'decoder_version', %s, %s::jsonb)",
                 (row["id"], json.dumps({"version": version})))
    return {"id": row["id"], "version": version}


@router.get("/decoder-versions/{version_id}")
def get_version(version_id: uuid.UUID, conn=Depends(tenant_tx)) -> dict:
    """A version with its document, validation result, runs, inferred register outputs and their approvals."""
    v = _version(conn, version_id)
    d = _definition(conn, v["decoder_definition_id"])
    runs = conn.execute("""
        SELECT r.id, r.suite_id, r.suite_revision, r.engine_version, r.run_at, r.outcome,
               r.content_sha256 = dv.content_sha256 AS current_content,
               (SELECT count(*) FROM catalog.decoder_test_result t WHERE t.run_id = r.id) AS cases,
               (SELECT count(*) FROM catalog.decoder_test_result t WHERE t.run_id = r.id AND t.passed) AS passed_cases
          FROM catalog.decoder_test_run r JOIN catalog.decoder_version dv ON dv.id = r.decoder_version_id
         WHERE r.decoder_version_id = %s ORDER BY r.run_at DESC""", (version_id,)).fetchall()
    inferred = conn.execute("""
        SELECT o.frame_id, o.output_from, o.register_code, a.reason, u.display_name AS approved_by_name, a.approved_at
          FROM catalog.inferred_register_outputs(%s) o
          LEFT JOIN catalog.decoder_field_approval a ON a.decoder_version_id = %s AND a.frame_id = o.frame_id
                                                    AND a.output_from = o.output_from
          LEFT JOIN tenancy.app_user u ON u.id = a.approved_by""", (json.dumps(v["document"]), version_id)).fetchall()
    newest = conn.execute("SELECT catalog.newest_frozen_suite(%s) AS s", (v["decoder_definition_id"],)).fetchone()["s"]
    return {"version": v, "definition": d, "issues": _issues(conn, v["document"]), "runs": runs,
            "inferred_register_outputs": inferred, "newest_frozen_suite_id": newest,
            "you_are_author": conn.execute("SELECT %s::uuid IS NOT DISTINCT FROM tenancy.current_user_id() AS me",
                                           (v["authored_by"],)).fetchone()["me"]}


@router.put("/decoder-versions/{version_id}")
def change_draft(version_id: uuid.UUID, body: Document, conn=Depends(tenant_tx)) -> dict:
    """Replace a draft's document (the database refuses once it is tested). Needs decoder.author."""
    _require(conn, "decoder.author")
    v = _version(conn, version_id)
    d = _definition(conn, v["decoder_definition_id"])
    if v["status"] != "draft":
        raise HTTPException(status_code=409, detail="not_draft")
    version = _check_document(conn, d, body.document)
    if version != v["version"]:
        raise HTTPException(status_code=422, detail={"error": "version_number_changed"})
    conn.execute("UPDATE catalog.decoder_version SET document = %s WHERE id = %s", (json.dumps(body.document), version_id))
    conn.execute("SELECT audit.write('decoder_version.edit', 'catalog', 'decoder_version', %s, '{}'::jsonb)", (version_id,))
    return {"id": version_id}


class Trial(BaseModel):
    fport: int | None = Field(None, ge=0, le=255)
    payload_hex: str | None = Field(None, pattern=r"^([0-9a-fA-F]{2})*$", max_length=2048)
    raw_message_id: uuid.UUID | None = None
    document: dict | None = None      # try unsaved changes; otherwise the stored document


@router.post("/decoder-versions/{version_id}/try")
def try_version(version_id: uuid.UUID, body: Trial, conn=Depends(tenant_tx)) -> dict:
    """Decode one payload (typed, or a stored raw message) with this version, or with an unsaved
    document. Nothing is stored."""
    v = _version(conn, version_id)
    document = body.document or v["document"]
    issues = _issues(conn, document)
    if any(i["severity"] == "error" for i in issues):
        raise HTTPException(status_code=422, detail={"error": "invalid_document", "issues": issues})
    received_at, source = None, "typed"
    if body.raw_message_id:
        m = conn.execute("SELECT fport, encode(payload, 'hex') AS hex, received_at FROM ingest.raw_message WHERE id = %s",
                         (body.raw_message_id,)).fetchone()
        if not m:
            raise HTTPException(status_code=404, detail="message_not_found")
        if m["fport"] is None or m["hex"] is None:
            raise HTTPException(status_code=422, detail="message_has_no_payload")
        fport, payload, received_at, source = m["fport"], bytes.fromhex(m["hex"]), m["received_at"].isoformat(), "raw_message"
    else:
        if body.fport is None or body.payload_hex is None:
            raise HTTPException(status_code=422, detail="fport_and_payload_required")
        fport, payload = body.fport, bytes.fromhex(body.payload_hex)
    out = decode(document, fport, payload, received_at=received_at,
                 decoder_meta={"definition_key": document.get("definition", {}).get("key"), "version": document.get("version")})
    return {"source": source, "fport": fport, "payload_hex": payload.hex(),
            "output": normalize(out, conventions={}, reference_time=received_at)}


# -- tests -----------------------------------------------------------------------------------------------

class NewTestCase(BaseModel):
    vector: dict
    source_kind: Literal["sample_record", "document", "constructed"]


@router.post("/decoders/{definition_id}/test-cases", status_code=201)
def add_test_case(definition_id: uuid.UUID, body: NewTestCase, conn=Depends(tenant_tx)) -> dict:
    """A test vector (spec §10: id, revision, input with fport and payload_hex, expected). Starts as a
    draft; freeze it to put it in a suite. Needs decoder.author."""
    _require(conn, "decoder.author")
    _definition(conn, definition_id)
    vec = body.vector
    try:
        vid, rev = str(vec["id"]), int(vec["revision"])
        bytes.fromhex(vec["input"]["payload_hex"])
        int(vec["input"]["fport"])
        assert isinstance(vec["expected"], dict) and "outcome" in vec["expected"]
    except (KeyError, TypeError, ValueError, AssertionError):
        raise HTTPException(status_code=422, detail="invalid_vector") from None
    row = conn.execute("""
        INSERT INTO catalog.decoder_test_case (decoder_definition_id, vector_id, revision, vector, source_kind)
        VALUES (%s, %s, %s, %s, %s) RETURNING id""", (definition_id, vid, rev, json.dumps(vec), body.source_kind)).fetchone()
    return {"id": row["id"]}


@router.post("/decoder-test-cases/{case_id}/freeze")
def freeze_case(case_id: uuid.UUID, conn=Depends(tenant_tx)) -> dict:
    _require(conn, "decoder.author")
    n = conn.execute("UPDATE catalog.decoder_test_case SET status = 'frozen' WHERE id = %s AND status = 'draft'", (case_id,)).rowcount
    if not n:
        raise HTTPException(status_code=409, detail="not_draft")
    return {"id": case_id, "status": "frozen"}


class NewSuite(BaseModel):
    case_ids: list[uuid.UUID] = Field(min_length=1)


@router.post("/decoders/{definition_id}/suites", status_code=201)
def add_suite(definition_id: uuid.UUID, body: NewSuite, conn=Depends(tenant_tx)) -> dict:
    """A new frozen suite revision made of frozen cases. Versions must pass the newest frozen suite
    to become tested. Needs decoder.author."""
    _require(conn, "decoder.author")
    _definition(conn, definition_id)
    rev = conn.execute("SELECT coalesce(max(suite_revision), 0) + 1 AS r FROM catalog.decoder_test_suite WHERE decoder_definition_id = %s",
                       (definition_id,)).fetchone()["r"]
    sid = conn.execute("INSERT INTO catalog.decoder_test_suite (decoder_definition_id, suite_revision) VALUES (%s, %s) RETURNING id",
                       (definition_id, rev)).fetchone()["id"]
    for cid in dict.fromkeys(body.case_ids):
        conn.execute("INSERT INTO catalog.decoder_test_suite_case (suite_id, test_case_id) VALUES (%s, %s)", (sid, cid))
    conn.execute("UPDATE catalog.decoder_test_suite SET status = 'frozen', frozen_at = now() WHERE id = %s", (sid,))
    conn.execute("SELECT audit.write('decoder_suite.freeze', 'catalog', 'decoder_test_suite', %s, %s::jsonb)",
                 (sid, json.dumps({"revision": rev, "cases": len(body.case_ids)})))
    return {"id": sid, "suite_revision": rev}


class RunRequest(BaseModel):
    suite_id: uuid.UUID | None = None     # default: the newest frozen suite


@router.post("/decoder-versions/{version_id}/runs", status_code=201)
def run_tests(version_id: uuid.UUID, body: RunRequest, conn=Depends(tenant_tx)) -> dict:
    """Run a frozen suite against this version's stored content with the engine, and record the run
    and each result. Needs decoder.author or decoder.approve."""
    if not conn.execute("SELECT tenancy.has_permission('decoder.author') OR tenancy.has_permission('decoder.approve') AS ok").fetchone()["ok"]:
        raise HTTPException(status_code=403, detail="not_allowed")
    v = _version(conn, version_id)
    suite_id = body.suite_id or conn.execute("SELECT catalog.newest_frozen_suite(%s) AS s", (v["decoder_definition_id"],)).fetchone()["s"]
    suite = conn.execute("SELECT id, suite_revision, status FROM catalog.decoder_test_suite WHERE id = %s AND decoder_definition_id = %s",
                         (suite_id, v["decoder_definition_id"])).fetchone() if suite_id else None
    if not suite or suite["status"] != "frozen":
        raise HTTPException(status_code=409, detail="no_frozen_suite")
    cases = conn.execute("""
        SELECT c.id, c.vector FROM catalog.decoder_test_suite_case sc JOIN catalog.decoder_test_case c ON c.id = sc.test_case_id
         WHERE sc.suite_id = %s ORDER BY c.vector_id, c.revision""", (suite_id,)).fetchall()
    meta = {"content_sha256": v["content_sha256"]}
    results = []
    for c in cases:
        try:
            r = run_vector(v["document"], c["vector"], decoder_meta=meta)
            results.append((c["id"], r.passed, r.actual, r.differences))
        except Exception as exc:  # a malformed vector fails its case; it never passes silently
            results.append((c["id"], False, None, [{"path": "(vector)", "expected": "a runnable vector", "actual": type(exc).__name__}]))
    outcome = "passed" if results and all(p for _, p, _, _ in results) else "failed"
    run = conn.execute("""
        INSERT INTO catalog.decoder_test_run (decoder_version_id, content_sha256, suite_id, suite_revision, engine_version, outcome)
        SELECT id, content_sha256, %s, %s, %s, %s FROM catalog.decoder_version WHERE id = %s RETURNING id""",
                       (suite_id, suite["suite_revision"], ENGINE_VERSION, outcome, version_id)).fetchone()["id"]
    for cid, passed, actual, diffs in results:
        conn.execute("INSERT INTO catalog.decoder_test_result (run_id, test_case_id, passed, actual, difference) VALUES (%s,%s,%s,%s,%s)",
                     (run, cid, passed, json.dumps(actual, default=str) if actual is not None else None,
                      json.dumps(diffs) if diffs else None))
    return {"id": run, "outcome": outcome, "suite_revision": suite["suite_revision"],
            "results": [{"test_case_id": cid, "passed": p, "differences": d} for cid, p, _, d in results]}


@router.get("/decoder-runs/{run_id}")
def get_run(run_id: uuid.UUID, conn=Depends(tenant_tx)) -> dict:
    run = conn.execute("SELECT id, decoder_version_id, suite_id, suite_revision, engine_version, run_at, outcome FROM catalog.decoder_test_run WHERE id = %s",
                       (run_id,)).fetchone()
    if not run:
        raise HTTPException(status_code=404, detail="not_found")
    results = conn.execute("""
        SELECT t.test_case_id, c.vector_id, c.revision, t.passed, t.difference
          FROM catalog.decoder_test_result t JOIN catalog.decoder_test_case c ON c.id = t.test_case_id
         WHERE t.run_id = %s ORDER BY c.vector_id""", (run_id,)).fetchall()
    return {"run": run, "results": results}


# -- lifecycle -------------------------------------------------------------------------------------------

class Transition(BaseModel):
    to: Literal["tested", "approved", "withdrawn", "retired"]
    run_id: uuid.UUID | None = None
    reason: str | None = Field(None, max_length=1000)


@router.post("/decoder-versions/{version_id}/transition")
def transition(version_id: uuid.UUID, body: Transition, conn=Depends(tenant_tx)) -> dict:
    """Move a version through its lifecycle (draft → tested → approved → retired, or withdrawn). The
    database checks every rule: passing run, second person, field approvals, no open assignment."""
    v = _version(conn, version_id)
    run = body.run_id
    if body.to == "approved" and run is None:
        run = conn.execute("""
            SELECT r.id FROM catalog.decoder_test_run r JOIN catalog.decoder_version dv ON dv.id = r.decoder_version_id
             WHERE r.decoder_version_id = %s AND r.content_sha256 = dv.content_sha256 AND r.outcome = 'passed'
               AND r.suite_id = catalog.newest_frozen_suite(dv.decoder_definition_id)
             ORDER BY r.run_at DESC LIMIT 1""", (version_id,)).fetchone()
        run = run["id"] if run else None
        if run is None:
            raise HTTPException(status_code=409, detail="no_passing_run")
    conn.execute("SELECT catalog.transition_version(%s, %s, %s, %s)", (version_id, body.to, run, body.reason))
    # Deferred checks (such as no open assignment on retirement) answer this request, not the commit.
    conn.execute("SET CONSTRAINTS ALL IMMEDIATE")
    return {"id": version_id, "from": v["status"], "to": body.to}


class FieldApproval(BaseModel):
    frame_id: str = Field(min_length=1, max_length=200)
    output_from: str = Field(min_length=1, max_length=200)
    reason: str = Field(min_length=1, max_length=1000)


@router.post("/decoder-versions/{version_id}/field-approvals", status_code=201)
def approve_field(version_id: uuid.UUID, body: FieldApproval, conn=Depends(tenant_tx)) -> dict:
    """Approve one inferred register output of a tested version (D-48). Needs decoder.approve; not the author."""
    _version(conn, version_id)
    fid = conn.execute("SELECT catalog.approve_inferred_field(%s, %s, %s, %s) AS id",
                       (version_id, body.frame_id, body.output_from, body.reason)).fetchone()["id"]
    return {"id": fid}


# -- assignments -----------------------------------------------------------------------------------------

class NewAssignment(BaseModel):
    meter_model_id: uuid.UUID
    selector_key: str = Field("*", pattern=r"^(\*|[0-9]{1,3})$", description="fPort, or * for every fPort")
    valid_from: dt.datetime | None = None
    reason: str | None = Field(None, max_length=1000)


@router.post("/decoder-versions/{version_id}/assignments", status_code=201)
def assign(version_id: uuid.UUID, body: NewAssignment, conn=Depends(tenant_tx)) -> dict:
    """Use this approved, qualified version for a meter model (and fPort) in this organization from now
    or a given time. Needs decoder.assign. Overlapping assignments of the same scope are refused."""
    _require(conn, "decoder.assign")
    _version(conn, version_id)
    if not conn.execute("SELECT 1 FROM catalog.meter_model WHERE id = %s", (body.meter_model_id,)).fetchone():
        raise HTTPException(status_code=404, detail="meter_model_not_found")
    row = conn.execute("""
        INSERT INTO catalog.decoder_assignment (scope, organization_id, meter_model_key, selector_key, decoder_version_id,
                                                valid_during, reason, created_by)
        VALUES ('tenant', tenancy.current_org(), %s, %s, %s, tstzrange(coalesce(%s, now()), NULL), %s, tenancy.current_user_id())
        RETURNING id""", (str(body.meter_model_id), body.selector_key, version_id, body.valid_from, body.reason)).fetchone()
    conn.execute("SELECT audit.write('decoder_assignment.create', 'catalog', 'decoder_assignment', %s, %s::jsonb, %s)",
                 (row["id"], json.dumps({"version": str(version_id), "meter_model": str(body.meter_model_id),
                                         "selector": body.selector_key}), body.reason))
    return {"id": row["id"]}


class EndAssignment(BaseModel):
    reason: str = Field(min_length=1, max_length=1000)


@router.post("/decoder-assignments/{assignment_id}/end")
def end_assignment(assignment_id: uuid.UUID, body: EndAssignment, conn=Depends(tenant_tx)) -> dict:
    """End an open assignment now (the period is closed, never deleted). Needs decoder.assign."""
    _require(conn, "decoder.assign")
    n = conn.execute("""
        UPDATE catalog.decoder_assignment SET valid_during = tstzrange(lower(valid_during), greatest(now(), lower(valid_during)))
         WHERE id = %s AND upper_inf(valid_during) AND organization_id = tenancy.current_org()""", (assignment_id,)).rowcount
    if not n:
        raise HTTPException(status_code=409, detail="not_open")
    conn.execute("SELECT audit.write('decoder_assignment.end', 'catalog', 'decoder_assignment', %s, '{}'::jsonb, %s)",
                 (assignment_id, body.reason))
    return {"id": assignment_id}


@router.get("/catalog/manufacturers")
def manufacturers(conn=Depends(tenant_tx)) -> dict:
    rows = conn.execute("""
        SELECT m.id, p.legal_name AS name, m.organization_id IS NULL AS platform
          FROM catalog.manufacturer m JOIN tenancy.party p ON p.id = m.party_id ORDER BY p.legal_name""").fetchall()
    return {"manufacturers": rows}
