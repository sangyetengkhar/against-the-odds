"""Is one model better than another? Always on the same matches, always with the uncertainty.

The unit is the paired difference per match: the reference's log loss minus the candidate's, so positive means that
the candidate was better. Matches are not independent of each other:

- The same team plays all season, in its league and in the Champions League, and a wrong idea of it lasts. So every
  pair of matches that share a team counts as related, however far apart they are.
- A league can be different for a whole season, with more draws or a smaller home advantage. So the matches of one
  season of a competition count as related.
- What a week brings is shared by all competitions and can last for weeks. So all matches of a week, and of the weeks
  near it, count as related too, the less the further apart.

They make one interval. docs/prediction-evaluation.md says how it was chosen, and research/simulate.py how often it
is wrong.
"""

import math
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Final

import numpy as np
from scipy.stats import t as student  # type: ignore[import-untyped]  # SciPy has no type information

from research.metrics import Floats, log_losses, recalibration
from research.models import OUTCOMES
from research.protocol import (
    ACCEPTANCE,
    CONFIRMING_FOLD,
    FOLDS,
    RELATED_WEEKS,
    Acceptance,
    require_readable,
)

PREMIER_LEAGUE: Final = "premier-league"


@dataclass(frozen=True)
class Scored:
    """One forecast with its outcome (0 home, 1 draw, 2 away)."""

    ref: str
    competition: str
    start_year: int
    cutoff: datetime
    teams: tuple[str, str]
    probabilities: tuple[float, float, float]
    outcome: int
    goals: tuple[float, float] | None = None  # expected, from models that forecast scores
    notes: tuple[str, ...] = ()  # what the model had to do without


@dataclass(frozen=True)
class Interval:
    low: float
    high: float


@dataclass(frozen=True)
class Difference:
    matches: int
    mean: float  # positive: the candidate is better
    deviation: float  # of a single match
    interval: Interval


class NotComparableError(ValueError):
    """The two sets of forecasts are not about the same matches."""


def pair(candidate: Sequence[Scored], reference: Sequence[Scored]) -> tuple[list[Scored], list[Scored]]:
    first, second = (sorted(one, key=lambda match: match.ref) for one in (candidate, reference))

    def matches(scored: Sequence[Scored]) -> list[tuple[str, int, int]]:
        return [(one.ref, one.start_year, one.outcome) for one in scored]

    if not first or matches(first) != matches(second) or len({one.ref for one in first}) < len(first):
        raise NotComparableError("the two models were not scored on exactly the same matches")
    require_readable(one.start_year for one in first)
    return first, second


def losses(scored: Sequence[Scored]) -> Floats:
    return log_losses(np.array([one.probabilities for one in scored]), np.array([one.outcome for one in scored]))


def difference(matches: Sequence[Scored], values: Floats, *, confidence: float = 0.95) -> Difference:
    """The mean of `values`, one per match, with its interval."""
    mean = float(np.mean(values))
    independent = float(np.var(values)) / len(values)
    by_weeks, weeks = error_by_weeks(matches, values)
    # Most matches that share a team also share a league and a season, so the larger of these two counts, not both.
    # The weeks come on top. Each contains the variance that independent matches would have, which is counted once.
    lasting = max(error_by_teams(matches, values), error_by_leagues(matches, values))
    variance = lasting**2 + max(by_weeks**2 - independent, 0)
    # Few separate stretches of weeks say little about how much such stretches differ.
    reach = float(student.ppf((1 + confidence) / 2, max(weeks / RELATED_WEEKS - 1, 1))) * math.sqrt(variance)
    return Difference(len(values), mean, float(np.std(values)), Interval(mean - reach, mean + reach))


def error_parts(matches: Sequence[Scored], values: Floats) -> dict[str, float]:
    """How much larger each kind of relation makes the error than independent matches would: 1 means not at all."""
    independent = float(np.std(values)) / math.sqrt(len(values))
    parts = {
        "teams": error_by_teams(matches, values),
        "leagues": error_by_leagues(matches, values),
        "weeks": error_by_weeks(matches, values)[0],
    }
    return {name: error / independent for name, error in parts.items()} if independent > 0 else {}


