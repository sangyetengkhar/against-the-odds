"""The forecasts of the live application, for matches of the past. app/prediction/engine.py does the work, unchanged.

What this module decides is only what the engine is given:

- the matches of the same season and competition whose result was known at the cutoff. The live application passes the
  whole season, and the engine takes what has finished and kicked off earlier. That is the same, except for matches that
  were still being played at the cutoff: in the past they already have a final score, which nobody knew then.
- the score after 90 minutes. The provider's score of a cup match includes extra time.
- without matches that were awarded, disputed or abandoned (the policy for evidence, as for every model).
- as head-to-head, every earlier meeting in the data: from 2020-21, in the six competitions. The provider of the live
  application knows older ones, so this is not exactly what the application shows.

The engine rounds its answer to whole percentages. What it had before rounding follows from the rest of its answer, and
every single forecast is checked: rounded again, it must be what the engine said.
"""

from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, time
from typing import Final

import numpy as np

from app.prediction.engine import (
    EDGE_TO_SHARE,
    MAX_TOTAL_GOALS,
    MIN_TOTAL_GOALS,
    predict_match,
    scoreline_probabilities,
    to_whole_percentages,
)
from app.prediction.types import Match as EngineMatch
from app.prediction.types import Prediction
from research.metrics import Recalibration, recalibration
from research.models import OUTCOMES, Forecast, Forecaster, Training
from research.replay import Match, Result, Season

NO_MATCHES: Final = "team-without-matches"  # the engine then has nothing but home advantage, and meetings
NO_MEETINGS: Final = "no-meetings"
NOT_CALIBRATED: Final = "not-calibrated"
MINIMUM_FOR_CALIBRATION: Final = 500


class DifferentAnswerError(RuntimeError):
    """What was worked out from the engine's answer is not what the engine said."""


def unrounded(prediction: Prediction) -> tuple[tuple[float, float, float], tuple[float, float]]:
    """The probabilities and expected goals behind an answer of the engine, before it rounded them."""
    home, away = prediction["teams"]["home"]["adjusted"], prediction["teams"]["away"]["adjusted"]
    edge = 0.0
    for factor in prediction["factors"]:  # these the engine itself rounds before it goes on
        edge += factor["contribution"]
    expected = (
        (home["goalsForPerGame"] + away["goalsAgainstPerGame"]) / 2
        + (away["goalsForPerGame"] + home["goalsAgainstPerGame"]) / 2
    )  # fmt: skip
    total = min(MAX_TOTAL_GOALS, max(MIN_TOTAL_GOALS, expected))
    share = min(0.85, max(0.15, 0.5 + EDGE_TO_SHARE * min(1, max(-1, edge))))
    goals = (total * share, total * (1 - share))
    found = scoreline_probabilities(*goals)
    probabilities = (found["home"], found["draw"], found["away"])
    said, shown = prediction["probabilities"], prediction["expectedGoals"]
    same_goals = abs(goals[0] - shown["home"]) < 0.0051 and abs(goals[1] - shown["away"]) < 0.0051
    if to_whole_percentages(probabilities) != [said["homeWin"], said["draw"], said["awayWin"]] or not same_goals:
        raise DifferentAnswerError(f"{probabilities} and {goals} do not round to {said}")
    return probabilities, goals


@dataclass(frozen=True)
class OriginalEngine:
    """Nothing is fitted: its weights were chosen by hand and stay as they are."""

    head_to_head: bool

    def fit(self, training: Training) -> Forecaster:
        return EngineForecaster(head_to_head=self.head_to_head)


