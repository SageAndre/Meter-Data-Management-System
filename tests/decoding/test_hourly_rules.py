"""Placing hourly series on the clock (DF-A3), without a database."""

import datetime as dt

from mdms.client.hourly import interval_ends, midnight_before
from mdms.decoding import errors, validate_definition

from .helpers import doc, f

UTC = dt.timezone.utc
PLUS2 = {"kind": "fixed_offset", "value": "+02:00"}


def at(text):
    return dt.datetime.fromisoformat(text).replace(tzinfo=UTC)


def test_midnight_is_on_the_meters_own_clock():
    assert midnight_before(at("2026-12-21T00:47"), PLUS2) == at("2026-12-20T22:00")     # 02:47 local
    assert midnight_before(at("2026-12-20T23:59"), PLUS2) == at("2026-12-20T22:00")
    assert midnight_before(at("2026-12-20T21:59"), PLUS2) == at("2026-12-19T22:00")
    assert midnight_before(at("2026-07-01T01:00"), {"kind": "named_zone", "value": "Europe/Paris"}) == at("2026-06-30T22:00")
    assert midnight_before(at("2026-12-21T00:47"), None) is None
    assert midnight_before(at("2026-12-21T00:47"), {"kind": "unknown_unverified"}) is None


def test_order_decides_which_end_is_the_newest():
    i = {"duration": "PT1H", "anchor": "midnight_before_reception", "evidence_basis": "documented"}
    m = at("2026-12-20T22:00")
    back = interval_ends(24, {**i, "order": "latest_first"}, None, m)
    assert back[0] == m and back[23] == m - dt.timedelta(hours=23)
    assert interval_ends(24, i, None, m) == back[::-1]


def test_nothing_is_placed_without_evidence_or_a_clock():
    i = {"duration": "PT1H", "anchor": "midnight_before_reception", "evidence_basis": "documented"}
    assert interval_ends(24, i, None, None) is None
    assert interval_ends(24, {**i, "evidence_basis": "unverified"}, None, at("2026-12-20T22:00")) is None
    assert interval_ends(24, {"duration": "PT1H", "anchor": "unknown"}, None, at("2026-12-20T22:00")) is None


def test_series_with_a_timestamp():
    t = {"utc_candidate": "2026-12-20T10:00:00Z"}
    last = {"duration": "PT15M", "anchor": "last_element_ends_at_time", "evidence_basis": "documented"}
    assert interval_ends(3, last, t, None) == [at("2026-12-20T09:30"), at("2026-12-20T09:45"), at("2026-12-20T10:00")]
    first = {"duration": "PT15M", "anchor": "first_element_ends_at_time", "order": "latest_first", "evidence_basis": "documented"}
    assert interval_ends(3, first, t, None) == [at("2026-12-20T10:00"), at("2026-12-20T09:45"), at("2026-12-20T09:30")]


def test_reception_anchor_needs_reception_time():
    def definition(basis):
        interval = {"duration": "PT1H", "anchor": "midnight_before_reception", "order": "latest_first",
                    "evidence_basis": "experimentally_verified"}
        return doc([f("hours", "array", offset=0, count=24, stride=1, element={"type": "uint", "size": 1, "endian": "little"})], length={"exact": 24},
                   outputs=[{"from": "hours", "kind": "interval_series", "measurement_type": "interval_volume", "unit": None,
                             "interval": interval, "time": {"basis": basis, "evidence_basis": "experimentally_verified"}}])
    assert errors(validate_definition(definition("reception"))) == []
    assert [i.rule for i in errors(validate_definition(definition("none")))] == ["DF-A3"]
