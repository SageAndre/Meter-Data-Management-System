"""Adversarial tenant-isolation tests (Stage 1a criterion 10, amendment C-02)."""

import psycopg
import pytest

from .conftest import as_app, open_session


def _register(world, tenant, serial, deveui):
    with as_app(world, tenant.tokens["admin"]) as c:
        return c.execute(
            "SELECT registry.register_meter(%s, %s, %s, now(), 'manual', NULL, NULL, NULL, %s::jsonb) AS r",
            (world.platform["meter_model"], serial, f"MN-{serial}",
             f'[{{"namespace": "lorawan_dev_eui", "value": "{deveui}"}}]'),
        ).fetchone()["r"]


@pytest.fixture(scope="module")
def meters(world):
    a = _register(world, world.a, "ISO-A-1", "AA00000000000001")
    b = _register(world, world.b, "ISO-B-1", "BB00000000000001")
    assert a["outcome"] == "registered" and b["outcome"] == "registered"
    return a, b


def test_user_a_cannot_read_org_b(world, meters):
    _, b = meters
    with as_app(world, world.a.tokens["admin"]) as c:
        assert c.execute("SELECT count(*) AS n FROM registry.meter WHERE id = %s", (b["meter_id"],)).fetchone()["n"] == 0
        assert c.execute("SELECT count(*) AS n FROM registry.meter_custody WHERE organization_id = %s",
                         (world.b.org_id,)).fetchone()["n"] == 0
        assert c.execute("SELECT count(*) AS n FROM tenancy.organization WHERE id = %s",
                         (world.b.org_id,)).fetchone()["n"] == 0


def test_user_a_sees_own(world, meters):
    a, _ = meters
    with as_app(world, world.a.tokens["admin"]) as c:
        assert c.execute("SELECT count(*) AS n FROM registry.meter WHERE id = %s", (a["meter_id"],)).fetchone()["n"] == 1


def test_insert_with_other_org_id_refused(world, meters):
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with as_app(world, world.a.tokens["admin"]) as c:
            c.execute("INSERT INTO ingest.integration (organization_id, integration_type, name) VALUES (%s,'manual','x')",
                      (world.b.org_id,))


def test_setting_app_org_has_no_effect(world, meters):
    _, b = meters
    with as_app(world, world.a.tokens["admin"]) as c:
        c.execute("SELECT set_config('app.org', %s, true)", (str(world.b.org_id),))
        assert c.execute("SELECT count(*) AS n FROM registry.meter WHERE id = %s", (b["meter_id"],)).fetchone()["n"] == 0
        assert c.execute("SELECT tenancy.current_org() AS o").fetchone()["o"] == world.a.org_id


def test_no_token_sees_nothing(world, meters):
    with as_app(world, None) as c:
        assert c.execute("SELECT count(*) AS n FROM registry.meter").fetchone()["n"] == 0
        assert c.execute("SELECT tenancy.current_org() AS o").fetchone()["o"] is None


def test_garbage_token_fails_closed(world, meters):
    with as_app(world, "not-a-token") as c:
        assert c.execute("SELECT tenancy.current_org() AS o").fetchone()["o"] is None
        assert c.execute("SELECT count(*) AS n FROM ingest.integration").fetchone()["n"] == 0


def test_expired_token_refused(world, admin):
    token = open_session(admin, world.a.admin_user, world.a.org_id)
    admin.execute("ALTER TABLE tenancy.db_session DISABLE TRIGGER db_session_immutable")
    admin.execute("UPDATE tenancy.db_session SET issued_at = now() - interval '2 hours', expires_at = now() - interval '1 second' "
                  "WHERE token_hash = sha256(convert_to(%s,'UTF8'))", (token,))
    admin.execute("ALTER TABLE tenancy.db_session ENABLE TRIGGER db_session_immutable")
    with as_app(world, token) as c:
        assert c.execute("SELECT tenancy.current_org() AS o").fetchone()["o"] is None