class EngineForecaster:
    def __init__(self, *, head_to_head: bool) -> None:
        self._head_to_head = head_to_head
        self._season: dict[tuple[str, int], list[EngineMatch]] = {}
        self._meetings: dict[frozenset[int], list[EngineMatch]] = {}

    def start_season(self, season: Season) -> None:
        pass

    def learn(self, result: Result) -> None:
        match = engine_match(result)
        self._season.setdefault((result.competition, result.start_year), []).append(match)
        self._meetings.setdefault(frozenset((result.home_team_id, result.away_team_id)), []).append(match)

    def forecast(self, match: Match) -> Forecast:
        season = self._season.get((match.competition, match.start_year), [])
        meetings = self._meetings.get(frozenset((match.home_team_id, match.away_team_id)), [])
        target: EngineMatch = {
            "homeTeamId": match.home_team_id,
            "awayTeamId": match.away_team_id,
            "kickoffAt": match.facts.query.cutoff,
        }
        answer = predict_match(target, season, meetings if self._head_to_head else None)
        probabilities, goals = unrounded(answer)
        notes = []
        if min(answer["teams"]["home"]["matchesPlayed"], answer["teams"]["away"]["matchesPlayed"]) == 0:
            notes.append(NO_MATCHES)
        if self._head_to_head and answer["headToHead"]["meetings"] == 0:
            notes.append(NO_MEETINGS)
        return Forecast(*probabilities, goals=goals, notes=tuple(notes))


def engine_match(result: Result) -> EngineMatch:
    """A result as the application stores it. Everything learned was known before the cutoff, so the day is enough: it
    is there for the order, and no team plays twice on one."""
    return {
        "homeTeamId": result.home_team_id,
        "awayTeamId": result.away_team_id,
        "homeScore": result.home_goals,
        "awayScore": result.away_goals,
        "status": "FT",
        "kickoffAt": datetime.combine(result.kickoff_date, time(), tzinfo=UTC),
        "competition": result.competition,
    }


# ---- calibration ----


@dataclass(frozen=True)
class CalibratedEngine:
    """The engine, with its probabilities corrected by three numbers: p ** slope, times a factor for home wins and one
    for draws, and made to add up to 1 again. The slope corrects too much or too little confidence, the factors
    correct outcomes that are generally over- or underestimated.

    The numbers are fitted on the engine's forecasts for the earlier seasons. Those are real forecasts: the engine
    has no fitted parameters, so it cannot have adapted to the outcomes. This would be wrong for a model that is
    fitted on the same seasons."""

    head_to_head: bool

    def fit(self, training: Training) -> Forecaster:
        engine = EngineForecaster(head_to_head=self.head_to_head)
        given: list[tuple[float, ...]] = []
        happened: list[int] = []
        for moment in training.replay():
            for result in moment.results:
                engine.learn(result)
            for match in moment.matches:
                if (outcome := training.outcomes.get(match.fixture_id)) is not None:
                    given.append(tuple(engine.forecast(match)))
                    happened.append(OUTCOMES.index(outcome))
        return CalibratedForecaster(EngineForecaster(head_to_head=self.head_to_head), _correction(given, happened))


def _correction(given: Sequence[tuple[float, ...]], happened: Sequence[int]) -> Recalibration | None:
    """None if there is too little to fit it on. The forecasts then stay as they are and say so."""
    if len(given) < MINIMUM_FOR_CALIBRATION:
        return None
    return recalibration(np.array(given), np.array(happened))


class CalibratedForecaster:
    def __init__(self, engine: EngineForecaster, correction: Recalibration | None) -> None:
        self._engine = engine
        self.correction = correction

    def start_season(self, season: Season) -> None:
        self._engine.start_season(season)

    def learn(self, result: Result) -> None:
        self._engine.learn(result)

    def forecast(self, match: Match) -> Forecast:
        raw = self._engine.forecast(match)
        if self.correction is None:
            return replace(raw, goals=None, notes=(*raw.notes, NOT_CALIBRATED))
        # Without goals: those of the engine no longer belong to these probabilities.
        [corrected] = self.correction.apply(np.array([tuple(raw)]))
        home, draw, away = (float(p) for p in corrected)
        return Forecast(home, draw, away, notes=raw.notes)
