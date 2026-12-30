"""Elo: one number for the strength of each team, corrected after every match by how surprising the result was.

Two steps are kept apart:

- **Ratings.** The difference between two ratings, plus home advantage, gives an expected *score*: 1 for a win, a half
  for a draw. The score says nothing about draws: 0.6 can be 60% wins and no draws, or 45% wins and 30% draws. After the
  match both ratings move by the surprise times a speed.
- **Probabilities.** An ordered logistic model turns the same difference into home, draw and away. It has two numbers,
  fitted on the seasons before the scored one.

The settings (speed, home advantage and those of the extensions) are chosen from short lists by how well the forecasts
of the earlier seasons turned out. Those forecasts are made in the order of time as well: every rating in them
comes from results that were known before the match. Moving a rating after a match is no fitting.

Each extension can be switched on alone. docs/elo-evaluation.md explains them and shows what they were worth.
"""

import math
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field, replace
from datetime import date
from statistics import fmean
from typing import Any, Final

import numpy as np
from scipy.optimize import minimize  # type: ignore[import-untyped]  # SciPy has no type information

from research.metrics import Floats, Integers
from research.models import OUTCOMES, Forecast, Forecaster, Training
from research.replay import Match, Result, Season

START: Final = 1500.0  # of every team in the first season of the data. Only differences between ratings matter
SCALE: Final = 400.0  # a team this much stronger is expected to score 10 points for every 1 of the other
CUP: Final = "champions-league"
# Its rules, published before each season, put the final on a neutral ground. No other match in the data is known to be
# on one, and none is assumed to be.
NEUTRAL: Final = frozenset({(CUP, "final")})
SETTLING: Final = 10  # matches in which a new team may move faster
LARGEST_MARGIN: Final = 5  # goals; more counts as this many
ABROAD: Final = "other leagues"  # teams that are only seen in the Champions League

NO_RESULT: Final = "team-without-result"
NEUTRAL_GROUND: Final = "neutral-ground"


@dataclass(frozen=True)
class Settings:
    """The defaults of the extensions switch them off."""

    speed: float = 20.0  # rating points for a complete surprise
    home: float = 60.0  # rating points for playing at home
    # Seasons
    forget: float = 0.0  # how much of its distance to the league's mean a team loses between seasons
    promoted: float = 0.0  # how far below the teams that stayed a team enters a league
    abroad: float = 0.0  # how far below the teams of the five leagues others enter the Champions League
    settling: float = 1.0  # how much faster new teams move in their first matches
    # Margin
    margin: float = 0.0  # how much more a clear win counts: 1 + margin * ln(goals)
    # Home advantage by competition: rating points more or less than `home`
    home_in: Mapping[str, float] = field(default_factory=dict)
    # Leagues
    shared: float = 0.0  # how much of a team's surprise against another league also moves its whole league


