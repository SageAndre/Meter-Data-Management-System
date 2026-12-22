"""W2 communication states (0019): reporting profiles, which profile applies, and the four states."""

import datetime as dt
import uuid

import psycopg
import pytest

from .conftest import as_app
from .test_intake import envelope, ingest, make_site, payload

NOW = lambda: dt.datetime.now(dt.timezone.utc)  # noqa: E731


def heard(world, site, hours_ago, fcnt):
    t = NOW() - dt.timedelta(hours=hours_ago)
    wall = t.replace(tzinfo=None, microsecond=0) + dt.timedelta(hours=2)
    ingest(world, site["integration"], envelope(site["eui"], payload(wall=wall), fcnt=fcnt, gw_time=t), received=t)


def comm(world, meter_id, tenant=None):
    tenant = tenant or world.a
    with as_app(world, tenant.tokens["admin"]) as c:
        return c.execute("SELECT * FROM client.meter_communication WHERE meter_id = %s", (meter_id,)).fetchone()


def profile(world, code, expected, offline, tenant=None):
    tenant = tenant or world.a
    with as_app(world, tenant.tokens["admin"]) as c:
        return c.execute("INSERT INTO catalog.reporting_profile (organization_id, code, name, expected_interval, offline_after) "
                         "VALUES (%s, %s, %s, %s, %s) RETURNING id",
                         (tenant.org_id, code, code, expected, offline)).fetchone()["id"]


def assign(world, scope, profile_id, meter_id=None, model_id=None):
    with as_app(world, world.a.tokens["admin"]) as c:
        return c.execute("INSERT INTO client.reporting_profile_assignment (organization_id, scope, meter_id, meter_model_id, "
                         "reporting_profile_id, valid_during) VALUES (%s,%s,%s,%s,%s, tstzrange(now() - interval '1 second', NULL)) "
                         "RETURNING id", (world.a.org_id, scope, meter_id, model_id, profile_id)).fetchone()["id"]


def close(world, assignment_id):
    with as_app(world, world.a.tokens["admin"]) as c:
        c.execute("UPDATE client.reporting_profile_assignment SET valid_during = tstzrange(lower(valid_during), now()) "
                  "WHERE id = %s", (assignment_id,))


def test_confirmed_default_gives_four_states_with_evidence(world):
    sites = {h: make_site(world) for h in (0.1, 30, 80)}
    for i, (h, s) in enumerate(sites.items()):
        heard(world, s, h, 300 + i)
    never = make_site(world)
    states = {h: comm(world, s["meter_id"]) for h, s in sites.items()}
    assert [states[h]["communication_state"] for h in (0.1, 30, 80)] == ["online", "delayed", "offline"]
    r = states[30]
    assert r["reporting_profile_code"] == "daily-24h-72h" and r["reporting_profile_basis"] == "product_owner_decision"
    assert r["reporting_profile_source"] == "organization" and r["assignment_basis"] == "product_owner_decision"
    assert r["expected_interval"] == dt.timedelta(hours=24) and r["offline_after"] == dt.timedelta(hours=72)
    assert r["last_uplink_basis"] == "gateway_time"
    assert r["delayed_from"] == r["last_uplink_at"] + dt.timedelta(hours=24)
    assert r["offline_from"] == r["last_uplink_at"] + dt.timedelta(hours=72)
    n = comm(world, never["meter_id"])
    assert n["communication_state"] == "unknown" and n["last_uplink_at"] is None and n["reporting_profile_id"]


def test_meter_override_beats_model_default_beats_organization_default(world):
    s = make_site(world)
    heard(world, s, 2, 310)                                 # 2 hours ago
    assert comm(world, s["meter_id"])["communication_state"] == "online"
    hourly = profile(world, f"hourly-{uuid.uuid4().hex[:6]}", "1 hour", "3 hours")
    weekly = profile(world, f"weekly-{uuid.uuid4().hex[:6]}", "7 days", "21 days")
    model = assign(world, "meter_model", hourly, model_id=world.platform["meter_model"])
    try:
        r = comm(world, s["meter_id"])
        assert (r["communication_state"], r["reporting_profile_source"]) == ("delayed", "meter_model")
        meter = assign(world, "meter", weekly, meter_id=s["meter_id"])
        r = comm(world, s["meter_id"])
        assert (r["communication_state"], r["reporting_profile_source"]) == ("online", "meter")
        close(world, meter)
        assert comm(world, s["meter_id"])["reporting_profile_source"] == "meter_model"
    finally:
        close(world, model)
    assert comm(world, s["meter_id"])["reporting_profile_source"] == "organization"


