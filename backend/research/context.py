"""Corrects the forecast of another model by the circumstances of the match, and by no more than the past supports.

For a match with the probabilities p of the model below (the base):

    s = sum over the circumstances of  weight * (home team's value - away team's value)
    home = p(home) * exp(+s/2) / n      draw = p(draw) / n      away = p(away) * exp(-s/2) / n

n makes the three add up to 1. So s moves the odds of a home win against an away win, nothing else, and without
circumstances the forecast is exactly that of the base. There is no constant and no weight on the base itself: this
model cannot repair general mistakes of the base and then call them circumstances.

- **The weights are fitted**, one for each circumstance, on the outcomes of the seasons before the scored one. No weight
  is set by hand.
- **They are held back** by a quadratic penalty (ridge): each is assumed to be near 0, with the same spread for all of
  them in units of what an ordinary match differs in that circumstance (PENALTY_SPREAD). That number comes from invented
  data (research.simulate penalty), not from football results.
- **What is not known** does not move the forecast, does not count when that weight is fitted, and is noted.

The base was fitted on the same seasons as the weights, so its forecasts for them are a little too good. The strengths
behind them only came from earlier results, as in every forecast.
"""

import math
from collections.abc import Callable, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass
from typing import Any, Final

import numpy as np

from research.assumed import cup_after
from research.average import Average, AverageForecaster
from research.circumstances import CIRCUMSTANCES, Form, Observer, Question, apart
from research.elo import Elo, EloForecaster
from research.goals import GoalModel
from research.metrics import Floats, Integers, log_losses
from research.models import OUTCOMES, Forecast, Forecaster, Model, Sides, Training
from research.replay import Match, Result, Season

COMPLETE_GOALS: Final = {
    "strength": True, "decay": True, "seasons": True, "attack_and_defence": True, "low_scores": True,
}  # fmt: skip
BASES: Final[Mapping[str, Callable[[], Model]]] = {
    "average": lambda: Average(goals=COMPLETE_GOALS),
    "elo": Elo,
    "goals": lambda: GoalModel(**COMPLETE_GOALS),
}
# With `assumed`, what cannot be shown to have been known. Its name says so in every forecast and in the ledger.
ASSUMED: Final[Mapping[str, Callable[[Question], Sides | None]]] = {"assumed-cup-after": cup_after}
KNOWN: Final = {**CIRCUMSTANCES, **ASSUMED}

# By how much a circumstance of ordinary size may move the logarithm of the odds, home against away: the spread of the
# normal distribution that each weight is assumed to come from. Chosen on invented data (simulate.py) before any run.
PENALTY_SPREAD: Final = 0.1
FEW_RESULTS: Final = "form-from-few-results"
_DECIMALS: Final = 10  # of a weight: the same on every machine
_STEPS: Final = 50


# ---- the correction ----


def corrected(probabilities: Floats, shifts: Floats) -> Floats:
    """Home, draw and away after moving the odds of home against away by exp(shift)."""
    logs = np.log(probabilities)
    logs[:, 0] += shifts / 2
    logs[:, 2] -= shifts / 2
    powers = np.exp(logs - logs.max(axis=1, keepdims=True))
    found: Floats = powers / powers.sum(axis=1, keepdims=True)
    return found


@dataclass(frozen=True)
class Weights:
    values: Floats
    errors: Floats  # standard errors as if matches were independent, with the penalty
    spreads: Floats  # of the values fitted on: the ordinary size of each circumstance


def fit_weights(probabilities: Floats, values: Floats, outcomes: Integers, spread: float | None) -> Weights:
    """The most likely weights under the penalty. `values`: matches x circumstances, 0 where not known. `spread`: that
    of the penalty, None for none. The function has one maximum, and Newton's method finds it."""
    count = values.shape[1]
    sizes = np.sqrt((values**2).mean(axis=0)) if len(values) else np.zeros(count)
    used = sizes > 0  # a circumstance that never occurred gets the weight 0
    price = np.zeros((count, count)) if spread is None else np.diag((sizes / spread) ** 2)
    signs = np.array([0.5, 0.0, -0.5])
    weights, inverse = np.zeros(count), np.zeros((count, count))
    inside = np.ix_(used, used)
    for _ in range(_STEPS if used.any() else 0):
        now = corrected(probabilities, values @ weights)
        mean = now @ signs
        slope = values.T @ (signs[outcomes] - mean) - price @ weights
        curve = (values * (now @ signs**2 - mean**2)[:, None]).T @ values + price
        inverse[inside] = np.linalg.inv(curve[inside])
        step = inverse @ slope
        weights = weights + step
        if np.abs(step * sizes).max() < 1e-12:
            break
    else:
        if used.any():
            raise ArithmeticError("the weights of the circumstances were not found")
    return Weights(np.round(weights, _DECIMALS), np.sqrt(np.diag(inverse)), sizes)


# ---- the model ----