class Ratings:
    """The ratings as they are at one moment. Used in the same way for fitting and for forecasting."""

    def __init__(self, settings: Settings, *, on_time: bool = False) -> None:
        self.settings = settings
        self._on_time = on_time
        self._started: set[tuple[str, int]] = set()
        self.of_team: dict[int, float] = {}
        self.of_league: dict[str, float] = {}
        self._league: dict[int, tuple[str, int]] = {}  # the last domestic league of a team, and its season
        self._last_season: dict[int, int] = {}
        self._settling: dict[int, int] = {}
        self._played: set[int] = set()
        self._day: date | None = None
        self._waiting: dict[str, float] = {}

    # ---- seasons ----

    def start_season(self, season: Season) -> None:
        self._end_day()
        self._started.add((season.competition, season.start_year))
        if season.competition == CUP:
            self._start_cup(season.teams, season.start_year)
        else:
            self._start_league(season)
        self._last_season.update(dict.fromkeys(season.teams, season.start_year))

    def _start_league(self, season: Season) -> None:
        for team in season.teams:
            self._league[team] = (season.competition, season.start_year)
        if season.joined is None:
            return  # the first season of the data: all start level
        stayed = {team: self.rating(team) for team in season.teams if team not in season.joined}
        mean = fmean(stayed.values()) if stayed else START
        for team, rating in stayed.items():
            self.of_team[team] = mean + (1 - self.settings.forget) * (rating - mean)
        for team in season.teams:
            if team in season.joined:
                self._enter(team, mean - self.settings.promoted, season.start_year)
                self._settling[team] = SETTLING

    def arrive(self, match: Match | Result) -> None:
        """The first evening of a Champions League season is forecast two hours before the list of its teams counts as
        known. The official variants then rate a team never seen before at START (docs/elo-evaluation.md, limits). With
        `on_time` it enters at the level that was meant."""
        teams, year = (match.home_team_id, match.away_team_id), match.start_year
        if self._on_time and match.competition == CUP and (CUP, year) not in self._started:
            waiting = tuple(team for team in teams if self._last_season.get(team) != year)
            self._start_cup(waiting, year)
            self._last_season.update(dict.fromkeys(waiting, year))

    def _start_cup(self, teams: Sequence[int], year: int) -> None:
        """Teams of the five leagues bring their rating along. The others are not seen between two of these seasons."""
        inside = [self.rating(team) for team, (_, last) in self._league.items() if last == year]
        level = (fmean(inside) if inside else START) - self.settings.abroad
        for team in teams:
            if self._league.get(team, ("", 0))[1] != year:
                if team not in self.of_team:
                    self._settling[team] = SETTLING
                self._enter(team, level, year)

    def _enter(self, team: int, level: float, year: int) -> None:
        """At the usual level of such teams. What is known of the team from before counts less with every year."""
        old = self.of_team.get(team)
        kept = 0.0 if old is None else (1 - self.settings.forget) ** (year - self._last_season.get(team, year))
        self.of_team[team] = level + kept * ((level if old is None else old) - level)

    # ---- matches ----

    def rating(self, team: int) -> float:
        return self.of_team.get(team, START)

    def league(self, team: int) -> str:
        return self._league.get(team, (ABROAD, 0))[0]

    def has_played(self, team: int) -> bool:
        return team in self._played

    def difference(self, match: Match | Result) -> float:
        """How much stronger the home team is, in rating points, with home advantage."""
        home, away = match.home_team_id, match.away_team_id
        found = self.rating(home) - self.rating(away)
        first, second = self.league(home), self.league(away)
        if first != second:
            found += self.of_league.get(first, 0.0) - self.of_league.get(second, 0.0)
        if (match.competition, match.stage) not in NEUTRAL:
            found += self.settings.home + self.settings.home_in.get(match.competition, 0.0)
        return found

    def learn(self, result: Result) -> None:
        self.arrive(result)
        if result.kickoff_date != self._day:
            self._end_day()
            self._day = result.kickoff_date
        settings, goals = self.settings, result.home_goals - result.away_goals
        scored = 1.0 if goals > 0 else 0.5 if goals == 0 else 0.0
        surprise = settings.speed * (scored - expected_score(self.difference(result)))
        if settings.margin and goals:
            surprise *= 1 + settings.margin * math.log(min(abs(goals), LARGEST_MARGIN))
        home, away = result.home_team_id, result.away_team_id
        for team, change in ((home, surprise), (away, -surprise)):
            if (left := self._settling.get(team, 0)) > 0:
                self._settling[team] = left - 1
                change *= settings.settling
            self.of_team[team] = self.rating(team) + change
            self._played.add(team)
        first, second = self.league(home), self.league(away)
        if settings.shared and first != second:
            self._waiting[first] = self._waiting.get(first, 0.0) + settings.shared * surprise
            self._waiting[second] = self._waiting.get(second, 0.0) - settings.shared * surprise

    def _end_day(self) -> None:
        """Leagues move at the end of a day, so that the order of simultaneous matches makes no difference."""
        for league, change in self._waiting.items():
            self.of_league[league] = self.of_league.get(league, 0.0) + change
        self._waiting.clear()

    def before_forecasts(self) -> None:
        self._end_day()


def expected_score(difference: float) -> float:
    return float(1 / (1 + 10 ** (-difference / SCALE)))


# ---- from a difference to probabilities ----


@dataclass(frozen=True)
class Outcomes:
    """An ordered logistic model: a win if strength plus chance exceeds a threshold, a loss below the same threshold on
    the other side, a draw in between. So draws are likeliest between equal teams, and never impossible."""

    steepness: float  # per SCALE rating points
    threshold: float

    def forecast(self, difference: float) -> tuple[float, float, float]:
        home, draw, away = self.forecasts(np.array([difference]))[0]
        return float(home), float(draw), float(away)

    def forecasts(self, differences: Floats) -> Floats:
        strength = self.steepness * differences / SCALE
        home, away = _logistic(strength - self.threshold), _logistic(-strength - self.threshold)
        found: Floats = np.stack([home, 1 - home - away, away], axis=1)
        return found


