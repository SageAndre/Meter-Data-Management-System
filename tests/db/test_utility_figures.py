"""Client view step 5: utility documents and figures, and usage from them."""

import datetime as dt
import hashlib
import uuid
from fractions import Fraction

import psycopg
import pytest

from mdms.client.utility import utility_usage

from .conftest import as_app
from .test_clients import client_permissions  # noqa: F401

D = lambda *a: dt.datetime(*a, tzinfo=dt.timezone.utc)  # noqa: E731


@pytest.fixture(scope="module", autouse=True)
def utility_permissions(world):
    """Admins enter figures; approvers verify them (a different person)."""
    with psycopg.connect(world.dsn, autocommit=True) as c:
        for role, perm in (("admin", "utility_figure.enter"), ("decoder_approver", "utility_figure.verify")):
            c.execute("INSERT INTO tenancy.role_permission SELECT r.id, p.id FROM tenancy.role r, tenancy.permission p "
                      "WHERE r.code = %s AND p.code = %s ON CONFLICT DO NOTHING", (role, perm))


@pytest.fixture()
def point(world):
    with as_app(world, world.a.tokens["admin"]) as c:
        site = c.execute("INSERT INTO client.site (organization_id, name) VALUES (%s,%s) RETURNING id",
                         (world.a.org_id, f"U {uuid.uuid4().hex[:6]}")).fetchone()["id"]
        return c.execute("INSERT INTO client.measurement_point (organization_id, site_id, name, purpose, is_third_party) "
                         "VALUES (%s,%s,'Utility supply','utility_supply',true) RETURNING id", (world.a.org_id, site)).fetchone()["id"]


def document(c, world, kind="bill"):
    blob = uuid.uuid4().bytes
    return c.execute("INSERT INTO client.utility_document (organization_id, storage_key, sha256, size_bytes, media_type, "
                     "document_kind, bill_reference, uploaded_by) VALUES (%s,%s,%s,%s,'application/pdf',%s,'B-1',%s) RETURNING id",
                     (world.a.org_id, f"bills/{uuid.uuid4()}", hashlib.sha256(blob).digest(), 1234, kind,
                      world.a.admin_user)).fetchone()["id"]


def figure(c, world, point, kind, value, unit="m3", at=None, period=None, source="bill", doc=True):
    d = document(c, world) if doc and source != "manual" else None
    return c.execute("INSERT INTO client.utility_figure (organization_id, measurement_point_id, kind, value, unit, "
                     "reading_at, period, source, document_id, entered_by) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id",
                     (world.a.org_id, point, kind, value, unit, at, period, source, d, world.a.approver_user)).fetchone()["id"]


def verify(world, fid, who="approver"):
    with as_app(world, world.a.tokens[who]) as c:
        c.execute("UPDATE client.utility_figure SET status = 'verified' WHERE id = %s", (fid,))


def test_author_comes_from_session_and_verifier_must_differ(world, point):
    with as_app(world, world.a.tokens["admin"]) as c:
        f = figure(c, world, point, "billed_reading", "1200.5", at=D(2026, 3, 1))
        row = c.execute("SELECT entered_by, status FROM client.utility_figure WHERE id = %s", (f,)).fetchone()
    assert row == {"entered_by": world.a.admin_user, "status": "entered"}   # the claimed author was ignored
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        verify(world, f, who="admin")                                        # no verify permission
    with psycopg.connect(world.dsn, autocommit=True) as c:                   # give the author verify too
        c.execute("INSERT INTO tenancy.role_permission SELECT r.id, p.id FROM tenancy.role r, tenancy.permission p "
                  "WHERE r.code = 'admin' AND p.code = 'utility_figure.verify' ON CONFLICT DO NOTHING")
    try:
        with pytest.raises(psycopg.errors.IntegrityConstraintViolation, match="verifier_is_author"):
            verify(world, f, who="admin")
    finally:
        with psycopg.connect(world.dsn, autocommit=True) as c:
            c.execute("DELETE FROM tenancy.role_permission WHERE role_id = (SELECT id FROM tenancy.role WHERE code = 'admin') "
                      "AND permission_id = (SELECT id FROM tenancy.permission WHERE code = 'utility_figure.verify')")
    verify(world, f)
    with as_app(world, world.a.tokens["admin"]) as c:
        row = c.execute("SELECT status, verified_by FROM client.utility_figure WHERE id = %s", (f,)).fetchone()
    assert row == {"status": "verified", "verified_by": world.a.approver_user}


