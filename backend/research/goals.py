"""Goal models: how many goals each team is expected to score, and from that every score and the outcome.

For a match in competition c, with x = 1 or 0 on neutral ground:

    middle = average + rate[c] + (openness[home team] + openness[away team]) / 2
    apart  = home * x + strength[home team] - strength[away team]
    log(goals of the home team) = middle + apart / 2
    log(goals of the away team) = middle - apart / 2

A team's attack is (openness + strength) / 2 and its defence (strength - openness) / 2. So "one strength" is the same
model without openness, and the question whether attack and defence are worth separating is whether openness is.

**Fitting.** Before the first forecast of each day (UTC) all numbers are fitted again to every result known by then: the
most probable values under independent Poisson goals, where a match counts half as much after every half-life, and each
number is assumed to lie near a middle value (a normal distribution). For a team that middle is 0, or lower if it has
just joined its league or comes from another one. This makes the answer unique (only differences between teams matter
to the goals), keeps teams with few matches near the usual, and lets one whose matches are old return there.

**Settings** (how far teams differ, the half-life, how much lower teams enter) are chosen from short lists by the
forecasts for the seasons before the scored one, made in the order of time. docs/goal-model-evaluation.md explains
every choice.
"""

import math
import os
from collections.abc import Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, dataclass, replace
from datetime import date
from typing import Any, Final, Self

import numpy as np
from numpy.typing import NDArray
from scipy.linalg import cho_factor, cho_solve  # type: ignore[import-untyped]  # SciPy has no type information
from scipy.optimize import minimize_scalar  # type: ignore[import-untyped]

from research.elo import CUP, NEUTRAL, NEUTRAL_GROUND, NO_RESULT
from research.metrics import Floats, log_losses
from research.models import OUTCOMES, Forecast, Forecaster, Training
from research.protocol import WARM_UP
from research.replay import Match, Result, Season
from research.scorelines import FEWEST_EXPECTED, MOST_EXPECTED, RHO, correction, outcomes, score_losses

FIT_FAILED: Final = "fit-failed"  # the numbers of the last successful fit were used
OUT_OF_RANGE: Final = "goals-out-of-range"

# The middle and the spread that are assumed for what all matches share. Thousands of matches decide it, so the values
# matter only in the first weeks of the data.
AVERAGE: Final = (math.log(1.35), 1.0)  # goals per team
HOME: Final = (0.0, 1.0)
RATE_SPREAD: Final = 0.1  # how far competitions differ: about 10% more or fewer goals

# Newton's method. The problem has exactly one solution, and the fit of the day before is a good start.
MOST_STEPS: Final = 50
SMALL_STEP: Final = 1e-6  # the error left after a step of this size is about its square
_DECIMALS: Final = 10  # of expected goals: differences between computers are far smaller, so forecasts are the same


@dataclass(frozen=True)
class Settings:
    """The defaults switch everything off that concerns teams."""

    strength: float = 0.0  # how far teams differ (standard deviation); 0: all are the same
    half_life: float | None = None  # days; None: old matches count as much as new ones
    promoted: float = 0.0  # how much weaker a team is assumed to be that has just joined its league
    abroad: float = 0.0  # the same for teams that are only seen in the Champions League
    openness: float = 0.0  # how far teams differ in the number of goals at both ends; 0: one strength
    # What an ablation leaves out
    home: bool = True
    rates: bool = True  # each competition has its own number of goals
    cup: bool = True  # results of the Champions League count, the only ones that link leagues


