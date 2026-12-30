"""How often are our own rules wrong? Tried on invented numbers whose truth is known.

    uv run --locked --group research python -m research.simulate intervals      # false alarms and what is found
    uv run --locked --group research python -m research.simulate calibration    # who passes the production standards

Only the calendar and the teams of the three folds are real. No outcome is read, so nothing here depends on how good a
model turned out to be. The same seed gives the same numbers. docs/prediction-evaluation.md has the results.
"""

import argparse
import math
import sys
from collections import Counter, defaultdict
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, replace
from functools import partial
from typing import Final

import numpy as np
from scipy.stats import norm  # type: ignore[import-untyped]  # SciPy has no type information
from scipy.stats import t as student

from research.calibration import measure
from research.compare import PREMIER_LEAGUE, Scored, difference, error_by_teams, error_by_weeks, week_of
from research.dataset import development_data, read_dataset
from research.metrics import Floats
from research.protocol import ACCEPTANCE, CONFIRMING_FOLD, FOLDS, PRODUCTION_CALIBRATION, WARM_UP
from research.replay import STANDARD

SEED: Final = 20261230
_SINGLE: Final = 0.1  # how much the difference of a single match varies


def calendar() -> list[Scored]:
    """Every match of the folds, with a forecast and an outcome that mean nothing."""
    with development_data() as connection:
        data = read_dataset(connection, range(WARM_UP, FOLDS[-1].score + 1))
    years, found = {fold.score for fold in FOLDS}, []
    for match in data.fixtures:
        cutoff = STANDARD.cutoff(match)
        if match.start_year in years and cutoff is not None:
            teams = (data.team_refs[match.fixed["home_team_id"]], data.team_refs[match.fixed["away_team_id"]])
            found.append(
                Scored(match.ref, match.fixed["competition"], match.start_year, cutoff, teams, (0.4, 0.3, 0.3), 0)
            )
    return found


# ---- intervals ----


@dataclass(frozen=True)
class Shared:
    """What the invented differences have in common. Each number is the spread of one kind of effect."""

    weeks: float = 0
    lasting: float = 0.7  # how much of a week's effect is still there a week later
    teams: float = 0  # a team, for a season
    teams_always: float = 0  # a team, for all three seasons
    leagues: float = 0  # one season of a competition
    heavy_tails: bool = False


SCENARIOS: Final[Mapping[str, Shared]] = {
    "nothing": Shared(),
    "nothing, with extreme matches": Shared(heavy_tails=True),
    "teams, for a season": Shared(teams=0.02),
    "teams, for three seasons": Shared(teams_always=0.02),
    "a league, for a season": Shared(leagues=0.01),
    "weeks, half gone after 2": Shared(weeks=0.01),
    "weeks, half gone after 4": Shared(weeks=0.01, lasting=0.85),
    "weeks, half gone after 14": Shared(weeks=0.01, lasting=0.95),
    "teams and weeks": Shared(teams=0.015, weeks=0.007),
    "teams, weeks and leagues": Shared(teams=0.015, weeks=0.007, leagues=0.005),
}


def invent(matches: Sequence[Scored], shared: Shared, random: np.random.Generator) -> Floats:
    """One difference per match. The true mean is 0."""
    count = len(matches)
    single = random.standard_t(3, count) / math.sqrt(3) if shared.heavy_tails else random.normal(size=count)
    effects: dict[object, float] = defaultdict(lambda: 0.0)

    def draw(names: set[tuple[object, ...]], spread: float) -> None:
        if spread:
            effects.update((name, float(random.normal(scale=spread))) for name in sorted(names, key=str))

    draw({("team", team, one.start_year) for one in matches for team in one.teams}, shared.teams)
    draw({("team", team) for one in matches for team in one.teams}, shared.teams_always)
    draw({("league", one.competition, one.start_year) for one in matches}, shared.leagues)
    if shared.weeks:
        for year in sorted({one.start_year for one in matches}):
            value = float(random.normal(scale=shared.weeks / math.sqrt(1 - shared.lasting**2)))
            for week in sorted({week_of(one.cutoff) for one in matches if one.start_year == year}):
                effects["week", week] = value
                value = shared.lasting * value + float(random.normal(scale=shared.weeks))
    values = [
        _SINGLE * float(alone)
        + sum(effects["team", team, one.start_year] + effects["team", team] for team in one.teams)
        + effects["league", one.competition, one.start_year]
        + effects["week", week_of(one.cutoff)]
        for one, alone in zip(matches, single, strict=True)
    ]
    return np.array(values)


