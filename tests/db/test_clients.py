"""Client view step 1: clients, sites, measurement points, positions and meter installations."""

import uuid

import psycopg
import pytest

from .conftest import as_app

T0 = "2026-01-01T00:00:00Z"


@pytest.fixture(scope="module", autouse=True)
def client_permissions(world):
    """Give the seeded admin role the client permissions added by migration 0010."""
    with psycopg.connect(world.dsn, autocommit=True) as c:
        c.execute("INSERT INTO tenancy.role_permission SELECT r.id, p.id FROM tenancy.role r, tenancy.permission p "
                  "WHERE r.code = 'admin' AND p.code IN ('client.view','client.manage','installation.manage') "
                  "ON CONFLICT DO NOTHING")


def register_meter(world, tenant, since="400 days"):
    tag = uuid.uuid4().hex[:10].upper()
    with as_app(world, tenant.tokens["admin"]) as c:
        r = c.execute("SELECT registry.register_meter(%s,%s,%s, now() - %s::interval) AS r",
                      (world.platform["meter_model"], f"CL-{tag}", f"N-{tag}", since)).fetchone()["r"]
    assert r["outcome"] == "registered"
    return r["meter_id"]


def make_layout(world, tenant, customer_type="school"):
    """A client with one site, a measurement point and its primary position."""
    tag = uuid.uuid4().hex[:6]
    with as_app(world, tenant.tokens["admin"]) as c:
        cust = c.execute("INSERT INTO client.customer (organization_id, name, customer_type) VALUES (%s,%s,%s) RETURNING id",
                         (tenant.org_id, f"Client {tag}", customer_type)).fetchone()["id"]
        site = c.execute("INSERT INTO client.site (organization_id, name) VALUES (%s,%s) RETURNING id",
                         (tenant.org_id, f"Site {tag}")).fetchone()["id"]
        c.execute("INSERT INTO client.customer_site (organization_id, customer_id, site_id, valid_during) "
                  "VALUES (%s,%s,%s,tstzrange(%s,NULL))", (tenant.org_id, cust, site, T0))
        mp = c.execute("INSERT INTO client.measurement_point (organization_id, site_id, name, purpose) "
                       "VALUES (%s,%s,'Main','bulk_supply') RETURNING id", (tenant.org_id, site)).fetchone()["id"]
        pos = c.execute("INSERT INTO client.meter_position (organization_id, measurement_point_id) VALUES (%s,%s) RETURNING id",
                        (tenant.org_id, mp)).fetchone()["id"]
    return {"customer": cust, "site": site, "point": mp, "position": pos}


def install(c, tenant, meter, position, earliest, latest=None, removed=None):
    return c.execute(
        "INSERT INTO client.meter_installation (organization_id, meter_id, meter_position_id, installed_earliest, "
        "installed_latest, removed_earliest, removed_latest) VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING id",
        (tenant.org_id, meter, position, earliest, latest or earliest,
         removed[0] if removed else None, removed[1] if removed else None)).fetchone()["id"]


def test_client_type_is_free_vocabulary(world):
    for kind in ("school", "industrial", "warehouse", "residential_estate", "hospital"):
        make_layout(world, world.a, kind)
    with pytest.raises(psycopg.errors.CheckViolation):
        make_layout(world, world.a, "Not A Label!")


def test_tenant_isolation(world):
    lay = make_layout(world, world.a)
    with as_app(world, world.b.tokens["admin"]) as c:
        assert c.execute("SELECT count(*) AS n FROM client.customer WHERE id = %s", (lay["customer"],)).fetchone()["n"] == 0
        assert c.execute("SELECT count(*) AS n FROM client.site WHERE id = %s", (lay["site"],)).fetchone()["n"] == 0
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with as_app(world, world.b.tokens["admin"]) as c:
            c.execute("INSERT INTO client.customer (organization_id, name, customer_type) VALUES (%s,'X','school')",
                      (world.a.org_id,))
    # A tenant cannot hang its rows on another tenant's site (composite foreign keys).
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        with as_app(world, world.b.tokens["admin"]) as c:
            c.execute("INSERT INTO client.measurement_point (organization_id, site_id, name, purpose) "
                      "VALUES (%s,%s,'Sneaky','zone')", (world.b.org_id, lay["site"]))


