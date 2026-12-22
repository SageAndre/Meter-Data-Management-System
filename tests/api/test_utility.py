"""A7: utility bills in private storage and the figures read from them, checked by a second person."""

from __future__ import annotations

import uuid

import psycopg
import pytest

from mdms.storage import LocalStore
from tests.db.test_clients import client_permissions  # noqa: F401

from .test_clients import _as, csrf
from .test_layouts import _layout


@pytest.fixture(scope="module", autouse=True)
def storage(client, tmp_path_factory):
    before = client.app.state.store
    client.app.state.store = LocalStore(tmp_path_factory.mktemp("documents"))
    yield client.app.state.store
    client.app.state.store = before


@pytest.fixture(scope="module", autouse=True)
def utility_permissions(world):
    """Admins enter and may verify; approvers verify. Nobody verifies their own figure."""
    with psycopg.connect(world.dsn, autocommit=True) as c:
        for role, perm in (("admin", "utility_figure.enter"), ("admin", "utility_figure.verify"),
                           ("decoder_approver", "utility_figure.verify")):
            c.execute("INSERT INTO tenancy.role_permission SELECT r.id, p.id FROM tenancy.role r, tenancy.permission p "
                      "WHERE r.code = %s AND p.code = %s ON CONFLICT DO NOTHING", (role, perm))


def pdf(tag: str | None = None) -> bytes:
    return b"%PDF-1.4\n% synthetic test bill " + (tag or uuid.uuid4().hex).encode() + b"\n%%EOF\n"


def upload(client, data: bytes, kind="bill", ref="B-1", name="bill.pdf", media="application/pdf"):
    return client.post("/api/utility-documents", files={"file": (name, data, media)},
                       data={"document_kind": kind, "bill_reference": ref}, headers=csrf(client))


def test_documents_are_checked_kept_once_and_served_only_inside_the_tenant(client, world):
    data = pdf()
    with _as(client, world.a.tokens["admin"]):
        r = upload(client, data, ref="INV-77")
        assert r.status_code == 201, r.text
        doc = r.json()["id"]
        again = upload(client, data, ref="other name")
        assert again.status_code == 201 and again.json() == {"id": doc, "duplicate": True}
        fake = upload(client, b"<html><script>alert(1)</script>", name="bill.pdf")
        assert fake.status_code == 415 and fake.json()["error"] == "unsupported_document_type"
        assert upload(client, b"").status_code == 422
        content = client.get(f"/api/utility-documents/{doc}/content")
        assert content.status_code == 200 and content.content == data
        assert content.headers["content-type"] == "application/pdf"
        assert content.headers["x-content-type-options"] == "nosniff"
        assert 'filename="INV-77.pdf"' in content.headers["content-disposition"]
        listed = client.get("/api/utility-documents", params={"q": "INV-77"}).json()["documents"]
        assert [d["id"] for d in listed] == [doc] and listed[0]["media_type"] == "application/pdf"
    with _as(client, world.a.tokens["author"]):
        assert upload(client, pdf()).status_code == 403
    with _as(client, world.b.tokens["admin"]):
        assert client.get(f"/api/utility-documents/{doc}/content").status_code == 404
    with psycopg.connect(world.dsn) as c:
        key = c.execute("SELECT storage_key FROM client.utility_document WHERE id = %s", (doc,)).fetchone()[0]
        assert key.startswith(f"org/{world.a.org_id}/documents/") and key.endswith(".pdf")
        assert c.execute("SELECT count(*) FROM audit.audit_log WHERE action = 'utility_document.upload' AND entity_id = %s",
                         (doc,)).fetchone()[0] == 1


