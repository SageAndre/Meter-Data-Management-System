"""Pure rules of the usage calculation (no database)."""

import datetime as dt
from fractions import Fraction

from mdms.client.usage import _boundary, _covered, _duration, fraction_to_decimal

T = dt.datetime(2026, 5, 1, tzinfo=dt.timezone.utc)
H = dt.timedelta(hours=1)


def test_fraction_to_decimal_is_exact_or_nothing():
    assert fraction_to_decimal(Fraction(5, 2)) == "2.5"
    assert fraction_to_decimal(Fraction(1, 8)) == "0.125"
    assert fraction_to_decimal(Fraction(12345, 1000)) == "12.345"
    assert fraction_to_decimal(Fraction(3)) == "3"
    assert fraction_to_decimal(Fraction(1, 3)) is None
    assert fraction_to_decimal(Fraction(1, 2 ** 10)) is None     # needs 10 places
    assert fraction_to_decimal(None) is None


def test_boundary_nearest_interpolated_open():
    pts = [(T, Fraction(10)), (T + 24 * H, Fraction(34))]
    assert _boundary(pts, T + H, 2 * H)[:2] == (Fraction(10), "nearest")
    assert _boundary(pts, T + 6 * H, 2 * H)[:2] == (Fraction(16), "interpolated")
    assert _boundary(pts, T - 5 * H, 2 * H)[1] == "open"
    assert _boundary([], T, 2 * H)[1] == "open"


def test_covered_counts_only_gaps_within_tolerance():
    times = [T, T + 10 * H, T + 40 * H, T + 50 * H]
    assert _covered(times, T, T + 50 * H, 26 * H) == 20 * H
    assert _covered(times, T + 5 * H, T + 45 * H, 26 * H) == 10 * H


def test_policy_durations():
    assert _duration("PT26H", H) == 26 * H
    assert _duration("P1DT2H", H) == 26 * H
    assert _duration(None, H) == H