@dataclass(frozen=True)
class Context:
    """`uses`: the circumstances with a weight. `records`: others that are only written down beside the forecast, for
    reports. They change nothing, and a forecast without `uses` is that of the base."""

    uses: Sequence[str] = ()
    records: Sequence[str] = ()
    base: str = "average"

    def __post_init__(self) -> None:
        names = [*self.uses, *self.records]
        if unknown := set(names) - set(KNOWN):
            raise ValueError(f"There is no circumstance {', '.join(sorted(unknown))}")
        if len(set(names)) < len(names):
            raise ValueError("a circumstance is named twice")
        if self.base not in BASES:
            raise ValueError(f"There is no base {self.base!r}")

    def fit(self, training: Training) -> Forecaster:
        base, rating = BASES[self.base]().fit(training), Elo().fit(training)
        assert isinstance(rating, EloForecaster)  # noqa: S101 - what Elo().fit gives
        observer = Observer((*self.uses, *self.records), Form(rating.ratings.settings), KNOWN)
        weights, about = self._fit_weights(training, deepcopy(base), deepcopy(observer))
        about["form"] = rating.fitted["settings"]
        about["base"] = getattr(base, "fitted", {})
        return ContextForecaster(base, observer, weights, about)

    def _fit_weights(
        self, training: Training, base: Forecaster, observer: Observer
    ) -> tuple[dict[str, float], dict[str, Any]]:
        """Goes through the fitted seasons in the order of time, with the forecasts and circumstances of each moment."""
        given, values, happened = list[tuple[float, ...]](), list[list[float | None]](), list[int]()
        for moment in training.replay():
            for season in moment.seasons:
                base.start_season(season)
                observer.start_season(season)
            for result in moment.results:
                base.learn(result)
                observer.learn(result)
            for match in moment.matches:
                if (outcome := training.outcomes.get(match.fixture_id)) is not None:
                    given.append(tuple(base.forecast(match)))
                    seen = observer.observe(match)
                    values.append([apart(seen[name]) if name in seen else 0.0 for name in self.uses])
                    happened.append(OUTCOMES.index(outcome))
        probabilities, outcomes = np.array(given), np.array(happened, dtype=np.int64)
        table = np.array([[value or 0.0 for value in row] for row in values]).reshape(len(values), len(self.uses))
        found = fit_weights(probabilities, table, outcomes, PENALTY_SPREAD)
        about = {
            "matches": len(happened),
            "logLossOfBase": float(log_losses(probabilities, outcomes).mean()),
            "logLoss": float(log_losses(corrected(probabilities, table @ found.values), outcomes).mean()),
            "penaltySpread": PENALTY_SPREAD,
            "weights": {
                name: {
                    "weight": float(found.values[i]), "standardError": float(found.errors[i]),
                    "spread": float(found.spreads[i]), "matches": int(np.count_nonzero(table[:, i])),
                    "notKnown": sum(row[i] is None for row in values),
                }
                for i, name in enumerate(self.uses)
            },
        }  # fmt: skip
        return {name: float(found.values[i]) for i, name in enumerate(self.uses)}, about


class ContextForecaster:
    def __init__(
        self, base: Forecaster, observer: Observer, weights: Mapping[str, float], about: Mapping[str, Any] | None = None
    ) -> None:
        self._base, self._observer, self.weights = base, observer, dict(weights)
        self.fitted: dict[str, Any] = dict(about or {})

    def start_season(self, season: Season) -> None:
        self._base.start_season(season)
        self._observer.start_season(season)

    def learn(self, result: Result) -> None:
        self._base.learn(result)
        self._observer.learn(result)

    def forecast(self, match: Match) -> Forecast:
        base, scores = self._of_base(match)
        seen = self._observer.observe(match)
        shift, notes = 0.0, list(base.notes)
        for name, weight in self.weights.items():
            if name not in seen:
                continue
            value = apart(seen[name])
            if value is None:
                notes.append(f"{name}-not-known")
            else:
                shift += weight * value
        if "form" in self.weights and self._observer.few_results(match):
            notes.append(FEW_RESULTS)
        probabilities = tuple(base) if shift == 0 else corrected(np.array([tuple(base)]), np.array([shift]))[0]
        home, draw, away = (float(value) for value in probabilities)
        goals, rho = (None, None) if scores is None else (scores.goals, scores.rho)
        return Forecast(home, draw, away, goals, tuple(notes), rho, goals is not None, seen)

    def _of_base(self, match: Match) -> tuple[Forecast, Forecast | None]:
        """The base's forecast, and the one whose scores belong to it."""
        if isinstance(self._base, AverageForecaster):
            parts = self._base.parts(match)
            return self._base.mean(parts), parts["goals"]
        found = self._base.forecast(match)
        return found, found if found.goals is not None else None


def moved_by(weight: float, home: float = 0.44, draw: float = 0.26) -> float:
    """By how many percentage points this shift moves a home win of an ordinary match. To read a weight."""
    given = np.array([[home, draw, 1 - home - draw]])
    return 100 * float(corrected(given, np.array([weight]))[0, 0] - home) if math.isfinite(weight) else math.nan
