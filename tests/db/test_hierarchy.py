"""Client view step 3: the feeds hierarchy between measurement points."""

import uuid

import psycopg
import pytest

from .conftest import as_app
from .test_clients import client_permissions  # noqa: F401  (autouse fixture)


def points(world, n, tenant=None):
    tenant = tenant or world.a
    tag = uuid.uuid4().hex[:6]
    with as_app(world, tenant.tokens["admin"]) as c:
        site = c.execute("INSERT INTO client.site (organization_id, name) VALUES (%s,%s) RETURNING id",
                         (tenant.org_id, f"H {tag}")).fetchone()["id"]
        return [c.execute("INSERT INTO client.measurement_point (organization_id, site_id, name, purpose) "
                          "VALUES (%s,%s,%s,'zone') RETURNING id", (tenant.org_id, site, f"P{i}")).fetchone()["id"]
                for i in range(n)]


def link(c, world, up, down, during="[2026-01-01,)", exception=None, relationship="supplies"):
    return c.execute("INSERT INTO client.point_relationship (organization_id, upstream_point_id, downstream_point_id, "
                     "valid_during, relationship, basis, cycle_exception_ref) VALUES (%s,%s,%s,%s::tstzrange,%s,"
                     "'site_survey',%s) RETURNING id",
                     (world.a.org_id, up, down, during, relationship, exception)).fetchone()["id"]


def test_any_depth_tree_and_downstream_walk(world):
    utility, bulk, z1, z2, house = points(world, 5)
    with as_app(world, world.a.tokens["admin"]) as c:
        link(c, world, utility, bulk)
        link(c, world, bulk, z1)
        link(c, world, bulk, z2, relationship="partial")
        link(c, world, z1, house)
        rows = c.execute("SELECT point_id, depth, relationship FROM client.downstream_points(%s, '2026-06-01')",
                         (utility,)).fetchall()
    got = {r["point_id"]: (r["depth"], r["relationship"]) for r in rows}
    assert got == {bulk: (1, "supplies"), z1: (2, "supplies"), z2: (2, "partial"), house: (3, "supplies")}


def test_self_loop_and_duplicate_pair_refused(world):
    p, q = points(world, 2)
    with pytest.raises(psycopg.errors.CheckViolation):
        with as_app(world, world.a.tokens["admin"]) as c:
            link(c, world, p, p)
    with pytest.raises(psycopg.errors.ExclusionViolation):
        with as_app(world, world.a.tokens["admin"]) as c:
            link(c, world, p, q)
            link(c, world, p, q, during="[2026-03-01,)")


def test_cycles_refused_at_any_depth(world):
    a, b, c_, d = points(world, 4)
    with as_app(world, world.a.tokens["admin"]) as c:
        link(c, world, a, b)
        link(c, world, b, c_)
        link(c, world, c_, d)
    for up, down in ((b, a), (d, a), (d, b)):
        with pytest.raises(psycopg.errors.IntegrityConstraintViolation, match="hierarchy_cycle"):
            with as_app(world, world.a.tokens["admin"]) as c:
                link(c, world, up, down)


def test_loop_through_periods_that_never_coexist_is_allowed(world):
    a, b, c_ = points(world, 3)
    with as_app(world, world.a.tokens["admin"]) as c:
        link(c, world, a, b, during="[2026-01-01,2026-03-01)")
        link(c, world, b, c_, during="[2026-02-01,2026-05-01)")
        # c -> a during April: a -> b had ended, so there is no loop at any instant.
        link(c, world, c_, a, during="[2026-04-01,)")
    # But c -> b in April would loop with b -> c.
    with pytest.raises(psycopg.errors.IntegrityConstraintViolation, match="hierarchy_cycle"):
        with as_app(world, world.a.tokens["admin"]) as c:
            link(c, world, c_, b, during="[2026-04-01,2026-04-15)")


def test_documented_loop_needs_every_edge_documented(world):
    a, b, c_ = points(world, 3)
    with as_app(world, world.a.tokens["admin"]) as c:
        link(c, world, a, b, exception="ring main drawing R-12")
        link(c, world, b, c_)                       # not documented
    with pytest.raises(psycopg.errors.IntegrityConstraintViolation, match="hierarchy_cycle"):
        with as_app(world, world.a.tokens["admin"]) as c:
            link(c, world, c_, a, exception="ring main drawing R-12")
    x, y = points(world, 2)
    with as_app(world, world.a.tokens["admin"]) as c:
        link(c, world, x, y, exception="ring main drawing R-12")
        link(c, world, y, x, exception="ring main drawing R-12")
        rows = c.execute("SELECT point_id FROM client.downstream_points(%s)", (x,)).fetchall()
    assert [r["point_id"] for r in rows] == [y]     # the walk terminates on a documented loop


def test_layout_change_closes_period_and_keeps_history(world):
    bulk, old_zone, new_zone = points(world, 3)
    with as_app(world, world.a.tokens["admin"]) as c:
        r = link(c, world, bulk, old_zone)
        c.execute("UPDATE client.point_relationship SET valid_during = tstzrange(lower(valid_during), '2026-07-01') "
                  "WHERE id = %s", (r,))
        link(c, world, bulk, new_zone, during="[2026-07-01,)")
        before = c.execute("SELECT point_id FROM client.downstream_points(%s, '2026-06-01')", (bulk,)).fetchall()
        after = c.execute("SELECT point_id FROM client.downstream_points(%s, '2026-08-01')", (bulk,)).fetchall()
    assert [r["point_id"] for r in before] == [old_zone] and [r["point_id"] for r in after] == [new_zone]
    with pytest.raises(psycopg.errors.IntegrityConstraintViolation):
        with as_app(world, world.a.tokens["admin"]) as c:
            c.execute("UPDATE client.point_relationship SET relationship = 'partial' WHERE id = %s", (r,))


def test_points_cross_sites_but_never_tenants(world):
    (supply,), (bulk_a,), (bulk_b,) = points(world, 1), points(world, 1), points(world, 1)
    with as_app(world, world.a.tokens["admin"]) as c:   # one utility point feeding two sites
        link(c, world, supply, bulk_a)
        link(c, world, supply, bulk_b)
    (foreign,) = points(world, 1, tenant=world.b)
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        with as_app(world, world.a.tokens["admin"]) as c:
            link(c, world, supply, foreign)
    with as_app(world, world.b.tokens["admin"]) as c:
        assert c.execute("SELECT count(*) AS n FROM client.point_relationship WHERE upstream_point_id = %s",
                         (supply,)).fetchone()["n"] == 0
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with as_app(world, world.a.tokens["author"]) as c:
            link(c, world, bulk_a, bulk_b)
