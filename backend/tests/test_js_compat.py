"""Unit tests for the JavaScript-compatible helpers. Golden values from Node.js are checked in
test_golden_parity.py; these tests document the differences from plain Python."""

import math
from datetime import UTC, datetime

import pytest

from app.js_compat import (
    collapse_whitespace,
    date_time_ms,
    imul,
    is_finite_number,
    math_max,
    math_min,
    math_round,
    template_value,
    to_iso_string,
    to_uint32,
    trim,
)


def is_negative_zero(value: float) -> bool:
    return value == 0 and math.copysign(1, value) < 0


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (0.5, 1),
        (1.5, 2),
        (2.5, 3),
        (-0.5, 0),
        (-1.5, -1),
        (-2.5, -2),
        (0.49999999999999994, 0),
        (28.499999999999996, 28),
    ],
)
def test_math_round_rounds_halves_up_unlike_python(value: float, expected: int) -> None:
    assert math_round(value) == expected


def test_math_round_keeps_negative_zero() -> None:
    assert is_negative_zero(math_round(-0.4))
    assert is_negative_zero(math_round(-0.0))
    assert not is_negative_zero(math_round(0.4))
    assert math.isnan(math_round(math.nan))


def test_min_and_max_follow_javascript_for_nan_and_signed_zero() -> None:
    assert math.isnan(math_max(1, math.nan))
    assert math.isnan(math_min(math.nan, 1))
    assert not is_negative_zero(math_max(-0.0, 0.0))
    assert is_negative_zero(math_min(0.0, -0.0))
    assert math_max(-1, 2) == 2
    assert math_min(-1, 2) == -1


def test_is_finite_number_excludes_booleans_and_non_numbers() -> None:
    assert is_finite_number(0)
    assert is_finite_number(1.5)
    for value in (True, None, "1", math.nan, math.inf):
        assert not is_finite_number(value)


def test_whitespace_uses_the_javascript_character_set() -> None:
    assert collapse_whitespace("a \u00a0\u2003\ufeff\n b") == "a b"
    # Python treats U+001C as whitespace; JavaScript does not.
    assert collapse_whitespace("a\x1cb") == "a\x1cb"
    assert trim("\ufeff\u3000 a b \u2028") == "a b"
    assert trim("\x1ca\x1c") == "\x1ca\x1c"


def test_template_values_match_template_literals() -> None:
    assert [template_value(v) for v in (None, True, 3.0, 2.5, 7, "x")] == ["null", "true", "3", "2.5", "7", "x"]


def test_32_bit_arithmetic() -> None:
    assert to_uint32(-1) == 0xFFFFFFFF
    assert to_uint32(2**32 + 5) == 5
    assert imul(0xFFFFFFFF, 5) == to_uint32(-5)  # Math.imul(-1, 5) === -5
    assert imul(0x7FFFFFFF, 0x7FFFFFFF) == 1


def test_date_parsing_follows_new_date_get_time() -> None:
    assert date_time_ms("1970-01-01T00:00:01.000Z") == 1000
    assert date_time_ms("2026-08-01T17:00:00+02:00") == date_time_ms("2026-08-01T15:00:00Z")
    assert date_time_ms(datetime(2026, 8, 1, 15, tzinfo=UTC)) == date_time_ms("2026-08-01T15:00:00Z")
    assert date_time_ms("1970-01-01T00:00:00.0019Z") == 1  # whole milliseconds only
    assert date_time_ms(None) == 0  # new Date(null) is the epoch
    for invalid in ("not a date", "", object()):
        assert math.isnan(date_time_ms(invalid))


def test_iso_strings_are_zero_padded() -> None:
    assert to_iso_string(datetime(100, 8, 21, 15, tzinfo=UTC)) == "0100-08-21T15:00:00.000Z"
    assert to_iso_string(datetime(2025, 8, 16, 12, 30, 0, 999_999, tzinfo=UTC)) == "2025-08-16T12:30:00.999Z"
