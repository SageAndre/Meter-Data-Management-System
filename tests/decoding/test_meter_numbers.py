"""D-91: letters in front of a meter's printed number are not part of it. Made-up numbers; no database."""

from __future__ import annotations

import pytest

from mdms.meter_numbers import digits_of, meter_number


@pytest.mark.parametrize("text, digits", [
    ("ABCD270002068666", "270002068666"),
    ("abcd030001311315", "030001311315"),     # leading zeros kept, letter case ignored
    ("XY 123456", "123456"),
    ("'Q123456789", "123456789"),             # a stray spreadsheet apostrophe goes
])
def test_letters_in_front_are_left_out(text, digits):
    assert digits_of(text) == digits and meter_number(text) == digits


@pytest.mark.parametrize("text", [
    "270002068666",          # already a number
    "ABCD12345",             # fewer than six digits
    "ABCDEFGHI123456",       # more than eight letters
    "12AB345678",            # letters inside
    "123456AB",              # letters behind
    "N-123456",              # a hyphen is not a letter
    "", None,
])
def test_other_texts_are_kept(text):
    assert digits_of(text) is None
    if text:
        assert meter_number(text) == text
