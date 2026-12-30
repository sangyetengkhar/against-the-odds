"""From the goals that two teams are expected to score to the probability of every score, and of home, draw and away.

Without a correction the goals of the two teams are independent and each follows a Poisson distribution. The correction
of Dixon and Coles (1997) moves probability between 0-0, 1-0, 0-1 and 1-1 only, with one number rho: below 0 the draws
0-0 and 1-1 are likelier and 1-0 and 0-1 rarer than independence says, by the same total. So nothing has to be
normalised, the expected goals of each team stay the same, and rho = 0 gives independence.

Expected goals here are what a model forecasts from earlier scores. They are not measured from shots.
"""

from typing import Final

import numpy as np
from scipy.special import gammaln, pdtr  # type: ignore[import-untyped]  # SciPy has no type information

from research.metrics import Floats, Integers

# No team is expected to score less or more than this. Far outside anything that a fit gives, and the sums below stay
# exact for it: beyond MOST goals there is less than 1e-15 of probability.
FEWEST_EXPECTED: Final = 0.02
MOST_EXPECTED: Final = 10.0
MOST: Final = 50
RHO: Final = (-0.2, 0.2)  # where rho is looked for


def poisson(means: Floats, goals: Integers | int) -> Floats:
    found: Floats = np.exp(goals * np.log(means) - means - gammaln(np.asarray(goals) + 1))
    return found


def allowed(rho: float, home: Floats, away: Floats) -> Floats:
    """rho, or the nearest value that leaves every probability of the match above zero."""
    low = -0.99 / np.maximum(home, away)
    high = 0.99 * np.minimum(1 / (home * away), 1)
    found: Floats = np.clip(rho, low, high)
    return found


def outcomes(home: Floats, away: Floats, rho: float = 0.0) -> Floats:
    """Home, draw and away for each match, from the complete distribution and not from a table that ends somewhere."""
    goals = np.arange(MOST + 1)
    first, second = poisson(home[:, None], goals), poisson(away[:, None], goals)
    draw = (first * second).sum(axis=1)
    home_win = (first[:, 1:] * pdtr(goals[:-1], away[:, None])).sum(axis=1)
    away_win = (second[:, 1:] * pdtr(goals[:-1], home[:, None])).sum(axis=1)
    # What 1-0 and 0-1 lose, each, is what 0-0 and 1-1 win.
    moved = allowed(rho, home, away) * home * away * np.exp(-home - away)
    found = np.stack([home_win + moved, draw - 2 * moved, away_win + moved], axis=1)
    found /= found.sum(axis=1, keepdims=True)  # only rounding is left
    return found


def correction(home: Floats, away: Floats, scores: Integers, rho: float) -> Floats:
    """By how much rho multiplies the probability of these scores. 1 for all others."""
    rho_here = allowed(rho, home, away)
    first, second = scores[:, 0], scores[:, 1]
    found = np.ones(len(scores))
    for (one, other), factor in {
        (0, 0): 1 - home * away * rho_here,
        (0, 1): 1 + home * rho_here,
        (1, 0): 1 + away * rho_here,
        (1, 1): 1 - rho_here,
    }.items():
        here = (first == one) & (second == other)
        found[here] = factor[here]
    return found


def score_losses(home: Floats, away: Floats, scores: Integers, rho: float = 0.0) -> Floats:
    """Minus the logarithm of the probability of the exact score, for any score."""
    first, second = scores[:, 0], scores[:, 1]
    logs = first * np.log(home) - home - gammaln(first + 1) + second * np.log(away) - away - gammaln(second + 1)
    found: Floats = -logs - np.log(correction(home, away, scores, rho))
    return found


def table(home: float, away: float, rho: float = 0.0, most: int = MOST) -> Floats:
    """The probability of every score up to `most` goals each. What is beyond is left out, not spread over the rest."""
    goals = np.arange(most + 1)
    found: Floats = np.outer(poisson(np.array(home), goals), poisson(np.array(away), goals))
    cells = np.array([(0, 0), (0, 1), (1, 0), (1, 1)])
    means = np.full(4, home), np.full(4, away)
    found[cells[:, 0], cells[:, 1]] *= correction(*means, cells, rho)
    return found
