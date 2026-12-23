"""Database test fixtures.

Needs a PostgreSQL 18 server. Set MDMS_TEST_ADMIN_DSN to a superuser DSN of a server
where a scratch database may be created, e.g.
    postgresql://postgres:dev@127.0.0.1:55432/postgres
Each test session creates a fresh database, applies all migrations and seeds two tenants.
"""

from __future__ import annotations

import contextlib
import json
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
            q("INSERT INTO tenancy.organization_identity_provider (organization_id, provider_key, protocol, issuer, display_name) "
              "VALUES (%s,'test','oidc','https://idp.example.test/tenant-1/v2.0','Test provider') RETURNING id", org)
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


# Shared by the intake and client-view tests: one constructed decoder per test session.
CITE = [{"kind": "lab_experiment", "ref": "constructed test case"}]


def fld(name, type_, **kw):
    return {"name": name, "type": type_, "evidence_basis": "experimentally_verified", "citations": CITE, **kw}


DOCUMENT = {
    "format_version": "1.0",
    "definition": {"key": "intake.test", "name": "Constructed decoder for intake tests",
                   "payload_protocol": {"key": "intake.proto"}},
    "version": "1.0.0",
    "frames": [{
        "id": "status",
        "match": {"fport": 10, "length": {"exact": 11}},
        "fields": [
            fld("total", "uint", offset=0, size=4, endian="little", transform={"scale": "0.001"}),
            fld("battery", "uint", offset=4, size=2, endian="little", unit="mV"),
            fld("flags", "uint", offset=6, size=1, endian="little"),
            fld("leak", "bits", offset=6, size=1, endian="little", bit_offset=0, bit_length=1),
            fld("device_time", "timestamp", offset=7, size=4, endian="little", encoding="epoch_seconds",
                semantics="wall_clock", clock_source="meter"),
        ],
        "outputs": [
            {"from": "total", "kind": "register_reading", "measurement_type": "volume_forward", "register_code": "fwd",
             "unit": "m3", "unit_evidence_basis": "experimentally_verified",
             "time": {"basis": "timestamp_field", "timestamp": "device_time"}},
            {"from": "battery", "kind": "measurement", "measurement_type": "battery_voltage", "unit": "mV",
             "time": {"basis": "timestamp_field", "timestamp": "device_time"}},
            {"from": "leak", "kind": "device_state", "measurement_type": "leak_alarm",
             "time": {"basis": "timestamp_field", "timestamp": "device_time"}},
        ],
    }],
}


def publish_decoder(world, document: dict, selector: str):
    """An approved, qualified tenant-A decoder version assigned to the test meter model on one fPort."""
    a = world.a
    key = f"intake-{uuid.uuid4().hex[:8]}"
    with as_app(world, a.tokens["author"]) as c:
        d = c.execute("INSERT INTO catalog.decoder_definition (organization_id, key, name, manufacturer_id, payload_protocol_key) "
                      "VALUES (%s,%s,'Intake test',%s,'intake.proto') RETURNING id",
                      (a.org_id, key, world.platform["manufacturer"])).fetchone()["id"]
        case = c.execute("INSERT INTO catalog.decoder_test_case (decoder_definition_id, vector_id, revision, vector, source_kind, status) "
                         "VALUES (%s,'v1',1,'{}','constructed','frozen') RETURNING id", (d,)).fetchone()["id"]
        suite = c.execute("INSERT INTO catalog.decoder_test_suite (decoder_definition_id, suite_revision) VALUES (%s,1) RETURNING id",
                          (d,)).fetchone()["id"]
        c.execute("INSERT INTO catalog.decoder_test_suite_case VALUES (%s,%s)", (suite, case))
        c.execute("UPDATE catalog.decoder_test_suite SET status='frozen', frozen_at=now() WHERE id=%s", (suite,))
        v = c.execute("INSERT INTO catalog.decoder_version (decoder_definition_id, version, document, authored_by) "
                      "VALUES (%s,'1.0.0',%s,%s) RETURNING id, content_sha256", (d, json.dumps(document), a.author_user)).fetchone()
        run = c.execute("INSERT INTO catalog.decoder_test_run (decoder_version_id, content_sha256, suite_id, suite_revision, "
                        "engine_version, outcome) VALUES (%s,%s,%s,1,'engine-test','passed') RETURNING id",
                        (v["id"], v["content_sha256"], suite)).fetchone()["id"]
        c.execute("SELECT catalog.transition_version(%s,'tested',%s,NULL)", (v["id"], run))
    with as_app(world, a.tokens["approver"]) as c:
        c.execute("SELECT catalog.transition_version(%s,'approved',%s,NULL)", (v["id"], run))
    with as_app(world, a.tokens["admin"]) as c:
        c.execute("INSERT INTO catalog.decoder_assignment (scope, organization_id, meter_model_key, selector_key, "
                  "decoder_version_id, valid_during) VALUES ('tenant',%s,%s,%s,%s,tstzrange(now() - interval '30 days',NULL))",
                  (a.org_id, str(world.platform["meter_model"]), selector, v["id"]))
    return v["id"]


@pytest.fixture(scope="session")
def decoder(world):
    """The constructed decoder on fPort 10, and a +02:00 meter clock convention for the model."""
    a = world.a
    version = publish_decoder(world, DOCUMENT, "10")
    with as_app(world, a.tokens["admin"]) as c:
        c.execute("INSERT INTO catalog.clock_convention (organization_id, scope, meter_model_id, clock_source, convention, "
                  "utc_offset, basis, valid_during) VALUES (%s,'meter_model',%s,'meter','fixed_offset',interval '2 hours',"
                  "'inferred',tstzrange(now() - interval '30 days',NULL))", (a.org_id, world.platform["meter_model"]))
    return version
