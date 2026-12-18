"""JavaScript-compatible helpers for code ported from the Express backend.

The Python ports must give the same results as the JavaScript originals, including their
quirks. Python and JavaScript differ in a few places that matter here:

- Math.round rounds halves towards +infinity (2.5 -> 3, -2.5 -> -2) and can return -0;
  Python's round() rounds halves to even.
- Math.min/Math.max return NaN if either argument is NaN; Python's min/max do not.
- The regular expression class \\s and String.prototype.trim use a different set of
  whitespace characters from Python's re and str.strip.
- Bitwise operators work on 32-bit integers; Python integers are unbounded.
- new Date(value).getTime() and Date.prototype.toISOString have their own rules.

Python's built-in sum() of floats uses compensated summation (since 3.12), so ported code
adds floats in an explicit loop to match JavaScript's left-to-right additions.
"""

import math
import re
from datetime import UTC, datetime, timedelta
from typing import Final, TypeIs

# The characters matched by JavaScript's \s (WhiteSpace and LineTerminator), which is also
# what String.prototype.trim removes.
JS_WHITESPACE: Final = "".join(
    chr(code) for code in (9, 10, 11, 12, 13, 32, 160, 5760, *range(8192, 8203), 8232, 8233, 8239, 8287, 12288, 65279)
)
_JS_WHITESPACE_RUN: Final = re.compile(f"[{re.escape(JS_WHITESPACE)}]+")

UINT32_MASK: Final = 0xFFFFFFFF
_EPOCH: Final = datetime(1970, 1, 1, tzinfo=UTC)
_MAX_TIME_MS: Final = 8.64e15  # the largest time value a JavaScript Date can hold


def is_finite_number(value: object) -> TypeIs[int | float]:
    """Number.isFinite: true only for finite numbers (never for booleans, strings or None)."""
    return isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value)


def math_round(value: float) -> float:
    """Math.round: the nearest integer, halves rounded towards +infinity, keeping -0."""
    if not math.isfinite(value):
        return value
    floor = math.floor(value)
    result = float(floor + 1 if value - floor >= 0.5 else floor)
    if result == 0 and math.copysign(1.0, value) < 0:
        return -0.0  # Math.round(-0.4) and Math.round(-0) are -0
    return result


def math_max(a: float, b: float) -> float:
    """Math.max(a, b): NaN wins, and +0 is larger than -0."""
    if math.isnan(a) or math.isnan(b):
        return math.nan
    if a == b == 0:
        return a if math.copysign(1.0, a) > 0 else b
    return a if a > b else b


def math_min(a: float, b: float) -> float:
    """Math.min(a, b): NaN wins, and -0 is smaller than +0."""
    if math.isnan(a) or math.isnan(b):
        return math.nan
    if a == b == 0:
        return a if math.copysign(1.0, a) < 0 else b
    return a if a < b else b


def collapse_whitespace(text: str) -> str:
    """text.replace(/\\s+/g, ' ')"""
    return _JS_WHITESPACE_RUN.sub(" ", text)


def trim(text: str) -> str:
    """String.prototype.trim"""
    return text.strip(JS_WHITESPACE)


