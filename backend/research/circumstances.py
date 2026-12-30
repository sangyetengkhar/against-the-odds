"""What is known about the circumstances of a match: one number for each of the two teams.

Every value has three possibilities, and they are kept apart:

- a number: this is known. "No Champions League match was recorded" is a 0, and says nothing about other cups, about
  friendlies or about how tired anybody is;
- None: it cannot be told, for example because the source does not say who was in charge;
- no value at all for the match: the question does not arise, such as relegation in the Champions League.

Only what was available before the cutoff is used: the facts that come with the match, and results that were learned
earlier. assumed.py has the one exception, which is never part of these. docs/context-evaluation.md explains each.
"""

from bisect import insort
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Final

from app.canonical.eligibility import Condition, Use
from app.canonical.history import PastMatch
from research.elo import CUP, Ratings, expected_score
from research.elo import Settings as EloSettings
from research.models import Sides
from research.replay import Match, ReplayedHistory, Result, Season

# Written down before the first run and never searched.
RECENT: Final = 6  # results
RECENT_DAYS: Final = 120
NEAR: Final = (1, 4)  # days between a Champions League match and a league match
WEEK_EARLIER: Final = (8, 11)  # the same matches, seen a week later, when nobody is tired of them any more
NEW_MANAGER: Final = 45  # days in charge
FINAL_MATCHES: Final = 8
WITHIN_REACH: Final = 3  # points: one win


class Form:
    """How the results of each team turned out against what Elo expected before each match.

    A team that always does as expected has form 0, strong or weak. The expectation is that of the core rating model
    with its own fitted settings, home advantage included, and it is taken before the rating learns the result.
    """

    def __init__(self, settings: EloSettings) -> None:
        self._ratings = Ratings(settings)
        self._surprises: dict[int, list[tuple[date, int, float]]] = {}  # of each team: day, match, points share

    def start_season(self, season: Season) -> None:
        self._ratings.start_season(season)

    def learn(self, result: Result) -> None:
        self._ratings.arrive(result)
        goals = result.home_goals - result.away_goals
        scored = 1.0 if goals > 0 else 0.5 if goals == 0 else 0.0
        surprise = scored - expected_score(self._ratings.difference(result))
        for team, value in ((result.home_team_id, surprise), (result.away_team_id, -surprise)):
            insort(self._surprises.setdefault(team, []), (result.kickoff_date, result.fixture_id, value))
        self._ratings.learn(result)

    def recent(self, team: int, day: date) -> list[float]:
        """The last results of the team before this day, in any competition and also of the season before."""
        first = day - timedelta(days=RECENT_DAYS)
        return [value for when, _, value in self._surprises.get(team, []) if first <= when < day][-RECENT:]

    def of(self, team: int, day: date) -> float:
        """The mean over the last six. A match that is missing counts as one that went as expected: the fewer are known,
        the closer to 0. That is a guess in the absence of facts, so few_results() marks such forecasts."""
        return sum(self.recent(team, day)) / RECENT


@dataclass(frozen=True)
class Question:
    """What a circumstance may look at."""

    match: Match
    day: date  # of the match, where it is played
    form: Form

    @property
    def facts(self) -> ReplayedHistory:
        return self.match.facts

    @property
    def teams(self) -> tuple[int, int]:
        return self.match.home_team_id, self.match.away_team_id

    @property
    def in_a_league(self) -> bool:
        return self.match.competition != CUP

    def each(self, of: Callable[[int], float | None]) -> Sides:
        home, away = self.teams
        return of(home), of(away)


def form(question: Question) -> Sides:
    return question.each(lambda team: question.form.of(team, question.day))


# ---- the Champions League ----


def cup_before(question: Question) -> Sides | None:
    """A recorded Champions League match of the team 1 to 4 days before this league match. It is about dates only."""
    return _cup_match(question, NEAR)


def cup_week_earlier(question: Question) -> Sides | None:
    """A control: the same teams in the same weeks of the season, but seven days after such a match."""
    return _cup_match(question, WEEK_EARLIER)


def _cup_match(question: Question, days: tuple[int, int]) -> Sides | None:
    if not question.in_a_league:
        return None
    first, last = (question.day - timedelta(days=number) for number in reversed(days))

    def of(team: int) -> float | None:
        known = question.facts.team_matches(team).value
        if known is None:
            return None if question.facts.participation(team).value is None else 0.0
        cup = [one for one in known if one.competition == CUP]
        here = [one for one in cup if one.kickoff_date is not None and first <= one.kickoff_date <= last]
        if any(one.usable_for(Use.PLAYED) for one in here):
            return 1.0
        # A match that should have been played and has no result: nobody can say if the team was on the pitch.
        return None if any(Condition.CANCELLED not in one.conditions for one in here) else 0.0

    return question.each(of)


def cup_season(question: Question) -> Sides | None:
    """A control: the team takes part in this season's Champions League, near this match or not. Not known before that
    season's first match, when nobody can tell from the data who takes part."""
    if not question.in_a_league:
        return None
    announced = bool(question.facts.season_teams(CUP, question.match.start_year))

    def of(team: int) -> float | None:
        known = question.facts.participation(team).value
        if known is None or not announced:
            return None
        return float(any((one.competition, one.start_year) == (CUP, question.match.start_year) for one in known))

    return question.each(of)