def test_manage_permission_required(world):
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with as_app(world, world.a.tokens["author"]) as c:
            c.execute("INSERT INTO client.customer (organization_id, name, customer_type) VALUES (%s,'Y','school')",
                      (world.a.org_id,))


def test_one_client_per_site_at_a_time(world):
    lay = make_layout(world, world.a)
    other = make_layout(world, world.a)
    with pytest.raises(psycopg.errors.ExclusionViolation):
        with as_app(world, world.a.tokens["admin"]) as c:
            c.execute("INSERT INTO client.customer_site (organization_id, customer_id, site_id, valid_during) "
                      "VALUES (%s,%s,%s,tstzrange('2026-06-01',NULL))", (world.a.org_id, other["customer"], lay["site"]))
    # Closing the first period lets the site move to another client, keeping history.
    with as_app(world, world.a.tokens["admin"]) as c:
        c.execute("UPDATE client.customer_site SET valid_during = tstzrange(lower(valid_during), '2026-06-01') "
                  "WHERE site_id = %s", (lay["site"],))
        c.execute("INSERT INTO client.customer_site (organization_id, customer_id, site_id, valid_during) "
                  "VALUES (%s,%s,%s,tstzrange('2026-06-01',NULL))", (world.a.org_id, other["customer"], lay["site"]))
        n = c.execute("SELECT count(*) AS n FROM client.customer_site WHERE site_id = %s", (lay["site"],)).fetchone()["n"]
    assert n == 2


def test_no_overlapping_installations(world):
    a = world.a
    m1, m2 = register_meter(world, a), register_meter(world, a)
    l1, l2 = make_layout(world, a), make_layout(world, a)
    with as_app(world, a.tokens["admin"]) as c:
        install(c, a, m1, l1["position"], "2026-02-01", removed=("2026-03-01", "2026-03-02"))
    # Same meter, another position, overlapping the possible occupancy.
    with pytest.raises(psycopg.errors.ExclusionViolation):
        with as_app(world, a.tokens["admin"]) as c:
            install(c, a, m1, l2["position"], "2026-03-01T12:00:00Z")
    # Another meter at the same position, overlapping.
    with pytest.raises(psycopg.errors.ExclusionViolation):
        with as_app(world, a.tokens["admin"]) as c:
            install(c, a, m2, l1["position"], "2026-02-15")
    # A replacement after the removal window is fine.
    with as_app(world, a.tokens["admin"]) as c:
        install(c, a, m2, l1["position"], "2026-03-02")
        install(c, a, m1, l2["position"], "2026-03-05")


def test_installation_bounds_are_ordered(world):
    a = world.a
    m, lay = register_meter(world, a), make_layout(world, a)
    with pytest.raises(psycopg.errors.CheckViolation):
        with as_app(world, a.tokens["admin"]) as c:
            install(c, a, m, lay["position"], "2026-02-05", latest="2026-02-01")
    with pytest.raises(psycopg.errors.CheckViolation):
        with as_app(world, a.tokens["admin"]) as c:
            install(c, a, m, lay["position"], "2026-02-01", latest="2026-02-10", removed=("2026-02-05", "2026-02-20"))


def test_custody_must_cover_installation(world):
    a = world.a
    m = register_meter(world, a, since="10 days")
    lay = make_layout(world, a)
    # Installed before the meter came into custody.
    with pytest.raises(psycopg.errors.IntegrityConstraintViolation, match="meter_not_in_custody"):
        with as_app(world, a.tokens["admin"]) as c:
            install(c, a, m, lay["position"], "2026-01-15")
    # Another tenant's meter can never be installed.
    other = register_meter(world, world.b)
    with pytest.raises(psycopg.errors.IntegrityConstraintViolation, match="meter_not_in_custody"):
        with as_app(world, a.tokens["admin"]) as c:
            install(c, a, other, lay["position"], "2026-12-01")
    with as_app(world, a.tokens["admin"]) as c:
        c.execute("INSERT INTO client.meter_installation (organization_id, meter_id, meter_position_id, "
                  "installed_earliest, installed_latest) VALUES (%s,%s,%s,now(),now())", (a.org_id, m, lay["position"]))