def test_figures_are_entered_checked_by_someone_else_and_corrected(client, world):
    with _as(client, world.a.tokens["admin"]):
        lay = _layout(client)
        point = lay["points"]["utility_supply"]["id"]
        doc = upload(client, pdf(), ref="MAR-2026").json()["id"]
        no_bill = client.post("/api/utility-figures", json={"measurement_point_id": point, "kind": "billed_reading",
                                                            "value": "1200", "reading_at": "2026-03-01T00:00:00Z"},
                              headers=csrf(client))
        assert no_bill.status_code == 422 and no_bill.json()["error"] == "bill_required"
        bad = client.post("/api/utility-figures", json={"measurement_point_id": point, "kind": "billed_reading", "value": "12.3.4",
                                                        "reading_at": "2026-03-01T00:00:00Z", "document_id": doc}, headers=csrf(client))
        assert bad.status_code == 422
        ids = []
        for value, at in (("1200.5", "2026-03-01T00:00:00Z"), ("1290", "2026-04-01T00:00:00Z")):
            r = client.post("/api/utility-figures", json={"measurement_point_id": point, "kind": "billed_reading", "value": value,
                                                          "unit": "m3", "reading_at": at, "document_id": doc,
                                                          "meter_identifier_as_printed": "UT-0042"}, headers=csrf(client))
            assert r.status_code == 201, r.text
            ids.append(r.json()["id"])
        manual = client.post("/api/utility-figures", json={"measurement_point_id": point, "kind": "manual_reading", "value": "1250",
                                                           "reading_at": "2026-03-15T00:00:00Z"}, headers=csrf(client))
        assert manual.status_code == 201
        own = client.post(f"/api/utility-figures/{ids[0]}/verify", headers=csrf(client))
        assert own.status_code == 409 and own.json()["error"] == "verifier_is_author"
        listing = client.get(f"/api/points/{point}/utility-figures").json()
        assert listing["point"]["name"] == "Utility" and listing["can_enter"]
        assert not any(f["can_verify"] for f in listing["figures"])
    with _as(client, world.a.tokens["approver"]):
        assert all(f["can_verify"] for f in client.get(f"/api/points/{point}/utility-figures").json()["figures"])
        for fid in ids:
            assert client.post(f"/api/utility-figures/{fid}/verify", headers=csrf(client)).status_code == 200
        twice = client.post(f"/api/utility-figures/{ids[0]}/verify", headers=csrf(client))
        assert twice.status_code == 409 and twice.json()["error"] == "figure_verified"
        assert client.post(f"/api/utility-figures/{ids[1]}/correct", json={"value": "1300", "reason": "misread"},
                           headers=csrf(client)).status_code == 403
    with _as(client, world.a.tokens["admin"]):
        usage = client.get(f"/api/points/{point}/utility-usage",
                           params={"start": "2026-03-01T00:00:00Z", "end": "2026-04-01T00:00:00Z"}).json()
        assert usage["value"] == "89.5" and usage["method"] == "readings" and "unverified" not in usage["flags"]
        r = client.post(f"/api/utility-figures/{ids[1]}/correct", json={"value": "1291", "reason": "the 0 was a 1 on the bill"},
                        headers=csrf(client))
        assert r.status_code == 201, r.text
        fixed = r.json()["id"]
        stale = client.post(f"/api/utility-figures/{ids[1]}/correct", json={"value": "1292", "reason": "again"}, headers=csrf(client))
        assert stale.status_code == 409 and stale.json()["error"] == "figure_not_current"
        figs = {f["id"]: f for f in client.get(f"/api/points/{point}/utility-figures").json()["figures"]}
        assert figs[ids[1]]["status"] == "superseded" and figs[ids[1]]["superseded_by"] == fixed
        assert figs[fixed]["status"] == "entered" and figs[fixed]["value"] == "1291"
        assert figs[fixed]["correction_reason"] == "the 0 was a 1 on the bill" and figs[fixed]["bill_reference"] == "MAR-2026"
        usage = client.get(f"/api/points/{point}/utility-usage",
                           params={"start": "2026-03-01T00:00:00Z", "end": "2026-04-01T00:00:00Z"}).json()
        assert usage["value"] == "90.5" and "unverified" in usage["flags"]       # the correction needs checking again


def test_a_billed_volume_needs_its_period(client, world):
    with _as(client, world.a.tokens["admin"]):
        lay = _layout(client)
        point = lay["points"]["utility_supply"]["id"]
        doc = upload(client, pdf(), ref="Q1").json()["id"]
        base = {"measurement_point_id": point, "kind": "billed_volume", "value": "310", "document_id": doc}
        r = client.post("/api/utility-figures", json={**base, "reading_at": "2026-03-01T00:00:00Z"}, headers=csrf(client))
        assert r.status_code == 422 and r.json()["error"] == "period_required"
        r = client.post("/api/utility-figures", json={**base, "period_start": "2026-04-01T00:00:00Z",
                                                      "period_end": "2026-03-01T00:00:00Z"}, headers=csrf(client))
        assert r.status_code == 422 and r.json()["error"] == "period_end_before_start"
        r = client.post("/api/utility-figures", json={**base, "period_start": "2026-03-01T00:00:00Z",
                                                      "period_end": "2026-04-01T00:00:00Z"}, headers=csrf(client))
        assert r.status_code == 201, r.text
        usage = client.get(f"/api/points/{point}/utility-usage",
                           params={"start": "2026-03-01T00:00:00Z", "end": "2026-04-01T00:00:00Z"}).json()
        assert usage["value"] == "310" and usage["method"] == "billed_volume" and "unverified" in usage["flags"]