def template_value(value: object) -> str:
    """How a template literal shows a value, for the values the ported code interpolates."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def to_uint32(value: int) -> int:
    """value >>> 0 for an integer value."""
    return value & UINT32_MASK


def imul(a: int, b: int) -> int:
    """Math.imul, working on and returning unsigned 32-bit values (the same bits)."""
    return (to_uint32(a) * to_uint32(b)) & UINT32_MASK


def date_time_ms(value: object) -> float:
    """new Date(value).getTime() for the kinds of value the ported code receives.

    Supported: datetime objects (naive ones are treated as UTC), ISO 8601 strings, numbers
    (milliseconds) and None (which JavaScript treats as 0). Anything else, including a string
    that is not ISO 8601, gives NaN. JavaScript also parses some non-ISO date strings, and
    reads an ISO date-time without an offset as local time; neither occurs in our data,
    which always has explicit UTC timestamps.
    """
    if value is None:
        return 0.0
    if isinstance(value, bool):
        return float(value)
    if isinstance(value, int | float):
        return float(math.trunc(value)) if math.isfinite(value) and abs(value) <= _MAX_TIME_MS else math.nan
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return math.nan
    if isinstance(value, datetime):
        moment = value if value.tzinfo is not None else value.replace(tzinfo=UTC)
        return float((moment - _EPOCH) // timedelta(milliseconds=1))
    return math.nan


def to_iso_string(moment: datetime) -> str:
    """Date.prototype.toISOString for years 0 to 9999: 2025-08-16T12:00:00.000Z"""
    utc = moment.astimezone(UTC)
    # Explicit padding: strftime's %Y does not zero-pad years below 1000 on every platform.
    return (
        f"{utc.year:04d}-{utc.month:02d}-{utc.day:02d}T"
        f"{utc.hour:02d}:{utc.minute:02d}:{utc.second:02d}.{utc.microsecond // 1000:03d}Z"
    )


def truthy(value: object) -> bool:
    """JavaScript truthiness: false, 0, NaN, "", null and undefined are falsy; objects never are."""
    if value is None or value is False:
        return False
    if isinstance(value, int | float) and not isinstance(value, bool):
        return value != 0 and not math.isnan(value)
    if isinstance(value, str):
        return value != ""
    return True  # true, dicts and lists (even empty ones) are truthy


def is_integer(value: object) -> TypeIs[int | float]:
    """Number.isInteger: a finite number with no fractional part (2.0 counts; booleans do not)."""
    return is_finite_number(value) and float(value).is_integer()


def as_javascript_number(value: int | float) -> int | float:
    """The value as JavaScript would hold and serialise it: integral floats become ints (2.0 -> 2)."""
    return int(value) if isinstance(value, float) and value.is_integer() else value


_DECIMAL_LITERAL: Final = re.compile(
    r"[+-]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?"
)  # ASCII digits only, unlike \d
_RADIX_LITERALS: Final = (
    (re.compile(r"0[xX][0-9a-fA-F]+"), 16),
    (re.compile(r"0[oO][0-7]+"), 8),
    (re.compile(r"0[bB][01]+"), 2),
)


def number_from_string(text: str) -> float:
    """Number(text) for a string: trims JavaScript whitespace, "" is 0, anything invalid is NaN.

    Unlike float(), it refuses "inf", "nan" and "1_000", and accepts "Infinity" and the
    0x, 0o and 0b prefixes, as JavaScript does.
    """
    trimmed = trim(text)
    if trimmed == "":
        return 0.0
    if _DECIMAL_LITERAL.fullmatch(trimmed):
        return float(trimmed)
    if trimmed in ("Infinity", "+Infinity", "-Infinity"):
        return -math.inf if trimmed.startswith("-") else math.inf
    for pattern, base in _RADIX_LITERALS:
        if pattern.fullmatch(trimmed):
            return float(int(trimmed[2:], base))
    return math.nan


def utf16_length(text: str) -> int:
    """String#length: UTF-16 code units, so a character outside the BMP (an emoji) counts as 2."""
    return len(text) + sum(1 for character in text if ord(character) > 0xFFFF)


def as_utf16_units(text: str) -> str:
    """The text with each character outside the BMP split into its two surrogates.

    A JavaScript regular expression without the `u` flag matches UTF-16 code units: `.{2}` or
    `[^@]{2,}` sees an emoji as two characters. Matching a Python pattern against this form
    gives the same result (surrogates are neither whitespace nor any ASCII character).
    """
    if all(ord(character) <= 0xFFFF for character in text):
        return text
    units: list[str] = []
    for character in text:
        code = ord(character)
        if code > 0xFFFF:
            code -= 0x10000
            units.append(chr(0xD800 + (code >> 10)))
            units.append(chr(0xDC00 + (code & 0x3FF)))
        else:
            units.append(character)
    return "".join(units)


def json_number(value: object) -> float:
    """Number(value) for a value parsed from JSON (null, booleans, numbers, text, arrays, objects).

    As in JavaScript: null is 0, true is 1, text is read by number_from_string, an object is NaN,
    and an array is converted through its text (String([5]) is "5", String([]) is "", and any
    array of two or more items contains a comma, so it is NaN). Integers too large for a double
    become +/-Infinity, as JSON.parse would read them.
    """
    if value is None or isinstance(value, bool):
        return float(bool(value))
    if isinstance(value, int | float):
        try:
            return float(value)
        except OverflowError:
            return math.inf if value > 0 else -math.inf
    if isinstance(value, str):
        return number_from_string(value)
    if isinstance(value, list):
        if not value:
            return 0.0
        if len(value) > 1:
            return math.nan
        return _array_item_number(value[0])
    return math.nan


def _array_item_number(item: object) -> float:
    # Number(String([item])): null becomes "" (0), booleans "true"/"false" (NaN), a number keeps
    # its value (String of a number reads back exactly; -0 is written "0"), objects NaN.
    if item is None:
        return 0.0
    if isinstance(item, bool | dict):
        return math.nan
    number = json_number(item)
    return 0.0 if number == 0 else number