def test_without_any_profile_the_state_is_unknown(world):
    s = make_site(world)
    heard(world, s, 0.1, 320)
    with as_app(world, world.a.tokens["admin"]) as c:
        org = c.execute("SELECT id, reporting_profile_id FROM client.reporting_profile_assignment "
                        "WHERE scope = 'organization' AND valid_during @> now()").fetchone()
    close(world, org["id"])
    try:
        r = comm(world, s["meter_id"])
        assert r["communication_state"] == "unknown" and r["reporting_profile_id"] is None and r["last_uplink_at"]
    finally:
        with as_app(world, world.a.tokens["admin"]) as c:
            c.execute("INSERT INTO client.reporting_profile_assignment (organization_id, scope, reporting_profile_id) "
                      "VALUES (%s, 'organization', %s)", (world.a.org_id, org["reporting_profile_id"]))
    assert comm(world, s["meter_id"])["communication_state"] == "online"


def test_profiles_and_assignments_protect_history(world):
    pid = profile(world, f"p-{uuid.uuid4().hex[:6]}", "6 hours", "12 hours")
    with pytest.raises(psycopg.errors.CheckViolation), as_app(world, world.a.tokens["admin"]) as c:
        c.execute("INSERT INTO catalog.reporting_profile (organization_id, code, name, expected_interval, offline_after) "
                  "VALUES (%s, 'bad', 'bad', '2 days', '1 day')", (world.a.org_id,))
    with pytest.raises(psycopg.errors.IntegrityConstraintViolation), as_app(world, world.a.tokens["admin"]) as c:
        c.execute("UPDATE catalog.reporting_profile SET expected_interval = '1 hour' WHERE id = %s", (pid,))
    s = make_site(world)
    a = assign(world, "meter", pid, meter_id=s["meter_id"])
    with pytest.raises(psycopg.errors.ExclusionViolation):
        assign(world, "meter", pid, meter_id=s["meter_id"])            # one profile at a time
    close(world, a)
    with pytest.raises(psycopg.errors.CheckViolation), as_app(world, world.a.tokens["admin"]) as c:
        c.execute("UPDATE client.reporting_profile_assignment SET valid_during = tstzrange(lower(valid_during), NULL) "
                  "WHERE id = %s", (a,))                               # a closed assignment stays closed


def test_organizations_keep_profiles_and_assignments_apart(world):
    pid = profile(world, f"own-{uuid.uuid4().hex[:6]}", "2 hours", "4 hours")
    with as_app(world, world.b.tokens["admin"]) as c:
        assert c.execute("SELECT count(*) AS n FROM catalog.reporting_profile WHERE id = %s", (pid,)).fetchone()["n"] == 0
        assert c.execute("SELECT count(*) AS n FROM client.reporting_profile_assignment "
                         "WHERE organization_id = %s", (world.a.org_id,)).fetchone()["n"] == 0
        with pytest.raises(psycopg.errors.ForeignKeyViolation):      # a's private profile is not b's to use
            c.execute("INSERT INTO client.reporting_profile_assignment (organization_id, scope, reporting_profile_id, "
                      "valid_during) VALUES (%s, 'organization', %s, tstzrange(now() + interval '1 day', NULL))",
                      (world.b.org_id, pid))
    s = make_site(world)                                             # a meter in a's custody
    with as_app(world, world.b.tokens["admin"]) as c, pytest.raises(psycopg.errors.ForeignKeyViolation):
        c.execute("INSERT INTO client.reporting_profile_assignment (organization_id, scope, meter_id, reporting_profile_id) "
                  "SELECT %s, 'meter', %s, id FROM catalog.reporting_profile WHERE code = 'daily-24h-72h'",
                  (world.b.org_id, s["meter_id"]))


