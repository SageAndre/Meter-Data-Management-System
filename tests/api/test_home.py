"""W6 starting points: home pages per perspective and the default perspective per role."""

from __future__ import annotations

import datetime as dt

from tests.db.conftest import as_app
from tests.db.test_clients import client_permissions, install  # noqa: F401
from tests.db.test_intake import envelope, ingest, make_site, payload
from tests.db.test_meter_summary import installed_site

from .test_communication import _as, csrf


def _me(client, token):
    with _as(client, token):
        return client.get("/api/me").json()["default_perspective"]


def test_default_perspective_follows_roles_and_stays_in_the_organization(client, world):
    a, b = world.a, world.b
    assert _me(client, a.tokens["admin"]) == {"perspective": "operations", "source": "default"}
    try:
        with _as(client, a.tokens["admin"]):
            assert client.put("/api/role-perspectives/decoder_author", json={"perspective": "technical"}, headers=csrf(client)).status_code == 200
            assert client.put("/api/role-perspectives/admin", json={"perspective": "management"}, headers=csrf(client)).status_code == 200
            roles = {r["code"]: r["perspective"] for r in client.get("/api/role-perspectives").json()["roles"]}
            assert roles["decoder_author"] == "technical" and roles["admin"] == "management"
            assert client.put("/api/role-perspectives/no-such-role", json={"perspective": "technical"}, headers=csrf(client)).status_code == 404
            assert client.put("/api/role-perspectives/admin", json={"perspective": "finance"}, headers=csrf(client)).status_code == 422
        # admin holds admin (management) and decoder_author (technical): technical comes before management.
        assert _me(client, a.tokens["admin"]) == {"perspective": "technical", "source": "role"}
        assert _me(client, a.tokens["author"])["perspective"] == "technical"
        assert _me(client, b.tokens["admin"]) == {"perspective": "operations", "source": "default"}   # other tenant untouched
        with _as(client, a.tokens["author"]):                                                       # no user.manage
            assert client.put("/api/role-perspectives/admin", json={"perspective": None}, headers=csrf(client)).status_code == 403
        with _as(client, a.tokens["admin"]):
            r = client.get("/api/home"); assert r.status_code == 200, r.text; assert r.json()["perspective"] == "technical"
    finally:
        with _as(client, a.tokens["admin"]):
            for code in ("admin", "decoder_author"):
                assert client.put(f"/api/role-perspectives/{code}", json={"perspective": None}, headers=csrf(client)).status_code == 200
    assert _me(client, a.tokens["admin"])["source"] == "default"


def test_home_pages_show_states_exceptions_messages_and_client_figures(client, world, decoder):
    s = installed_site(world, decoder)
    now = dt.datetime.now(dt.timezone.utc)
    ingest(world, s["integration"], envelope(s["eui"], payload(total=1000), fcnt=41, gw_time=now - dt.timedelta(hours=3)))
    ingest(world, s["integration"], envelope(s["eui"], payload(total=1600), fcnt=42, gw_time=now - dt.timedelta(minutes=5)))
    # A zone meter fed by the client's main meter: it must not be added to the main meter's usage.
    zone_meter = make_site(world)
    with as_app(world, world.a.tokens["admin"]) as c:
        zone = c.execute("INSERT INTO client.measurement_point (organization_id, site_id, name, purpose) "
                         "VALUES (%s,%s,'Zone 1','zone') RETURNING id", (world.a.org_id, s["site"])).fetchone()["id"]
        pos = c.execute("INSERT INTO client.meter_position (organization_id, measurement_point_id) VALUES (%s,%s) RETURNING id",
                        (world.a.org_id, zone)).fetchone()["id"]
        install(c, world.a, zone_meter["meter_id"], pos, now - dt.timedelta(days=10))
        c.execute("INSERT INTO client.point_relationship (organization_id, upstream_point_id, downstream_point_id, "
                  "valid_during, basis) VALUES (%s,%s,%s,tstzrange(now() - interval '10 days', NULL),'site_survey')",
                  (world.a.org_id, s["point"], zone))
    with _as(client, world.a.tokens["admin"]):
        ops = client.get("/api/home", params={"perspective": "operations"}).json()
        assert ops["perspective"] == "operations" and ops["states"]["installed"] >= 2 and ops["states"]["online"] >= 1
        assert ops["exceptions"]["focus"] == ["communication", "asset_operations"]
        assert set(ops["exceptions"]["by_age"]) == {"under_1_day", "days_1_to_7", "over_7_days"}
        assert "clients_needing_attention" in ops
        tech = client.get("/api/home", params={"perspective": "technical"}).json()
        assert tech["messages"]["received"] >= 2 and tech["messages"]["gateways"] >= 1
        assert tech["exceptions"]["focus"] == ["data_processing", "data_quality"]
        mgmt = client.get("/api/home", params={"perspective": "management"}).json()
        mine = [x for x in mgmt["clients"] if x["id"] == str(s["customer"])][0]
        assert [p["name"] for p in mine["usage_month_to_date"]["points"]] == ["Main"]
        assert mine["usage_month_to_date"]["unit"] == "m3" and mine["reconciliation"] is None
        assert client.get("/api/home", params={"perspective": "finance"}).status_code == 422
    with _as(client, world.b.tokens["admin"]):
        other = client.get("/api/home", params={"perspective": "management"}).json()
        assert str(s["customer"]) not in [x["id"] for x in other["clients"]]


def test_role_perspectives_are_written_only_through_the_audited_function(world):
    import psycopg
    import pytest
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with as_app(world, world.a.tokens["admin"]) as c:
            c.execute("INSERT INTO tenancy.role_perspective (organization_id, role_id, perspective, set_by) "
                      "SELECT %s, id, 'technical', tenancy.current_user_id() FROM tenancy.role WHERE code = 'admin'",
                      (world.a.org_id,))
    with as_app(world, world.a.tokens["admin"]) as c:
        c.execute("SELECT tenancy.set_role_perspective('admin', 'management')")
        c.execute("SELECT tenancy.set_role_perspective('admin', NULL)")
    with psycopg.connect(world.dsn) as db:
        n = db.execute("SELECT count(*) FROM audit.audit_log WHERE action = 'role.set_perspective'").fetchone()[0]
        assert n >= 2
