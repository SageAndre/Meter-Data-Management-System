"""Database test fixtures.

Needs a PostgreSQL 18 server. Set MDMS_TEST_ADMIN_DSN to a superuser DSN of a server
where a scratch database may be created, e.g.
    postgresql://postgres:dev@127.0.0.1:55432/postgres
Each test session creates a fresh database, applies all migrations and seeds two tenants.
"""

from __future__ import annotations

import contextlib
import os
import uuid
from dataclasses import dataclass, field

import psycopg
import pytest
from psycopg.rows import dict_row

from mdms.db.migrate import apply

ADMIN_DSN = os.environ.get("MDMS_TEST_ADMIN_DSN")


def _dsn_for(db: str) -> str:
    base, _, _ = ADMIN_DSN.rpartition("/")
    return f"{base}/{db}"


@dataclass
class Tenant:
    org_id: uuid.UUID
    admin_user: uuid.UUID
    author_user: uuid.UUID
    approver_user: uuid.UUID
    tokens: dict[str, str] = field(default_factory=dict)


@dataclass
class World:
    dsn: str
    a: Tenant
    b: Tenant
    platform: dict


@pytest.fixture(scope="session")
def world() -> World:
    if not ADMIN_DSN:
        pytest.skip("MDMS_TEST_ADMIN_DSN not set")
    db = f"mdms_test_{uuid.uuid4().hex[:8]}"
    with psycopg.connect(ADMIN_DSN, autocommit=True) as c:
        c.execute(f'CREATE DATABASE "{db}"')
    dsn = _dsn_for(db)
    apply(dsn)
    w = _seed(dsn)
    yield w
    with psycopg.connect(ADMIN_DSN, autocommit=True) as c:
        c.execute(f'DROP DATABASE "{db}" WITH (FORCE)')


def _seed(dsn: str) -> World:
    with psycopg.connect(dsn, autocommit=True, row_factory=dict_row) as c:
        q = lambda sql, *a: c.execute(sql, a).fetchone()  # noqa: E731
        mparty = q("INSERT INTO tenancy.party (party_kind, legal_name) VALUES ('company','Example Meter Maker') RETURNING id")["id"]
        manu = q("INSERT INTO catalog.manufacturer (party_id) VALUES (%s) RETURNING id", mparty)["id"]
        vol = q("INSERT INTO catalog.measurement_type (code, value_kind, canonical_unit, category) "
                "VALUES ('volume_forward','numeric','m3','register') RETURNING id")["id"]
        batt = q("INSERT INTO catalog.measurement_type (code, value_kind, canonical_unit, category) "
                 "VALUES ('battery_voltage','numeric','mV','diagnostic') RETURNING id")["id"]
        leak = q("INSERT INTO catalog.measurement_type (code, value_kind, category) "
                 "VALUES ('leak_alarm','boolean','event') RETURNING id")["id"]
        q("INSERT INTO catalog.identity_namespace (code, identity_type, uniqueness_scope, normalization) "
          "VALUES ('lorawan_dev_eui','dev_eui','global','upper_hex') RETURNING id")
        q("INSERT INTO catalog.identity_namespace (code, identity_type, uniqueness_scope) "
          "VALUES ('vendor_device_ref','vendor_ref','manufacturer') RETURNING id")
        cm = q("INSERT INTO catalog.communication_device_model (manufacturer_id, model_code, technology, physical_integration, field_serviceable) "
               "VALUES (%s,'RADIO-1','lorawan','integrated',false) RETURNING id", manu)["id"]
        mm = q("INSERT INTO catalog.meter_model (manufacturer_id, model_code, integrated_comm_model_id) "
               "VALUES (%s,'METER-1',%s) RETURNING id", manu, cm)["id"]
        reg = q("INSERT INTO catalog.meter_model_register (meter_model_id, register_code, measurement_type_id, unit, decimals) "
                "VALUES (%s,'fwd',%s,'m3',3) RETURNING id", mm, vol)["id"]
        roles = {}
        for code, perms in {
            "admin": ["user.manage", "meter.register", "device.link", "decoder.assign", "integration.manage", "import.run", "catalog.manage"],
            "decoder_author": ["decoder.author"],
            "decoder_approver": ["decoder.approve"],
            "platform_catalog": ["catalog.platform", "decoder.author", "decoder.approve"],
        }.items():
            rid = q("INSERT INTO tenancy.role (code, name) VALUES (%s,%s) RETURNING id", code, code)["id"]
            roles[code] = rid
            for p in perms:
                c.execute("INSERT INTO tenancy.role_permission SELECT %s, id FROM tenancy.permission WHERE code = %s", (rid, p))

        def tenant(name: str) -> Tenant:
            party = q("INSERT INTO tenancy.party (party_kind, legal_name) VALUES ('company',%s) RETURNING id", name)["id"]
            org = q("INSERT INTO tenancy.organization (party_id, name) VALUES (%s,%s) RETURNING id", party, name)["id"]
            users = {}
            for who, rlist in {"admin": ["admin", "decoder_author"], "author": ["decoder_author", "platform_catalog"],
                               "approver": ["decoder_approver", "platform_catalog"]}.items():
                u = q("INSERT INTO tenancy.app_user (identity_provider, identity_provider_subject, email, display_name, status) "
                      "VALUES ('test',%s,%s,%s,'active') RETURNING id", f"{name}-{who}", f"{who}@{name}.test", who)["id"]
                m = q("INSERT INTO tenancy.membership (organization_id, user_id, status, valid_during) "
                      "VALUES (%s,%s,'active',tstzrange(now() - interval '1 day', NULL)) RETURNING id", org, u)["id"]
                for r in rlist:
                    c.execute("INSERT INTO tenancy.membership_role VALUES (%s,%s,%s)", (org, m, roles[r]))
                users[who] = u
            return Tenant(org, users["admin"], users["author"], users["approver"])

        a, b = tenant("alpha"), tenant("beta")
        for t in (a, b):
            for who, uid in (("admin", t.admin_user), ("author", t.author_user), ("approver", t.approver_user)):
                t.tokens[who] = open_session(c, uid, t.org_id)
        for t in (a, b):
            q("INSERT INTO ingest.integration (organization_id, integration_type, name) VALUES (%s,'chirpstack_v4','ns') RETURNING id", t.org_id)
        platform = {"manufacturer": manu, "comm_model": cm, "meter_model": mm, "register": reg,
                    "mt_volume": vol, "mt_battery": batt, "mt_leak": leak}
    return World(dsn, a, b, platform)


def open_session(conn, user_id, org_id) -> str:
    conn.execute("SET ROLE mdms_auth")
    try:
        return conn.execute("SELECT tenancy.open_session(%s,%s)", (user_id, org_id)).fetchone()["open_session"]
    finally:
        conn.execute("RESET ROLE")


@contextlib.contextmanager
def as_app(world: World, token: str | None, role: str = "mdms_app"):
    """A transaction as a runtime role with the given session token (or none)."""
    with psycopg.connect(world.dsn, row_factory=dict_row) as c:
        with c.transaction():
            c.execute(f"SET LOCAL ROLE {role}")
            if token is not None:
                c.execute("SELECT set_config('app.session_token', %s, true)", (token,))
            yield c


@pytest.fixture()
def admin(world):
    with psycopg.connect(world.dsn, autocommit=True, row_factory=dict_row) as c:
        yield c
