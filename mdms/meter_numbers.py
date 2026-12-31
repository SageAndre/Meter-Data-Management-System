"""Meter numbers written with letters in front of them (D-91).

Network servers and hand-typed lists sometimes show a meter's printed number with a few letters in front, as
in a device name made of a label followed by the number. The meter number is the digits: such a text means
the meter whose number is those digits, leading zeros kept. This matches the history uploader's rule for
device names (digits only, at least six of them). Nothing here names a supplier or a prefix.
"""

from __future__ import annotations

import re

_PREFIXED = re.compile(r"^[A-Za-z]{1,8}(\d{6,20})$")
_STRAY = re.compile(r"[\s'’‘`\"]")


def digits_of(text: str | None) -> str | None:
    """The meter number in a text made of 1 to 8 letters followed by 6 to 20 digits; None for any other text."""
    if not text:
        return None
    m = _PREFIXED.match(_STRAY.sub("", text))
    return m.group(1) if m else None


def meter_number(text: str) -> str:
    """The meter number a text stands for: its digits when letters stand in front of them, else the text."""
    return digits_of(text) or text
