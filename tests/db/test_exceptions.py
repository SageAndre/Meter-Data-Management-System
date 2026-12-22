"""W3 exceptions (0020): detection, idempotent reruns, positive clearing evidence, people's actions,
history, settings, and the rules the database enforces (D-63..D-68)."""

import datetime as dt
import uuid

import psycopg
import pytest

from .conftest import as_app
from .test_clients import install, make_layout
from .test_intake import envelope, ingest, make_site, payload

NOW = lambda: dt.datetime.now(dt.timezone.utc)  # noqa: E731


@pytest.fixture(scope="module", autouse=True)
def exception_permissions(world, decoder):
    with psycopg.connect(world.dsn, autocommit=True) as c:
        c.execute("INSERT INTO tenancy.role_permission SELECT r.id, p.id FROM tenancy.role r, tenancy.permission p "
                  "WHERE r.code = 'admin' AND p.code IN ('exception.manage', 'organization.manage', 'client.view', "
                  "'client.manage', 'installation.manage') ON CONFLICT DO NOTHING")


def heard(world, site, hours_ago, fcnt, total=12345, fport=10, data=None):
    t = NOW() - dt.timedelta(hours=hours_ago)
    wall = t.replace(tzinfo=None, microsecond=0) + dt.timedelta(hours=2)
    body = data if data is not None else payload(total=total, wall=wall)
    return ingest(world, site["integration"], envelope(site["eui"], body, fport=fport, fcnt=fcnt, gw_time=t), received=t)


def detect(world, tenant=None):
    tenant = tenant or world.a
    with as_app(world, None, role="mdms_detector") as c:
        rows = c.execute("SELECT * FROM ops.detect(%s)", (tenant.org_id,)).fetchall()
    assert {r["type_code"]: r["error"] for r in rows if r["error"]} == {}
    return {r["type_code"]: r for r in rows}


def exceptions(world, type_code, tenant=None, **where):
    tenant = tenant or world.a
    sql = "SELECT * FROM ops.exception WHERE type_code = %s"
    args = [type_code]
    for k, v in where.items():
        sql += f" AND {k} = %s"
        args.append(v)
    with as_app(world, tenant.tokens["admin"]) as c:
        return c.execute(sql + " ORDER BY first_detected_at", args).fetchall()


def history(world, exception_id):
    with as_app(world, world.a.tokens["admin"]) as c:
        return [r["action"] for r in c.execute("SELECT action FROM ops.exception_event WHERE exception_id = %s ORDER BY at",
                                              (exception_id,))]


def test_every_detector_runs_and_records_its_run(world):
    runs = detect(world)
    assert set(runs) == {"meter_not_reporting", "communication_gap", "unrecognised_device", "decoding_failure",
                         "unsupported_payload", "invalid_reading", "out_of_order_reading", "possible_duplicate",
                         "meter_without_installation", "identity_conflict"}
    with as_app(world, world.a.tokens["admin"]) as c:
        last = c.execute("SELECT * FROM ops.detector_run WHERE type_code = 'meter_not_reporting' "
                         "ORDER BY started_at DESC LIMIT 1").fetchone()
    assert last["actor_kind"] == "system" and last["finished_at"] and last["error"] is None


def test_offline_meter_is_raised_once_and_resolves_only_on_a_new_uplink(world):
    s = make_site(world)
    heard(world, s, 80, 700)
    runs = detect(world)
    assert runs["meter_not_reporting"]["raised"] >= 1                  # each detector runs once per pass
    [e] = exceptions(world, "meter_not_reporting", meter_id=s["meter_id"])
    assert e["status"] == "open" and e["severity"] == "warning" and e["category"] == "communication"
    assert "offline after 3 d" in e["reason"] and e["evidence"]["profile"]
    assert e["evidence"]["last_raw_message_id"]
    assert detect(world)["meter_not_reporting"]["raised"] == 0       # rerun: nothing new
    [again] = exceptions(world, "meter_not_reporting", meter_id=s["meter_id"])
    assert again["occurrence_count"] == 1 and again["status"] == "open"
    heard(world, s, 0.1, 701)                                        # the meter reports again
    assert detect(world)["meter_not_reporting"]["auto_resolved"] >= 1
    [closed] = exceptions(world, "meter_not_reporting", meter_id=s["meter_id"])
    assert closed["status"] == "resolved" and closed["closed_by_kind"] == "system"
    assert closed["clearing_evidence"]["raw_message_id"] and closed["close_reason"] is None
    assert history(world, e["id"]) == ["detected", "auto_resolved"]


