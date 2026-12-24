"""Comparing Python results with golden outputs exported from the JavaScript code.

The golden files in tests/golden/ were written by generate_golden.mjs from the unchanged
Express modules (see tests/EXPRESS_RECORDINGS.md); they are never produced from the Python code.

Comparison rules:
- Key names and key order, strings (including explanation text), booleans, null and every
  integer must match exactly.
- Every value the engine rounds (probabilities, expected goals, scores, weights, edge, the
  per-game figures shown to users) must match exactly.
- Only raw, unrounded floating-point intermediates may differ, by at most
  RAW_FLOAT_RELATIVE_TOLERANCE. Each comparison names them by path (see PREDICTION_RAW).

Why a tolerance at all: Math.exp and ** in V8 and math.exp and ** in CPython come from
different math libraries, which may differ in the last bit (one ulp, about 2e-16 relative)
on some platforms. Such a difference can grow a little through the 121-cell Poisson grid and
its normalisation, but stays far below 1e-13. On the development machine every value is
bit-identical. Any change to the algorithm (a constant, a weight, a formula) changes these
values by many orders of magnitude more, so the tolerance cannot hide one.
"""

import json
import math
import re
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

GOLDEN_DIR = Path(__file__).parent / "golden"
RAW_FLOAT_RELATIVE_TOLERANCE = 1e-13

type RawPath = Callable[[str], bool]


def exact_only(path: str) -> bool:
    return False


def raw_matching(pattern: str) -> RawPath:
    """Paths (like $.teams.home.adjusted.goalsForPerGame) that hold unrounded floats."""
    compiled = re.compile(pattern)
    return lambda path: compiled.search(path) is not None


# In a prediction only the shrunk team rates are unrounded; everything else shown is rounded.
PREDICTION_RAW = raw_matching(r"\.adjusted\.\w+$")


def load_golden(name: str) -> Any:
    return json.loads((GOLDEN_DIR / name).read_text(encoding="utf-8"))


def to_json_value(value: object) -> Any:
    """The value as JSON would carry it: tuples become lists, mappings become dicts."""
    return json.loads(json.dumps(value))


def decode_number(value: object) -> float:
    """Reads a number written by exactNumber() in the generator ({"negativeZero": true} is -0)."""
    if isinstance(value, Mapping) and value.get("negativeZero") is True:
        return -0.0
    if isinstance(value, int | float) and not isinstance(value, bool):
        return value
    raise TypeError(f"not a golden number: {value!r}")


def same_float(actual: float, expected: float) -> bool:
    if actual == expected:
        return True
    return math.isclose(actual, expected, rel_tol=RAW_FLOAT_RELATIVE_TOLERANCE, abs_tol=0.0)


def differences(actual: object, expected: object, path: str = "$", raw: RawPath = exact_only) -> list[str]:
    """Every difference between `actual` and the golden `expected` value, as readable lines."""
    if isinstance(expected, dict):
        if not isinstance(actual, dict):
            return [f"{path}: expected an object, got {actual!r}"]
        if list(actual) != list(expected):
            return [f"{path}: keys {list(actual)} != {list(expected)}"]
        found: list[str] = []
        for key in expected:
            found += differences(actual[key], expected[key], f"{path}.{key}", raw)
        return found
    if isinstance(expected, list):
        if not isinstance(actual, list) or len(actual) != len(expected):
            return [f"{path}: expected a list of {len(expected)}, got {actual!r}"]
        found = []
        for index, (item, expected_item) in enumerate(zip(actual, expected, strict=True)):
            found += differences(item, expected_item, f"{path}[{index}]", raw)
        return found
    if expected is None or isinstance(expected, bool | str):
        same = actual == expected and type(actual) is type(expected)
        return [] if same else [f"{path}: {actual!r} != {expected!r}"]
    if isinstance(actual, bool) or not isinstance(actual, int | float):
        return [f"{path}: expected the number {expected!r}, got {actual!r}"]
    assert isinstance(expected, int | float)
    # JSON integers come from integral JavaScript numbers and must match exactly; so must
    # every rounded value. Only raw intermediates get the tolerance.
    if actual == expected or (raw(path) and isinstance(expected, float) and same_float(float(actual), expected)):
        return []
    return [f"{path}: {actual!r} != {expected!r}"]


def assert_matches_js(actual: object, expected: object, label: str, raw: RawPath = exact_only) -> None:
    found = differences(to_json_value(actual), expected, "$", raw)
    assert not found, f"{label}: {len(found)} difference(s) from JavaScript:\n" + "\n".join(found[:20])


def resolve_inputs(value: object, inputs: Mapping[str, Sequence[Any]]) -> Any:
    """Shared match lists are stored once in prediction_cases.json and referred to by name."""
    if isinstance(value, str) and value in inputs:
        return inputs[value]
    return value
