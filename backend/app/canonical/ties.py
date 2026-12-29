"""Knockout ties: legs, aggregate scores and who went through, computed from the matches known at a
moment. Nothing is stored, so a second leg can never reach an analysis of the first.

A match has two outcomes and a tie a third, and a model needs to know which one it predicts:

- after 90 minutes (what a 1X2 forecast is about);
- at the end of the match, extra time included. A penalty shoot-out leaves it a draw;
- which team qualifies, which depends on both legs, the away goals rule of that season and penalties.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any, Final, LiteralString

from sqlalchemy import Connection, text

from app.canonical.availability import AVAILABLE_FACT, QueryMode, as_of_parameters
from app.canonical.fixtures import current_season_fixtures, season_fixtures_as_of

Score = tuple[int, int]


class Outcome(StrEnum):
    HOME = "home"
    DRAW = "draw"
    AWAY = "away"


class DecidedBy(StrEnum):
    NORMAL_TIME = "normal_time"  # the score, or aggregate score, after 90 minutes of the last match
    EXTRA_TIME = "extra_time"
    AWAY_GOALS = "away_goals"
    PENALTIES = "penalties"


@dataclass(frozen=True)
class Leg:
    """Scores are home first. extra_time is the score at the end of extra time, not the goals in it."""

    fixture_id: int
    home: int
    away: int
    full_time: Score | None = None  # after 90 minutes; None: not known
    extra_time: Score | None = None
    penalties: Score | None = None
    disputed: bool = False  # sources disagree on this result; see the open issue

    @property
    def outcome_after_90_minutes(self) -> Outcome | None:
        """None while sources disagree: a wrong outcome is worse than a missing one."""
        return None if self.disputed else outcome_of(self.full_time)

    @property
    def outcome(self) -> Outcome | None:
        return outcome_of(self.extra_time or self.full_time)


@dataclass(frozen=True)
class Tie:
    """`first` played at home in the first leg (or is the home side of a single match). Aggregates
    are first, then second."""

    first: int
    second: int
    legs: tuple[Leg, ...]
    legs_expected: int
    aggregate: Score | None  # of the results known so far, extra time included
    winner: int | None = None  # None: not decided yet, or see `problem`
    decided_by: DecidedBy | None = None
    problem: str | None = None  # the results contradict each other or the rules


@dataclass(frozen=True)
class TieRules:
    legs: int
    away_goals: bool


def outcome_of(score: Score | None) -> Outcome | None:
    if score is None:
        return None
    home, away = score
    return Outcome.HOME if home > away else Outcome.AWAY if away > home else Outcome.DRAW


def settle(legs: Sequence[Leg], rules: TieRules) -> Tie:
    """The state of a tie after these legs, given in the order they are played."""
    first, second = legs[0].home, legs[0].away
    known = [leg for leg in legs if leg.full_time is not None]
    aggregate = aggregate_score(known, first, extra_time=True) if known else None
    undecided = Tie(first, second, tuple(legs), rules.legs, aggregate)

    def problem(text_: str) -> Tie:
        return Tie(first, second, tuple(legs), rules.legs, aggregate, problem=text_)

    def won(score: Score, decided_by: DecidedBy) -> Tie:
        winner = first if score[0] > score[1] else second
        return Tie(first, second, tuple(legs), rules.legs, aggregate, winner, decided_by)

    if len(legs) > rules.legs or (len(legs) == 2 and (legs[1].home, legs[1].away) != (second, first)):
        return problem("the legs do not form one tie")
    if any(leg.extra_time or leg.penalties for leg in legs[: rules.legs - 1]):
        return problem("extra time before the last leg")
    if len(known) < rules.legs:
        return undecided

    last = legs[-1]
    after_90 = aggregate_score(known, first, extra_time=False)
    away_after_90 = away_goals(known, first, extra_time=False)
    level = after_90[0] == after_90[1] and not (rules.away_goals and away_after_90[0] != away_after_90[1])
    if not level:
        if last.extra_time or last.penalties:
            return problem("extra time or penalties although the tie was decided after 90 minutes")
        if after_90[0] != after_90[1]:
            return won(after_90, DecidedBy.NORMAL_TIME)
        return won(away_after_90, DecidedBy.AWAY_GOALS)
    if last.extra_time is None:
        return problem("level after 90 minutes, but no extra time")

    after_extra = aggregate_score(known, first, extra_time=True)
    away_after_extra = away_goals(known, first, extra_time=True)
    settled = after_extra[0] != after_extra[1] or (rules.away_goals and away_after_extra[0] != away_after_extra[1])
    if settled:
        if last.penalties:
            return problem("penalties although extra time decided the tie")
        if after_extra[0] != after_extra[1]:
            return won(after_extra, DecidedBy.EXTRA_TIME)
        return won(away_after_extra, DecidedBy.AWAY_GOALS)
    if last.penalties is None or last.penalties[0] == last.penalties[1]:
        return problem("level after extra time, but no winner on penalties")
    return won(_of_first(last, last.penalties, first), DecidedBy.PENALTIES)


def _of_first(leg: Leg, score: Score, first: int) -> Score:
    return score if leg.home == first else (score[1], score[0])


def _final_score(leg: Leg, *, extra_time: bool) -> Score:
    score = leg.extra_time if extra_time and leg.extra_time else leg.full_time
    assert score is not None  # noqa: S101 - callers pass only legs with a result
    return score


def aggregate_score(legs: Sequence[Leg], first: int, *, extra_time: bool) -> Score:
    """Goals of `first` and of the other team. Every leg needs a result."""
    scores = [_of_first(leg, _final_score(leg, extra_time=extra_time), first) for leg in legs]
    return sum(score[0] for score in scores), sum(score[1] for score in scores)


def away_goals(legs: Sequence[Leg], first: int, *, extra_time: bool) -> Score:
    """Goals each team scored away, extra time of the last leg included when asked."""
    goals = [0, 0]
    for leg in legs:
        goals[0 if leg.away == first else 1] += _final_score(leg, extra_time=extra_time)[1]
    return goals[0], goals[1]


# ---- the ties at a moment ----

_STAGES: Final[LiteralString] = """
    SELECT fact.id, fact.key, fact.legs, fact.away_goals_rule FROM stages fact
    JOIN seasons s ON s.id = fact.season_id JOIN competitions c ON c.id = s.competition_id
    WHERE c.key = :competition AND s.start_year = :start_year AND fact.kind = 'knockout' AND ({condition})
    ORDER BY fact.position
