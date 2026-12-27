"""Reads stay fast as history grows (0032): one index lookup per meter for its last uplink, the same answers as
working it out from every message, and a fixed number of queries however many meters a client has."""

from __future__ import annotations

import datetime as dt

from mdms.client.usage import Evidence, meter_summary_with_usage, usage

from .conftest import as_app
from .test_clients import client_permissions, make_layout  # noqa: F401  (fixture and helper)
from .test_intake import envelope, ingest, make_site, payload  # noqa: F401  (fixture and helpers)
from .test_meter_summary import installed_site

H = dt.timedelta(hours=1)
NOW = lambda: dt.datetime.now(dt.timezone.utc)  # noqa: E731

# The last uplink as it was worked out before 0032: from every message and reception.
FROM_EVERY_MESSAGE = """
    SELECT DISTINCT ON (r.meter_id) r.meter_id, m.id AS raw_message_id, coalesce(g.first, m.received_at) AS uplink_at,
           CASE WHEN g.first IS NOT NULL THEN 'gateway_time' ELSE 'received_time' END AS uplink_at_basis, g.n AS gateway_count
      FROM ingest.message_resolution r
      JOIN ingest.raw_message m ON m.id = r.raw_message_id AND m.received_at = r.raw_message_received_at
      LEFT JOIN LATERAL (SELECT min(x.gateway_time) AS first, count(*) AS n FROM ingest.gateway_reception x
                          WHERE x.raw_message_id = m.id AND x.raw_message_received_at = m.received_at) g ON true
     WHERE r.outcome = 'resolved' AND r.superseded_by IS NULL
     ORDER BY r.meter_id, coalesce(g.first, m.received_at) DESC, m.received_at DESC"""


def last_uplink(world, meter_id, tenant=None):
    with as_app(world, (tenant or world.a).tokens["admin"]) as c:
        return c.execute("SELECT * FROM client.meter_last_uplink WHERE meter_id = %s", (meter_id,)).fetchall()


def test_last_uplink_is_the_latest_sent_not_the_latest_received(world, decoder):
    s, now = make_site(world), NOW()
    ingest(world, s["integration"], envelope(s["eui"], payload(total=2), fcnt=2, gw_time=now - 2 * H), received=now - 2 * H)
    # Sent earlier, delivered later: it must not become the last uplink.
    ingest(world, s["integration"], envelope(s["eui"], payload(total=1), fcnt=1, gw_time=now - 3 * H), received=now - 1 * H)
    [row] = last_uplink(world, s["meter_id"])
    assert abs((row["uplink_at"] - (now - 2 * H)).total_seconds()) < 1
    assert row["uplink_at_basis"] == "gateway_time" and row["gateway_count"] == 1
    assert last_uplink(world, s["meter_id"], world.b) == []


def test_last_uplinks_equal_those_worked_out_from_every_message(world, decoder):
    now = NOW()
    for i in range(3):
        s = make_site(world)
        for n in range(4):
            t = now - (n * 7 + i) * H
            ingest(world, s["integration"], envelope(s["eui"], payload(total=100 - n), fcnt=50 - n, gw_time=t), received=t)
    for tenant in (world.a, world.b):
        with as_app(world, tenant.tokens["admin"]) as c:
            expected = {r["meter_id"]: r for r in c.execute(FROM_EVERY_MESSAGE).fetchall()}
            got = {r["meter_id"]: r for r in c.execute("SELECT * FROM client.meter_last_uplink").fetchall()}
        assert expected.keys() == got.keys()
        for meter, e in expected.items():
            assert {k: got[meter][k] for k in e} == e


def test_uplink_time_comes_from_the_database_not_the_caller(world, decoder, admin):
    s, now = make_site(world), NOW()
    ingest(world, s["integration"], envelope(s["eui"], payload(), fcnt=9, gw_time=now - 5 * H), received=now - 4 * H)
    r = admin.execute("SELECT * FROM ingest.message_resolution WHERE meter_id = %s", (s["meter_id"],)).fetchone()
    with as_app(world, world.a.tokens["admin"]) as c:
        # Resolved again (for example by a person): the claimed uplink time is ignored, the stored receptions decide.
        c.execute("SELECT observation.supersede_resolution(%s, jsonb_build_object('resolution_basis', 'manual', 'outcome', 'resolved', "
                  "'meter_id', %s::text, 'event_time', now()::text, 'uplink_at', now()::text))", (r["id"], s["meter_id"]))
    [row] = last_uplink(world, s["meter_id"])
    assert row["uplink_at"] == r["uplink_at"] and abs((row["uplink_at"] - (now - 5 * H)).total_seconds()) < 1