class Strengths:
    """What is known of all teams at one moment. Used in the same way for fitting and for forecasting."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.refits = self.failed = self.most_steps = 0
        self.last_failed = False
        self._members: dict[tuple[str, int], frozenset[int]] = {}
        self._league_year: dict[int, int] = {}
        self._level: dict[int, float] = {}
        self._slot: dict[int, int] = {}
        self._competition: dict[str, int] = {}
        self._played: set[int] = set()
        self._count = 0
        self._whole = np.zeros((1024, 7), dtype=np.int64)  # home, away, competition, day, goals, goals, at home?
        self._day: date | None = None
        self._shared = np.array([AVERAGE[0], HOME[0], HOME[0]])
        self._rates, self._deviation, self._openness = np.zeros(0), np.zeros(0), np.zeros(0)
        self._levels = np.zeros(0)

    # ---- who plays where ----

    def start_season(self, season: Season) -> None:
        for team in season.teams:
            self._place(team, season.competition, season.start_year, season.joined)
        self._members[season.competition, season.start_year] = frozenset(season.teams)

    def _place(self, team: int, competition: str, year: int, joined: frozenset[int] | None) -> None:
        """The level that is assumed for a team before anything is known of it, or when that is long ago."""
        if competition != CUP:
            new = joined is not None and team in joined
            self._league_year[team] = year
            self._level[team] = -self.settings.promoted if new else 0.0
        elif self._league_year.get(team) != year:
            self._level[team] = -self.settings.abroad

    def _arrive(self, match: Match | Result) -> None:
        """The first matches of a season can come before the list of its teams counts as known. The two teams of a match
        are known, so they are placed by the same rules."""
        season = (match.competition, match.start_year)
        if season in self._members:
            return
        before = self._members.get((match.competition, match.start_year - 1))
        for team in (match.home_team_id, match.away_team_id):
            old = self._level.get(team)
            self._place(team, *season, None if before is None else frozenset({team}) - before)
            if self._level.get(team) != old:
                self._day = None  # what was fitted today assumed something else

    # ---- results ----

    def learn(self, result: Result) -> None:
        self._arrive(result)
        self._played |= {result.home_team_id, result.away_team_id}
        if result.competition == CUP and not self.settings.cup:
            return
        if self._count == len(self._whole):
            self._whole = np.concatenate([self._whole, np.zeros_like(self._whole)])
        home, away = (self._slot.setdefault(t, len(self._slot)) for t in (result.home_team_id, result.away_team_id))
        where = self._competition.setdefault(result.competition, len(self._competition))
        neutral = (result.competition, result.stage) in NEUTRAL
        at_home = 0 if neutral else 2 if result.start_year == WARM_UP else 1
        self._whole[self._count] = (
            home, away, where, result.kickoff_date.toordinal(), result.home_goals, result.away_goals, at_home
        )  # fmt: skip
        self._count += 1

    def has_played(self, team: int) -> bool:
        return team in self._played

    # ---- fitting ----

    def before_forecast(self, match: Match, day: date) -> None:
        self._arrive(match)
        if day != self._day:
            self._day = day
            self.fit(day)

    def fit(self, day: date) -> None:
        """All numbers again, from the results known so far. If that fails, the old ones stay."""
        teams, places = len(self._slot), len(self._competition)
        self._deviation = _longer(self._deviation, teams)
        self._openness = _longer(self._openness, teams)
        self._rates = _longer(self._rates, places)
        levels = np.array([self._level.get(team, 0.0) for team in self._slot])
        problem = Problem(self._whole[: self._count], day.toordinal(), levels, places, self.settings)
        start = problem.join(self._shared, self._rates, self._deviation, self._openness)
        found, steps = problem.solve(start)
        self.refits += 1
        self.most_steps = max(self.most_steps, steps)
        self.last_failed = found is None
        if found is None:
            self.failed += 1
            return
        self._shared, self._rates, self._deviation, self._openness = problem.split(found)
        self._levels = levels

    # ---- forecasting ----

    def strength(self, team: int) -> float:
        slot = self._slot.get(team)
        if slot is None or slot >= len(self._levels):
            return self._level.get(team, 0.0)
        return float(self._levels[slot] + self._deviation[slot])

    def openness(self, team: int) -> float:
        slot = self._slot.get(team)
        return 0.0 if slot is None or slot >= len(self._levels) else float(self._openness[slot])

    def goals(self, match: Match) -> tuple[float, float]:
        """Expected goals of the home and of the away team."""
        home, away = match.home_team_id, match.away_team_id
        place = self._competition.get(match.competition)
        middle = float(self._shared[0]) + (0.0 if place is None or place >= len(self._rates) else self._rates[place])
        middle += (self.openness(home) + self.openness(away)) / 2
        apart = self.strength(home) - self.strength(away)
        if (match.competition, match.stage) not in NEUTRAL:
            apart += float(self._shared[1])
        return math.exp(middle + apart / 2), math.exp(middle - apart / 2)

    def shared(self) -> dict[str, Any]:
        """The numbers that all matches have in common, for reports."""
        return {
            "average": math.exp(self._shared[0]),
            "home": float(self._shared[1]),
            "rates": {name: float(self._rates[i]) for name, i in self._competition.items() if i < len(self._rates)},
        }


def _longer(values: Floats, size: int) -> Floats:
    return np.concatenate([values, np.zeros(size - len(values))])


class Problem:
    """One fit: the results with their weights, and the penalty for numbers far from their middle."""

    def __init__(self, results: NDArray[np.int64], today: int, levels: Floats, places: int, settings: Settings) -> None:
        self.home, self.away, self.place, days, first, second, at_home = results.T
        self.teams, self.places = len(levels), places
        self.with_strength, self.with_openness = settings.strength > 0, settings.openness > 0
        self.weights = (
            np.ones(len(results)) if settings.half_life is None else 0.5 ** ((today - days) / settings.half_life)
        )
        self.total, self.lead = (first + second).astype(float), (first - second).astype(float)
        self.head_start = levels[self.home] - levels[self.away] if self.teams else np.zeros(0)
        # What all matches share: the columns of the middle and of the distance between the teams.
        rates = np.zeros((len(results), places))
        rates[np.arange(len(results)), self.place] = settings.rates
        self.middle = np.concatenate([np.ones((len(results), 1)), rates], axis=1)
        self.apart = np.stack([at_home == 1, at_home == 2], axis=1).astype(float) * settings.home
        self.size = 1 + 2 + places
        precision = [np.array([AVERAGE[1], HOME[1], HOME[1]]) ** -2.0, np.full(places, RATE_SPREAD**-2)]
        if self.with_strength:
            precision.append(np.full(self.teams, settings.strength**-2))
        if self.with_openness:
            precision.append(np.full(self.teams, settings.openness**-2))
        self.precision = np.concatenate(precision)
        self.centre = np.zeros(len(self.precision))
        self.centre[:3] = AVERAGE[0], HOME[0], HOME[0]
        self._pair = self.home * self.teams + self.away

    # The order of all numbers: average, home advantage twice, rates, then strengths and openness of the teams.

    def join(self, shared: Floats, rates: Floats, strength: Floats, openness: Floats) -> Floats:
        parts = [shared, rates]
        if self.with_strength:
            parts.append(strength)
        if self.with_openness:
            parts.append(openness)
        return np.concatenate(parts)

    def split(self, values: Floats) -> tuple[Floats, Floats, Floats, Floats]:
        shared, rates = values[:3], values[3 : self.size]
        rest, nothing = values[self.size :], np.zeros(self.teams)
        strength = rest[: self.teams] if self.with_strength else nothing
        return shared, rates, strength, rest[-self.teams :] if self.with_openness and self.teams else nothing

    def expected(self, values: Floats) -> tuple[Floats, Floats, Floats, Floats]:
        """The middle and the distance of the logarithms, and the expected goals."""
        shared, rates, strength, openness = self.split(values)
        middle = self.middle @ np.concatenate([shared[:1], rates])
        apart = self.apart @ shared[1:] + self.head_start
        if self.with_strength:
            apart = apart + strength[self.home] - strength[self.away]
        if self.with_openness:
            middle = middle + (openness[self.home] + openness[self.away]) / 2
        with np.errstate(over="ignore"):  # a step too far is noticed and halved
            return middle, apart, np.exp(middle + apart / 2), np.exp(middle - apart / 2)

    def value(self, values: Floats) -> float:
        """What is to be as large as possible: the logarithm of the probability, without what does not depend on the
        numbers."""
        middle, apart, home, away = self.expected(values)
        with np.errstate(invalid="ignore"):
            fits = self.weights @ (self.total * middle + self.lead * apart / 2 - home - away)
        return float(fits - self.precision @ (values - self.centre) ** 2 / 2)

    def gradient(self, values: Floats) -> Floats:
        return self._derivatives(values)[0]

    def _derivatives(self, values: Floats) -> tuple[Floats, Floats]:
        """The gradient, and minus the second derivatives."""
        _, _, home, away = self.expected(values)
        both, lead = self.weights * (home + away), self.weights * (home - away) / 2
        by_middle = self.weights * self.total - both
        by_apart = self.weights * self.lead / 2 - lead
        shared = np.concatenate([[by_middle.sum()], self.apart.T @ by_apart, self.middle[:, 1:].T @ by_middle])
        gradient, matrix = [shared], np.zeros((len(values), len(values)))
        # Columns of the shared numbers in the order of `values`, and which of them belong to the distance
        columns = np.concatenate([self.middle[:, :1], self.apart, self.middle[:, 1:]], axis=1)
        distance = np.zeros(self.size, dtype=bool)
        distance[1:3] = True
        inner = np.where(distance, columns * both[:, None] / 4, columns * lead[:, None])  # with the distance
        outer = np.where(distance, columns * lead[:, None], columns * both[:, None])  # with the middle
        matrix[: self.size, : self.size] = np.where(distance, inner.T @ columns, outer.T @ columns)
        at = self.size
        if self.with_strength:
            gradient.append(self._sum(by_apart, by_apart, minus=True))
            strengths = slice(at, at + self.teams)
            matrix[strengths, strengths] = self._between(both / 4, both / 4, -both / 4, -both / 4)
            self._set(matrix, strengths, [self._sum(one, one, minus=True) for one in inner.T])
            at += self.teams
        if self.with_openness:
            gradient.append(self._sum(by_middle / 2, by_middle / 2))
            opennesses = slice(at, at + self.teams)
            matrix[opennesses, opennesses] = self._between(both / 4, both / 4, both / 4, both / 4)
            self._set(matrix, opennesses, [self._sum(one / 2, one / 2) for one in outer.T])
            if self.with_strength:
                cross = self._between(lead / 2, -lead / 2, lead / 2, -lead / 2)
                matrix[strengths, opennesses], matrix[opennesses, strengths] = cross, cross.T
        matrix[np.diag_indices(len(values))] += self.precision
        return np.concatenate(gradient) - self.precision * (values - self.centre), matrix

    def _sum(self, home: Floats, away: Floats, *, minus: bool = False) -> Floats:
        """For each team: what its home matches give, and its away matches."""
        first = np.bincount(self.home, home, self.teams)
        second = np.bincount(self.away, away, self.teams)
        found: Floats = first - second if minus else first + second
        return found

    def _between(self, home: Floats, away: Floats, across: Floats, back: Floats) -> Floats:
        """Teams by teams: home with home, away with away, home (row) with away (column), and away with home."""
        shape, size = (self.teams, self.teams), self.teams**2
        found: Floats = (
            np.bincount(self._pair, across, size).reshape(shape) + np.bincount(self._pair, back, size).reshape(shape).T
        )
        found[np.diag_indices(self.teams)] += self._sum(home, away)
        return found

    def _set(self, matrix: Floats, teams: slice, rows: list[Floats]) -> None:
        block = np.stack(rows)
        matrix[: self.size, teams], matrix[teams, : self.size] = block, block.T

    def solve(self, start: Floats) -> tuple[Floats | None, int]:
        """Newton's method with steps halved until they help. None if it does not arrive, and the number of steps."""
        values, reached = start, self.value(start)
        if not math.isfinite(reached):
            values = self.centre.copy()
            reached = self.value(values)
        for number in range(1, MOST_STEPS + 1):
            gradient, matrix = self._derivatives(values)
            try:
                step = cho_solve(cho_factor(matrix, check_finite=False), gradient, check_finite=False)
            except np.linalg.LinAlgError:
                return None, number
            if not np.isfinite(step).all():
                return None, number
            for _ in range(MOST_STEPS):
                after = self.value(values + step)
                if after >= reached - 1e-9 * (1 + abs(reached)):
                    break
                step = step / 2
            else:
                return None, number
            values, reached = values + step, after
            if np.abs(step).max() < SMALL_STEP:
                return values, number
        return None, MOST_STEPS


