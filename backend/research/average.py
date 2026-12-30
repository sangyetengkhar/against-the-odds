"""The mean of the probabilities of a rating model and a goal model, half each. The weights are not fitted.

Two models that are wrong in different matches are better together than either alone. By how much depends on how
different they are: if they nearly always agree, their mean is nothing new.

The mean has no scores. Its three probabilities are not those of the goal model, so giving that model's scores beside
them would contradict itself. docs/goal-model-evaluation.md describes how an application could show both.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from research.elo import Elo
from research.goals import GoalModel
from research.models import Forecast, Forecaster, Training
from research.replay import Match, Result, Season


@dataclass(frozen=True)
class Average:
    elo: Mapping[str, bool] = field(default_factory=dict)
    goals: Mapping[str, bool] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self._models()  # a wrong setting is found before anything runs

    def _models(self) -> tuple[Elo, GoalModel]:
        return Elo(**self.elo), GoalModel(**self.goals)

    def fit(self, training: Training) -> Forecaster:
        rating, goals = self._models()
        return AverageForecaster({"elo": rating.fit(training), "goals": goals.fit(training)})


class AverageForecaster:
    def __init__(self, models: Mapping[str, Forecaster]) -> None:
        self._models = models
        self.fitted: dict[str, Any] = {
            name: {key: value for key, value in getattr(model, "fitted", {}).items() if key != "around"}
            for name, model in models.items()
        }

    def start_season(self, season: Season) -> None:
        for model in self._models.values():
            model.start_season(season)

    def learn(self, result: Result) -> None:
        for model in self._models.values():
            model.learn(result)

    def parts(self, match: Match) -> dict[str, Forecast]:
        """What each of the two models says."""
        return {name: model.forecast(match) for name, model in self._models.items()}

    def forecast(self, match: Match) -> Forecast:
        return self.mean(self.parts(match))

    @staticmethod
    def mean(parts: Mapping[str, Forecast]) -> Forecast:
        found = list(parts.values())
        home, draw, away = (sum(values) / len(found) for values in zip(*found, strict=True))
        return Forecast(home, draw, away, notes=tuple(sorted({note for one in found for note in one.notes})))
