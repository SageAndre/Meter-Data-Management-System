"""Client view step 2: organization time zone, client-view policies, meter summary and client overview."""

import datetime as dt
import json

import psycopg
import pytest

from .conftest import as_app
from .test_clients import client_permissions, make_layout  # noqa: F401  (fixture and helper)
from .test_intake import envelope, ingest, make_site, payload  # noqa: F401  (fixture and helpers)

NOW = lambda: dt.datetime.now(dt.timezone.utc)  # noqa: E731


@pytest.fixture(scope="module", autouse=True)
def org_permission(world):
    with psycopg.connect(world.dsn, autocommit=True) as c:
        c.execute("INSERT INTO tenancy.role_permission SELECT r.id, p.id FROM tenancy.role r, tenancy.permission p "
                  "WHERE r.code = 'admin' AND p.code = 'organization.manage' ON CONFLICT DO NOTHING")


def installed_site(world, decoder, customer_type="warehouse"):  # noqa: F811
    """A registered, network-registered meter installed at a fresh client's measurement point."""
    s = make_site(world)
    lay = make_layout(world, world.a, customer_type)
    with as_app(world, world.a.tokens["admin"]) as c:
        c.execute("INSERT INTO client.meter_installation (organization_id, meter_id, meter_position_id, "
                  "installed_earliest, installed_latest) VALUES (%s,%s,%s,now() - interval '10 days',"
                  "now() - interval '10 days') RETURNING id", (world.a.org_id, s["meter_id"], lay["position"]))
    return {**s, **lay}


def summary(world, meter_id, token="admin", tenant=None):
    tenant = tenant or world.a
    with as_app(world, tenant.tokens[token]) as c:
        return c.execute("SELECT * FROM client.meter_summary WHERE meter_id = %s", (meter_id,)).fetchone()


def test_reporting_meter_is_online_with_signal_and_alarm(world, decoder):  # noqa: F811
    s = installed_site(world, decoder)
    ingest(world, s["integration"], envelope(s["eui"], payload(leak=1), fcnt=1))
    row = summary(world, s["meter_id"])
    assert row["customer_id"] == s["customer"] and row["site_id"] == s["site"]
    assert row["serial"].startswith("INTAKE-") and row["meter_number"].startswith("N-")
    assert row["online"] and row["offline_since"] is None
    assert row["last_uplink_basis"] == "gateway_time"
    assert (row["best_gateway"], row["rssi"], str(row["snr"]), row["gateway_count"]) == ("gw-test", -100, "5.5", 1)
    assert row["active_alarms"] == ["leak_alarm"]
    assert not row["clock_check_failed"] and not row["last_reading_suspect"] and not row["last_uplink_not_decoded"]
    assert not row["installation_uncertain"]
    # The alarm clears with a later uplink.
    ingest(world, s["integration"], envelope(s["eui"], payload(leak=0), fcnt=2))
    assert summary(world, s["meter_id"])["active_alarms"] == []


def test_meter_silent_for_over_24h_is_not_online_since_last_uplink(world, decoder):  # noqa: F811
    # Since W2 (0019) the state follows the reporting profile: under the provisional default (24 h expected,
    # 72 h offline) 30 h of silence is Delayed. Details in test_communication_states.py.
    s = installed_site(world, decoder)
    t = NOW() - dt.timedelta(hours=30)
    wall = t.replace(tzinfo=None, microsecond=0) + dt.timedelta(hours=2)
    ingest(world, s["integration"], envelope(s["eui"], payload(wall=wall), fcnt=3, gw_time=t), received=t)
    row = summary(world, s["meter_id"])
    assert not row["online"] and row["communication_state"] == "delayed"
    assert abs((row["offline_since"] - t).total_seconds()) < 1


def test_meter_that_never_reported_is_unknown(world, decoder):  # noqa: F811
    s = installed_site(world, decoder)
    row = summary(world, s["meter_id"])
    assert not row["online"] and row["communication_state"] == "unknown" and row["last_uplink_at"] is None and row["offline_since"] is None


def test_wrong_meter_clock_does_not_change_online(world, decoder):  # noqa: F811
    s = installed_site(world, decoder)
    old_wall = NOW().replace(tzinfo=None, microsecond=0) - dt.timedelta(days=10)
    ingest(world, s["integration"], envelope(s["eui"], payload(wall=old_wall), fcnt=4))
    row = summary(world, s["meter_id"])
    assert row["online"]
    assert row["clock_check_failed"]


def test_best_reception_is_highest_snr_then_rssi(world, decoder):  # noqa: F811
    s = installed_site(world, decoder)
    t = NOW()
    body = json.loads(envelope(s["eui"], payload(), fcnt=5, gw_time=t))
    body["rxInfo"] = [
        {"gatewayId": "gw-far", "gwTime": t.isoformat(), "rssi": -118, "snr": -7.25},
        {"gatewayId": "gw-near", "gwTime": t.isoformat(), "rssi": -90, "snr": 9},
        {"gatewayId": "gw-tie", "gwTime": t.isoformat(), "rssi": -95, "snr": 9},
    ]
    ingest(world, s["integration"], json.dumps(body).encode())
    row = summary(world, s["meter_id"])
    assert (row["best_gateway"], row["rssi"], row["gateway_count"]) == ("gw-near", -90, 3)