def test_values_are_immutable_and_corrections_supersede(world, point):
    with as_app(world, world.a.tokens["admin"]) as c:
        f = figure(c, world, point, "billed_reading", "100", at=D(2026, 3, 1))
    verify(world, f)
    with pytest.raises(psycopg.errors.IntegrityConstraintViolation, match="invalid_transition"):
        with as_app(world, world.a.tokens["admin"]) as c:
            c.execute("UPDATE client.utility_figure SET status = 'entered' WHERE id = %s", (f,))
    with pytest.raises(psycopg.errors.InsufficientPrivilege):      # values aren't even updatable columns
        with as_app(world, world.a.tokens["admin"]) as c:
            c.execute("UPDATE client.utility_figure SET value = 1 WHERE id = %s", (f,))
    with as_app(world, world.a.tokens["admin"]) as c:
        new = c.execute("SELECT client.correct_utility_figure(%s, '{\"value\": \"1000\"}', 'digit missed on entry') AS id",
                        (f,)).fetchone()["id"]
        rows = {r["id"]: r for r in c.execute("SELECT id, status, value::text AS v, corrects_id, superseded_by "
                                               "FROM client.utility_figure WHERE id IN (%s,%s)", (f, new))}
    assert rows[f]["status"] == "superseded" and rows[f]["superseded_by"] == new
    assert rows[new] == {"id": new, "status": "entered", "v": "1000", "corrects_id": f, "superseded_by": None}
    # A correction row that doesn't supersede what it names is refused at commit.
    with pytest.raises(psycopg.errors.IntegrityConstraintViolation, match="correction_incomplete"):
        with as_app(world, world.a.tokens["admin"]) as c:
            c.execute("INSERT INTO client.utility_figure (organization_id, measurement_point_id, kind, value, unit, "
                      "reading_at, source, corrects_id, correction_reason, entered_by) "
                      "VALUES (%s,%s,'manual_reading',5,'m3',now(),'manual',%s,'x',%s)", (world.a.org_id, point, new, world.a.admin_user))


def test_shape_rules(world, point):
    for kind, kw in (("billed_volume", {"at": D(2026, 3, 1)}),                       # volume needs a period
                     ("billed_reading", {"period": "[2026-01-01 00:00+00,2026-02-01 00:00+00)"}),       # reading needs a time
                     ("billed_reading", {"at": D(2026, 3, 1), "source": "manual"})):   # billed figures come from bills
        with pytest.raises(psycopg.errors.CheckViolation):
            with as_app(world, world.a.tokens["admin"]) as c:
                figure(c, world, point, kind, "1", **kw)
    with pytest.raises(psycopg.errors.CheckViolation):                               # a photo keeps its original
        with as_app(world, world.a.tokens["admin"]) as c:
            figure(c, world, point, "manual_reading", "1", at=D(2026, 3, 1), source="photo", doc=False)


def test_permission_and_tenant_isolation(world, point):
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with as_app(world, world.a.tokens["author"]) as c:
            figure(c, world, point, "manual_reading", "1", at=D(2026, 3, 1), source="manual")
    with as_app(world, world.a.tokens["admin"]) as c:
        f = figure(c, world, point, "manual_reading", "1", at=D(2026, 3, 1), source="manual")
    with as_app(world, world.b.tokens["admin"]) as c:
        assert c.execute("SELECT count(*) AS n FROM client.utility_figure WHERE id = %s", (f,)).fetchone()["n"] == 0


def test_usage_from_billed_volumes_with_proration(world, point):
    with as_app(world, world.a.tokens["admin"]) as c:
        jan = figure(c, world, point, "billed_volume", "310", period="[2026-01-01 00:00+00,2026-02-01 00:00+00)")
        feb = figure(c, world, point, "billed_volume", "28000", unit="L", period="[2026-02-01 00:00+00,2026-03-01 00:00+00)")
    verify(world, jan)
    verify(world, feb)
    with as_app(world, world.a.tokens["admin"]) as c:
        u = utility_usage(c, point, D(2026, 1, 1), D(2026, 3, 1))
        assert (u.value_decimal, u.status, u.method) == ("338", "complete_with_flags", "billed_volume")
        assert u.flags == ["unit_converted"]
        # Jan 16 to Feb 15: half of January (155) plus 14/28 of February (14) = 169, prorated exactly.
        u = utility_usage(c, point, D(2026, 1, 17), D(2026, 2, 15))
        assert u.value == Fraction(310 * 15, 31) + 14 and "prorated" in u.flags


def test_usage_from_readings_reports_actual_dates(world, point):
    with as_app(world, world.a.tokens["admin"]) as c:
        a = figure(c, world, point, "billed_reading", "1000", at=D(2026, 4, 1))
        b = figure(c, world, point, "manual_reading", "1045.5", at=D(2026, 4, 30, 9), source="manual")
        u = utility_usage(c, point, D(2026, 4, 1), D(2026, 5, 1))
    assert u.value_decimal == "45.5" and u.method == "readings" and u.figures_used == [a, b]
    assert u.actual_end == D(2026, 4, 30, 9)
    assert {"manual_reading", "unverified", "period_differs"} <= set(u.flags) and u.status == "partial"


def test_no_figures_is_insufficient(world, point):
    with as_app(world, world.a.tokens["admin"]) as c:
        u = utility_usage(c, point, D(2026, 1, 1), D(2026, 2, 1))
    assert u.value is None and u.status == "insufficient"
