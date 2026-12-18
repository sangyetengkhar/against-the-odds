"""Prediction input and JavaScript's Number(), checked against vectors exported from Express's
own validators (tests/predictions_compat/vectors.json, written by generate_vectors.mjs), plus
the lock rule and LOCK_STARTED_MATCHES. No database."""

import json
import math
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from api_support import START_MS, api_settings
from express_parity import SERVER_DIR, run_node_script

from app.errors import AppError
from app.js_compat import json_number
from app.predictions.service import PredictionService
from app.predictions.validation import PredictionInput, validate_prediction

COMPAT_DIR = Path(__file__).parent / "predictions_compat"
VECTORS = json.loads((COMPAT_DIR / "vectors.json").read_text(encoding="utf-8"))


def as_express_number(number: float) -> object:
    if math.isnan(number):
        return "NaN"
    if math.isinf(number):
        return "Infinity" if number > 0 else "-Infinity"
    if number == 0 and math.copysign(1.0, number) < 0:
        return "-0"
    return int(number) if number.is_integer() else number


def parse_as_javascript(text: str) -> Any:
    # JSON.parse reads -0 as negative zero; Python's json reads the integer 0. No validator can
    # tell them apart (ranges, comparisons and the stored value are the same), so the request
    # parser keeps Python's reading; here -0 is read as JavaScript reads it to test Number().
    return json.loads(text, parse_int=lambda digits: -0.0 if digits == "-0" else int(digits))


@pytest.mark.parametrize("entry", VECTORS["numbers"], ids=lambda entry: entry["value"])
def test_json_values_convert_as_javascript_number_does(entry: dict[str, Any]) -> None:
    assert as_express_number(json_number(parse_as_javascript(entry["value"]))) == entry["number"]


def outcome(body_text: str | None, *, require_match_id: bool) -> dict[str, Any]:
    body = None if body_text is None else json.loads(body_text)
    try:
        data = validate_prediction(body, require_match_id=require_match_id)
    except AppError as error:
        return {"input": body_text, "status": error.status_code, "message": error.message, "details": error.details}
    return {"input": body_text, "result": as_body(data, require_match_id=require_match_id)}


def as_body(data: PredictionInput, *, require_match_id: bool) -> dict[str, Any]:
    """The validated values in the order Express puts them in req.body."""
    body: dict[str, Any] = {"matchId": data.match_id} if require_match_id else {}
    body |= {
        "predictedOutcome": data.predicted_outcome,
        "predictedHomeScore": data.predicted_home_score,
        "predictedAwayScore": data.predicted_away_score,
    }
    return body


@pytest.mark.parametrize("entry", VECTORS["create"], ids=lambda entry: str(entry["input"]))
def test_create_input_is_validated_as_express_validates_it(entry: dict[str, Any]) -> None:
    result = outcome(entry["input"], require_match_id=True)
    assert json.dumps(result) == json.dumps(entry)  # key order included


@pytest.mark.parametrize("entry", VECTORS["update"], ids=lambda entry: str(entry["input"]))
def test_update_input_is_validated_as_express_validates_it(entry: dict[str, Any]) -> None:
    result = outcome(entry["input"], require_match_id=False)
    assert json.dumps(result) == json.dumps(entry)


def test_validated_values_are_python_integers() -> None:
    data = validate_prediction(
        {"matchId": "1e1", "predictedOutcome": "home", "predictedHomeScore": 2.0, "predictedAwayScore": "-0"},
        require_match_id=True,
    )
    assert data == PredictionInput(10, "HOME", 2, 0)
    assert all(type(value) is int for value in (data.match_id, data.predicted_home_score, data.predicted_away_score))


def test_the_vectors_are_current() -> None:
    if not (SERVER_DIR / "node_modules").is_dir():
        pytest.skip("server/node_modules is not installed")
    completed = run_node_script(COMPAT_DIR / "generate_vectors.mjs", "--check")
    assert "vectors.json is current" in completed.stdout


# ---- The lock: LOCK_STARTED_MATCHES and the kick-off boundary ----


def match(status: str, kickoff_ms: int) -> Any:
    return {"status": status, "kickoffAt": datetime.fromtimestamp(kickoff_ms / 1000, UTC)}


@pytest.mark.parametrize(
    ("status", "kickoff_offset_ms", "locked"),
    [
        ("NS", 1, False),
        ("NS", 0, True),  # kick-off <= now
        ("NS", -1, True),
        ("TBD", 60_000, False),
        ("PST", 60_000, False),
        ("FT", 60_000, True),  # any other status: no longer scheduled
        ("1H", 60_000, True),
        ("CANC", 60_000, True),
        ("ns", 60_000, True),  # statuses are compared exactly
    ],
)
def test_a_match_locks_at_kick_off_or_when_no_longer_scheduled(
    status: str, kickoff_offset_ms: int, locked: bool
) -> None:
    service = PredictionService(object(), lock_started_matches=True, clock=lambda: START_MS)  # type: ignore[arg-type]
    assert service.is_locked(match(status, START_MS + kickoff_offset_ms)) is locked


def test_nothing_locks_when_the_setting_is_off() -> None:
    service = PredictionService(object(), lock_started_matches=False, clock=lambda: START_MS)  # type: ignore[arg-type]
    assert service.is_locked(match("FT", START_MS - 1)) is False


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, True),
        ("", True),
        ("1", True),
        ("true", True),
        ("TRUE", True),
        ("Yes", True),
        ("0", False),
        ("false", False),
        ("no", False),
        ("on", False),  # env.js's toBoolean knows only 1, true and yes
        (" true", False),
        ("y", False),
        (True, True),
        (False, False),
    ],
)
def test_lock_started_matches_is_read_as_env_js_reads_it(value: object, expected: bool) -> None:
    overrides = {} if value is None else {"lock_started_matches": value}
    assert api_settings(**overrides).lock_started_matches is expected


def test_lock_started_matches_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LOCK_STARTED_MATCHES", "")
    assert api_settings().lock_started_matches is True
    monkeypatch.setenv("LOCK_STARTED_MATCHES", "off")
    assert api_settings().lock_started_matches is False
