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
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Final

import numpy as np
from numpy.typing import NDArray
from scipy.stats import t as student  # type: ignore[import-untyped]  # SciPy has no type information

from research.metrics import Floats, log_losses, recalibration
from research.models import OUTCOMES, Sides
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
    rho: float | None = None  # with `goals`: the correction of low scores
    conditioned: bool = False  # the scores are rescaled to `probabilities`
    circumstances: Mapping[str, Sides] = field(default_factory=dict)  # of each team, home first; None: not known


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


def difference(
    matches: Sequence[Scored], values: Floats, *, confidence: float = 0.95, related: int = RELATED_WEEKS
) -> Difference:
    """The mean of `values`, one per match, with its interval."""
    return Relations(matches).difference(values, confidence=confidence, related=related)


def error_parts(matches: Sequence[Scored], values: Floats) -> dict[str, float]:
    """How much larger each kind of relation makes the error than independent matches would: 1 means not at all."""
    independent, relations = float(np.std(values)) / math.sqrt(len(values)), Relations(matches)
    parts = {
        "teams": relations.error_by_teams(values),
        "leagues": relations.error_by_leagues(values),
        "weeks": relations.error_by_weeks(values),
    }
    return {name: error / independent for name, error in parts.items()} if independent > 0 else {}


def week_of(moment: datetime) -> int:
    """Weeks from Monday to Sunday, in UTC."""
    return (moment.date() - timedelta(days=moment.weekday())).toordinal() // 7


class Relations:
    """Which matches are related. Made once for a set of matches, then used for any values of them."""

    def __init__(self, matches: Sequence[Scored]) -> None:
        self.count = len(matches)
        self._home = _numbered(
            [one.teams[0] for one in matches], names := sorted({t for m in matches for t in m.teams})
        )
        self._away = _numbered([one.teams[1] for one in matches], names)
        self._pair = _numbered([tuple(sorted(one.teams)) for one in matches])
        self._league = _numbered([(one.competition, one.start_year) for one in matches])
        weeks = [(one.start_year, week_of(one.cutoff)) for one in matches]
        self._week = _numbered(weeks)
        years = [year for year, _ in sorted(set(weeks))]
        self.weeks = len(years)
        self._seasons = [slice(years.index(year), years.index(year) + years.count(year)) for year in sorted(set(years))]

    def difference(self, values: Floats, *, confidence: float = 0.95, related: int = RELATED_WEEKS) -> Difference:
        mean, independent = float(np.mean(values)), float(np.var(values)) / len(values)
        # Most matches that share a team also share a league and a season, so the larger of these two counts, not both.
        # The weeks come on top. Each contains the variance that independent matches would have, which counts once.
        lasting = max(self.error_by_teams(values), self.error_by_leagues(values))
        variance = lasting**2 + max(self.error_by_weeks(values, related) ** 2 - independent, 0)
        # Few separate stretches of weeks say little about how much such stretches differ.
        limit = float(student.ppf((1 + confidence) / 2, max(self.weeks / related - 1, 1)))
        reach = limit * math.sqrt(variance)
        return Difference(len(values), mean, float(np.std(values)), Interval(mean - reach, mean + reach))

    def error_by_weeks(self, values: Floats, related: int = RELATED_WEEKS) -> float:
        """The standard error of the mean when matches of nearby weeks may be related. Weeks without matches do not
        count, and seasons are apart. The weights fall evenly from 1 to 0 (Newey and West)."""
        weeks = np.bincount(self._week, values - np.mean(values))
        total = 0.0
        for season in self._seasons:
            sums = weeks[season]
            total += float(sums @ sums)
            for apart in range(1, min(related, len(sums))):
                total += 2 * (1 - apart / related) * float(sums[apart:] @ sums[:-apart])
        return math.sqrt(max(total, 0)) / self.count

    def error_by_teams(self, values: Floats) -> float:
        """The standard error of the mean when matches that share a team may be related. Never smaller than the one
        for independent matches, which chance could otherwise give in a small sample."""
        centred = values - np.mean(values)
        teams = np.bincount(self._home, centred, self._teams) + np.bincount(self._away, centred, self._teams)
        pairs = np.bincount(self._pair, centred)
        # Two matches between the same two teams share both, and were counted twice.
        return math.sqrt(max(float(teams @ teams - pairs @ pairs), float(centred @ centred))) / self.count

    def error_by_leagues(self, values: Floats) -> float:
        """The standard error of the mean when all matches of a season of a competition may be related. 0 for a
        single one: it cannot be compared with others."""
        sums = np.bincount(self._league, values - np.mean(values))
        return math.sqrt(float(sums @ sums) * len(sums) / (len(sums) - 1)) / self.count if len(sums) > 1 else 0

    @property
    def _teams(self) -> int:
        return int(max(self._home.max(), self._away.max())) + 1


def _numbered(keys: Sequence[Any], names: Sequence[Any] | None = None) -> NDArray[np.int64]:
    numbers = {name: number for number, name in enumerate(sorted(set(keys)) if names is None else names)}
    return np.array([numbers[key] for key in keys], dtype=np.int64)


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
    chains: int,
    earlier: bool = True,
    sensitivity: Mapping[str, tuple[Sequence[Scored], Sequence[Scored]] | None],
    acceptance: Acceptance = ACCEPTANCE,
    related: int = RELATED_WEEKS,
) -> Verdict:
    """Applies the rules of the protocol. `chains`: how many chains of comparisons share the level of the family.
    `earlier`: whether every comparison before this one in its chain was accepted. `sensitivity`: the same two models
    under other assumptions about time, None where that has not been run."""
    if chains < 1:
        raise ValueError("this comparison belongs to a chain")
    first, second = pair(candidate, reference)
    gains = losses(second) - losses(first)
    confidence = 1 - acceptance.significance / chains
    pooled = difference(first, gains, confidence=confidence, related=related)

    def part(*, year: int | None = None, competition: str | None = None, at: float = 0.95) -> Difference | None:
        index = [
            number
            for number, one in enumerate(first)
            if year in (None, one.start_year) and competition in (None, one.competition)
        ]
        if not index:
            return None
        return difference([first[number] for number in index], gains[index], confidence=at, related=related)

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
             f"at {confidence:.2%}, chains: {chains}: {_text(pooled.interval)}"),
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
        Rule("comparisons before it in its chain", earlier, "accepted" if earlier else "not all accepted"),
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