def test_removal_is_set_once_and_rest_is_immutable(world):
    a = world.a
    m, lay = register_meter(world, a), make_layout(world, a)
    with as_app(world, a.tokens["admin"]) as c:
        i = install(c, a, m, lay["position"], "2026-02-01")
        c.execute("UPDATE client.meter_installation SET removed_earliest='2026-04-01', removed_latest='2026-04-01', "
                  "removal_reason='replaced' WHERE id = %s", (i,))
    with pytest.raises(psycopg.errors.IntegrityConstraintViolation, match="removal_set_once"):
        with as_app(world, a.tokens["admin"]) as c:
            c.execute("UPDATE client.meter_installation SET removed_latest='2026-04-05' WHERE id = %s", (i,))
    with pytest.raises(psycopg.errors.IntegrityConstraintViolation, match="immutable_row"):
        with as_app(world, a.tokens["admin"]) as c:
            c.execute("UPDATE client.meter_installation SET installed_earliest='2026-01-20' WHERE id = %s", (i,))
    # Supersession can't be pointed at an unrelated row.
    with pytest.raises(psycopg.errors.IntegrityConstraintViolation, match="superseded_by_must_correct"):
        with as_app(world, a.tokens["admin"]) as c:
            c.execute("UPDATE client.meter_installation SET superseded_by = %s WHERE id = %s",
                      (install(c, a, register_meter(world, a), make_layout(world, a)["position"], "2026-02-01"), i))


def test_correct_installation_supersedes_and_keeps_history(world):
    a = world.a
    m, lay = register_meter(world, a), make_layout(world, a)
    with as_app(world, a.tokens["admin"]) as c:
        old = install(c, a, m, lay["position"], "2026-02-10")
        new = c.execute("SELECT client.correct_installation(%s, %s::jsonb) AS id",
                        (old, '{"installed_earliest": "2026-02-01", "installed_latest": "2026-02-03", '
                              '"reported_installed": "early Feb per technician"}')).fetchone()["id"]
    with as_app(world, a.tokens["admin"]) as c:
        rows = {r["id"]: r for r in c.execute("SELECT * FROM client.meter_installation WHERE meter_id = %s", (m,))}
    assert rows[old]["superseded_by"] == new
    assert rows[new]["corrects_id"] == old and rows[new]["superseded_by"] is None
    assert str(rows[new]["installed_earliest"].date()) == "2026-02-01"
    assert rows[new]["recorded_by"] == a.admin_user
    # A superseded row can't be corrected again.
    with pytest.raises(psycopg.errors.RaiseException, match="installation_not_current"):
        with as_app(world, a.tokens["admin"]) as c:
            c.execute("SELECT client.correct_installation(%s, '{}'::jsonb)", (old,))


def test_meter_assignment_view(world):
    a = world.a
    m, lay = register_meter(world, a), make_layout(world, a)
    with as_app(world, a.tokens["admin"]) as c:
        i = install(c, a, m, lay["position"], "2026-02-01", latest="2026-02-03", removed=("2026-05-01", "2026-05-02"))
        r = c.execute("SELECT * FROM client.meter_assignment WHERE installation_id = %s", (i,)).fetchone()
    assert r["customer_id"] == lay["customer"] and r["site_id"] == lay["site"]
    assert str(r["definite_during"].lower.date()) == "2026-02-03"
    assert str(r["definite_during"].upper.date()) == "2026-05-01"
    assert str(r["possible_during"].lower.date()) == "2026-02-01"
    with as_app(world, world.b.tokens["admin"]) as c:
        assert c.execute("SELECT count(*) AS n FROM client.meter_assignment WHERE installation_id = %s",
                         (i,)).fetchone()["n"] == 0