# ---- choosing the settings ----

# Every value that is tried. They were written down before the first run and are the same in every fold.
STRENGTH: Final = (0.2, 0.3, 0.4, 0.5, 0.6, 0.8)
HALF_LIFE: Final = (180.0, 270.0, 365.0, 540.0, 730.0, 1095.0)
PROMOTED: Final = (0.0, 0.15, 0.3, 0.45, 0.6)
FROM_ABROAD: Final = (0.0, 0.2, 0.4, 0.6)
OPENNESS: Final = (0.0, 0.1, 0.2, 0.3, 0.4)
SWEEPS: Final = 10
_ENOUGH_FOR_PROCESSES: Final = 1000  # matches; for fewer, starting processes takes longer than the search


type Step = tuple[Season | Result | Match, ...]


@dataclass(frozen=True)
class Tried:
    """What one combination of settings gave for the seasons to learn from."""

    goals: Floats  # expected, home and away, for each match
    outcome_loss: float  # of all matches together
    score_loss: float
    refits: int
    failed: int
    most_steps: int


class Past:
    """The seasons to learn from, replayed once and then used for every setting that is tried."""

    def __init__(self, training: Training) -> None:
        self._steps: list[tuple[date, Step]] = []
        happened, scores = [], []
        for moment in training.replay():
            labelled = tuple(
                replace(match, facts=None)  # type: ignore[arg-type]  # not needed here, and only good for one moment
                for match in moment.matches
                if match.fixture_id in training.outcomes
            )
            self._steps.append((moment.cutoff.date(), (*moment.seasons, *moment.results, *labelled)))
            happened += [OUTCOMES.index(training.outcomes[match.fixture_id]) for match in labelled]
            scores += [training.scores[match.fixture_id] for match in labelled]
        self.outcomes, self.scores = np.array(happened), np.array(scores)
        self.count = len(happened)
        self._tried: dict[str, Tried] = {}
        self._pool: ProcessPoolExecutor | None = None

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        if self._pool is not None:
            self._pool.shutdown()
            self._pool = None

    def __getstate__(self) -> dict[str, Any]:
        """For the other processes: the matches, not what was tried."""
        return {**self.__dict__, "_tried": {}, "_pool": None}

    def play(self, settings: Settings) -> Tried:
        strengths, found = Strengths(settings), []
        for day, step in self._steps:
            for one in step:
                if isinstance(one, Result):
                    strengths.learn(one)
                elif isinstance(one, Match):
                    strengths.before_forecast(one, day)
                    found.append(strengths.goals(one))
                else:
                    strengths.start_season(one)
        goals = usable_goals(np.array(found))
        home, away = goals[:, 0], goals[:, 1]
        return Tried(
            goals,
            float(log_losses(outcomes(home, away), self.outcomes).sum()),
            float(score_losses(home, away, self.scores).sum()),
            strengths.refits, strengths.failed, strengths.most_steps,
        )  # fmt: skip

    def try_all(self, settings: Sequence[Settings]) -> list[Tried]:
        new = [one for one in dict.fromkeys(settings_key(one) for one in settings) if one not in self._tried]
        by_key = {settings_key(one): one for one in settings}
        if len(new) > 1 and self.count >= _ENOUGH_FOR_PROCESSES:
            results = self._in_processes([by_key[key] for key in new])
        else:
            results = [self.play(by_key[key]) for key in new]
        self._tried.update(zip(new, results, strict=True))
        return [self._tried[settings_key(one)] for one in settings]

    def _in_processes(self, settings: Sequence[Settings]) -> list[Tried]:
        """Side by side. Starting processes takes seconds, so the same ones work until the search is over."""
        if self._pool is None:
            workers = max((os.cpu_count() or 2) - 2, 1)
            self._pool = ProcessPoolExecutor(workers, initializer=_share, initargs=(self,))
        return list(self._pool.map(_play_shared, settings))

    def search(
        self, start: Settings, choices: Mapping[str, Sequence[Any]], *, by_score: bool = False
    ) -> tuple[Settings, dict[str, dict[str, float]]]:
        """Changes one setting after the other to the value with the lowest price, until none changes any more. Also
        what every value of each setting costs beside the others that were chosen, per match."""

        def prices(settings: Sequence[Settings]) -> list[float]:
            return [
                (tried.score_loss if by_score else tried.outcome_loss) + _price(one)
                for one, tried in zip(settings, self.try_all(settings), strict=True)
            ]

        best = start
        for _ in range(SWEEPS):
            before = best
            for name, values in choices.items():
                ways = [replace(best, **{name: value}) for value in values]
                found = prices(ways)
                best = ways[found.index(min(found))]
            if best == before:
                break
        around = {}
        for name, values in choices.items():
            ways = [replace(best, **{name: value}) for value in values]
            around[name] = {
                str(value): round(price / self.count, 6) for value, price in zip(values, prices(ways), strict=True)
            }
        return best, around

    def low_scores(self, goals: Floats) -> float:
        """rho under which the scores of these seasons were most likely, with the goals expected at the time."""
        found = minimize_scalar(
            lambda rho: -float(np.log(correction(goals[:, 0], goals[:, 1], self.scores, rho)).sum()),
            bounds=RHO, method="bounded", options={"xatol": 1e-7},
        )  # fmt: skip
        return round(float(found.x), 6)


