"""DF-A1 (D-28): decimals that would need rounding, or exceed the storage range, are rejected."""

from decimal import Decimal

import pytest

from mdms.decoding import decode, exact

from .helpers import doc, f, field_of


def test_exact_results_are_kept_as_strings():
    assert exact.to_text(exact.affine(440, "0.001", None)) == "0.44"
    assert exact.to_text(exact.affine(184, "40", "-0.5")) == "7359.5"


def test_too_many_fractional_digits_rejected_not_rounded():
    with pytest.raises(exact.DecimalRejected) as caught:
        exact.affine(1, "0.0000000001", None)
    assert caught.value.code == "precision_exceeded"
    assert caught.value.exact == Decimal("1E-10")


def test_too_many_significant_digits_rejected():
    with pytest.raises(exact.DecimalRejected) as caught:
        exact.affine(12345678901234567, "1.23456789012345", None)
    assert caught.value.code == "precision_exceeded"


def test_out_of_storage_range_rejected():
    with pytest.raises(exact.DecimalRejected) as caught:
        exact.checked(exact.power(1, 2, 255))
    assert caught.value.code == "range_exceeded"


def test_engine_marks_field_invalid_and_keeps_exact_value():
    out = decode(doc([f("a", "uint", offset=0, size=1, endian="little", transform={"scale": "0.0000000001"})]),
                 10, bytes([3]))
    a = field_of(out, "a")
    assert a["presence"] == "invalid" and a["value"] is None
    assert "precision_exceeded" in a["warnings"]
    assert "exact_value:0.0000000003" in a["warnings"]
    assert out["outcome"] == "partial"


def test_mantissa_exponent_beyond_range_invalid():
    out = decode(doc([f("m", "mantissa_exponent", offset=0, size=2, endian="little",
                        mantissa_bits=[0, 8], exponent_bits=[8, 8], base=10)]), 10, bytes([1, 30]))
    m = field_of(out, "m")
    assert m["presence"] == "invalid" and "range_exceeded" in m["warnings"]