def test_meter_that_left_and_came_back_has_one_last_uplink(world, decoder, admin):
    s, now = make_site(world), NOW()
    ingest(world, s["integration"], envelope(s["eui"], payload(), fcnt=3, gw_time=now - 72 * H), received=now - 72 * H)
    admin.execute("UPDATE registry.meter_custody SET valid_during = tstzrange(lower(valid_during), %s) WHERE meter_id = %s",
                  (now - 48 * H, s["meter_id"]))
    admin.execute("INSERT INTO registry.meter_custody (organization_id, meter_id, meter_number, valid_during) "
                  "VALUES (%s, %s, %s, tstzrange(%s, NULL))", (world.a.org_id, s["meter_id"], f"BACK-{s['meter_id']}", now - 24 * H))
    assert len(last_uplink(world, s["meter_id"])) == 1


def test_last_uplink_reads_an_index_entry_per_meter(world, decoder):
    """The plan must not depend on statistics: a bulk load leaves them behind, and then the old view was read again
    for every meter."""
    s = installed_site(world, decoder)
    ingest(world, s["integration"], envelope(s["eui"], payload(), fcnt=1))
    with as_app(world, world.a.tokens["admin"]) as c:
        for view in ("client.meter_last_uplink", "client.meter_communication", "client.meter_summary", "client.client_overview"):
            c.execute("SET LOCAL enable_seqscan = off")        # a handful of rows would be scanned whatever the index
            plan = "\n".join(r["QUERY PLAN"] for r in c.execute(f"EXPLAIN SELECT * FROM {view}").fetchall())
            assert "message_resolution_last_uplink" in plan, view


class Counting:
    def __init__(self, conn):
        self.conn, self.queries = conn, 0

    def execute(self, *args, **kw):
        self.queries += 1
        return self.conn.execute(*args, **kw)


def test_client_usage_takes_the_same_number_of_queries_for_any_number_of_meters(world, decoder):
    s, now = installed_site(world, decoder), NOW()
    counts = []
    for extra in range(3):
        if extra:
            m = make_site(world)
            with as_app(world, world.a.tokens["admin"]) as c:
                point = c.execute("INSERT INTO client.measurement_point (organization_id, site_id, name, purpose) "
                                  "VALUES (%s,%s,%s,'zone') RETURNING id", (world.a.org_id, s["site"], f"Zone {extra}")).fetchone()["id"]
                pos = c.execute("INSERT INTO client.meter_position (organization_id, measurement_point_id) VALUES (%s,%s) RETURNING id",
                                (world.a.org_id, point)).fetchone()["id"]
                c.execute("INSERT INTO client.meter_installation (organization_id, meter_id, meter_position_id, installed_earliest, "
                          "installed_latest) VALUES (%s,%s,%s,now() - interval '5 days',now() - interval '5 days')",
                          (world.a.org_id, m["meter_id"], pos))
            for hours, total in ((30, 1000 * extra), (1, 4000 * extra)):
                t = now - hours * H
                ingest(world, m["integration"], envelope(m["eui"], payload(total=total, wall=(t + 2 * H).replace(tzinfo=None, microsecond=0)),
                                                         fcnt=total, gw_time=t), received=t)
        with as_app(world, world.a.tokens["admin"]) as c:
            counting = Counting(c)
            rows = meter_summary_with_usage(counting, s["customer"], now=now)
            assert len(rows) == extra + 1
            for r in rows:       # read together, each the same as worked out alone
                start = dt.datetime.fromisoformat(r["usage_month_to_date"]["start"])
                assert r["usage_month_to_date"] == usage(c, r["measurement_point_id"], start, now).as_dict()
            counts.append(counting.queries)
    # A unit conversion is looked up once more when the first readings appear, then never again.
    assert counts[2] == counts[1]


def test_evidence_is_refused_outside_what_it_was_read_for(world, decoder):
    s, now = installed_site(world, decoder), NOW()
    with as_app(world, world.a.tokens["admin"]) as c:
        evidence = Evidence(c, [s["point"]], now - 24 * H, now)
        usage(c, s["point"], now - 12 * H, now, evidence=evidence)
        for point, start in ((s["point"], now - 25 * H), (s["site"], now - 12 * H)):
            try:
                usage(c, point, start, now, evidence=evidence)
            except ValueError:
                continue
            raise AssertionError("evidence used beyond what it was read for")