def first_plan(matches: Sequence[Scored], values: Floats, seed: int, *, samples: int = 1000, block: int = 4) -> bool:
    """The method first proposed: seasons refilled with runs of four weeks (bootstrap), and beside it an interval for
    teams. It called a difference real if both 95% intervals excluded 0."""
    seasons: dict[int, dict[int, list[int]]] = defaultdict(lambda: defaultdict(list))
    for index, match in enumerate(matches):
        seasons[match.start_year][week_of(match.cutoff)].append(index)
    random = np.random.default_rng(seed)
    totals, counts = np.zeros(samples), np.zeros(samples)
    for year in sorted(seasons):
        weeks = [seasons[year][week] for week in sorted(seasons[year])]
        sums, sizes = np.array([values[week].sum() for week in weeks]), np.array([len(week) for week in weeks])
        starts = random.integers(len(weeks), size=(samples, -(-len(weeks) // block)))
        chosen = ((starts[:, :, None] + np.arange(block)) % len(weeks)).reshape(samples, -1)[:, : len(weeks)]
        totals += sums[chosen].sum(axis=1)
        counts += sizes[chosen].sum(axis=1)
    low, high = np.quantile(totals / counts, [0.025, 0.975])
    teams = abs(np.mean(values)) > norm.ppf(0.975) * error_by_teams(matches, values)
    return bool(teams and (low > 0 or high < 0))


def version_1(matches: Sequence[Scored], values: Floats) -> bool:
    """The interval of protocol 1: teams, and weeks up to 12 apart."""
    by_weeks, weeks = error_by_weeks(matches, values, 12)
    variance = error_by_teams(matches, values) ** 2 + max(by_weeks**2 - float(np.var(values)) / len(values), 0)
    return bool(abs(np.mean(values)) > student.ppf(0.975, max(weeks / 12 - 1, 1)) * math.sqrt(variance))


IMPROVEMENTS: Final = (0.0, 0.003, 0.006, 0.01)
_COMPARISONS: Final = 10  # to see how the correction for many comparisons does


def try_intervals(matches: Sequence[Scored], repetitions: int, job: tuple[str, int]) -> Counter[str]:
    """`repetitions` invented sets for one scenario, and how often each method finds something."""
    name, part = job
    random = np.random.default_rng([SEED, list(SCENARIOS).index(name), part])
    years = np.array([one.start_year for one in matches])
    found: Counter[str] = Counter(sets=repetitions)
    for number in range(repetitions):
        values = invent(matches, SCENARIOS[name], random)
        mean = float(np.mean(values))
        found["ordinary"] += abs(mean) > norm.ppf(0.975) * float(np.std(values)) / math.sqrt(len(values))
        found["first plan"] += first_plan(matches, values, number)
        found["version 1"] += version_1(matches, values)
        interval = difference(matches, values).interval
        reach = interval.high - mean
        found["now"] += abs(mean) > reach
        strict = difference(matches, values, confidence=1 - ACCEPTANCE.significance / _COMPARISONS).interval
        found["now, one of ten"] += strict.low > 0 or strict.high < 0
        found["reach"] += reach  # type: ignore[assignment]  # a sum, for the mean
        folds = {fold.score: float(np.mean(values[years == fold.score])) for fold in FOLDS}
        for extra in IMPROVEMENTS:
            found[f"accepted at {extra}"] += (
                interval.low + extra > 0
                and mean + extra >= ACCEPTANCE.minimum_improvement
                and sum(fold + extra > 0 for fold in folds.values()) >= ACCEPTANCE.folds_improved
                and folds[CONFIRMING_FOLD.score] + extra >= -ACCEPTANCE.confirming_fold_tolerance
            )
    return found


def report_intervals(repetitions: int) -> None:
    parts = 4
    jobs = [(name, part) for name in SCENARIOS for part in range(parts)]
    with ProcessPoolExecutor() as pool:
        results = list(pool.map(partial(try_intervals, calendar(), repetitions // parts), jobs))
    print(f"{repetitions} invented sets each. A 95% interval should be wrong in 5% of them.")
    print("False alarms: ordinary, first plan, version 1, now, now at 99.5% | reach of the interval | accepted if the")
    print("true improvement is", ", ".join(str(extra) for extra in IMPROVEMENTS))
    for name in SCENARIOS:
        total: Counter[str] = sum((one for job, one in zip(jobs, results, strict=True) if job[0] == name), Counter())
        sets = total["sets"]
        wrong = [total[method] / sets for method in ("ordinary", "first plan", "version 1", "now", "now, one of ten")]
        accepted = [total[f"accepted at {extra}"] / sets for extra in IMPROVEMENTS]
        print(
            f"{name:32}" + "".join(f"{rate:7.1%}" for rate in wrong)
            + f" | {total['reach'] / sets:.4f} |" + "".join(f"{rate:6.0%}" if rate >= 0.1 else f"{rate:6.1%}"
                                                          for rate in accepted)
        )  # fmt: skip
    worst = max(math.sqrt(rate * (1 - rate) / repetitions) for rate in (0.05, 0.2))
    print(
        f"Chance alone moves these rates by up to {2 * math.sqrt(0.05 * 0.95 / repetitions):.1%} near 5% and by up to"
    )
    print(f"{2 * worst:.1%} near 20%.")


# ---- calibration ----

# What is done to the true probabilities to get the forecasts: a power (above 1: too bold), and a shift towards home.
FORECASTERS: Final[Mapping[str, tuple[float, float]]] = {
    "right": (1.0, 0.0),
    "slightly too bold (slope 0.95)": (1 / 0.95, 0.0),
    "too bold (slope 0.8)": (1 / 0.8, 0.0),
    "too cautious (slope 1.25)": (1 / 1.25, 0.0),
    "home wins too likely by 0.02": (1.0, 0.02),
    "home wins too likely by 0.04": (1.0, 0.04),
}


def try_calibration(matches: Sequence[Scored], repetitions: int, job: tuple[str, int]) -> Counter[str]:
    name, part = job
    power, shift = FORECASTERS[name]
    random = np.random.default_rng([SEED, 1, list(FORECASTERS).index(name), part])
    passed: Counter[str] = Counter()
    for _ in range(repetitions):
        strength = random.normal(scale=0.55, size=len(matches))
        scores = np.stack([0.25 + strength, np.full(len(matches), -0.12), -strength], axis=1)
        truth = np.exp(scores) / np.exp(scores).sum(axis=1, keepdims=True)
        outcomes = (random.random((len(matches), 1)) > np.cumsum(truth, axis=1)).sum(axis=1)
        given = truth**power / (truth**power).sum(axis=1, keepdims=True)
        given = given * (1 - shift / (1 - given[:, :1].mean())) + np.array([shift / (1 - given[:, 0].mean()), 0, 0])
        scored = [
            replace(one, probabilities=(float(p[0]), float(p[1]), float(p[2])), outcome=int(outcome))
            for one, p, outcome in zip(matches, given, outcomes, strict=True)
        ]
        parts = {
            "three folds": scored,
            "Premier League, three folds": [one for one in scored if one.competition == PREMIER_LEAGUE],
            "final test": [one for one in scored if one.start_year == CONFIRMING_FOLD.score],  # of the same size
        }
        for standard, chosen in parts.items():
            passed[standard] += all(rule.passed for rule in measure(chosen, PRODUCTION_CALIBRATION[standard]))
    return passed


def report_calibration(repetitions: int) -> None:
    parts = 4
    jobs = [(name, part) for name in FORECASTERS for part in range(parts)]
    with ProcessPoolExecutor() as pool:
        results = list(pool.map(partial(try_calibration, calendar(), repetitions // parts), jobs))
    print(f"{repetitions} invented sets each. How often the standards are fulfilled:")
    print(f"{'forecasts':34}" + "".join(f"{name:>30}" for name in PRODUCTION_CALIBRATION))
    for name in FORECASTERS:
        total: Counter[str] = sum((one for job, one in zip(jobs, results, strict=True) if job[0] == name), Counter())
        print(f"{name:34}" + "".join(f"{total[one] / repetitions:30.1%}" for one in PRODUCTION_CALIBRATION))


STUDIES: Final[Mapping[str, tuple[Callable[[int], None], int]]] = {
    "intervals": (report_intervals, 2000),
    "calibration": (report_calibration, 400),
}


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m research.simulate", description=__doc__.split("\n")[0])
    parser.add_argument("study", choices=STUDIES)
    parser.add_argument("--repetitions", type=int)
    chosen = parser.parse_args(argv)
    study, usual = STUDIES[chosen.study]
    study(chosen.repetitions or usual)
    return 0


if __name__ == "__main__":
    sys.exit(main())