def test_undecodable_last_uplink_is_flagged(world, decoder):  # noqa: F811
    s = installed_site(world, decoder)
    ingest(world, s["integration"], envelope(s["eui"], b"\x01\x02\x03", fport=99, fcnt=6))
    row = summary(world, s["meter_id"])
    assert row["online"] and row["last_uplink_not_decoded"]


def test_removed_meter_leaves_the_summary(world, decoder):  # noqa: F811
    s = installed_site(world, decoder)
    with as_app(world, world.a.tokens["admin"]) as c:
        c.execute("UPDATE client.meter_installation SET removed_earliest = now() - interval '1 day', "
                  "removed_latest = now() - interval '1 day' WHERE meter_id = %s", (s["meter_id"],))
    assert summary(world, s["meter_id"]) is None


def test_client_overview_counts_and_isolation(world, decoder):  # noqa: F811
    s = installed_site(world, decoder, "residential_estate")
    ingest(world, s["integration"], envelope(s["eui"], payload(leak=1), fcnt=8))
    with as_app(world, world.a.tokens["admin"]) as c:
        row = c.execute("SELECT * FROM client.client_overview WHERE customer_id = %s", (s["customer"],)).fetchone()
    assert row["customer_type"] == "residential_estate"
    assert (row["sites"], row["measurement_points"], row["meters_installed"], row["meters_online"],
            row["meters_offline"], row["meters_with_alarms"]) == (1, 1, 1, 1, 0, 1)
    assert summary(world, s["meter_id"], tenant=world.b) is None
    with as_app(world, world.b.tokens["admin"]) as c:
        assert c.execute("SELECT count(*) AS n FROM client.client_overview WHERE customer_id = %s",
                         (s["customer"],)).fetchone()["n"] == 0


def test_time_zone_is_validated_permissioned_and_audited(world):
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with as_app(world, world.a.tokens["author"]) as c:
            c.execute("SELECT tenancy.set_time_zone('Africa/Gaborone')")
    with pytest.raises(psycopg.errors.CheckViolation, match="unknown_time_zone"):
        with as_app(world, world.a.tokens["admin"]) as c:
            c.execute("SELECT tenancy.set_time_zone('Mars/Olympus')")
    with as_app(world, world.a.tokens["admin"]) as c:
        c.execute("SELECT tenancy.set_time_zone('Africa/Gaborone')")
        assert c.execute("SELECT default_time_zone FROM tenancy.organization").fetchone()["default_time_zone"] == "Africa/Gaborone"
    with psycopg.connect(world.dsn) as c:
        n = c.execute("SELECT count(*) FROM audit.audit_log WHERE action = 'set_time_zone' AND entity_id = %s",
                      (world.a.org_id,)).fetchone()[0]
    assert n >= 1
    # Direct updates by the application role are not possible.
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with as_app(world, world.a.tokens["admin"]) as c:
            c.execute("UPDATE tenancy.organization SET default_time_zone = 'UTC'")


def test_policy_defaults_and_organization_override(world):
    with as_app(world, world.a.tokens["admin"]) as c:
        p = c.execute("SELECT client.policy_parameters('usage') AS p").fetchone()["p"]
        assert p["missing_uplink_tolerance"] == "PT26H" and p["include_suspect"] is True
        r = c.execute("SELECT client.policy_parameters('reconciliation') AS p").fetchone()["p"]
        assert r["tolerance_percent"] == {"utility_vs_bulk": "2", "bulk_vs_zones": "5"}
        pid = c.execute("INSERT INTO catalog.policy (organization_id, policy_type, code) VALUES (%s,'usage','default') "
                        "RETURNING id", (world.a.org_id,)).fetchone()["id"]
        c.execute("INSERT INTO catalog.policy_version (policy_id, version, parameters, valid_during, status) "
                  "VALUES (%s,1,'{\"missing_uplink_tolerance\": \"PT2H\"}',tstzrange('2030-01-01',NULL),'active')", (pid,))
        # Future-dated so other tests keep the platform defaults; versions apply by time.
        assert c.execute("SELECT client.policy_parameters('usage') AS p").fetchone()["p"]["missing_uplink_tolerance"] == "PT26H"
        p = c.execute("SELECT client.policy_parameters('usage', '2030-06-01') AS p").fetchone()["p"]
        assert p["missing_uplink_tolerance"] == "PT2H" and p["include_suspect"] is True
    with as_app(world, world.b.tokens["admin"]) as c:
        assert c.execute("SELECT client.policy_parameters('usage') AS p").fetchone()["p"]["missing_uplink_tolerance"] == "PT26H"