def settings_key(settings: Settings) -> str:
    return repr(settings)


def usable_goals(goals: Floats) -> Floats:
    found: Floats = np.round(np.clip(goals, FEWEST_EXPECTED, MOST_EXPECTED), _DECIMALS)
    return found


def _price(settings: Settings) -> float:
    """Each part that is switched on costs 1 in the log loss of all matches together (Akaike's criterion), so that
    chance alone rarely switches one on. The spread of the strengths and the half-life have no off."""
    return float((settings.promoted != 0) + (settings.abroad != 0) + (settings.openness != 0))


_shared_past: Past | None = None  # in the other processes only


def _share(past: Past) -> None:
    global _shared_past  # the only way to give a process something once
    _shared_past = past


def _play_shared(settings: Settings) -> Tried:
    if _shared_past is None:
        raise RuntimeError("this process has no past")
    return _shared_past.play(settings)


# ---- the model ----


@dataclass(frozen=True)
class GoalModel:
    """Without any part, only competitions and home advantage differ. Each part adds its settings to the search."""

    strength: bool = False
    decay: bool = False
    seasons: bool = False
    attack_and_defence: bool = False
    low_scores: bool = False  # the correction of Dixon and Coles
    # For ablations
    home: bool = True
    rates: bool = True
    cup: bool = True

    def __post_init__(self) -> None:
        if not self.strength and (self.decay or self.seasons or self.attack_and_defence):
            raise ValueError("these parts are about teams, so they need strengths")

    def fit(self, training: Training) -> Forecaster:
        settings = Settings(home=self.home, rates=self.rates, cup=self.cup)
        choices: dict[str, Sequence[Any]] = {}
        if self.strength:
            settings, choices["strength"] = replace(settings, strength=STRENGTH[2]), STRENGTH
        if self.decay:
            settings, choices["half_life"] = replace(settings, half_life=HALF_LIFE[2]), HALF_LIFE
        if self.seasons:
            choices |= {"promoted": PROMOTED, "abroad": FROM_ABROAD}
        with Past(training) as past:
            # First what decides who wins, by the outcomes. Then what decides how many goals fall, by the scores.
            settings, around = past.search(settings, choices)
            if self.attack_and_defence:
                settings, more = past.search(settings, {"openness": OPENNESS}, by_score=True)
                around |= more
            [tried] = past.try_all([settings])
        rho = past.low_scores(tried.goals) if self.low_scores else 0.0
        return GoalForecaster(settings, rho, fitted_on(past, tried, rho, around))


