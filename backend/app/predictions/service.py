"""The logged-in user's predictions: a port of server/src/controllers/predictionController.js.

The order of checks is Express's, so the same request gets the same error: a create looks up
the match (404), the lock (409), then an existing prediction (409) before inserting; an update
or delete looks up the prediction (404, then 403 when it belongs to someone else) first.
Ownership is enforced again in SQL by every query that reads or changes content
(app.predictions.repository); find_prediction_by_id returns only ids and owners, never content.

The check-then-insert is not atomic, as in Express: two simultaneous creates for the same match
both pass the check, and the database's unique constraint refuses the second (23505), which the
API answers with 409 "That record already exists".
"""

from collections.abc import Callable
from typing import Final

from app.db.engine import Database
from app.errors import AppError
from app.js_compat import date_time_ms, is_integer, number_from_string
from app.matches.repository import Match, find_match_by_id
from app.predictions import repository
from app.predictions.repository import PredictionWithMatch
from app.predictions.validation import MAX_ID, PredictionInput

NOT_STARTED: Final = ("NS", "TBD", "PST")
LOCKED_MESSAGE: Final = "Predictions are locked once a match has kicked off"
DUPLICATE_MESSAGE: Final = "You already have a prediction for this match. Edit it instead"
INVALID_MATCH_ID_MESSAGE: Final = "matchId must be a positive whole number"

Clock = Callable[[], float]


class PredictionService:
    def __init__(self, database: Database, *, lock_started_matches: bool, clock: Clock) -> None:
        self._database = database
        self._lock_started_matches = lock_started_matches
        self._clock = clock

    def is_locked(self, match: Match) -> bool:
        """A match is locked once it has kicked off, or its status shows it is no longer scheduled."""
        if not self._lock_started_matches:
            return False
        not_started = match["status"] in NOT_STARTED
        return not not_started or date_time_ms(match["kickoffAt"]) <= self._clock()

    def list(self, user_id: int, match_id_text: str | None) -> list[PredictionWithMatch]:
        """All of the user's predictions, or (with ?matchId=) the one for that match, as a list."""
        if match_id_text is None:
            return repository.find_predictions_by_user(self._database, user_id)
        match_id = number_from_string(match_id_text)
        # Express checks only for a positive whole number and lets PostgreSQL refuse larger ids
        # with a 500; ids beyond the integer column's range are refused here instead (approved).
        if not is_integer(match_id) or not 1 <= match_id <= MAX_ID:
            raise AppError(400, INVALID_MATCH_ID_MESSAGE)
        prediction = repository.find_prediction_for_user_and_match(self._database, user_id, int(match_id))
        return [prediction] if prediction is not None else []

    def create(self, user_id: int, data: PredictionInput) -> tuple[int, PredictionWithMatch | None]:
        """The new prediction's id and the prediction with its match (None only if it vanished)."""
        if data.match_id is None:
            raise ValueError("a create needs the input of validate_prediction(require_match_id=True)")
        match = find_match_by_id(self._database, data.match_id)
        if match is None:
            raise AppError(404, "Match not found")
        if self.is_locked(match):
            raise AppError(409, LOCKED_MESSAGE)
        if repository.find_prediction_for_user_and_match(self._database, user_id, match["id"]) is not None:
            raise AppError(409, DUPLICATE_MESSAGE)
        new_id = repository.create_prediction(
            self._database,
            user_id=user_id,
            match_id=data.match_id,
            predicted_outcome=data.predicted_outcome,
            predicted_home_score=data.predicted_home_score,
            predicted_away_score=data.predicted_away_score,
        )
        return new_id, repository.find_prediction_with_match(self._database, new_id, user_id)

    def update(self, user_id: int, prediction_id: int, data: PredictionInput) -> PredictionWithMatch | None:
        owned = self._owned(prediction_id, user_id)
        if self._lock_started_matches:
            match = find_match_by_id(self._database, owned["matchId"])
            # Only if the match was deleted after the prediction was read (deleting a match
            # deletes its predictions). Express fails here with a TypeError: a 500 either way.
            if match is None:
                raise LookupError("the prediction's match no longer exists")
            if self.is_locked(match):
                raise AppError(409, LOCKED_MESSAGE)
        repository.update_prediction(
            self._database,
            owned["id"],
            user_id,
            predicted_outcome=data.predicted_outcome,
            predicted_home_score=data.predicted_home_score,
            predicted_away_score=data.predicted_away_score,
        )
        return repository.find_prediction_with_match(self._database, owned["id"], user_id)

    def delete(self, user_id: int, prediction_id: int) -> None:
        owned = self._owned(prediction_id, user_id)
        repository.delete_prediction(self._database, owned["id"], user_id)

    def _owned(self, prediction_id: int, user_id: int) -> repository.PredictionOwner:
        """The prediction's ids, after checking it exists (404) and is the user's own (403)."""
        prediction = repository.find_prediction_by_id(self._database, prediction_id)
        if prediction is None:
            raise AppError(404, "Prediction not found")
        if prediction["userId"] != user_id:
            raise AppError(403, "You can only manage your own predictions")
        return prediction