def test_revoked_token_refused(world, admin):
    token = open_session(admin, world.a.admin_user, world.a.org_id)
    with as_app(world, token) as c:
        assert c.execute("SELECT tenancy.current_org() AS o").fetchone()["o"] == world.a.org_id
    admin.execute("SET ROLE mdms_auth")
    admin.execute("SELECT tenancy.revoke_sessions(%s, 'logout')", (world.a.admin_user,))
    admin.execute("RESET ROLE")
    with as_app(world, token) as c:
        assert c.execute("SELECT tenancy.current_org() AS o").fetchone()["o"] is None
    # restore a working token for other tests
    world.a.tokens["admin"] = open_session(admin, world.a.admin_user, world.a.org_id)


def test_pooled_connection_reuse_has_no_context(world, meters):
    with psycopg.connect(world.dsn) as c:
        with c.transaction():
            c.execute("SET LOCAL ROLE mdms_app")
            c.execute("SELECT set_config('app.session_token', %s, true)", (world.b.tokens["admin"],))
            assert c.execute("SELECT tenancy.current_org()").fetchone()[0] == world.b.org_id
        with c.transaction():
            c.execute("SET LOCAL ROLE mdms_app")
            assert c.execute("SELECT tenancy.current_org()").fetchone()[0] is None
            assert c.execute("SELECT count(*) FROM registry.meter").fetchone()[0] == 0


def test_suspended_membership_with_live_token(world, admin):
    user = admin.execute("INSERT INTO tenancy.app_user (identity_provider, identity_provider_subject, email, display_name, status) "
                         "VALUES ('test','susp','s@alpha.test','s','active') RETURNING id").fetchone()["id"]
    m = admin.execute("INSERT INTO tenancy.membership (organization_id, user_id, status, valid_during) "
                      "VALUES (%s,%s,'active',tstzrange(now()-interval '1 hour', NULL)) RETURNING id",
                      (world.a.org_id, user)).fetchone()["id"]
    token = open_session(admin, user, world.a.org_id)
    with as_app(world, token) as c:
        assert c.execute("SELECT tenancy.current_org() AS o").fetchone()["o"] == world.a.org_id
    admin.execute("UPDATE tenancy.membership SET status = 'suspended' WHERE id = %s", (m,))
    with as_app(world, token) as c:
        assert c.execute("SELECT tenancy.current_org() AS o").fetchone()["o"] is None
    # sessions were revoked in the same transaction as the suspension
    assert admin.execute("SELECT revoked_at IS NOT NULL AS r FROM tenancy.db_session WHERE membership_id = %s",
                         (m,)).fetchone()["r"]


def test_app_cannot_read_sessions(world):
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with as_app(world, world.a.tokens["admin"]) as c:
            c.execute("SELECT * FROM tenancy.db_session")


def test_app_cannot_open_sessions(world):
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with as_app(world, None) as c:
            c.execute("SELECT tenancy.open_session(%s,%s)", (world.b.admin_user, world.b.org_id))


def test_ingest_role_cannot_read_tenant_tables(world, meters):
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with as_app(world, None, role="mdms_ingest") as c:
            c.execute("SELECT * FROM ingest.raw_message")


def test_no_delete_grant_for_app(world, admin):
    rows = admin.execute(
        "SELECT table_schema, table_name FROM information_schema.role_table_grants "
        "WHERE grantee = 'mdms_app' AND privilege_type IN ('DELETE','TRUNCATE')").fetchall()
    assert rows == []


def test_app_role_is_not_privileged(admin):
    r = admin.execute("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = 'mdms_app'").fetchone()
    assert r == {"rolsuper": False, "rolbypassrls": False}
    owned = admin.execute("SELECT count(*) AS n FROM pg_class c JOIN pg_roles r ON r.oid = c.relowner "
                          "WHERE r.rolname = 'mdms_app'").fetchone()["n"]
    assert owned == 0