def test_gap_unknown_device_unsupported_payload_and_falling_register(world):
    s = make_site(world)
    heard(world, s, 100, 710, total=5000)
    heard(world, s, 1, 711, total=4000)                              # 99 h gap, register fell
    heard(world, s, 0.5, 712, data=b"")                              # nothing to decode
    stranger = dict(s, eui=uuid.uuid4().hex[:16].upper())
    heard(world, stranger, 0.2, 1)                                   # resolves to no meter
    detect(world)
    [gap] = exceptions(world, "communication_gap", meter_id=s["meter_id"])
    assert gap["evidence"]["gap_from"] and "No uplink for 4 d 3 h" in gap["reason"]
    [failed] = exceptions(world, "decoding_failure", meter_id=s["meter_id"])
    assert failed["evidence"]["outcome"] == "payload_invalid" and failed["subject_kind"] == "meter"
    [fell] = exceptions(world, "out_of_order_reading", meter_id=s["meter_id"])
    assert fell["evidence"]["check"] == "register_fell" and fell["meter_register_id"]
    [unknown] = exceptions(world, "unrecognised_device", external_device_ref=stranger["eui"])
    assert unknown["integration_id"] == s["integration"] and unknown["meter_id"] is None
    heard(world, stranger, 0.1, 2)                                   # same device again: one exception, two occurrences
    detect(world)
    [unknown] = exceptions(world, "unrecognised_device", external_device_ref=stranger["eui"])
    assert unknown["occurrence_count"] == 2 and history(world, unknown["id"]) == ["detected", "recurred"]


def test_meter_without_installation_after_grace_and_auto_resolved_by_installation(world):
    fresh = make_site(world, since="2 days")
    old = make_site(world, since="30 days")
    detect(world)
    assert exceptions(world, "meter_without_installation", meter_id=fresh["meter_id"]) == []
    [e] = exceptions(world, "meter_without_installation", meter_id=old["meter_id"])
    assert e["evidence"]["grace_days"] == 7
    layout = make_layout(world, world.a)
    with as_app(world, world.a.tokens["admin"]) as c:
        install(c, world.a, old["meter_id"], layout["position"], NOW() - dt.timedelta(hours=1))
    detect(world)
    [e] = exceptions(world, "meter_without_installation", meter_id=old["meter_id"])
    assert e["status"] == "resolved" and e["clearing_evidence"]["installation_id"]


def test_people_acknowledge_resolve_and_dismiss_with_reasons(world):
    a, b, c3 = (make_site(world) for _ in range(3))
    for i, s in enumerate((a, b, c3)):
        heard(world, s, 90, 720 + i)
    detect(world)
    ea, eb, ec = (exceptions(world, "meter_not_reporting", meter_id=s["meter_id"])[0]["id"] for s in (a, b, c3))
    tok = world.a.tokens["admin"]
    with as_app(world, tok) as c:
        c.execute("SELECT ops.acknowledge_exception(%s, 'looking')", (ea,))
    with pytest.raises(psycopg.errors.CheckViolation), as_app(world, tok) as c:
        c.execute("SELECT ops.close_exception(%s, 'resolved', '')", (ea,))          # a person says why
    with as_app(world, tok) as c:
        c.execute("SELECT ops.close_exception(%s, 'resolved', 'Battery replaced on site')", (ea,))
    with pytest.raises(psycopg.errors.RaiseException), as_app(world, tok) as c:
        c.execute("SELECT ops.acknowledge_exception(%s)", (ea,))                     # closed is final
    with as_app(world, tok) as c:
        c.execute("SELECT ops.close_exception(%s, 'dismissed', 'Meter stored, expected silent')", (eb,))
        c.execute("SELECT ops.close_exception(%s, 'dismissed', 'Site closed for holidays', now() + interval '10 days')", (ec,))
    assert history(world, ea) == ["detected", "acknowledged", "resolved"]
    heard(world, a, 80, 730)                                 # newer uplink, but still offline
    heard(world, b, 80, 731)
    heard(world, c3, 80, 732)
    detect(world)
    ra = exceptions(world, "meter_not_reporting", meter_id=a["meter_id"])
    assert len(ra) == 2 and ra[1]["previous_exception_id"] == ea and ra[1]["status"] == "open"   # recurrence = new record
    assert len(exceptions(world, "meter_not_reporting", meter_id=b["meter_id"])) == 2            # no default suppression
    [suppressed] = exceptions(world, "meter_not_reporting", meter_id=c3["meter_id"])              # suppressed until set date
    assert suppressed["status"] == "dismissed" and history(world, ec)[-1] == "suppressed_recurrence"


