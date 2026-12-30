"""How often are our own rules wrong? Tried on invented numbers whose truth is known.

    uv run --locked --group research python -m research.simulate intervals      # false alarms of one interval
    uv run --locked --group research python -m research.simulate acceptance     # and of the whole decision
    uv run --locked --group research python -m research.simulate calibration    # who passes the production standards
    uv run --locked --group research python -m research.simulate penalty        # how far to hold back fitted weights

Only the calendar and the teams of the three folds are real. No outcome is read, so nothing here depends on how good a
model turned out to be. The same seed gives the same numbers. docs/prediction-evaluation.md has the results.
"""

import argparse
import math
import sys
from collections import Counter, defaultdict
from collections.abc import Callable, Hashable, Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, replace
from functools import partial
from typing import Any, Final

import numpy as np
from numpy.typing import NDArray
from scipy.stats import norm  # type: ignore[import-untyped]  # SciPy has no type information
from scipy.stats import t as student

from research.calibration import measure
from research.compare import PREMIER_LEAGUE, Relations, Scored, judge, week_of
from research.context import corrected, fit_weights
from research.dataset import development_data, read_dataset
from research.metrics import Floats, log_losses
from research.protocol import ACCEPTANCE, CONFIRMING_FOLD, FOLDS, PRODUCTION_CALIBRATION, RELATED_WEEKS, WARM_UP
from research.replay import SENSITIVITY, STANDARD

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


def first_plan(
    matches: Sequence[Scored], relations: Relations, values: Floats, seed: int, *, samples: int = 1000, block: int = 4
) -> bool:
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
    teams = abs(np.mean(values)) > norm.ppf(0.975) * relations.error_by_teams(values)
    return bool(teams and (low > 0 or high < 0))


def version_1(relations: Relations, values: Floats) -> bool:
    """The interval of protocol 1: teams, and weeks up to 12 apart."""
    alone = float(np.var(values)) / len(values)
    variance = relations.error_by_teams(values) ** 2 + max(relations.error_by_weeks(values, 12) ** 2 - alone, 0)
    return bool(abs(np.mean(values)) > student.ppf(0.975, max(relations.weeks / 12 - 1, 1)) * math.sqrt(variance))


_VERSION_2: Final = 16  # weeks


def try_intervals(matches: Sequence[Scored], repetitions: int, job: tuple[str, int]) -> Counter[str]:
    """`repetitions` invented sets for one scenario, and how often each method finds something."""
    name, part = job
    random = np.random.default_rng([SEED, list(SCENARIOS).index(name), part])
    relations = Relations(matches)
    found: Counter[str] = Counter(sets=repetitions)
    for number in range(repetitions):
        values = invent(matches, SCENARIOS[name], random)
        mean = float(np.mean(values))
        found["ordinary"] += abs(mean) > norm.ppf(0.975) * float(np.std(values)) / math.sqrt(len(values))
        found["first plan"] += first_plan(matches, relations, values, number)
        found["version 1"] += version_1(relations, values)
        for method, related, confidence in (
            ("version 2", _VERSION_2, 0.95), ("now", RELATED_WEEKS, 0.95), ("now, two chains", RELATED_WEEKS, 0.975),
        ):  # fmt: skip
            interval = relations.difference(values, confidence=confidence, related=related).interval
            found[method] += interval.low > 0 or interval.high < 0
            found[f"reach, {method}"] += interval.high - mean  # type: ignore[assignment]  # a sum, for the mean
    return found


METHODS: Final = ("ordinary", "first plan", "version 1", "version 2", "now", "now, two chains")


def report_intervals(repetitions: int) -> None:
    totals = _in_parts(try_intervals, list(SCENARIOS), repetitions)
    print(f"{repetitions} invented sets each. A 95% interval should be wrong in 5% of them, the last one in 2.5%.")
    print(f"False alarms: {', '.join(METHODS)} | mean reach of version 2 and now")
    for name, total in totals.items():
        print(
            f"{name:32}" + "".join(f"{total[method] / repetitions:7.1%}" for method in METHODS)
            + " |" + "".join(f" {total[f'reach, {method}'] / repetitions:.4f}" for method in ("version 2", "now"))
        )  # fmt: skip
    print(f"Chance alone moves a rate near 5% by up to {2 * math.sqrt(0.05 * 0.95 / repetitions):.1%}.")