# ---- managers ----


def new_manager(question: Question) -> Sides:
    """In charge for at most 45 days, by the day that the source states. None if it does not say who is in charge, or if
    a start given as a month or a year leaves it open: that is a gap in the source, not a team without a change."""

    def of(team: int) -> float | None:
        found = question.facts.manager(team).value
        if found is None:
            return None
        most, least = ((question.day - start).days for start in (found.started.earliest, found.started.latest))
        return None if least <= NEW_MANAGER < most else float(most <= NEW_MANAGER)

    return question.each(of)


def manager_unknown(question: Question) -> Sides:
    """A control: does it matter that the source has a gap? If it does, documentation is measured, not football."""
    home, away = new_manager(question)
    return float(home is None), float(away is None)


# ---- the table ----


@dataclass(frozen=True)
class Standing:
    """What can be said about going down from points alone. Goal difference and the matches that rivals still play
    against each other are left out, so nothing is called decided before it is."""

    left: int  # matches still to play, this one included
    ahead: int  # points more than the team on the last safe place; negative: fewer
    safe: bool  # cannot end in a place that leads down, whatever happens
    lost: bool  # cannot leave them any more

    @property
    def in_danger(self) -> bool:
        """This is arithmetic about the table. It does not say how anybody feels or plays."""
        return self.left <= FINAL_MATCHES and not self.safe and not self.lost and self.ahead <= WITHIN_REACH


def standings(facts: ReplayedHistory, competition: str, start_year: int, day: date) -> dict[int, Standing] | None:
    """Of every team of a domestic league. None if a result that was due is missing: the table is then not certain."""
    rules, matches = facts.league(competition, start_year), facts.season_matches(competition, start_year).value or ()
    if rules is None:
        return None
    points: Counter[int] = Counter()
    played: Counter[int] = Counter()
    for match in matches:
        if match.usable_for(Use.TABLE) and match.regular_time is not None:
            _count(match, rules.points_win, rules.points_draw, points, played)
        elif Condition.NOT_YET not in match.conditions and Condition.NO_DATE not in match.conditions:
            return None
    for decision in facts.points_decisions(competition, start_year).value or ():
        if decision.effective_on <= day:
            points[decision.team_id] += decision.points
    teams = facts.season_teams(competition, start_year)
    reachable = {team: points[team] + rules.points_win * (rules.matches - played[team]) for team in teams}
    last_safe = sorted(points[team] for team in teams)[rules.in_danger]
    return {
        team: Standing(
            rules.matches - played[team],
            points[team] - last_safe,
            sum(reachable[other] < points[team] for other in teams if other != team) >= rules.in_danger,
            sum(points[other] > reachable[team] for other in teams if other != team) >= len(teams) - rules.in_danger,
        )
        for team in teams
    }


def _count(match: PastMatch, win: int, draw: int, points: Counter[int], played: Counter[int]) -> None:
    assert match.regular_time is not None  # noqa: S101 - from the caller
    home, away = match.regular_time
    points[match.home_team_id] += win if home > away else draw if home == away else 0
    points[match.away_team_id] += win if away > home else draw if home == away else 0
    played.update((match.home_team_id, match.away_team_id))


def relegation(question: Question) -> Sides | None:
    """The team can still go down and still escape, is at most one win above the last safe place or below it, and has
    at most eight matches left. A play-off place counts as going down."""
    if not question.in_a_league:
        return None
    found = standings(question.facts, question.match.competition, question.match.start_year, question.day)
    return question.each(lambda team: None if found is None or team not in found else float(found[team].in_danger))


CIRCUMSTANCES: Final[Mapping[str, Callable[[Question], Sides | None]]] = {
    "form": form,
    "cup-before": cup_before,
    "cup-week-earlier": cup_week_earlier,
    "cup-season": cup_season,
    "new-manager": new_manager,
    "manager-unknown": manager_unknown,
    "relegation": relegation,
}


@dataclass
class Observer:
    """Goes through the seasons beside a model and answers for each match."""

    names: tuple[str, ...]
    form: Form
    known: Mapping[str, Callable[[Question], Sides | None]] = field(default_factory=lambda: CIRCUMSTANCES)

    def start_season(self, season: Season) -> None:
        self.form.start_season(season)

    def learn(self, result: Result) -> None:
        self.form.learn(result)

    def observe(self, match: Match) -> dict[str, Sides]:
        """Only the questions that arise."""
        day = match.facts.match_day(match)
        if day is None:
            return dict.fromkeys(self.names, (None, None))
        question = Question(match, day, self.form)
        return {name: sides for name in self.names if (sides := self.known[name](question)) is not None}

    def few_results(self, match: Match) -> bool:
        """Whether the form of one of the teams rests on fewer than six results."""
        day = match.facts.match_day(match)
        teams = match.home_team_id, match.away_team_id
        return day is None or any(len(self.form.recent(team, day)) < RECENT for team in teams)


def apart(sides: Sides | None) -> float | None:
    """Home minus away: what a model sees. None if one of the two is not known."""
    if sides is None:
        return None
    home, away = sides
    return None if home is None or away is None else home - away
