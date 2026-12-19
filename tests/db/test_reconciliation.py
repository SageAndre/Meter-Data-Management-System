"""Client view step 6: reconciliation templates and runs."""

import datetime as dt
import uuid

import psycopg
import pytest

from mdms.client import reconciliation as rec

from .conftest import as_app
from .test_clients import client_permissions  # noqa: F401
from .test_meter_summary import installed_site, org_permission  # noqa: F401
from .test_usage import BASE, H, feed
from .test_utility_figures import figure, utility_permissions, verify  # noqa: F401

END = BASE + 96 * H


@pytest.fixture(scope="module", autouse=True)
def reconciliation_permissions(world):
    with psycopg.connect(world.dsn, autocommit=True) as c:
        for role, perm in (("admin", "reconciliation.run"), ("admin", "reconciliation.finalize"),
                           ("decoder_approver", "reconciliation.finalize")):
            c.execute("INSERT INTO tenancy.role_permission SELECT r.id, p.id FROM tenancy.role r, tenancy.permission p "
                      "WHERE r.code = %s AND p.code = %s ON CONFLICT DO NOTHING", (role, perm))


def metered(world, decoder, litres_per_6h, site=None):  # noqa: F811
    s = installed_site(world, decoder)
    feed(world, s, [(BASE + i * 6 * H, 1000 + litres_per_6h * i) for i in range(17)])   # 16 steps over 96 h
    return s


def new_point(world, site, name, third_party=False):
    with as_app(world, world.a.tokens["admin"]) as c:
        return c.execute("INSERT INTO client.measurement_point (organization_id, site_id, name, purpose, is_third_party) "
                         "VALUES (%s,%s,%s,%s,%s) RETURNING id",
                         (world.a.org_id, site, name, "utility_supply" if third_party else "zone", third_party)).fetchone()["id"]


def run(world, version, start=BASE, end=END, token="admin"):
    with as_app(world, world.a.tokens[token]) as c:
        return rec.compute_run(c, version, start, end)


def test_utility_vs_bulk_within_tolerance_and_finalized_after_verification(world, decoder):  # noqa: F811
    bulk = metered(world, decoder, 625)                     # 16 x 0.625 = 10 m3
    utility = new_point(world, bulk["site"], "Utility supply", third_party=True)
    with as_app(world, world.a.tokens["admin"]) as c:
        fig = figure(c, world, utility, "billed_volume", "10.1", period=f"[{BASE.isoformat()},{END.isoformat()})")
        t = rec.create_template(c, bulk["customer"], "Utility vs bulk", [utility], [bulk["point"]])
    r = run(world, t["version_id"])
    assert (r["upstream_total"], r["downstream_total"], r["difference"]) == ("10.1", "10", "0.1")
    assert r["difference_percent"] == "100/101"              # 0.990099...% has no finite decimal: kept exact
    assert r["tolerance_percent"] == "2" and r["assessment"] == "within_tolerance"
    assert "input:unverified" in r["flags"]
    with pytest.raises(psycopg.errors.IntegrityConstraintViolation, match="unverified_figures"):
        with as_app(world, world.a.tokens["admin"]) as c:
            rec.finalize(c, r["run_id"])
    verify(world, fig)
    with as_app(world, world.a.tokens["admin"]) as c:
        rec.finalize(c, r["run_id"])
        row = c.execute("SELECT status, finalized_by FROM client.reconciliation_run WHERE id = %s", (r["run_id"],)).fetchone()
        n = c.execute("SELECT count(*) AS n FROM client.reconciliation_run_figure WHERE run_id = %s", (r["run_id"],)).fetchone()
    assert row == {"status": "final", "finalized_by": world.a.admin_user} and n["n"] == 1


def test_bulk_vs_zones_reports_downstream_exceeding_upstream(world, decoder):  # noqa: F811
    bulk = metered(world, decoder, 500)                     # 8 m3
    z1, z2 = metered(world, decoder, 375), metered(world, decoder, 250)     # 6 + 4 = 10 m3
    with as_app(world, world.a.tokens["admin"]) as c:
        t = rec.create_template(c, bulk["customer"], "Bulk vs zones", [bulk["point"]], [z1["point"], z2["point"]])
    r = run(world, t["version_id"])
    assert (r["difference"], r["difference_percent"]) == ("-2", "-25")
    assert r["assessment"] == "exceeds_tolerance" and "downstream_exceeds_upstream" in r["flags"]
    assert r["tolerance_percent"] == "5"                    # bulk vs zones default (CV-Q4 pending)


def test_missing_data_is_not_assessable_and_cannot_be_finalized(world, decoder):  # noqa: F811
    bulk = metered(world, decoder, 250)
    silent = installed_site(world, decoder)                 # installed, never reported
    with as_app(world, world.a.tokens["admin"]) as c:
        t = rec.create_template(c, bulk["customer"], "Bulk vs silent", [bulk["point"]], [silent["point"]])
    r = run(world, t["version_id"])
    assert r["assessment"] == "not_assessable" and "inputs_incomplete" in r["flags"]
    with pytest.raises(psycopg.errors.IntegrityConstraintViolation, match="not_assessable"):
        with as_app(world, world.a.tokens["admin"]) as c:
            rec.finalize(c, r["run_id"])