def _logistic(values: Floats) -> Floats:
    found: Floats = 1 / (1 + np.exp(-values))
    return found


def fit_outcomes(differences: Floats, outcomes: Integers) -> tuple[Outcomes, float]:
    """The two numbers under which these outcomes were most likely, and the log loss of all matches together."""
    strength = differences / SCALE
    won, lost = outcomes == 0, outcomes == 2

    def loss(values: Floats) -> tuple[float, Floats]:
        steepness, threshold = values[0], math.exp(values[1])
        home = _logistic(steepness * strength - threshold)
        away = _logistic(-steepness * strength - threshold)
        draw = 1 - home - away
        total = -float(np.log(np.where(won, home, np.where(lost, away, draw))).sum())
        # Derivatives of the logarithms for home - c and -strength - c, the two places where chance decides.
        up, down = home * (1 - home), away * (1 - away)
        by_strength = np.where(won, 1 - home, np.where(lost, -(1 - away), (down - up) / draw))
        by_threshold = np.where(won, -(1 - home), np.where(lost, -(1 - away), (up + down) / draw))
        return total, np.array([-float(by_strength @ strength), -float(by_threshold.sum()) * threshold])

    found = minimize(loss, np.array([2.0, math.log(0.6)]), jac=True, method="BFGS", options={"gtol": 1e-5})
    return Outcomes(float(found.x[0]), math.exp(float(found.x[1]))), float(found.fun)


# ---- choosing the settings ----

# Every value that is tried. They were written down before the first run and are the same in every fold.
SPEED: Final = (10.0, 15.0, 20.0, 25.0, 30.0, 40.0, 50.0)
HOME: Final = (20.0, 30.0, 40.0, 50.0, 60.0, 70.0, 80.0, 90.0, 100.0, 110.0)
FORGET: Final = (0.0, 0.1, 0.2, 0.3, 0.4, 0.5)
PROMOTED: Final = (0.0, 40.0, 80.0, 120.0, 160.0, 200.0)
FROM_ABROAD: Final = (0.0, 50.0, 100.0, 150.0, 200.0)
SETTLING_SPEED: Final = (1.0, 1.5, 2.0)
MARGIN: Final = (0.0, 0.5, 1.0, 1.5)
HOME_IN: Final = (0.0, -10.0, 10.0, -20.0, 20.0, -30.0, 30.0, -40.0, 40.0)
SHARED: Final = (0.0, 0.05, 0.1, 0.2, 0.4)
# How far home advantage is assumed to differ between competitions: a normal spread of this many points. It pulls
# the competitions towards each other unless many matches speak against it.
HOME_SPREAD: Final = 30.0
SWEEPS: Final = 10

type Step = tuple[Match | Result | Season, ...]


@dataclass(frozen=True)
class Elo:
    """The core rates teams by results alone. Each extension adds its settings to the search."""

    seasons: bool = False
    margin: bool = False
    home_by_competition: bool = False
    leagues: bool = False
    on_time: bool = False  # corrects Ratings.arrive, to measure what the deviation was worth

    def fit(self, training: Training) -> Forecaster:
        past = _Past(training, on_time=self.on_time)
        settings, outcomes, loss = past.search(self._choices(past.competitions))
        return EloForecaster(settings, outcomes, matches=past.count, loss=loss, on_time=self.on_time)

    def _choices(self, competitions: Sequence[str]) -> list[tuple[str, tuple[float, ...]]]:
        """What is searched, in this order: name of the setting and its values."""
        found: list[tuple[str, tuple[float, ...]]] = [("speed", SPEED), ("home", HOME)]
        if self.seasons:
            found += [
                ("forget", FORGET), ("promoted", PROMOTED), ("abroad", FROM_ABROAD), ("settling", SETTLING_SPEED)
            ]  # fmt: skip
        if self.margin:
            found += [("margin", MARGIN)]
        if self.home_by_competition:
            found += [(f"home_in {name}", HOME_IN) for name in competitions]
        if self.leagues:
            found += [("shared", SHARED)]
        return found


