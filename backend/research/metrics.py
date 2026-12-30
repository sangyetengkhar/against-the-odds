"""How good forecasts were. Log loss selects models; everything else explains or checks.

`probabilities` has one row per match with home, draw and away; `outcomes` has 0, 1 or 2 for the same matches.
Lower is better for the three losses.
"""

from dataclasses import dataclass
from typing import Any, Final

import numpy as np
from numpy.typing import NDArray
from scipy.optimize import minimize  # type: ignore[import-untyped]  # SciPy has no type information

from research.models import OUTCOMES

type Floats = NDArray[np.float64]
type Integers = NDArray[np.int64]

GROUPS: Final = 10  # of a reliability table
_MINIMUM_FOR_SLOPE: Final = 100


def log_losses(probabilities: Floats, outcomes: Integers) -> Floats:
    """-ln of the probability given to what happened. One third each gives 1.0986."""
    _check(probabilities, outcomes)
    losses: Floats = -np.log(probabilities[np.arange(len(outcomes)), outcomes])
    return losses


def brier_scores(probabilities: Floats, outcomes: Integers) -> Floats:
    """The squared errors of the three probabilities, added up: 0 to 2."""
    _check(probabilities, outcomes)
    scores: Floats = np.sum((probabilities - np.eye(3)[outcomes]) ** 2, axis=1)
    return scores


def ranked_probability_scores(probabilities: Floats, outcomes: Integers) -> Floats:
    """Like Brier on "home" and "home or draw", halved: an away win is further from a home win than a draw is."""
    _check(probabilities, outcomes)
    gaps = np.cumsum(probabilities - np.eye(3)[outcomes], axis=1)[:, :2]
    scores: Floats = np.sum(gaps**2, axis=1) / 2
    return scores


def _check(probabilities: Floats, outcomes: Integers) -> None:
    if probabilities.shape != (len(outcomes), 3) or len(outcomes) == 0:
        raise ValueError("one row of three probabilities for each outcome is needed")
    if not (np.all(probabilities > 0) and np.allclose(probabilities.sum(axis=1), 1, atol=1e-9)):
        raise ValueError("probabilities must be above 0 and add up to 1")
    if not np.all(np.isin(outcomes, (0, 1, 2))):
        raise ValueError("outcomes are 0, 1 or 2")


@dataclass(frozen=True)
class Recalibration:
    """What would have to be done to the forecasts for them to fit best: p -> p ** slope times a factor per outcome.
    A slope below 1 means that they were too bold, above 1 too cautious."""

    slope: float
    home: float  # logarithms of the factors; the one for an away win is 0
    draw: float
    standard_error: float  # of the slope, as if matches were independent
    influence: Floats  # of each match on the slope: adds up to 0, for intervals that know related matches

    def apply(self, probabilities: Floats) -> Floats:
        return _recalibrated(np.log(probabilities), np.array([self.slope, self.home, self.draw]))


def _shape(logs: Floats) -> Floats:
    """What the three numbers of a recalibration are multiplied with: matches x outcomes x numbers."""
    extra = [np.tile(row, (len(logs), 1)) for row in ([1.0, 0, 0], [0, 1.0, 0])]
    found: Floats = np.stack([logs, *extra], axis=2)
    return found


def _recalibrated(logs: Floats, values: Floats) -> Floats:
    scores = _shape(logs) @ values
    powers = np.exp(scores - scores.max(axis=1, keepdims=True))
    found: Floats = powers / powers.sum(axis=1, keepdims=True)
    return found


def recalibration(probabilities: Floats, outcomes: Integers) -> Recalibration | None:
    """None when it cannot be estimated: too few matches, or forecasts that hardly differ."""
    _check(probabilities, outcomes)
    logs = np.log(probabilities)
    ratios = logs[:, :2] - logs[:, 2:]
    if len(outcomes) < _MINIMUM_FOR_SLOPE or np.max(np.std(ratios, axis=0)) < 1e-6:
        return None
    happened, shape = np.eye(3)[outcomes], _shape(logs)

    def loss(values: Floats) -> tuple[float, Floats]:
        forecast = _recalibrated(logs, values)
        gradient: Floats = np.einsum("ij,ijk->k", forecast - happened, shape)
        return float(-np.sum(happened * np.log(forecast))), gradient

    found = minimize(loss, np.array([1.0, 0.0, 0.0]), jac=True, method="BFGS", options={"gtol": 1e-6 * len(outcomes)})
    forecast = _recalibrated(logs, found.x)
    centred = shape - np.einsum("ij,ijk->ik", forecast, shape)[:, None, :]
    inverse = np.linalg.inv(np.einsum("ij,ijk,ijl->kl", forecast, centred, centred))
    influence = len(outcomes) * np.einsum("ij,ijk,k->i", happened - forecast, shape, inverse[0])
    slope, home, draw = (float(value) for value in found.x)
    return Recalibration(slope, home, draw, float(np.sqrt(inverse[0, 0])), influence)


def reliability(probabilities: Floats, happened: NDArray[np.bool_]) -> list[dict[str, float]]:
    """For one outcome: groups of equal size from low to high forecasts. Mean forecast and frequency should agree."""
    order = np.argsort(probabilities, kind="stable")
    return [
        {
            "matches": len(group),
            "forecast": float(np.mean(probabilities[group])),
            "frequency": float(np.mean(happened[group])),
        }
        for group in np.array_split(order, min(GROUPS, len(order)))
    ]


def group_gap(probabilities: Floats, happened: NDArray[np.bool_]) -> float:
    """The mean distance between forecast and frequency over the groups of reliability(). Never 0, not even for perfect
    forecasts: with 577 matches in a group chance alone gives about 0.016."""
    groups = reliability(probabilities, happened)
    return float(sum(one["matches"] * abs(one["forecast"] - one["frequency"]) for one in groups) / len(happened))


def summary(probabilities: Floats, outcomes: Integers) -> dict[str, Any]:
    slope = recalibration(probabilities, outcomes)
    # Outcomes that are equally likely share the match: one third each names no outcome, not a home win.
    top = np.isclose(probabilities, probabilities.max(axis=1, keepdims=True), rtol=0, atol=1e-12)
    named = top / top.sum(axis=1, keepdims=True)
    classes = {}
    for index, outcome in enumerate(OUTCOMES):
        happened = outcomes == index
        times, both = float(np.sum(named[:, index])), float(np.sum(named[happened, index]))
        classes[outcome.value] = {
            "forecast": float(np.mean(probabilities[:, index])),
            "frequency": float(np.mean(happened)),
            "groupGap": group_gap(probabilities[:, index], happened),
            "named": times,  # how often it was the most likely outcome
            "precision": both / times if times else None,
            "recall": both / int(np.sum(happened)) if np.any(happened) else None,
        }
    return {
        "matches": len(outcomes),
        "logLoss": float(np.mean(log_losses(probabilities, outcomes))),
        "rps": float(np.mean(ranked_probability_scores(probabilities, outcomes))),
        "brier": float(np.mean(brier_scores(probabilities, outcomes))),
        "accuracy": float(np.mean(named[np.arange(len(outcomes)), outcomes])),
        "slope": None if slope is None else slope.slope,
        "slopeStandardError": None if slope is None else slope.standard_error,
        "outcomes": classes,
    }
