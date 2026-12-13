"""Database access for the `predictions` table: a port of server/src/models/predictionModel.js.

Ownership rule: every query that reads or changes a prediction's content also filters by
user_id in its SQL, so a user can never see or modify another user's predictions. The one
exception is `find_prediction_by_id`, which returns only the owner and match ids; it exists so
that Stage 4 can tell "not found" (404) from "not yours" (403), exactly as Express does, and
must only be used for that check, never to return a prediction.

Timestamps: createdAt and updatedAt are timezone-aware datetimes, but the nested `match`
object is built by PostgreSQL (json_build_object), so its kickoffAt is PostgreSQL's own text
in the session time zone (locally "2026-08-21T15:00:00-04:00"). It is returned unchanged.
"""

from datetime import datetime
from typing import Literal, TypedDict, cast

from sqlalchemy import text

from app.db.engine import Database

Outcome = Literal["HOME", "DRAW", "AWAY"]

# A prediction joined with the match it belongs to, shaped for the frontend.
PREDICTION_WITH_MATCH = """
  SELECT
    p.id,
    p.predicted_outcome    AS "predictedOutcome",
    p.predicted_home_score AS "predictedHomeScore",
    p.predicted_away_score AS "predictedAwayScore",
    p.created_at           AS "createdAt",
    p.updated_at           AS "updatedAt",
    json_build_object(
      'id', m.id,
      'externalMatchId', m.external_match_id,
      'competition', m.competition,
      'competitionLogo', m.competition_logo,
      'round', m.round,
      'homeTeam', m.home_team,
      'homeTeamLogo', m.home_team_logo,
      'awayTeam', m.away_team,
      'awayTeamLogo', m.away_team_logo,
      'kickoffAt', m.kickoff_at,
      'status', m.status,
      'homeScore', m.home_score,
      'awayScore', m.away_score
    ) AS match
  FROM predictions p
  JOIN matches m ON m.id = p.match_id"""

FIND_PREDICTIONS_BY_USER = text(
    f"{PREDICTION_WITH_MATCH} WHERE p.user_id = :user_id ORDER BY m.kickoff_at DESC, p.id DESC"
)
FIND_PREDICTION_FOR_USER_AND_MATCH = text(
    f"{PREDICTION_WITH_MATCH} WHERE p.user_id = :user_id AND p.match_id = :match_id"
)
FIND_PREDICTION_BY_ID = text('SELECT id, user_id AS "userId", match_id AS "matchId" FROM predictions WHERE id = :id')
FIND_PREDICTION_WITH_MATCH = text(f"{PREDICTION_WITH_MATCH} WHERE p.id = :id AND p.user_id = :user_id")
CREATE_PREDICTION = text("""
  INSERT INTO predictions (user_id, match_id, predicted_outcome, predicted_home_score, predicted_away_score)
  VALUES (:user_id, :match_id, :predicted_outcome, :predicted_home_score, :predicted_away_score)
  RETURNING id""")
UPDATE_PREDICTION = text("""
  UPDATE predictions
  SET predicted_outcome = :predicted_outcome, predicted_home_score = :predicted_home_score,
      predicted_away_score = :predicted_away_score, updated_at = NOW()
  WHERE id = :id AND user_id = :user_id""")
DELETE_PREDICTION = text("DELETE FROM predictions WHERE id = :id AND user_id = :user_id")


class PredictionMatch(TypedDict):
    """The nested match, as PostgreSQL's json_build_object writes it (kickoffAt is text)."""

    id: int
    externalMatchId: int
    competition: str
    competitionLogo: str | None
    round: str | None
    homeTeam: str
    homeTeamLogo: str | None
    awayTeam: str
    awayTeamLogo: str | None
    kickoffAt: str
    status: str
    homeScore: int | None
    awayScore: int | None


class PredictionWithMatch(TypedDict):
    id: int
    predictedOutcome: Outcome
    predictedHomeScore: int | None
    predictedAwayScore: int | None
    createdAt: datetime
    updatedAt: datetime
    match: PredictionMatch


class PredictionOwner(TypedDict):
    """Only what the ownership check needs: no prediction content."""

    id: int
    userId: int
    matchId: int


def find_predictions_by_user(database: Database, user_id: int) -> list[PredictionWithMatch]:
    """The user's predictions, latest kickoff first, then newest prediction first."""
    with database.connect() as connection:
        rows = connection.execute(FIND_PREDICTIONS_BY_USER, {"user_id": user_id}).mappings()
        return [cast(PredictionWithMatch, dict(row)) for row in rows]


def find_prediction_for_user_and_match(database: Database, user_id: int, match_id: int) -> PredictionWithMatch | None:
    with database.connect() as connection:
        row = (
            connection.execute(FIND_PREDICTION_FOR_USER_AND_MATCH, {"user_id": user_id, "match_id": match_id})
            .mappings()
            .first()
        )
    return cast(PredictionWithMatch, dict(row)) if row is not None else None


def find_prediction_by_id(database: Database, prediction_id: int) -> PredictionOwner | None:
    """Not filtered by user: only for the ownership check (404 vs 403). See the module docstring."""
    with database.connect() as connection:
        row = connection.execute(FIND_PREDICTION_BY_ID, {"id": prediction_id}).mappings().first()
    return cast(PredictionOwner, dict(row)) if row is not None else None


def find_prediction_with_match(database: Database, prediction_id: int, user_id: int) -> PredictionWithMatch | None:
    with database.connect() as connection:
        row = (
            connection.execute(FIND_PREDICTION_WITH_MATCH, {"id": prediction_id, "user_id": user_id}).mappings().first()
        )
    return cast(PredictionWithMatch, dict(row)) if row is not None else None


def create_prediction(
    database: Database,
    *,
    user_id: int,
    match_id: int,
    predicted_outcome: Outcome,
    predicted_home_score: int | None = None,
    predicted_away_score: int | None = None,
) -> int:
    """Inserts a prediction and returns its id. A second prediction for the same match raises (23505)."""
    with database.transaction() as connection:
        new_id = connection.execute(
            CREATE_PREDICTION,
            {
                "user_id": user_id,
                "match_id": match_id,
                "predicted_outcome": predicted_outcome,
                "predicted_home_score": predicted_home_score,
                "predicted_away_score": predicted_away_score,
            },
        ).scalar_one()
    return cast(int, new_id)


def update_prediction(
    database: Database,
    prediction_id: int,
    user_id: int,
    *,
    predicted_outcome: Outcome,
    predicted_home_score: int | None = None,
    predicted_away_score: int | None = None,
) -> bool:
    """Updates the user's own prediction. False if it does not exist or belongs to someone else."""
    with database.transaction() as connection:
        result = connection.execute(
            UPDATE_PREDICTION,
            {
                "predicted_outcome": predicted_outcome,
                "predicted_home_score": predicted_home_score,
                "predicted_away_score": predicted_away_score,
                "id": prediction_id,
                "user_id": user_id,
            },
        )
        return result.rowcount > 0


def delete_prediction(database: Database, prediction_id: int, user_id: int) -> bool:
    """Deletes the user's own prediction. False if it does not exist or belongs to someone else."""
    with database.transaction() as connection:
        return connection.execute(DELETE_PREDICTION, {"id": prediction_id, "user_id": user_id}).rowcount > 0