class _Past:
    """The seasons to learn from, replayed once and then used for every setting that is tried."""

    def __init__(self, training: Training, *, on_time: bool = False) -> None:
        self._on_time = on_time
        self._steps: list[Step] = []
        happened = []
        for moment in training.replay():
            labelled = tuple(match for match in moment.matches if match.fixture_id in training.outcomes)
            self._steps.append((*moment.seasons, *moment.results, *labelled))
            happened += [OUTCOMES.index(training.outcomes[match.fixture_id]) for match in labelled]
        self._outcomes = np.array(happened)
        self.count = len(happened)
        self.competitions = sorted({one.competition for step in self._steps for one in step if isinstance(one, Match)})
        self._tried: dict[str, tuple[float, Outcomes, float]] = {}

    def differences(self, settings: Settings) -> Floats:
        ratings, found = Ratings(settings, on_time=self._on_time), []
        for step in self._steps:
            for one in step:
                if isinstance(one, Result):
                    ratings.learn(one)
                elif isinstance(one, Match):
                    ratings.before_forecasts()
                    ratings.arrive(one)
                    found.append(ratings.difference(one))
                else:
                    ratings.start_season(one)
        return np.array(found)

    def _try(self, settings: Settings) -> tuple[float, Outcomes, float]:
        key = repr(settings)
        if key not in self._tried:
            outcomes, loss = fit_outcomes(self.differences(settings), self._outcomes)
            self._tried[key] = (loss + _price(settings), outcomes, loss)
        return self._tried[key]

    def search(self, choices: Sequence[tuple[str, tuple[float, ...]]]) -> tuple[Settings, Outcomes, float]:
        """Changes one setting after the other to the value with the lowest price, until none changes any more."""
        best = Settings()
        for _ in range(SWEEPS):
            before = best
            for name, values in choices:
                best = min((_changed(best, name, value) for value in values), key=lambda one: self._try(one)[0])
            if best == before:
                break
        _, outcomes, loss = self._try(best)
        return best, outcomes, loss


def _changed(settings: Settings, name: str, value: float) -> Settings:
    if name.startswith("home_in "):
        others = {key: old for key, old in settings.home_in.items() if key != name.split()[1]}
        return replace(settings, home_in=dict(sorted({**others, name.split()[1]: value}.items())) if value else others)
    changes: dict[str, Any] = {name: value}
    return replace(settings, **changes)


def _price(settings: Settings) -> float:
    """What a setting must earn, in log loss of all matches together. Each extension that is switched on costs 1, as in
    Akaike's criterion, so chance alone rarely switches one on."""
    off = Settings()
    names = ("forget", "promoted", "abroad", "settling", "margin", "shared")
    switched_on = sum(getattr(settings, name) != getattr(off, name) for name in names)
    return float(switched_on + sum((value / HOME_SPREAD) ** 2 / 2 for value in settings.home_in.values()))


# ---- forecasting ----


class EloForecaster:
    def __init__(
        self, settings: Settings, outcomes: Outcomes, *, matches: int = 0, loss: float = 0.0, on_time: bool = False
    ) -> None:
        self.ratings = Ratings(settings, on_time=on_time)
        self.outcomes = outcomes
        # What fitting found, for the ledger. Numbers only: it can be read again without this code.
        self.fitted: dict[str, Any] = {
            "settings": asdict(settings),
            "outcomes": asdict(outcomes),
            "matches": matches,
            "logLoss": loss / matches if matches else None,  # of the seasons fitted on
        }

    def start_season(self, season: Season) -> None:
        self.ratings.start_season(season)

    def learn(self, result: Result) -> None:
        self.ratings.learn(result)

    def forecast(self, match: Match) -> Forecast:
        self.ratings.before_forecasts()
        self.ratings.arrive(match)
        notes = []
        if not (self.ratings.has_played(match.home_team_id) and self.ratings.has_played(match.away_team_id)):
            notes.append(NO_RESULT)
        if (match.competition, match.stage) in NEUTRAL:
            notes.append(NEUTRAL_GROUND)
        return Forecast(*self.outcomes.forecast(self.ratings.difference(match)), notes=tuple(notes))


def from_document(document: Mapping[str, Any]) -> EloForecaster:
    """The model that `fitted` describes, without ratings yet."""
    return EloForecaster(Settings(**document["settings"]), Outcomes(**document["outcomes"]))