def test_the_database_protects_exception_records(world):
    s = make_site(world)
    heard(world, s, 90, 740)
    detect(world)
    [e] = exceptions(world, "meter_not_reporting", meter_id=s["meter_id"])
    tok = world.a.tokens["admin"]
    with pytest.raises(psycopg.errors.InsufficientPrivilege), as_app(world, tok) as c:
        c.execute("UPDATE ops.exception SET status = 'resolved' WHERE id = %s", (e["id"],))
    with pytest.raises(psycopg.errors.InsufficientPrivilege), as_app(world, tok) as c:
        c.execute("DELETE FROM ops.exception WHERE id = %s", (e["id"],))
    with pytest.raises(psycopg.errors.InsufficientPrivilege), as_app(world, tok) as c:
        c.execute("SELECT ops.detect(%s)", (world.a.org_id,))                        # only the detector role
    with psycopg.connect(world.dsn, autocommit=True) as c:
        with pytest.raises(psycopg.errors.IntegrityConstraintViolation):
            c.execute("DELETE FROM ops.exception WHERE id = %s", (e["id"],))         # not even the owner
        with pytest.raises(psycopg.errors.UniqueViolation):
            c.execute("INSERT INTO ops.exception (organization_id, type_code, category, severity, subject_kind, subject_key, "
                      "reason) SELECT organization_id, type_code, category, severity, subject_kind, subject_key, 'dup' "
                      "FROM ops.exception WHERE id = %s", (e["id"],))
        c.execute("UPDATE ops.exception SET status = 'dismissed', closed_at = now(), closed_by_kind = 'system', "
                  "clearing_evidence = '{}' WHERE id = %s", (e["id"],))
        with pytest.raises(psycopg.errors.CheckViolation):
            c.execute("UPDATE ops.exception SET status = 'open' WHERE id = %s", (e["id"],))
        with pytest.raises(psycopg.errors.IntegrityConstraintViolation):
            c.execute("UPDATE ops.exception SET severity = 'critical' WHERE id = %s", (e["id"],))


def test_tenants_permissions_and_settings(world):
    s = make_site(world)
    heard(world, s, 90, 750)
    detect(world)
    [e] = exceptions(world, "meter_not_reporting", meter_id=s["meter_id"])
    with as_app(world, world.b.tokens["admin"]) as c:
        assert c.execute("SELECT count(*) AS n FROM ops.exception WHERE id = %s", (e["id"],)).fetchone()["n"] == 0
        with pytest.raises(psycopg.errors.NoDataFound):
            c.execute("SELECT ops.acknowledge_exception(%s)", (e["id"],))
    with pytest.raises(psycopg.errors.InsufficientPrivilege), as_app(world, world.a.tokens["author"]) as c:
        c.execute("SELECT ops.acknowledge_exception(%s)", (e["id"],))
    with as_app(world, world.a.tokens["admin"]) as c:
        c.execute("SELECT ops.set_exception_type_setting('meter_not_reporting', true, 'critical', false)")
        c.execute("SELECT ops.set_exception_type_setting('communication_gap', false, NULL, NULL)")
        runs = c.execute("SELECT * FROM ops.detect_now()").fetchall()
    assert "communication_gap" not in {r["type_code"] for r in runs}
    t = make_site(world)
    heard(world, t, 90, 760)
    detect(world)
    [n] = exceptions(world, "meter_not_reporting", meter_id=t["meter_id"])
    assert n["severity"] == "critical"                                               # override for new detections
    assert exceptions(world, "meter_not_reporting", meter_id=s["meter_id"])[0]["severity"] == "warning"   # kept as detected
    heard(world, t, 0.1, 761)
    detect(world)
    assert exceptions(world, "meter_not_reporting", meter_id=t["meter_id"])[0]["status"] == "open"   # auto-resolve off
    with as_app(world, world.a.tokens["admin"]) as c:
        c.execute("SELECT ops.set_exception_type_setting('meter_not_reporting', true, NULL, NULL)")
        c.execute("SELECT ops.set_exception_type_setting('communication_gap', true, NULL, NULL)")
    detect(world)
    assert exceptions(world, "meter_not_reporting", meter_id=t["meter_id"])[0]["status"] == "resolved"


def test_detect_command_runs_every_organization(world):
    from mdms.exceptions.detect import run
    from psycopg.rows import dict_row
    with psycopg.connect(world.dsn, row_factory=dict_row) as conn:
        results = run(conn)
    orgs = {r.organization_id for r in results}
    assert {str(world.a.org_id), str(world.b.org_id)} <= orgs and not [r for r in results if r.error]
