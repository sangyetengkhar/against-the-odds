"""Match outcomes as labels: what a model would learn to predict. No model exists yet.

This is the only place that gives a match its own outcome. What could be known before it comes from
history.py, which never returns it.

A wrong label is worse than a missing one, so a match is left out, with the reason, when

- another source contradicts the result (an open conflict),
- the result was set or confirmed by a decision, or the match was not played to the end, or
- there is no result.

Every source behind the results must allow training.
"""

from collections import defaultdict
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Final

from sqlalchemy import Connection, text

from app.canonical.eligibility import POLICY, Condition, Use, conditions
from app.canonical.fixtures import current_season_fixtures
from app.canonical.sources import Operation, require_permission
from app.canonical.ties import Outcome, current_ties, outcome_of


class Exclusion(StrEnum):
    DISPUTED = "disputed"
    NOT_DECIDED_BY_PLAY = "not_decided_by_play"
    NO_RESULT = "no_result"


@dataclass
class TrainingResults:
    usable: list[dict[str, Any]] = field(default_factory=list)
    excluded: dict[Exclusion, list[int]] = field(default_factory=lambda: defaultdict(list))  # fixture ids


_SOURCES: Final = text("""
    SELECT DISTINCT d.key FROM fixture_results r
    JOIN data_sources d ON d.id = r.source_id
    JOIN fixtures f ON f.id = r.fixture_id
    JOIN seasons s ON s.id = f.season_id
    JOIN competitions c ON c.id = s.competition_id
    WHERE r.accepted AND c.key = :competition AND s.start_year = :start_year
""")


def training_results(connection: Connection, competition: str, start_year: int) -> TrainingResults:
    """The season's results after 90 minutes that are certain enough to learn from."""
    _require_training(connection, competition, start_year)
    found = TrainingResults()
    for fixture in current_season_fixtures(connection, competition, start_year):
        reason = _exclusion(fixture)
        if reason is None:
            found.usable.append(fixture)
        else:
            found.excluded[reason].append(fixture["fixture_id"])
    return found


def _require_training(connection: Connection, competition: str, start_year: int) -> None:
    season = {"competition": competition, "start_year": start_year}
    sources = connection.execute(_SOURCES, season).scalars().all()
    if sources:  # a season without any result has nothing to allow
        require_permission(connection, Operation.TRAIN, sources)


def _exclusion(fixture: dict[str, Any]) -> Exclusion | None:
    found = conditions(fixture) & POLICY[Use.TRAINING_LABEL]
    if not found:
        return None
    if Condition.DISPUTED in found:
        return Exclusion.DISPUTED
    if found & {Condition.RULING, Condition.AWAITING_RULING, Condition.CANCELLED}:
        return Exclusion.NOT_DECIDED_BY_PLAY
    return Exclusion.NO_RESULT


@dataclass(frozen=True)
class MatchLabel:
    """Three different outcomes. None is never a draw: the outcome is not certain, or does not apply."""

    fixture_id: int
    after_90_minutes: Outcome | None
    end_of_match: Outcome | None  # extra time included; a shoot-out leaves it a draw
    qualified: int | None  # the team that went through, only on the match that decided the tie
    excluded: Exclusion | None  # why the first two are missing


def outcome_labels(connection: Connection, competition: str, start_year: int) -> dict[int, MatchLabel]:
    """The labels of a season by fixture id."""
    _require_training(connection, competition, start_year)
    winners = {
        tie.legs[-1].fixture_id: tie.winner
        for ties in current_ties(connection, competition, start_year).values()
        for tie in ties
    }
    labels = {}
    for fixture in current_season_fixtures(connection, competition, start_year):
        reason, number = _exclusion(fixture), fixture["fixture_id"]
        after_90 = None if reason else outcome_of((fixture["full_time_home"], fixture["full_time_away"]))
        extra = (
            None
            if reason or fixture["extra_time_home"] is None
            else outcome_of((fixture["extra_time_home"], fixture["extra_time_away"]))
        )
        labels[number] = MatchLabel(number, after_90, extra or after_90, winners.get(number), reason)
    return labels