def fitted_on(past: Past, tried: Tried, rho: float, around: Mapping[str, Any]) -> dict[str, Any]:
    home, away = tried.goals[:, 0], tried.goals[:, 1]
    return {
        "matches": past.count,
        "logLoss": float(log_losses(outcomes(home, away, rho), past.outcomes).mean()),  # of the seasons fitted on
        "scoreLogLoss": float(score_losses(home, away, past.scores, rho).mean()),
        "refits": tried.refits, "failedRefits": tried.failed, "mostSteps": tried.most_steps,
        "around": dict(around),
    }  # fmt: skip


class GoalForecaster:
    def __init__(self, settings: Settings, rho: float, about: Mapping[str, Any] | None = None) -> None:
        self.strengths = Strengths(settings)
        self.rho = rho
        # What fitting found, for the ledger. The strengths themselves follow from the results.
        self.fitted: dict[str, Any] = {"settings": asdict(settings), "rho": rho, **(about or {})}

    def start_season(self, season: Season) -> None:
        self.strengths.start_season(season)

    def learn(self, result: Result) -> None:
        self.strengths.learn(result)

    def forecast(self, match: Match) -> Forecast:
        self.strengths.before_forecast(match, match.facts.query.cutoff.date())
        raw = np.array([self.strengths.goals(match)])
        goals, notes = usable_goals(raw), []
        if not (self.strengths.has_played(match.home_team_id) and self.strengths.has_played(match.away_team_id)):
            notes.append(NO_RESULT)
        if (match.competition, match.stage) in NEUTRAL:
            notes.append(NEUTRAL_GROUND)
        if self.strengths.last_failed:
            notes.append(FIT_FAILED)
        if not np.allclose(raw, goals, atol=1e-9):
            notes.append(OUT_OF_RANGE)
        home, draw, away = (float(p) for p in outcomes(goals[:, 0], goals[:, 1], self.rho)[0])
        return Forecast(home, draw, away, (float(goals[0, 0]), float(goals[0, 1])), tuple(notes), self.rho or None)


def from_document(document: Mapping[str, Any]) -> GoalForecaster:
    """The model that `fitted` describes, before any result."""
    return GoalForecaster(Settings(**document["settings"]), document["rho"])