def week_of(moment: datetime) -> int:
    """Weeks from Monday to Sunday, in UTC."""
    return (moment.date() - timedelta(days=moment.weekday())).toordinal() // 7


def error_by_weeks(matches: Sequence[Scored], values: Floats, related: int = RELATED_WEEKS) -> tuple[float, int]:
    """The standard error of the mean when matches of nearby weeks may be related, and the number of weeks. Weeks
    without matches do not count, and seasons are apart. The weights fall evenly from 1 to 0 (Newey and West)."""
    centred = values - np.mean(values)
    seasons: dict[int, dict[int, float]] = defaultdict(lambda: defaultdict(float))
    for match, value in zip(matches, centred, strict=True):
        seasons[match.start_year][week_of(match.cutoff)] += value
    total = 0.0
    for weeks in seasons.values():
        sums = np.array([weeks[week] for week in sorted(weeks)])
        total += float(np.sum(sums**2))
        for apart in range(1, min(related, len(sums))):
            total += 2 * (1 - apart / related) * float(np.sum(sums[apart:] * sums[:-apart]))
    return math.sqrt(max(total, 0)) / len(values), sum(len(weeks) for weeks in seasons.values())


def error_by_teams(matches: Sequence[Scored], values: Floats) -> float:
    """The standard error of the mean when matches that share a team may be related. Never smaller than the one
    for independent matches, which chance could otherwise give in a small sample."""
    centred = values - np.mean(values)
    of_team: dict[str, float] = defaultdict(float)
    of_pair: dict[frozenset[str], float] = defaultdict(float)
    for match, value in zip(matches, centred, strict=True):
        for team in match.teams:
            of_team[team] += value
        of_pair[frozenset(match.teams)] += value
    # Two matches between the same two teams share both, and were counted twice.
    total = sum(value**2 for value in of_team.values()) - sum(value**2 for value in of_pair.values())
    return float(np.sqrt(max(total, float(np.sum(centred**2))))) / len(values)


def error_by_leagues(matches: Sequence[Scored], values: Floats) -> float:
    """The standard error of the mean when all matches of a season of a competition may be related. 0 for a single
    one: it cannot be compared with others."""
    centred = values - np.mean(values)
    sums: dict[tuple[str, int], float] = defaultdict(float)
    for match, value in zip(matches, centred, strict=True):
        sums[match.competition, match.start_year] += value
    if len(sums) < 2:
        return 0
    return math.sqrt(sum(value**2 for value in sums.values()) * len(sums) / (len(sums) - 1)) / len(values)


# ---- the decision ----


@dataclass(frozen=True)
class Rule:
    name: str
    passed: bool | None  # None: not checked, which is not a pass
    detail: str


@dataclass(frozen=True)
class Verdict:
    accepted: bool
    rules: tuple[Rule, ...]
    pooled: Difference
    slices: Mapping[str, Difference]