def test_assignments_need_catalog_manage(world):
    with as_app(world, world.a.tokens["author"]) as c, pytest.raises(psycopg.errors.InsufficientPrivilege):
        c.execute("INSERT INTO client.reporting_profile_assignment (organization_id, scope, reporting_profile_id, valid_during) "
                  "SELECT %s, 'organization', id, tstzrange(now() + interval '1 day', NULL) FROM catalog.reporting_profile "
                  "WHERE code = 'daily-24h-72h'", (world.a.org_id,))


def test_new_organization_starts_on_the_confirmed_default(world):
    with psycopg.connect(world.dsn, autocommit=True) as c:
        party = c.execute("INSERT INTO tenancy.party (party_kind, legal_name) VALUES ('company', %s) RETURNING id",
                          (f"Org {uuid.uuid4().hex[:6]}",)).fetchone()[0]
        oid = c.execute("INSERT INTO tenancy.organization (party_id, name) VALUES (%s, 'Fresh') RETURNING id", (party,)).fetchone()[0]
        rows = c.execute("SELECT a.scope, a.basis, p.code FROM client.reporting_profile_assignment a "
                         "JOIN catalog.reporting_profile p ON p.id = a.reporting_profile_id "
                         "WHERE a.organization_id = %s AND a.valid_during @> now()", (oid,)).fetchall()
    assert rows == [("organization", "product_owner_decision", "daily-24h-72h")]


def test_migration_0021_moves_existing_organizations_without_rewriting_history():
    """An organization that existed on the provisional default keeps that period, closed, then the confirmed one."""
    from mdms.db.migrate import migration_files
    from .conftest import ADMIN_DSN, _dsn_for
    db = f"mdms_m21_{uuid.uuid4().hex[:8]}"
    with psycopg.connect(ADMIN_DSN, autocommit=True) as c:
        c.execute(f"CREATE DATABASE {db}")
    try:
        with psycopg.connect(_dsn_for(db), autocommit=True) as c:
            files = migration_files()
            for f in [f for f in files if f.name < "0021"]:
                with c.transaction():
                    c.execute(f.read_text(encoding="utf-8"))
            party = c.execute("INSERT INTO tenancy.party (party_kind, legal_name) VALUES ('company', 'Old') RETURNING id").fetchone()[0]
            org = c.execute("INSERT INTO tenancy.organization (party_id, name) VALUES (%s, 'Old') RETURNING id", (party,)).fetchone()[0]
            for f in [f for f in files if f.name >= "0021"]:
                with c.transaction():
                    c.execute(f.read_text(encoding="utf-8"))
            rows = c.execute("SELECT a.basis, upper(a.valid_during) IS NULL, p.code FROM client.reporting_profile_assignment a "
                             "JOIN catalog.reporting_profile p ON p.id = a.reporting_profile_id "
                             "WHERE a.organization_id = %s ORDER BY lower(a.valid_during)", (org,)).fetchall()
            old = c.execute("SELECT active, basis FROM catalog.reporting_profile WHERE code = 'default-24h-72h'").fetchone()
        assert rows == [("provisional_default", False, "default-24h-72h"), ("product_owner_decision", True, "daily-24h-72h")]
        assert old == (False, "provisional_default")
    finally:
        with psycopg.connect(ADMIN_DSN, autocommit=True) as c:
            c.execute(f"DROP DATABASE IF EXISTS {db} WITH (FORCE)")


def test_provisional_default_is_no_longer_offered(world):
    with psycopg.connect(world.dsn, autocommit=True) as c:
        old = c.execute("SELECT id FROM catalog.reporting_profile WHERE code = 'default-24h-72h'").fetchone()
    with as_app(world, world.a.tokens["admin"]) as c, pytest.raises(psycopg.errors.ForeignKeyViolation):
        c.execute("INSERT INTO client.reporting_profile_assignment (organization_id, scope, reporting_profile_id, valid_during) "
                  "VALUES (%s, 'organization', %s, tstzrange(now() + interval '1 day', NULL))", (world.a.org_id, old[0]))