def _in_parts[Name: Hashable](
    study: Callable[[Sequence[Scored], int, tuple[Name, int]], Counter[str]],
    names: Sequence[Name],
    repetitions: int,
    parts: int = 4,
) -> dict[Name, Counter[str]]:
    """The same study in independent parts at once. Their number is fixed, so that every computer gives the same."""
    jobs = [(name, part) for name in names for part in range(parts)]
    with ProcessPoolExecutor() as pool:
        results = list(pool.map(partial(study, calendar(), repetitions // parts), jobs))
    totals: dict[Name, Counter[str]] = {name: Counter() for name in names}
    for (name, _), one in zip(jobs, results, strict=True):
        totals[name].update(one)
    return totals


# ---- the whole decision ----


@dataclass(frozen=True)
class Drift:
    """How reality moves away from what the models assume, unknown to all of them, in the units of a team's strength
    below. 0.1 is worth about 4 percentage points for a home win between equal teams."""

    teams: float = 0  # the strength of a team, for a season
    leagues: float = 0  # home advantage in one season of a competition
    weeks: float = 0  # home advantage everywhere, a new push each week
    lasting: float = 0.7


REALITIES: Final[Mapping[str, Drift]] = {
    "as the models assume": Drift(),
    "teams change, for a season": Drift(teams=0.25),
    "home advantage by league": Drift(leagues=0.12),
    "weeks, half gone after 2": Drift(weeks=0.15),
    "weeks, half gone after 4": Drift(weeks=0.15, lasting=0.85),
    "small weeks, half gone after 14": Drift(weeks=0.05, lasting=0.95),
    "weeks, half gone after 14": Drift(weeks=0.15, lasting=0.95),
    "all of them": Drift(teams=0.2, leagues=0.06, weeks=0.1),
    "all of them, slow weeks": Drift(teams=0.2, leagues=0.06, weeks=0.1, lasting=0.95),
}
_COMPARISONS: Final = 8  # as many as the experiment with ratings announces
_CHAINS: Final = 2  # and in how many chains
# How far two models are apart, and by how much one of them is truly better, in log loss per match.
_APART: Final[Mapping[str, tuple[float, tuple[float, ...]]]] = {
    "two different models": (0.25, (0.005, 0.01, 0.02, 0.03)),
    "a model with one more part": (0.07, (0.001, 0.002, 0.004)),
}
_TIMES: Final = 0.03  # how much a forecast changes under other assumptions about time
_INFORMATION: Final = 0.64  # what the true mean of a difference is, for each unit of it below


class World:
    """The calendar, prepared for inventing seasons."""

    def __init__(self, matches: Sequence[Scored]) -> None:
        self.relations, self.count = Relations(matches), len(matches)
        sides = [[(one.teams[side], one.start_year) for one in matches] for side in (0, 1)]
        self._seasonal = _index([*sides[0], *sides[1]])
        self._always = _index([(team,) for side in sides for team, _ in side])
        self._leagues = _index([(one.competition, one.start_year) for one in matches])
        weeks = [(one.start_year, week_of(one.cutoff)) for one in matches]
        self._weeks = _index(weeks)
        self._years = [year for year, _ in sorted(set(weeks))]

    def _per_team(self, index: tuple[NDArray[np.int64], int], random: np.random.Generator) -> Floats:
        """Home minus away, for values that belong to a team."""
        values = random.normal(size=index[1])[index[0]]
        found: Floats = values[: self.count] - values[self.count :]
        return found

    def drift(self, reality: Drift, random: np.random.Generator) -> Floats:
        effects, value = np.zeros(len(self._years)), 0.0
        for number, year in enumerate(self._years):
            if number == 0 or year != self._years[number - 1]:
                value = float(random.normal()) / math.sqrt(1 - reality.lasting**2)
            else:
                value = reality.lasting * value + float(random.normal())
            effects[number] = reality.weeks * value
        leagues, count = self._leagues
        found: Floats = (
            reality.teams * self._per_team(self._seasonal, random)
            + reality.leagues * random.normal(size=count)[leagues]
            + effects[self._weeks[0]]
        )
        return found

    def disagreement(self, random: np.random.Generator) -> Floats:
        """What two models see differently: a third each about home advantage, about teams, and by match."""
        about_teams = self._per_team(self._always, random) / math.sqrt(2)
        home = float(random.choice((-1.0, 1.0)))
        found: Floats = (home + about_teams + random.normal(size=self.count)) / math.sqrt(3)
        return found


def _index(keys: Sequence[tuple[Any, ...]]) -> tuple[NDArray[np.int64], int]:
    numbers = {key: number for number, key in enumerate(sorted(set(keys)))}
    return np.array([numbers[key] for key in keys]), len(numbers)


def probabilities_of(strength: Floats) -> Floats:
    """Home, draw and away for a home team that is stronger by this much."""
    scores = np.stack([0.25 + strength, np.full(len(strength), -0.12), -strength], axis=1)
    powers = np.exp(scores - scores.max(axis=1, keepdims=True))
    found: Floats = powers / powers.sum(axis=1, keepdims=True)
    return found


def _with(matches: Sequence[Scored], probabilities: Floats, outcomes: Any) -> list[Scored]:
    return [
        replace(one, probabilities=(float(p[0]), float(p[1]), float(p[2])), outcome=int(outcome))
        for one, p, outcome in zip(matches, probabilities, outcomes, strict=True)
    ]


def try_acceptance(
    matches: Sequence[Scored], repetitions: int, job: tuple[tuple[str, str, float], int]
) -> Counter[str]:
    """Pairs of models on the same invented seasons, judged by the real rules. In each pair the two are equally wrong
    on average, except that the first candidate may be truly better."""
    (name, kind, better), part = job
    world, size = World(matches), _APART[kind][0] * 1.25
    chosen = [list(REALITIES).index(name), list(_APART).index(kind), round(better * 10_000)]
    random = np.random.default_rng([SEED, 2, *chosen, part])
    # The truth is moved towards the first candidate, which makes it better by this much on average.
    towards = better / (2 * _INFORMATION * (size / 2) ** 2) if better else 0.0
    rules = {
        "version 2": (_COMPARISONS, _VERSION_2, range(_COMPARISONS)),  # every comparison at a level of its own
        "now": (_CHAINS, RELATED_WEEKS, range(_CHAINS)),  # the first step of each chain; later ones need it
        "three chains": (3, RELATED_WEEKS, range(3)),  # as in the experiment with goal models
    }
    # Its own chance, so that the older columns give the numbers they always gave.
    of_its_own = np.random.default_rng([SEED, 3, *chosen, part])
    found: Counter[str] = Counter(sets=repetitions)
    for _ in range(repetitions):
        strength = random.normal(scale=0.55, size=len(matches))
        apart = [size * world.disagreement(random) / 2 for _ in range(1 if better else _COMPARISONS)]
        truth = probabilities_of(strength + world.drift(REALITIES[name], random) + towards * apart[0])
        outcomes = (random.random((len(matches), 1)) > np.cumsum(truth, axis=1)).sum(axis=1).clip(0, 2)
        gains = [
            log_losses(probabilities_of(strength - one), outcomes)
            - log_losses(probabilities_of(strength + one), outcomes)
            for one in apart
        ]
        found["mean"] += float(np.mean(gains[0]))  # type: ignore[assignment]  # sums, for the means
        found["deviation"] += float(np.std(gains[0]))  # type: ignore[assignment]
        found["weeks"] += (  # type: ignore[assignment]
            world.relations.error_by_weeks(gains[0]) / float(np.std(gains[0])) * math.sqrt(len(matches))
        )
        for rule, (level, related, some) in rules.items():
            accepted = passed = False
            for number in some:
                if number >= len(apart):
                    break
                interval = world.relations.difference(
                    gains[number], confidence=1 - ACCEPTANCE.significance / level, related=related
                ).interval
                if interval.low <= 0:
                    continue  # the other rules cannot save it
                passed = True
                chance = of_its_own if rule == "three chains" else random
                accepted |= _judged(matches, strength, apart[number], outcomes, level, related, chance)
            found[f"{rule}, interval"] += passed
            found[rule] += accepted
    return found


def _judged(
    matches: Sequence[Scored], strength: Floats, apart: Floats, outcomes: Any, chains: int, related: int,
    random: np.random.Generator,
) -> bool:  # fmt: skip
    def both(change: float) -> tuple[list[Scored], list[Scored]]:
        first, second = (
            _with(matches, probabilities_of(strength + side + change * random.normal(size=len(matches))), outcomes)
            for side in (apart, -apart)
        )
        return first, second

    candidate, reference = both(0)
    timings = {timing.name: both(_TIMES) for timing in SENSITIVITY}
    return judge(candidate, reference, chains=chains, sensitivity=timings, related=related).accepted


_FOR_POWER: Final = ("as the models assume", "teams change, for a season", "weeks, half gone after 4",
                     "all of them, slow weeks")  # fmt: skip


def report_acceptance(repetitions: int) -> None:
    some = "two different models"
    equal = [(name, some, 0.0) for name in REALITIES]
    better = [(name, kind, gain) for kind, (_, gains) in _APART.items() for gain in gains for name in _FOR_POWER]
    fewer = repetitions // 4  # how often something is found need not be known as closely
    totals = _in_parts(try_acceptance, equal, repetitions, 8) | _in_parts(try_acceptance, better, fewer, 8)
    print(f"{repetitions} invented sets of seasons each, {fewer} where a candidate is better.")
    print(f"No candidate is better. A family of {_COMPARISONS} comparisons accepts at least one: version 2 by the")
    print("interval alone and by all rules, now with two chains and with three (both ways) | weeks against independent")
    for key in equal:
        total = totals[key]
        rules = ("version 2", "now", "three chains")
        rates = [total[one] / repetitions for rule in rules for one in (f"{rule}, interval", rule)]
        print(f"{key[0]:32}" + "".join(f"{rate:7.1%}" for rate in rates) + f" | {total['weeks'] / repetitions:.1f}")
    print("One candidate is better. It is accepted by version 2, now with two and with three chains | true improvement")
    print("seen, spread of a match")
    for key in better:
        total = totals[key]
        print(
            f"{key[1]:28}+{key[2]:<6} {key[0]:28}{total['version 2'] / fewer:6.0%}"
            f"{total['now'] / fewer:6.0%}{total['three chains'] / fewer:6.0%} | {total['mean'] / fewer:+.4f}, "
            f"{total['deviation'] / fewer:.2f}"
        )
    print(f"Chance alone moves a rate near 5% by up to {2 * math.sqrt(0.05 * 0.95 / repetitions):.1%} and one near 50%")
    print(f"by up to {1 / math.sqrt(fewer):.1%}.")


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
        scored = _with(matches, given, outcomes)
        parts = {
            "three folds": scored,
            "Premier League, three folds": [one for one in scored if one.competition == PREMIER_LEAGUE],
            "final test": [one for one in scored if one.start_year == CONFIRMING_FOLD.score],  # of the same size
        }
        for standard, chosen in parts.items():
            passed[standard] += all(rule.passed for rule in measure(chosen, PRODUCTION_CALIBRATION[standard]))
    return passed


def report_calibration(repetitions: int) -> None:
    totals = _in_parts(try_calibration, list(FORECASTERS), repetitions)
    print(f"{repetitions} invented sets each. How often the standards are fulfilled:")
    print(f"{'forecasts':34}" + "".join(f"{name:>30}" for name in PRODUCTION_CALIBRATION))
    for name, total in totals.items():
        print(f"{name:34}" + "".join(f"{total[one] / repetitions:30.1%}" for one in PRODUCTION_CALIBRATION))


# ---- the penalty of fitted weights ----

SPREADS: Final = (0.025, 0.05, 0.1, 0.2, None)  # of the penalty in context.py; None: no penalty
# What two circumstances together could truly be worth, in log loss per match: from nothing to more than any milestone
# so far would call small.
WORTH: Final = (0.0, 0.0005, 0.001, 0.002, 0.004)
_PER_SEASON: Final = 1925


def try_penalty(repetitions: int, job: tuple[float, int]) -> dict[str, float]:
    """Two circumstances: one that varies in every match, like form, and one that differs in 6% of them, like a match in
    the Champions League. Weights are fitted on one, two or three invented seasons. What they win is measured against
    the invented truth itself, so no luck of a scored season is in it."""
    worth, part = job
    random = np.random.default_rng([SEED, 2, WORTH.index(worth), part])
    total: dict[str, float] = defaultdict(float)
    for _ in range(repetitions):
        for seasons in (1, 2, 3):
            count = seasons * _PER_SEASON
            strength = random.normal(scale=0.55, size=count + _PER_SEASON)
            scores = np.stack([0.25 + strength, np.full(len(strength), -0.12), -strength], axis=1)
            base = np.exp(scores) / np.exp(scores).sum(axis=1, keepdims=True)
            rare = (random.random(len(strength)) < 0.06) * random.choice((-1.0, 1.0), len(strength))
            values = np.stack([0.23 * random.normal(size=len(strength)), rare], axis=1)
            sizes = np.sqrt((values**2).mean(axis=0))
            signs = np.array([0.5, 0.0, -0.5])
            variance = float((base @ signs**2 - (base @ signs) ** 2).mean())
            # Each is worth half. Near 0 a weight is worth its square times the information, halved.
            weights = random.choice((-1.0, 1.0), 2) * math.sqrt(worth / variance) / sizes
            truth = corrected(base, values @ weights)
            outcomes = (random.random((len(truth), 1)) > np.cumsum(truth, axis=1)).sum(axis=1)
            later = slice(count, None)
            for spread in SPREADS:
                found = fit_weights(base[:count], values[:count], outcomes[:count], spread).values
                given = corrected(base[later], values[later] @ found)
                won = (truth[later] * (np.log(given) - np.log(base[later]))).sum(axis=1).mean()
                total[f"{seasons} {spread}"] += won
    return dict(total)


def report_penalty(repetitions: int) -> None:
    parts = 8
    jobs = [(worth, part) for worth in WORTH for part in range(parts)]
    with ProcessPoolExecutor() as pool:
        results = list(pool.map(partial(try_penalty, repetitions // parts), jobs))
    won = {(worth, f"{seasons} {spread}"): 0.0 for worth in WORTH for seasons in (1, 2, 3) for spread in SPREADS}
    for (worth, _), one in zip(jobs, results, strict=True):
        for name, value in one.items():
            won[worth, name] += value / repetitions
    names = [str(spread) for spread in SPREADS]
    print(f"{repetitions} invented sets each. Log loss won per match on new matches, in units of 0.0001:")
    print(f"{'seasons fitted on, truly worth':34}" + "".join(f"{name:>9}" for name in names))
    most = dict.fromkeys(names, 0.0)
    for seasons in (1, 2, 3):
        for worth in WORTH:
            row = [won[worth, f"{seasons} {name}"] for name in names]
            print(f"{f'{seasons}, {worth}':34}" + "".join(f"{10000 * value:9.2f}" for value in row))
            for name, value in zip(names, row, strict=True):
                most[name] = max(most[name], max(row) - value)
    print(f"{'most that it loses to the best':34}" + "".join(f"{10000 * most[name]:9.2f}" for name in names))
    print(f"smallest: {min(names, key=lambda name: most[name])}")


STUDIES: Final[Mapping[str, tuple[Callable[[int], None], int]]] = {
    "intervals": (report_intervals, 2000),
    "acceptance": (report_acceptance, 1600),
    "calibration": (report_calibration, 400),
    "penalty": (report_penalty, 400),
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