def judge(
    candidate: Sequence[Scored],
    reference: Sequence[Scored],
    *,
    tried: int,
    sensitivity: Mapping[str, tuple[Sequence[Scored], Sequence[Scored]] | None],
    acceptance: Acceptance = ACCEPTANCE,
) -> Verdict:
    """Applies the rules of the protocol. `tried`: all comparisons of the family. `sensitivity`: the same two models
    under other assumptions about time, None where that has not been run."""
    if tried < 1:
        raise ValueError("at least this comparison was made")
    first, second = pair(candidate, reference)
    gains = losses(second) - losses(first)
    confidence = 1 - acceptance.significance / tried
    pooled = difference(first, gains, confidence=confidence)

    def part(*, year: int | None = None, competition: str | None = None, at: float = 0.95) -> Difference | None:
        index = [
            number
            for number, one in enumerate(first)
            if year in (None, one.start_year) and competition in (None, one.competition)
        ]
        if not index:
            return None
        return difference([first[number] for number in index], gains[index], confidence=at)

    slices = {fold.name: part(year=fold.score) for fold in FOLDS}
    slices |= {name: part(competition=name) for name in sorted({one.competition for one in first})}
    folds = [slices[fold.name] for fold in FOLDS]
    confirming, league = slices[CONFIRMING_FOLD.name], part(competition=PREMIER_LEAGUE, at=0.9)
    complete = all(fold is not None for fold in folds)
    improved = sum(fold is not None and fold.mean > 0 for fold in folds)
    rules = [
        Rule("all three folds", complete, "2024-25 is only run to decide" if not complete else "scored"),
        Rule("minimum improvement", pooled.mean >= acceptance.minimum_improvement,
             f"{pooled.mean:+.4f}, needed +{acceptance.minimum_improvement}"),
        Rule("interval above zero", pooled.interval.low > 0,
             f"at {confidence:.2%} for {tried} comparisons: {_text(pooled.interval)}"),
        Rule("most folds improve", improved >= acceptance.folds_improved, f"{improved} of {len(folds)}"),
        Rule("2024-25 not worse", None if confirming is None else
             confirming.mean >= -acceptance.confirming_fold_tolerance,
             "not run" if confirming is None else f"{confirming.mean:+.4f}"),
        _calibration(first, second, acceptance),
        Rule("Premier League not worse", None if league is None else
             league.mean >= -acceptance.premier_league_tolerance
             and league.interval.low >= -acceptance.premier_league_margin,
             "no matches" if league is None else f"{league.mean:+.4f}, 90% not below {league.interval.low:+.4f}"),
        _sensitivity(sensitivity),
    ]  # fmt: skip
    return Verdict(
        accepted=all(rule.passed for rule in rules),
        rules=tuple(rules),
        pooled=pooled,
        slices={name: found for name, found in slices.items() if found is not None},
    )


def _calibration(candidate: Sequence[Scored], reference: Sequence[Scored], acceptance: Acceptance) -> Rule:
    """Within the tolerance, or at least no worse than the reference."""
    gap, old_gap = _outcome_gap(candidate), _outcome_gap(reference)
    slope, old_slope = _slope(candidate), _slope(reference)
    low, high = acceptance.slope
    if slope is None:
        return Rule("calibration", None, "the slope cannot be estimated")
    fits = low <= slope <= high or (old_slope is not None and abs(slope - 1) <= abs(old_slope - 1))
    return Rule(
        "calibration", gap <= max(acceptance.outcome_gap, old_gap) and fits,
        f"largest gap of an outcome {gap:.3f} (reference {old_gap:.3f}), slope {slope:.2f}",
    )  # fmt: skip


def outcome_gaps(scored: Sequence[Scored]) -> Floats:
    """Mean forecast minus frequency for each outcome."""
    means = np.mean([one.probabilities for one in scored], axis=0)
    gaps: Floats = means - np.bincount([one.outcome for one in scored], minlength=len(OUTCOMES)) / len(scored)
    return gaps


def _outcome_gap(scored: Sequence[Scored]) -> float:
    return float(np.max(np.abs(outcome_gaps(scored))))


def _slope(scored: Sequence[Scored]) -> float | None:
    found = recalibration(np.array([one.probabilities for one in scored]), np.array([one.outcome for one in scored]))
    return None if found is None else found.slope


def _sensitivity(runs: Mapping[str, tuple[Sequence[Scored], Sequence[Scored]] | None]) -> Rule:
    name, gains, missing = "same under other assumptions about time", {}, []
    for timing, both in runs.items():
        if both is None:
            missing.append(timing)
            continue
        first, second = pair(*both)
        gains[timing] = float(np.mean(losses(second) - losses(first)))
    detail = ", ".join(
        [f"{timing} {gain:+.4f}" for timing, gain in gains.items()] + [f"{one} not run" for one in missing]
    )
    if any(gain <= 0 for gain in gains.values()):
        return Rule(name, False, detail)
    return Rule(name, None if missing or not runs else True, detail or "not run")


def _text(interval: Interval) -> str:
    return f"{interval.low:+.4f} to {interval.high:+.4f}"


def difference_document(found: Difference) -> dict[str, Any]:
    return {
        "matches": found.matches,
        "mean": found.mean,
        "deviation": found.deviation,
        "interval": [found.interval.low, found.interval.high],
    }
