"""Prediction input: a port of validateCreatePrediction and validateUpdatePrediction in
server/src/middleware/validate.js, with the same messages, field order and conversions.

Values are converted with JavaScript's Number() (js_compat.json_number), so "1e1", [5], true
and " 2 " are read as Express reads them. A score counts as given unless it is missing, null
or "". Converted values are checked before they are used: match ids must be whole numbers from
1 to 2147483647 and scores whole numbers from 0 to 20.
"""

from dataclasses import dataclass
from typing import Final

from app.errors import AppError
from app.js_compat import is_integer, json_number
from app.predictions.repository import Outcome

INVALID_FIELDS_MESSAGE: Final = "Please fix the highlighted fields"
OUTCOMES: Final[tuple[Outcome, ...]] = ("HOME", "DRAW", "AWAY")
MAX_ID: Final = 2_147_483_647
_MISSING: Final = object()  # a field the body does not have (JavaScript's undefined)


@dataclass(frozen=True)
class PredictionInput:
    match_id: int | None  # only on create
    predicted_outcome: Outcome
    predicted_home_score: int | None
    predicted_away_score: int | None


def _whole_in_range(value: float, low: int, high: int) -> bool:
    return is_integer(value) and low <= value <= high


def _field(body: object, name: str) -> object:
    return body.get(name, _MISSING) if isinstance(body, dict) else _MISSING


def _number(value: object) -> float:
    return float("nan") if value is _MISSING else json_number(value)  # Number(undefined) is NaN


def _given(value: object) -> bool:
    return value is not _MISSING and value is not None and value != ""


def validate_prediction(body: object, *, require_match_id: bool) -> PredictionInput:
    errors: dict[str, str] = {}
    match_id: int | None = None

    if require_match_id:
        number = _number(_field(body, "matchId"))
        if not _whole_in_range(number, 1, MAX_ID):
            errors["matchId"] = "A valid match is required"
        else:
            match_id = int(number)

    raw_outcome = _field(body, "predictedOutcome")
    outcome = raw_outcome.upper() if isinstance(raw_outcome, str) else ""
    if outcome not in OUTCOMES:
        errors["predictedOutcome"] = "Choose home win, draw or away win"

    home_value, away_value = _field(body, "predictedHomeScore"), _field(body, "predictedAwayScore")
    home_score: int | None = None
    away_score: int | None = None
    if _given(home_value) or _given(away_value):
        home, away = _number(home_value), _number(away_value)
        if not _given(home_value) or not _given(away_value):
            errors["predictedScore"] = "Enter both scores or leave both empty"
        elif not _whole_in_range(home, 0, 20) or not _whole_in_range(away, 0, 20):
            errors["predictedScore"] = "Scores must be whole numbers between 0 and 20"
        elif (
            (outcome == "HOME" and home <= away)
            or (outcome == "DRAW" and home != away)
            or (outcome == "AWAY" and home >= away)
        ):
            errors["predictedScore"] = "The score does not match the outcome you picked"
        else:
            home_score, away_score = int(home), int(away)

    if errors:
        raise AppError(400, INVALID_FIELDS_MESSAGE, errors)
    return PredictionInput(match_id, outcome, home_score, away_score)  # type: ignore[arg-type]
