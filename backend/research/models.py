"""What every forecast model offers, and the simplest one.

A model has fixed settings. fit() may learn parameters from the outcomes of earlier seasons and returns a
Forecaster. The Forecaster then goes through all seasons from the start, in the order of time. What it does there with
learn() is not fitting: like a real forecaster it takes note of results once they are known.
"""

from collections import Counter
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final, Protocol

from app.canonical.ties import Outcome
from research.dataset import Dataset
from research.replay import Match, Moment, Result, Season, Timing, replay

OUTCOMES: Final = (Outcome.HOME, Outcome.DRAW, Outcome.AWAY)


@dataclass(frozen=True)
class Forecast:
    """The probabilities of the outcome after 90 minutes."""

    home: float
    draw: float
    away: float

    def __post_init__(self) -> None:
        if not all(0 < p < 1 for p in self) or abs(self.home + self.draw + self.away - 1) > 1e-9:
            raise ValueError(f"not three probabilities between 0 and 1 that add up to 1: {tuple(self)}")

    def __iter__(self) -> Iterator[float]:
        return iter((self.home, self.draw, self.away))


class Training:
    """What fit() may use: the past through the last season to learn from, and the outcomes of `years` only."""

    def __init__(self, dataset: Dataset, years: Sequence[int], outcomes: Mapping[int, Outcome], timing: Timing) -> None:
        self._dataset = dataset.through(max(years))
        self.years = tuple(years)
        self.outcomes = {
            f.id: outcomes[f.id] for f in self._dataset.fixtures if f.start_year in years and f.id in outcomes
        }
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
        found = {competition: _frequencies(counts) for competition, counts in of_competition.items()}
        return _Constant(_frequencies(everywhere), found if self.by_competition else {})


def _frequencies(counts: Counter[Outcome]) -> Forecast:
    """An outcome that has not happened yet is not impossible: each counts as if seen once more than it was."""
    return Forecast(*((counts[outcome] + 1) / (counts.total() + 3) for outcome in OUTCOMES))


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


# The models an experiment may name, with their settings as keyword arguments.
MODELS: Final[Mapping[str, Callable[..., Model]]] = {"outcome-frequencies": OutcomeFrequencies}


def create_model(name: str, settings: Mapping[str, Any]) -> Model:
    if name not in MODELS:
        raise ValueError(f"There is no model {name!r}")
    return MODELS[name](**settings)
