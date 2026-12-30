"""Are the probabilities right, whatever another model does? The standards that a model for production must fulfil.

They are fixed numbers in protocol.py. Every model can be measured with them; only the one that is to be released has
to pass, on the three folds, on the Premier League alone, and once more in the final test.
"""

from collections.abc import Sequence
from typing import Final

import numpy as np

from research.compare import PREMIER_LEAGUE, Interval, Rule, Scored, difference, outcome_gaps
from research.metrics import group_gap, recalibration
from research.models import OUTCOMES
from research.protocol import CALIBRATION_WEEKS, PRODUCTION_CALIBRATION, CalibrationStandard

CONFIDENCE: Final = 0.9


def production_calibration(scored: Sequence[Scored]) -> dict[str, tuple[Rule, ...]]:
    """What can be checked before the final test."""
    league = [one for one in scored if one.competition == PREMIER_LEAGUE]
    parts = {"three folds": scored, "Premier League, three folds": league}
    return {name: measure(part, PRODUCTION_CALIBRATION[name]) for name, part in parts.items() if part}


def measure(scored: Sequence[Scored], standard: CalibrationStandard) -> tuple[Rule, ...]:
    probabilities = np.array([one.probabilities for one in scored])
    outcomes = np.array([one.outcome for one in scored])
    rules = []
    for index, (outcome, gap) in enumerate(zip(OUTCOMES, outcome_gaps(scored), strict=True)):
        off = probabilities[:, index] - (outcomes == index)
        reach = difference(scored, off, confidence=CONFIDENCE, related=CALIBRATION_WEEKS).interval
        limit = standard.outcome_gap_interval
        rules.append(
            Rule(
                f"{outcome.value}: mean forecast",
                bool(abs(gap) <= standard.outcome_gap and (limit is None or max(-reach.low, reach.high) <= limit)),
                f"off by {gap:+.3f} ({reach.low:+.3f} to {reach.high:+.3f}), limit {standard.outcome_gap}",
            )
        )
    found = recalibration(probabilities, outcomes)
    if found is None:
        rules.append(Rule("slope", None, "cannot be estimated: the forecasts hardly differ"))
    else:
        slopes = found.slope + found.influence
        reach = difference(scored, slopes, confidence=CONFIDENCE, related=CALIBRATION_WEEKS).interval
        rules.append(
            Rule(
                "slope",
                _inside(Interval(found.slope, found.slope), standard.slope)
                and (standard.slope_interval is None or _inside(reach, standard.slope_interval)),
                f"{found.slope:.2f} ({reach.low:.2f} to {reach.high:.2f}), limits {standard.slope}",
            )
        )
    if standard.group_gap is not None:
        gaps = [group_gap(probabilities[:, index], outcomes == index) for index in range(len(OUTCOMES))]
        rules.append(
            Rule(
                "groups from low to high", max(gaps) <= standard.group_gap,
                f"mean gap {max(gaps):.3f} for the worst outcome, limit {standard.group_gap}",
            )
        )  # fmt: skip
    return tuple(rules)


def _inside(found: Interval, limits: tuple[float, float]) -> bool:
    return limits[0] <= found.low and found.high <= limits[1]
