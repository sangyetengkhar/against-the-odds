"""What every forecast model offers, and the simplest ones: they know nothing about the teams.

A model has fixed settings. fit() may learn parameters from the outcomes of earlier seasons and returns a
Forecaster. The Forecaster then goes through all seasons from the start, in the order of time. What it does there with
learn() is not fitting: like a real forecaster it takes note of results once they are known.
"""

from collections import Counter
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Final, Protocol

from app.canonical.ties import Outcome
from research.dataset import Dataset
from research.replay import Match, Moment, Result, Season, Timing, replay

type Sides = tuple[float | None, float | None]

OUTCOMES: Final = (Outcome.HOME, Outcome.DRAW, Outcome.AWAY)


@dataclass(frozen=True)
class Forecast:
    """The probabilities of the outcome after 90 minutes. The rest is only for reports."""

    home: float
    draw: float
    away: float
    goals: tuple[float, float] | None = None  # expected, home first, from models that forecast scores
    notes: tuple[str, ...] = ()  # what the model had to do without, such as "team-without-matches"
    rho: float | None = None  # with `goals`: how low scores differ from independence (scorelines.py)
    # `goals` and `rho` are those of a goal model whose scores are rescaled to these three probabilities
    # (scorelines.conditioned_table). Without this, home, draw and away follow from the goals themselves.
    conditioned: bool = False
    # What a model knew about the circumstances of each team, home first. None: not known, which is not the same as 0.
    circumstances: Mapping[str, Sides] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not all(0 < p < 1 for p in self) or abs(self.home + self.draw + self.away - 1) > 1e-9:
            raise ValueError(f"not three probabilities between 0 and 1 that add up to 1: {tuple(self)}")

    def __iter__(self) -> Iterator[float]:
        return iter((self.home, self.draw, self.away))


class Training:
    """What fit() may use: the past through the last season to learn from, and what happened in `years` only."""

    def __init__(
        self, dataset: Dataset, years: Sequence[int], outcomes: Mapping[int, Outcome], timing: Timing,
        scores: Mapping[int, tuple[int, int]] | None = None,
    ) -> None:  # fmt: skip
        self._dataset = dataset.through(max(years))
        self.years = tuple(years)
        self.outcomes = {
            f.id: outcomes[f.id] for f in self._dataset.fixtures if f.start_year in years and f.id in outcomes
        }
        self.scores = {number: goals for number, goals in (scores or {}).items() if number in self.outcomes}
        self._timing = timing

    def replay(self) -> Iterator[Moment]:
        return replay(self._dataset, self._timing)


class Forecaster(Protocol):
    def start_season(self, season: Season) -> None: ...

    def learn(self, result: Result) -> None: ...

    def forecast(self, match: Match) -> Forecast: ...


class Model(Protocol):
    def fit(self, training: Training) -> Forecaster: ...


@dataclass(frozen=True)
class OutcomeFrequencies:
    """How often home wins, draws and away wins happened in the seasons fitted on: the same forecast for every match,
    or for every match of a competition. It knows nothing about the teams. Whatever is worse than this is useless."""

    by_competition: bool

    def fit(self, training: Training) -> Forecaster:
        everywhere: Counter[Outcome] = Counter()
        of_competition: dict[str, Counter[Outcome]] = {}
        for moment in training.replay():
            for match in moment.matches:
                if (outcome := training.outcomes.get(match.fixture_id)) is not None:
                    everywhere[outcome] += 1
                    of_competition.setdefault(match.competition, Counter())[outcome] += 1
        found = {competition: outcome_frequencies(counts) for competition, counts in of_competition.items()}
        return _Constant(outcome_frequencies(everywhere), found if self.by_competition else {})


def outcome_frequencies(counts: Counter[Outcome]) -> Forecast:
    """An outcome that has not happened yet is not impossible: each counts as if seen once more than it was."""
    home, draw, away = ((counts[outcome] + 1) / (counts.total() + 3) for outcome in OUTCOMES)
    return Forecast(home, draw, away)


@dataclass(frozen=True)
class _Constant:
    everywhere: Forecast
    of_competition: Mapping[str, Forecast]

    def start_season(self, season: Season) -> None:
        pass

    def learn(self, result: Result) -> None:
        pass

    def forecast(self, match: Match) -> Forecast:
        return self.of_competition.get(match.competition, self.everywhere)


@dataclass(frozen=True)
class Uniform:
    """One third for each outcome: what is left when nothing at all is known, not even that playing at home helps."""

    def fit(self, training: Training) -> Forecaster:
        return _Constant(Forecast(1 / 3, 1 / 3, 1 / 3), {})
