"""Client view step 4: usage from register readings, through the real intake pipeline."""

import datetime as dt
from fractions import Fraction

import pytest

from mdms.client.usage import UsageCalculator, meter_summary_with_usage, usage

from .conftest import as_app
from .test_clients import client_permissions, make_layout  # noqa: F401
from .test_intake import envelope, ingest, make_site, payload
from .test_meter_summary import installed_site, org_permission  # noqa: F401

H = dt.timedelta(hours=1)
BASE = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=9)).replace(minute=0, second=0, microsecond=0)
_fcnt = iter(range(1000, 100000))


def feed(world, site, readings):
    """readings: (utc time, register litres). The meter clock is +02:00 wall time (fixture convention)."""
    for t, litres in readings:
        wall = t.replace(tzinfo=None) + dt.timedelta(hours=2)
        ingest(world, site["integration"], envelope(site["eui"], payload(total=litres, wall=wall, leak=0),
                                                    fcnt=next(_fcnt), gw_time=t), received=t)


def calc(world, point, start, end, unit="m3", tenant=None):
    tenant = tenant or world.a
    with as_app(world, tenant.tokens["admin"]) as c:
        return usage(c, point, start, end, unit)


@pytest.fixture()
def site(world, decoder):  # noqa: F811
    return installed_site(world, decoder)


def test_complete_usage_from_readings_on_boundaries(world, site):
    feed(world, site, [(BASE + i * 6 * H, 1000 + 250 * i) for i in range(0, 25)])   # 6-hourly, 0.25 m3 each
    u = calc(world, site["point"], BASE + 24 * H, BASE + 120 * H)
    assert u.value == Fraction(4) and u.value_decimal == "4"
    assert u.status == "complete" and u.flags == [] and u.coverage == 1
    assert u.segments[0].start_method == u.segments[0].end_method == "nearest"


def test_interpolated_boundary_is_exact_and_flagged(world, site):
    feed(world, site, [(BASE, 0), (BASE + 24 * H, 1000), (BASE + 48 * H, 3000)])
    u = calc(world, site["point"], BASE + 12 * H, BASE + 48 * H)
    assert u.value_decimal == "2.5" and u.status == "complete_with_flags" and "interpolated" in u.flags
    # A third of the way: 3 - 1/3 has no finite decimal, so it is kept as a fraction, never rounded.
    u = calc(world, site["point"], BASE + 8 * H, BASE + 48 * H)
    assert u.value == Fraction(8, 3) and u.value_decimal is None and "inexact_decimal" in u.flags
    assert u.as_dict()["value_fraction"] == "8/3" and u.approximate == "2.667"


def test_no_reading_before_the_period_gives_an_open_lower_bound(world, site):
    feed(world, site, [(BASE + 24 * H, 5000), (BASE + 48 * H, 6000)])
    u = calc(world, site["point"], BASE, BASE + 48 * H)
    assert u.value_decimal == "1" and u.is_lower_bound
    assert u.status == "partial" and "open_boundary" in u.flags


def test_replacement_never_subtracts_two_meters(world, decoder):  # noqa: F811
    a, b = make_site(world), make_site(world)
    lay = make_layout(world, world.a)
    cut = BASE + 48 * H
    with as_app(world, world.a.tokens["admin"]) as c:
        for m, since, until in ((a, BASE - 24 * H, cut), (b, cut, None)):
            c.execute("INSERT INTO client.meter_installation (organization_id, meter_id, meter_position_id, "
                      "installed_earliest, installed_latest, removed_earliest, removed_latest) "
                      "VALUES (%s,%s,%s,%s,%s,%s,%s)", (world.a.org_id, m["meter_id"], lay["position"], since, since, until, until))
    feed(world, a, [(BASE, 100000), (BASE + 24 * H, 105000), (cut - H, 110000)])
    feed(world, b, [(cut + H, 5000), (BASE + 72 * H, 6000), (BASE + 96 * H, 8000)])
    u = calc(world, lay["point"], BASE, BASE + 96 * H)
    assert u.value_decimal == "13"             # 10 from the old meter + 3 from the new one
    assert "replacement" in u.flags and len(u.segments) == 2


def test_units_convert_exactly_or_are_refused(world, site):
    feed(world, site, [(BASE, 1000), (BASE + 24 * H, 2250)])
    assert calc(world, site["point"], BASE, BASE + 24 * H, unit="L").value_decimal == "1250"
    u = calc(world, site["point"], BASE, BASE + 24 * H, unit="gal_us")
    assert u.value is None and u.status == "insufficient" and "unit_not_convertible" in u.flags


def test_unexplained_decrease_excludes_the_segment(world, site):
    feed(world, site, [(BASE, 5000), (BASE + 12 * H, 4000), (BASE + 24 * H, 4500)])
    u = calc(world, site["point"], BASE, BASE + 24 * H)
    assert u.value is None and "register_decreased" in u.flags and u.status == "insufficient"


def test_missing_uplinks_reduce_coverage_but_volume_stays_exact(world, site):
    feed(world, site, [(BASE, 0), (BASE + 24 * H, 1000), (BASE + 96 * H, 4000), (BASE + 120 * H, 5000)])
    u = calc(world, site["point"], BASE, BASE + 120 * H)
    assert u.value_decimal == "5"
    assert u.coverage == Fraction(2, 5) and u.status == "partial" and "coverage_below_policy" in u.flags


def test_other_tenants_see_no_usage(world, site):
    feed(world, site, [(BASE, 0), (BASE + 24 * H, 1000)])
    u = calc(world, site["point"], BASE, BASE + 24 * H, tenant=world.b)
    assert u.value is None and "no_installation" in u.flags


def test_meter_summary_carries_usage_today_and_month_to_date(world, site):
    now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
    feed(world, site, [(now - 30 * H, 0), (now - 2 * H, 2000)])
    with as_app(world, world.a.tokens["admin"]) as c:
        rows = meter_summary_with_usage(c, site["customer"], now=now)
    assert len(rows) == 1
    today, month = rows[0]["usage_today"], rows[0]["usage_month_to_date"]
    assert today["unit"] == "m3" and today["status"] in ("complete_with_flags", "partial", "complete")
    assert month is not None


def test_many_points_and_periods_together_equal_one_at_a_time(world, decoder):  # noqa: F811
    sites = [installed_site(world, decoder) for _ in range(3)]
    feed(world, sites[0], [(BASE + 6 * i * H, 100 * i) for i in range(9)])
    feed(world, sites[1], [(BASE + 5 * H, 0), (BASE + 29 * H, 2400), (BASE + 40 * H, 100)])    # a decrease, and gaps
    periods = [(BASE, BASE + 24 * H), (BASE + 3 * H, BASE + 45 * H), (BASE + 24 * H, BASE + 30 * H), (BASE - 48 * H, BASE - 24 * H)]
    wanted = [(s["point"], *p) for s in sites for p in periods]

    class Counting:
        queries = 0

        def __init__(self, conn):
            self.conn = conn

        def execute(self, *a):
            self.queries += 1
            return self.conn.execute(*a)

    with as_app(world, world.a.tokens["admin"]) as c:
        alone = [usage(c, *w) for w in wanted]
        few, many = Counting(c), Counting(c)
        UsageCalculator(few).calculate(wanted[:4])
        together = UsageCalculator(many).calculate(wanted)
        assert UsageCalculator(c).calculate([]) == []
        with pytest.raises(ValueError):
            UsageCalculator(c).calculate([wanted[0], (sites[1]["point"], BASE, BASE)])
    assert together == alone and any(u.value is not None for u in together)
    assert many.queries == few.queries                      # more points do not mean more queries
