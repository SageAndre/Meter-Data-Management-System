"""Exact decimal arithmetic for decoded values (spec §4.3, DF-A1 / D-28).

Values are computed exactly. A result that needs more than 28 significant digits or more than
9 fractional digits, or whose magnitude is 1e19 or more, is rejected: it is never rounded.
No binary floating point is used anywhere in the engine.
"""

from __future__ import annotations

from decimal import Context, Decimal, Inexact

SIGNIFICANT_DIGITS = 28
MAX_FRACTIONAL_DIGITS = 9
STORAGE_LIMIT = Decimal(10) ** 19

# Wide enough to hold every intermediate result exactly: inputs are at most 64-bit integers,
# base^exponent with an 8-bit exponent and 40-character decimal strings.
_EXACT = Context(prec=400, traps=[Inexact])


class DecimalRejected(Exception):
    """A value that cannot be represented without rounding or is out of the storage range."""

    def __init__(self, code: str, exact: Decimal):
        super().__init__(code)
        self.code = code  # precision_exceeded | range_exceeded
        self.exact = exact


def parse(text: str) -> Decimal:
    return Decimal(text)


def checked(value: Decimal) -> Decimal:
    """Return value unchanged if it fits the storage domain, else raise DecimalRejected."""
    if not value.is_finite():
        raise DecimalRejected("range_exceeded", value)
    if value != 0 and abs(value) >= STORAGE_LIMIT:
        raise DecimalRejected("range_exceeded", value)
    if value == 0:
        return Decimal(0)
    sign, digits, exponent = value.normalize(_EXACT).as_tuple()
    fractional = -exponent if exponent < 0 else 0
    if fractional > MAX_FRACTIONAL_DIGITS or len(digits) > SIGNIFICANT_DIGITS:
        raise DecimalRejected("precision_exceeded", value)
    return value


def affine(raw: int | Decimal, scale: str | None, add: str | None) -> Decimal:
    """raw x scale + add, exactly."""
    value = _EXACT.multiply(Decimal(raw), Decimal(scale) if scale is not None else Decimal(1))
    if add is not None:
        value = _EXACT.add(value, Decimal(add))
    return checked(value)


def power(mantissa: int, base: int, exponent: int) -> Decimal:
    return _EXACT.multiply(Decimal(mantissa), _EXACT.power(Decimal(base), exponent))


def to_text(value: Decimal) -> str:
    """Plain decimal notation without trailing zeros or exponent: 7360, 0.44, -1.5."""
    if value == 0:
        return "0"
    text = format(value.normalize(_EXACT), "f")
    return text


def exact_text(value: Decimal) -> str:
    return to_text(value)