def test_single_household_is_usage_only(world, decoder):  # noqa: F811
    house = metered(world, decoder, 50)
    with as_app(world, world.a.tokens["admin"]) as c:
        t = rec.create_template(c, house["customer"], "Household", [], [house["point"]], unit="L")
    r = run(world, t["version_id"])
    assert r["assessment"] == "usage_only" and r["downstream_total"] == "800" and r["difference"] is None


def test_final_runs_are_immutable_and_superseded_with_reason(world, decoder):  # noqa: F811
    house = metered(world, decoder, 50)
    with as_app(world, world.a.tokens["admin"]) as c:
        t = rec.create_template(c, house["customer"], "Household", [], [house["point"]])
        r = rec.compute_run(c, t["version_id"], BASE, END)
        rec.finalize(c, r["run_id"])
    with pytest.raises(psycopg.errors.IntegrityConstraintViolation, match="invalid_transition"):
        with as_app(world, world.a.tokens["admin"]) as c:
            c.execute("UPDATE client.reconciliation_run SET status = 'draft' WHERE id = %s", (r["run_id"],))
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with as_app(world, world.a.tokens["admin"]) as c:
            c.execute("UPDATE client.reconciliation_run SET difference = '0' WHERE id = %s", (r["run_id"],))
    with pytest.raises(psycopg.errors.IntegrityConstraintViolation, match="run_not_open"):
        with as_app(world, world.a.tokens["admin"]) as c:
            c.execute("INSERT INTO client.reconciliation_run_input VALUES (%s,%s,%s,'downstream','none',NULL,'insufficient','{}','{}')",
                      (world.a.org_id, r["run_id"], house["point"]))
    with as_app(world, world.a.tokens["admin"]) as c:
        new = rec.supersede(c, r["run_id"], "late readings arrived")
        rows = {x["id"]: x for x in c.execute("SELECT id, status, superseded_by, supersedes_id, supersede_reason "
                                               "FROM client.reconciliation_run WHERE id IN (%s,%s)", (r["run_id"], new["run_id"]))}
    assert rows[r["run_id"]]["status"] == "superseded" and rows[r["run_id"]]["superseded_by"] == new["run_id"]
    assert rows[new["run_id"]]["status"] == "draft" and rows[new["run_id"]]["supersede_reason"] == "late readings arrived"


def test_second_person_finalization_when_policy_requires_it(world, decoder):  # noqa: F811
    house = installed_site(world, decoder)
    with as_app(world, world.a.tokens["admin"]) as c:
        pid = c.execute("INSERT INTO catalog.policy (organization_id, policy_type, code) VALUES (%s,'reconciliation','default') "
                        "ON CONFLICT DO NOTHING RETURNING id", (world.a.org_id,)).fetchone()["id"]
        c.execute("INSERT INTO catalog.policy_version (policy_id, version, parameters, valid_during, status) "
                  "VALUES (%s,1,'{\"finalize\": \"second_person\"}',tstzrange('2031-01-01',NULL),'active')", (pid,))
        t = rec.create_template(c, house["customer"], "Future household", [], [house["point"]])
    start = dt.datetime(2031, 1, 1, tzinfo=dt.timezone.utc)
    r = run(world, t["version_id"], start, start + 24 * H)
    with pytest.raises(psycopg.errors.IntegrityConstraintViolation, match="second_person_required"):
        with as_app(world, world.a.tokens["admin"]) as c:
            rec.finalize(c, r["run_id"])
    with as_app(world, world.a.tokens["approver"]) as c:
        rec.finalize(c, r["run_id"])


def test_templates_version_suggest_and_isolate(world, decoder):  # noqa: F811
    bulk = installed_site(world, decoder)
    z1, z2 = (new_point(world, bulk["site"], f"Zone {uuid.uuid4().hex[:4]}") for _ in range(2))
    with as_app(world, world.a.tokens["admin"]) as c:
        for z in (z1, z2):
            c.execute("INSERT INTO client.point_relationship (organization_id, upstream_point_id, downstream_point_id, "
                      "valid_during, basis) VALUES (%s,%s,%s,tstzrange('2026-01-01',NULL),'site_survey')",
                      (world.a.org_id, bulk["point"], z))
        assert set(rec.suggest_downstream(c, bulk["point"])) == {z1, z2}
        t = rec.create_template(c, bulk["customer"], "Bulk vs zones", [bulk["point"]], [z1, z2])
        v2 = rec.new_version(c, t["template_id"], [bulk["point"]], [z1])
    assert (t["version"], v2["version"]) == (1, 2)
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        run(world, v2["version_id"], token="author")
    with as_app(world, world.b.tokens["admin"]) as c:
        assert c.execute("SELECT count(*) AS n FROM client.reconciliation_template WHERE id = %s",
                         (t["template_id"],)).fetchone()["n"] == 0
