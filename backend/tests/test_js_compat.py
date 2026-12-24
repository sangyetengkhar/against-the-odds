"""Unit tests for the JavaScript-compatible helpers. Golden values from Node.js are checked in
test_golden_parity.py; these tests document the differences from plain Python."""

import math
from datetime import UTC, datetime

import pytest

from app.js_compat import (
    as_javascript_number,
    collapse_whitespace,
    date_time_ms,
    imul,
    is_finite_number,
    is_integer,
    math_max,
    math_min,
    math_round,
    number_from_string,
    template_value,
    to_iso_string,
    to_uint32,
    trim,
    truthy,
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


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, False),
        (False, False),
        (0, False),
        (0.0, False),
        (-0.0, False),
        (math.nan, False),
        ("", False),
        (True, True),
        (1, True),
        (-1.5, True),
        (math.inf, True),
        ("0", True),
        (" ", True),
        ({}, True),
        ([], True),
    ],
)
def test_truthy_follows_javascript(value: object, expected: bool) -> None:
    assert truthy(value) is expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (2, True),
        (2.0, True),
        (-0.0, True),
        (2.5, False),
        (math.inf, False),
        (math.nan, False),
        (True, False),
        ("2", False),
    ],
)
def test_is_integer_is_number_is_integer(value: object, expected: bool) -> None:
    assert is_integer(value) is expected


def test_as_javascript_number_writes_integral_floats_as_integers() -> None:
    assert as_javascript_number(2.0) == 2
    assert type(as_javascript_number(2.0)) is int
    assert type(as_javascript_number(2.5)) is float
    assert type(as_javascript_number(7)) is int


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("", 0.0),
        ("   ", 0.0),
        ("42", 42.0),
        (" 42 ", 42.0),
        ("\u00a042\ufeff", 42.0),  # JavaScript whitespace is trimmed
        ("-1.5e2", -150.0),
        (".5", 0.5),
        ("5.", 5.0),
        ("+7", 7.0),
        ("0x1F", 31.0),
        ("0o17", 15.0),
        ("0b101", 5.0),
        ("Infinity", math.inf),
        ("-Infinity", -math.inf),
    ],
)
def test_number_from_string_follows_javascript_number(text: str, expected: float) -> None:
    assert number_from_string(text) == expected


@pytest.mark.parametrize("text", ["abc", "1_000", "inf", "nan", "NaN", "12px", "0x", "-0x10", "1e", "1 2", "\u0661"])
def test_number_from_string_refuses_what_javascript_refuses(text: str) -> None:
    assert math.isnan(number_from_string(text))