"""


def ties_as_of(
    connection: Connection, competition: str, start_year: int, *, as_of: datetime, mode: QueryMode
) -> dict[str, list[Tie]]:
    """Stage key -> its ties, as far as they were known at that moment. A leg appears on its match day."""
    fixtures = season_fixtures_as_of(connection, competition, start_year, as_of=as_of, mode=mode)
    return _ties(connection, competition, start_year, fixtures, AVAILABLE_FACT, as_of_parameters(as_of, mode))


def current_ties(connection: Connection, competition: str, start_year: int) -> dict[str, list[Tie]]:
    """The ties with everything known today. Never for a forecast of the past."""
    fixtures = current_season_fixtures(connection, competition, start_year)
    return _ties(connection, competition, start_year, fixtures, "TRUE", {})


def _ties(
    connection: Connection,
    competition: str,
    start_year: int,
    fixtures: Sequence[Mapping[str, Any]],
    condition: LiteralString,
    known: dict[str, Any],
) -> dict[str, list[Tie]]:
    season = {"competition": competition, "start_year": start_year} | known
    found: dict[str, list[Tie]] = {}
    for stage in connection.execute(text(_STAGES.format(condition=condition)), season):
        pairs: dict[frozenset[int], list[Leg]] = {}
        for fixture in fixtures:  # by date
            if fixture["stage_id"] == stage.id:
                leg = _leg(fixture)
                pairs.setdefault(frozenset((leg.home, leg.away)), []).append(leg)
        rules = TieRules(stage.legs, stage.away_goals_rule)
        found[stage.key] = [settle(legs, rules) for legs in pairs.values()]
    return found


def _leg(fixture: Mapping[str, Any]) -> Leg:
    def score(name: str) -> Score | None:
        home, away = fixture[f"{name}_home"], fixture[f"{name}_away"]
        return None if home is None else (home, away)

    return Leg(
        fixture["fixture_id"],
        fixture["home_team_id"],
        fixture["away_team_id"],
        score("full_time"),
        score("extra_time"),
        score("penalties"),
        fixture["disputed"],
    )
