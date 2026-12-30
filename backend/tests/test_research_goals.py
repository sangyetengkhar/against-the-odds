"""Goal models: scores by hand and by another formula, fits against another optimiser, invented leagues whose truth is
known, what happens when something is missing or fails, and the proof that nothing from the future gets in."""

import json
import math
import multiprocessing
from collections.abc import Iterator
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from functools import partial
from itertools import permutations
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
from research_support import fill, reading
from scipy.optimize import approx_fprime, minimize  # type: ignore[import-untyped]
from scipy.stats import poisson as scipy_poisson  # type: ignore[import-untyped]
from scipy.stats import skellam

from app.canonical.ties import Outcome
from app.db.engine import Database
from research import goalreport, goals, original
from research.average import Average
from research.compare import Scored
from research.dataset import Dataset, read_dataset, read_identity, read_outcomes, read_scores
from research.elo import CUP, NEUTRAL_GROUND, NO_RESULT, START, Elo, EloForecaster, Outcomes, Ratings
from research.elo import Settings as EloSettings
from research.experiment import forecast_fold, forecasts_document, read_family, read_forecast
from research.goals import (
    FIT_FAILED,
    OUT_OF_RANGE,
    GoalForecaster,
    GoalModel,
    Past,
    Problem,
    Settings,
    Strengths,
    from_document,
)
from research.ledger import Ledger
from research.metrics import Floats
from research.models import OUTCOMES, Forecast
from research.protocol import FOLDS
from research.replay import SENSITIVITY, STANDARD, TIMINGS, Match, Moment, Result, Season
from research.report import build, report, tables
from research.run import Workspace, chains_counted, compare, run
from research.scorelines import MOST_EXPECTED, allowed, outcomes, score_losses, table

FAMILY = read_family("goals")
ALL_PARTS = FAMILY.variants["goals-dixon-coles"].settings
DIXON = "goals-dixon-coles"
DAY = date(2022, 9, 1)
TEAMS = Settings(strength=0.5)


def result(
    home: int, away: int, score: tuple[int, int], *, day: date = DAY, where: str = "a", stage: str = "s",
    year: int = 2022,
) -> Result:  # fmt: skip
    return Result(f"{where}/{day}/{home}/{away}", 0, where, year, stage, home, away, day, *score)


def match(
    home: int, away: int, *, where: str = "a", stage: str = "s", number: int = 0, year: int = 2022, day: date = DAY
) -> Match:
    facts: Any = SimpleNamespace(query=SimpleNamespace(cutoff=datetime(day.year, day.month, day.day, 15, tzinfo=UTC)))
    return Match(f"{where}/{year}/{number}", number, where, year, stage, home, away, facts)


# ---- scores ----


def test_probabilities_of_scores_by_hand() -> None:
    grid = table(2.0, 1.0)
    assert grid[0, 0] == pytest.approx(math.exp(-3))
    assert grid[2, 1] == pytest.approx(2 * math.exp(-2) * math.exp(-1))
    assert score_losses(np.array([2.0]), np.array([1.0]), np.array([[2, 1]]))[0] == pytest.approx(3 - math.log(2))
    # Home wins by a single goal or more, against the distribution of the difference of two Poisson numbers.
    home, draw, away = outcomes(np.array([2.0]), np.array([1.0]))[0]
    assert home == pytest.approx(1 - skellam.cdf(0, 2, 1), abs=1e-12)
    assert draw == pytest.approx(skellam.pmf(0, 2, 1), abs=1e-12)
    assert away == pytest.approx(skellam.cdf(-1, 2, 1), abs=1e-12)


@pytest.mark.parametrize("rho", [-0.2, -0.07, 0.0, 0.05, 0.2])
@pytest.mark.parametrize("means", [(0.02, 0.02), (0.02, 10.0), (1.4, 1.1), (3.2, 0.4), (10.0, 10.0)])
def test_scores_and_outcomes_are_one_distribution(means: tuple[float, float], rho: float) -> None:
    grid = table(*means, rho)
    assert (grid > 0).all()
    assert grid.sum() == pytest.approx(1, abs=1e-12)  # the correction needs no normalising, and nothing is cut off
    home, away = np.array([means[0]]), np.array([means[1]])
    from_grid = [np.tril(grid, -1).sum(), np.trace(grid), np.triu(grid, 1).sum()]
    assert outcomes(home, away, rho)[0] == pytest.approx(from_grid, abs=1e-12)
    # The expected goals of both teams stay what they were.
    goal = np.arange(len(grid))
    assert grid.sum(axis=1) @ goal == pytest.approx(means[0], abs=1e-9)
    assert grid.sum(axis=0) @ goal == pytest.approx(means[1], abs=1e-9)
    scores = np.array([(0, 0), (0, 1), (1, 0), (1, 1), (2, 1), (0, 4)])
    many = np.full(6, means[0]), np.full(6, means[1])
    assert np.exp(-score_losses(*many, scores, rho)) == pytest.approx(grid[scores[:, 0], scores[:, 1]], rel=1e-9)


def test_the_correction_by_hand() -> None:
    plain, corrected = table(1.5, 1.2), table(1.5, 1.2, -0.1)
    ratio = corrected / plain
    assert ratio[0, 0] == pytest.approx(1 + 1.5 * 1.2 * 0.1)
    assert ratio[0, 1] == pytest.approx(1 - 1.5 * 0.1)
    assert ratio[1, 0] == pytest.approx(1 - 1.2 * 0.1)
    assert ratio[1, 1] == pytest.approx(1.1)
    ratio[:2, :2] = 1
    assert (ratio == 1).all()  # no other score changes
    moved = 0.1 * 1.5 * 1.2 * math.exp(-2.7)
    before, after = (outcomes(np.array([1.5]), np.array([1.2]), rho)[0] for rho in (0.0, -0.1))
    assert after - before == pytest.approx([-moved, 2 * moved, -moved])
    assert (table(1.5, 1.2, 0.0) == plain).all()


def test_rho_stays_where_every_probability_is_above_zero() -> None:
    home, away = np.array([8.0, 1.0, 0.5]), np.array([0.5, 1.0, 9.0])
    for rho in (-1.0, 1.0):
        here = allowed(rho, home, away)
        for factor in (1 - home * away * here, 1 + home * here, 1 + away * here, 1 - here):
            assert (factor > 0).all()
    assert (allowed(-0.05, home, away) == -0.05).all()  # and is not touched where it is fine


def test_very_many_and_very_few_goals() -> None:
    few, many = np.array([0.02]), np.array([MOST_EXPECTED])
    for means in ((few, few), (few, many), (many, many)):
        found = outcomes(*means, -0.2)[0]
        assert (found > 0).all()
        assert found.sum() == pytest.approx(1)
    assert np.isfinite(score_losses(few, few, np.array([[9, 9]]))).all()
    assert table(10, 10)[:10, :10] == pytest.approx(
        np.outer(*(scipy_poisson.pmf(np.arange(10), 10) for _ in range(2))), rel=1e-9
    )


# ---- one fit ----


def some_results(teams: int = 6, matches: int = 60, seed: int = 3) -> Any:
    random = np.random.default_rng(seed)
    rows = []
    for _ in range(matches):
        home, away = random.choice(teams, 2, replace=False)
        rows.append((home, away, random.integers(2), random.integers(700_000, 700_400), *random.poisson((1.6, 1.1)),
                     random.integers(3)))  # fmt: skip
    return np.array(rows, dtype=np.int64)


@pytest.mark.parametrize("parts", [
    Settings(), TEAMS, Settings(strength=0.5, half_life=200.0), Settings(strength=0.4, half_life=300.0, openness=0.3),
    Settings(strength=0.4, openness=0.3, home=False, rates=False),
], ids=["without teams", "strength", "decay", "openness", "without home and rates"])  # fmt: skip
def test_a_fit_against_numerical_derivatives_and_another_optimiser(parts: Settings) -> None:
    levels = np.array([0, 0, -0.3, 0, -0.2, 0])
    problem = Problem(some_results(), 700_400, levels, 2, parts)
    size = len(problem.precision)
    point = np.random.default_rng(1).normal(0, 0.2, size)
    gradient, matrix = problem._derivatives(point)
    assert gradient == pytest.approx(approx_fprime(point, problem.value, 1e-7), abs=1e-3)
    assert -matrix == pytest.approx(approx_fprime(point, problem.gradient, 1e-6), abs=1e-3)
    assert (np.linalg.eigvalsh(matrix) > 0).all()  # so there is one solution

    found, steps = problem.solve(point)
    assert found is not None
    assert steps < 10
    assert np.abs(problem.gradient(found)).max() < 1e-7
    other = minimize(lambda x: -problem.value(x), np.zeros(size), jac=lambda x: -problem.gradient(x), method="BFGS",
                     options={"gtol": 1e-8})  # fmt: skip
    assert found == pytest.approx(other.x, abs=1e-5)
    far, _ = problem.solve(point + 8)  # a bad start, where whole steps go wrong
    assert far == pytest.approx(found, abs=1e-6)


def test_a_fit_by_hand() -> None:
    """One result, 3-1: what the team is worth balances the surprise against the distance from its middle value."""
    results = np.array([[0, 1, 0, 700_000, 3, 1, 0]])  # on neutral ground
    problem = Problem(results, 700_000, np.zeros(2), 1, TEAMS)
    found, _ = problem.solve(np.zeros(len(problem.precision)))
    assert found is not None
    average, strength = found[0], found[-2:]
    home, away = (math.exp(average + found[3] + side * (strength[0] - strength[1]) / 2) for side in (1, -1))
    assert strength[0] == -strength[1]  # the middle of all teams stays where it is
    assert strength[0] / 0.5**2 == pytest.approx(((3 - 1) - (home - away)) / 2)
    old, _ = Problem(results, 700_100, np.zeros(2), 1, replace(TEAMS, half_life=100.0)).solve(found)
    assert old is not None
    assert 0 < old[-2] < strength[0]  # after one half-life the same result says less


def test_only_differences_and_the_results_matter_not_their_order() -> None:
    rows = [result(1, 2, (2, 0)), result(3, 4, (1, 1)), result(2, 3, (0, 3)), result(4, 1, (0, 0))]
    first, second = Strengths(replace(TEAMS, openness=0.2)), Strengths(replace(TEAMS, openness=0.2))
    for one in rows:
        first.learn(one)
    for one in reversed(rows):
        second.learn(one)
    for model in (first, second):
        model.before_forecast(match(1, 2), DAY)
    for team in (1, 2, 3, 4):
        assert first.strength(team) == pytest.approx(second.strength(team), abs=1e-9)
        assert first.openness(team) == pytest.approx(second.openness(team), abs=1e-9)
    assert sum(first.strength(team) for team in (1, 2, 3, 4)) == pytest.approx(0, abs=1e-9)
    assert first.strength(3) > first.strength(4) > first.strength(2)


def test_a_failed_fit_keeps_the_last_numbers_and_says_so(monkeypatch: pytest.MonkeyPatch) -> None:
    model = GoalForecaster(TEAMS, 0.0)
    model.learn(result(1, 2, (4, 0)))
    before = model.forecast(match(1, 2))
    monkeypatch.setattr(Problem, "solve", lambda self, start: (None, 50))
    model.learn(result(1, 2, (0, 9), day=DAY + timedelta(days=1)))
    model.learn(result(5, 6, (0, 9), day=DAY + timedelta(days=1)))
    after = model.forecast(match(1, 2, day=DAY + timedelta(days=2)))
    assert tuple(after) == tuple(before)
    assert after.notes == (FIT_FAILED,)
    assert (model.strengths.failed, model.strengths.refits) == (1, 2)
    other = model.forecast(match(5, 6, day=DAY + timedelta(days=2)))  # no match is left out
    assert other.home > other.away
    monkeypatch.undo()
    assert FIT_FAILED not in model.forecast(match(1, 2, day=DAY + timedelta(days=3))).notes


def test_problems_without_a_solution_are_reported() -> None:
    problem = Problem(some_results(), 700_400, np.zeros(6), 2, TEAMS)
    problem.weights = problem.weights * np.nan
    assert problem.solve(np.zeros(len(problem.precision)))[0] is None


def test_refits_happen_once_a_day_and_use_what_was_known_before() -> None:
    model = GoalForecaster(TEAMS, 0.0)
    model.learn(result(1, 2, (1, 0)))
    first = model.forecast(match(1, 2))
    model.learn(result(1, 2, (0, 7)))
    assert model.forecast(match(1, 2)) == first  # the same day
    assert model.strengths.refits == 1
    assert model.forecast(match(1, 2, day=DAY + timedelta(days=1))).home < first.home


# ---- teams that are new, come back or are not known yet ----


def league(year: int, teams: tuple[int, ...], joined: set[int] | None, where: str = "a") -> Season:
    return Season(where, year, teams, None if joined is None else frozenset(joined))


LEVELS = Settings(strength=0.4, half_life=365.0, promoted=0.3, abroad=0.2)


def test_where_teams_enter() -> None:
    model = Strengths(LEVELS)
    model.start_season(league(2021, (1, 2, 3), None))
    model.start_season(league(2021, (1, 7, 8), None, CUP))
    assert [model.strength(team) for team in (1, 2, 7, 9)] == [0, 0, -0.2, 0]
    model.start_season(league(2022, (1, 2, 4), {4}))
    assert model.strength(4) == -0.3
    # One clear win moves it, many decide: the assumption counts for less with every result.
    found = []
    for number in range(1, 13):
        model.learn(result(4, 1, (5, 0)))
        model.before_forecast(match(4, 1), DAY + timedelta(days=number))
        found.append(model.strength(4))
    assert found == sorted(found)
    assert -0.3 < found[0] < 0 < found[-1]
    assert model.strength(1) < 0
    model.start_season(league(2023, (1, 2, 4), set()))
    model.before_forecast(match(4, 1, year=2023, day=date(2023, 8, 1)), date(2023, 8, 1))
    assert model._level[4] == 0  # a team that stayed is like the others


def test_a_team_that_returns_falls_back_towards_where_teams_enter() -> None:
    model = Strengths(LEVELS)
    model.start_season(league(2020, (1, 2, 3), None))
    for number in range(20):
        model.learn(result(3, 1 + number % 2, (4, 0), day=date(2020, 9, 1), year=2020))
    model.before_forecast(match(3, 1, year=2020), date(2020, 9, 2))
    good = model.strength(3)
    model.start_season(league(2021, (1, 2, 4), {4}))
    model.start_season(league(2022, (1, 2, 3), {3}))
    model.before_forecast(match(3, 1), date(2022, 9, 2))
    assert -0.3 < model.strength(3) < good - 0.1
    model.before_forecast(match(3, 1), date(2040, 9, 2))
    assert model.strength(3) == pytest.approx(-0.3, abs=0.01)  # after a very long time nothing is left


def test_matches_before_the_list_of_teams_use_the_same_levels() -> None:
    """The deviation of four Elo forecasts (docs/elo-evaluation.md) must not happen here, in no competition."""
    model = Strengths(LEVELS)
    model.start_season(league(2021, (1, 2, 3), None))
    model.start_season(league(2021, (1, 7), None, CUP))
    model.learn(result(1, 2, (1, 0), day=date(2021, 9, 1), year=2021))
    early = match(9, 1, where=CUP)  # 9 has never been seen, and the list of 2022 is not known yet
    model.start_season(league(2022, (1, 2, 4), {4}))
    model.before_forecast(early, DAY)
    assert model.strength(9) == -0.2
    before = model.goals(early)
    model.start_season(league(2022, (1, 9), {9}, CUP))
    model.before_forecast(early, DAY)
    assert model.goals(early) == before
    # A league: 5 was not there last season, so it has joined. 1 and 2 were.
    opening = match(5, 1, year=2023, day=date(2023, 8, 1))
    model.before_forecast(opening, date(2023, 8, 1))
    assert (model._level[5], model._level[1]) == (-0.3, 0)
    returning = match(3, 2, year=2023, day=date(2023, 8, 1))  # not in 2022, so its old level is out of date
    refits = model.refits
    model.before_forecast(returning, date(2023, 8, 1))
    assert model._level[3] == -0.3
    assert model.refits == refits + 1  # what was fitted that day had assumed something else


def test_unknown_teams_and_neutral_ground_are_noted() -> None:
    model = GoalForecaster(Settings(strength=0.4, abroad=0.2), -0.05)
    model.start_season(league(2022, (1, 2), None))
    model.start_season(league(2022, (1, 7), None, CUP))
    for number in range(10):
        model.learn(result(1, 2, (2, 1), day=DAY - timedelta(days=number)))
    unknown = model.forecast(match(7, 1, where=CUP))
    assert unknown.notes == (NO_RESULT,)
    assert unknown.rho == -0.05
    final = model.forecast(match(1, 2, where=CUP, stage="final"))
    normal = model.forecast(match(1, 2, where=CUP))
    assert final.notes == (NEUTRAL_GROUND,)
    assert final.home < normal.home
    turned = model.forecast(match(2, 1, where=CUP, stage="final"))
    assert (turned.home, turned.away) == pytest.approx((final.away, final.home))


def test_impossible_expectations_are_limited_and_noted() -> None:
    model = GoalForecaster(Settings(strength=0.4), 0.0)
    model.strengths._shared = np.array([9.0, 0, 0])
    monkey: Any = model.strengths
    monkey.before_forecast = lambda *_: None
    found = model.forecast(match(1, 2))
    assert found.goals == (MOST_EXPECTED, MOST_EXPECTED)
    assert OUT_OF_RANGE in found.notes


def test_the_season_without_spectators_teaches_no_home_advantage() -> None:
    model = Strengths(TEAMS)
    for number in range(200):
        model.learn(result(number % 5, 5 + number % 7, (0, 3), day=date(2020, 10, 1), year=2020))
    model.before_forecast(match(1, 6), date(2020, 10, 2))
    assert model.shared()["home"] == pytest.approx(0, abs=1e-9)
    model.learn(result(1, 6, (3, 0)))
    model.before_forecast(match(1, 6), DAY)
    assert model.shared()["home"] > 0


# ---- invented leagues ----


class Country:
    """Leagues with known attack and defence. As a Training: outcomes and scores of the later seasons."""

    AVERAGE, HOME = 0.3, 0.25

    def __init__(
        self, *, years: int = 4, teams: int = 16, seed: int = 1, spread: float = 0.45, openness: float = 0.0,
        new_ones: float | None = None, rho: float = 0.0,
    ) -> None:  # fmt: skip
        random = np.random.default_rng(seed)
        self.strength = {team: float(random.normal(0, spread)) for team in range(teams)}
        self.openness = {team: float(random.normal(0, openness)) for team in range(teams)}
        self.years, self.outcomes, self.moments = tuple(range(2021, 2020 + years)), {}, list[Moment]()
        self.scores: dict[int, tuple[int, int]] = {}
        self.truth: list[Floats] = []
        members, number, before = list(range(teams)), 0, tuple[Result, ...]()
        for year in range(2020, 2020 + years):
            joined = frozenset[int]()
            if new_ones is not None and year > 2020:
                fresh = tuple(range(len(self.strength), len(self.strength) + 3))
                members, joined = [*members[3:], *fresh], frozenset(fresh)
                for team in fresh:
                    self.strength[team] = -new_ones + float(random.normal(0, 0.1))
                    self.openness[team] = 0.0
            pairs = [tuple(pair) for pair in permutations(members, 2)]
            random.shuffle(pairs)
            season = Season("a", year, tuple(members), joined if year > 2020 else None)
            for week in range(len(pairs) // (teams // 2)):
                matches, results = [], []
                day = date(year, 8, 10) + timedelta(days=7 * week)
                for one, other in pairs[week * (teams // 2) : (week + 1) * (teams // 2)]:
                    number += 1
                    middle = self.AVERAGE + (self.openness[one] + self.openness[other]) / 2
                    apart = self.HOME + self.strength[one] - self.strength[other]
                    means = math.exp(middle + apart / 2), math.exp(middle - apart / 2)
                    grid = table(*means, rho, 15)
                    drawn = int(random.choice(grid.size, p=(grid / grid.sum()).ravel()))
                    score = divmod(drawn, 16)
                    matches.append(match(one, other, number=number, year=year, day=day))
                    results.append(result(one, other, score, day=day, year=year))
                    if year in self.years:
                        order = 0 if score[0] > score[1] else 1 if score[0] == score[1] else 2
                        self.outcomes[number], self.scores[number] = OUTCOMES[order], score
                        self.truth.append(outcomes(np.array([means[0]]), np.array([means[1]]), rho)[0])
                cutoff = datetime(day.year, day.month, day.day, 15, tzinfo=UTC)
                self.moments.append(Moment(cutoff, (season,) if week == 0 else (), before, tuple(matches)))
                before = tuple(results)

    def replay(self) -> Iterator[Moment]:
        return iter(self.moments)


def played(model: GoalForecaster, country: Country) -> GoalForecaster:
    for moment in country.moments:
        for season in moment.seasons:
            model.start_season(season)
        for one in moment.results:
            model.learn(one)
    last = country.moments[-1].matches[0]
    model.strengths.before_forecast(last, date(2030, 1, 1))
    return model


def test_known_strengths_are_recovered() -> None:
    country: Any = Country(openness=0.25)
    model = GoalModel(strength=True, attack_and_defence=True).fit(country)
    assert isinstance(model, GoalForecaster)
    played(model, country)
    assert model.strengths.settings.openness > 0
    # Over other seeds: correlations of 0.92 to 0.99 and of 0.84 to 0.95, because goals at both ends say less.
    for truth, found, least in (
        (country.strength, model.strengths.strength, 0.9), (country.openness, model.strengths.openness, 0.8)
    ):  # fmt: skip
        true = np.array(list(truth.values()))
        guess = np.array([found(team) for team in truth])
        assert np.corrcoef(true, guess)[0, 1] > least
        assert 0.5 < np.polyfit(true, guess, 1)[0] < 1.2  # nearer to the middle than the truth, rarely further
    shared = model.strengths.shared()
    assert shared["home"] == pytest.approx(Country.HOME, abs=0.08)
    assert shared["average"] == pytest.approx(math.exp(Country.AVERAGE + np.mean(list(country.openness.values()))),
                                              rel=0.05)  # fmt: skip


def test_the_forecasts_are_nearly_as_good_as_the_truth() -> None:
    country: Any = Country(seed=4)
    model = GoalModel(strength=True).fit(country)
    assert isinstance(model, GoalForecaster)
    happened = np.array([OUTCOMES.index(one) for one in country.outcomes.values()])
    truth = -np.log(np.array(country.truth)[np.arange(len(happened)), happened]).mean()
    nothing = -np.log(np.bincount(happened) / len(happened))[happened].mean()
    assert truth - 0.02 < model.fitted["logLoss"] < truth + 0.25 * (nothing - truth)


def test_parts_stay_off_without_a_reason_and_come_on_with_one() -> None:
    model = GoalModel(strength=True, decay=True, seasons=True, attack_and_defence=True, low_scores=True)
    on = []
    for seed in range(3):
        calm: Any = Country(seed=seed)
        found = model.fit(calm)
        assert isinstance(found, GoalForecaster)
        settings = found.strengths.settings
        assert (settings.promoted, settings.abroad) == (0, 0)
        assert settings.half_life is not None
        assert settings.half_life >= 730  # strengths that never change: old matches are as good as new ones
        assert abs(found.rho) < 0.08
        on.append(settings.openness > 0)
    assert sum(on) <= 1  # by the price of a part, chance switches it on in about one of six cases

    changing: Any = Country(seed=2, new_ones=0.6)
    lower = GoalModel(strength=True, seasons=True).fit(changing)
    assert isinstance(lower, GoalForecaster)
    assert lower.strengths.settings.promoted >= 0.3


def test_a_correction_of_low_scores_is_recovered() -> None:
    found = []
    for seed in range(4):
        country: Any = Country(rho=-0.15, years=5, seed=seed)
        model = GoalModel(strength=True, low_scores=True).fit(country)
        assert isinstance(model, GoalForecaster)
        found.append(model.rho)
    assert np.mean(found) == pytest.approx(-0.15, abs=0.04)  # one of them varies by 0.026


def test_other_processes_give_the_same(monkeypatch: pytest.MonkeyPatch) -> None:
    country: Any = Country(years=2, teams=8)
    ways = [Settings(strength=spread, half_life=365.0) for spread in (0.3, 0.6)]
    with Past(country) as past:
        alone = past.try_all(ways)
        assert past._pool is None
    monkeypatch.setattr(goals, "_ENOUGH_FOR_PROCESSES", 1)
    # Linux would start them through a local socket, which a unit test may not open
    spawning = partial(ProcessPoolExecutor, mp_context=multiprocessing.get_context("spawn"))
    monkeypatch.setattr(goals, "ProcessPoolExecutor", spawning)
    with Past(country) as past:
        together = past.try_all(ways)
        assert past._pool is not None
    for one, other in zip(alone, together, strict=True):
        assert (one.goals == other.goals).all()
        assert (one.outcome_loss, one.score_loss, one.failed) == (other.outcome_loss, other.score_loss, 0)


def test_a_fitted_model_repeats_and_can_be_written_down() -> None:
    country: Any = Country(years=3, teams=8)
    model = GoalModel(**ALL_PARTS)
    first, again = model.fit(country), model.fit(country)
    assert isinstance(first, GoalForecaster)
    assert isinstance(again, GoalForecaster)
    assert first.fitted == again.fitted
    assert first.fitted["matches"] == len(country.outcomes)
    assert first.fitted["failedRefits"] == 0
    copy = from_document(json.loads(json.dumps(first.fitted)))
    last = match(1, 2, day=date(2030, 1, 1))
    assert played(copy, country).forecast(last) == played(first, country).forecast(last)


def test_parts_that_need_teams_say_so() -> None:
    with pytest.raises(ValueError, match="need strengths"):
        GoalModel(decay=True)


# ---- the average, and the four Elo forecasts ----


def test_the_average_is_the_mean_and_shows_no_scores() -> None:
    country: Any = Country(years=3, teams=8)
    mean = Average(goals={"strength": True}).fit(country)
    parts = (Elo().fit(country), GoalModel(strength=True).fit(country))
    for moment in country.moments:
        for one in (mean, *parts):
            for season in moment.seasons:
                one.start_season(season)
            for known in moment.results:
                one.learn(known)
    last = match(1, 2, day=date(2030, 1, 1))
    first, second = (one.forecast(last) for one in parts)
    found = mean.forecast(last)
    assert tuple(found) == pytest.approx([(a + b) / 2 for a, b in zip(first, second, strict=True)])
    assert found.goals is None
    with pytest.raises(TypeError):
        Average(goals={"half_lives": True})


def test_elo_can_enter_teams_before_the_list_is_known() -> None:
    seasons = (league(2022, (1, 2), None),)
    early = match(1, 9, where=CUP)
    found = {}
    for on_time in (False, True):
        model = EloForecaster(EloSettings(speed=20, home=0), Outcomes(2.0, 0.6), on_time=on_time)
        model.start_season(seasons[0])
        for _ in range(3):  # the level of the league moves away from where all started
            model.ratings.of_team = {1: 1600.0, 2: 1560.0}
        model.forecast(early)
        found[on_time] = model.ratings.rating(9)
        model.start_season(league(2022, (1, 9), None, CUP))
        assert model.ratings.rating(9) == 1580  # from then on both agree
        assert model.ratings.rating(1) == 1600
    assert found == {False: START, True: 1580}
    known = Ratings(EloSettings(), on_time=True)
    known.start_season(league(2021, (1, 9), None, CUP))
    known.of_team[9] = 1700.0
    known.arrive(early)
    assert known.rating(9) == 1700  # what is known of a team is kept


# ---- with the whole path ----


@pytest.fixture
def data(reference: Database) -> tuple[Dataset, dict[int, Outcome], dict[int, tuple[int, int]]]:
    fill(reference)
    with reading(reference) as connection:
        where = ["premier-league", CUP]
        return (
            read_dataset(connection, range(2020, 2025)),
            read_outcomes(connection, where, range(2021, 2025)),
            read_scores(connection, where, range(2021, 2025)),
        )


@pytest.mark.database
@pytest.mark.parametrize("timing", [STANDARD, *SENSITIVITY], ids=lambda timing: timing.name)
def test_changed_results_of_the_future_change_nothing_earlier(data: Any, timing: Any) -> None:
    dataset, happened, scores = data
    assert set(happened) == set(scores)  # the same matches may be learned from
    cutoffs = sorted(filter(None, (timing.cutoff(one) for one in dataset.fixtures if one.start_year == 2023)))
    moment = cutoffs[len(cutoffs) // 2]

    def changed(fixture: Any) -> Any:
        if (cutoff := timing.cutoff(fixture)) is None or cutoff < moment:
            return fixture
        rows = tuple({**row, "full_time_home": 0, "full_time_away": 9} for row in fixture.results)
        return replace(fixture, results=rows)

    later = replace(dataset, fixtures=tuple(changed(one) for one in dataset.fixtures))
    years = {one.id: one.start_year for one in dataset.fixtures}
    wrong = {number: Outcome.AWAY if years[number] >= 2023 else one for number, one in happened.items()}
    false = {number: (0, 9) if years[number] >= 2023 else one for number, one in scores.items()}
    for name in ("goals-dixon-coles", "average"):
        model, fitted = FAMILY.variants[name].create(), [dict[str, Any](), dict[str, Any]()]
        before, after = (
            forecast_fold(d, model, FOLDS[1], o, timing, found, s)
            for (d, o, s), found in zip(((dataset, happened, scores), (later, wrong, false)), fitted, strict=True)
        )
        first, second = ([one for one in some if one.cutoff <= moment] for some in (before, after))
        assert first == second, name
        assert len(first) >= 8
        assert before != after, name  # the change is one that the model would notice
        assert fitted[0] == fitted[1], name  # and nothing was fitted on it


@pytest.mark.database
def test_a_fit_only_receives_what_happened_in_earlier_seasons(
    reference: Database, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    given, model = [], FAMILY.variants["goals-rates"].create()

    class Watching:
        def fit(self, training: Any) -> Any:
            years = {fixture.id: fixture.start_year for fixture in training._dataset.fixtures}
            assert set(training.scores) == set(training.outcomes)
            given.append(({years[one] for one in training.scores}, max(years.values())))
            return model.fit(training)

    monkeypatch.setattr("research.experiment.Variant.create", lambda self: Watching())
    fill(reference)
    with reading(reference) as connection:
        code = {"code": "c0de", "commit": "0" * 40, "committed": True}
        expected = read_identity(connection).dataset_id
        place = Workspace(connection, Ledger(tmp_path / "ledger.jsonl"), tmp_path / "output", expected, code)
        run(place, FAMILY, "goals-rates", STANDARD, confirm=True)
    assert given == [({2021}, 2021), ({2021, 2022}, 2022), ({2021, 2022, 2023}, 2023)]


@pytest.mark.database
def test_forecasts_repeat_exactly_and_can_be_read_again(data: Any) -> None:
    dataset, happened, scores = data
    model = FAMILY.variants["goals-dixon-coles"].create()
    first, again = (
        forecasts_document(forecast_fold(dataset, model, FOLDS[2], happened, STANDARD, None, scores)) for _ in range(2)
    )
    assert first == again
    _, _, forecast = read_forecast(first.splitlines()[0])
    assert isinstance(forecast, Forecast)
    assert forecast.goals is not None
    assert tuple(forecast) == pytest.approx(
        outcomes(np.array(forecast.goals[:1]), np.array(forecast.goals[1:]), forecast.rho or 0.0)[0], abs=1e-12
    )


@pytest.mark.database
def test_the_report_on_goal_models(reference: Database, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from research.charts import draw_all

    monkeypatch.setattr(original, "MINIMUM_FOR_CALIBRATION", 10)
    monkeypatch.setattr("research.metrics._MINIMUM_FOR_SLOPE", 10)
    monkeypatch.setattr(goals, "HALF_LIFE", goals.HALF_LIFE[1:4])  # fewer ways, only to be quicker
    monkeypatch.setattr(goals, "OPENNESS", goals.OPENNESS[1:3])
    fill(reference)
    with reading(reference) as connection:
        code = {"code": "c0de", "commit": "0" * 40, "committed": True}
        expected = read_identity(connection).dataset_id
        place = Workspace(connection, Ledger(tmp_path / "ledger.jsonl"), tmp_path / "output", expected, code)
        for name in FAMILY.variants:
            for timing in TIMINGS.values():
                run(place, FAMILY, name, timing, confirm=True)
        entries = [compare(place, FAMILY, *step, confirm=True)[1] for step in FAMILY.comparisons]
        material, found = report(place, FAMILY, confirm=True)
        assert json.dumps(report(place, FAMILY, confirm=True)[1]) == json.dumps(found)
    assert {entry["chains"] for entry in entries} == {3} == {chains_counted(place.ledger, FAMILY)}
    about = found["goalModels"]
    assert len(about["settings"]) == 6 * 3
    lines = about["scorelines"]["variants"]
    goal_models = {name for name in FAMILY.variants if name.startswith("goals-")}
    assert set(lines) == {"frequencies", "original-with-meetings"} | goal_models
    assert lines["goals-dixon-coles"]["beyondTable"] < 1e-9
    assert len(about["strengths"]["teams"]) == 4
    assert "/Users/" not in tables(found) + json.dumps(found)
    for folder in ("one", "two"):
        (tmp_path / folder).mkdir()
        draw_all(tmp_path / folder, material, found, entries)
    charts = sorted(path.name for path in (tmp_path / "one").iterdir())
    assert charts == ["calibration.svg", "comparisons.svg", "half-life.svg", "scores.svg", "strengths.svg"]
    for name in charts:
        assert (tmp_path / "one" / name).read_bytes() == (tmp_path / "two" / name).read_bytes()
    # A family with neither Elo nor independent goals still gets every chart.
    alone = replace(material, family=read_family("goals-without"), scored={DIXON: material.scored[DIXON]})
    (tmp_path / "alone").mkdir()
    draw_all(tmp_path / "alone", alone, build(alone), [])
    assert sorted(path.name for path in (tmp_path / "alone").iterdir()) == [
        "calibration.svg", "half-life.svg", "scores.svg", "strengths.svg",
    ]  # fmt: skip


# ---- the measures of whole distributions ----


def test_measures_of_distributions_by_hand() -> None:
    grid = np.array([[[0.5, 0.0], [0.0, 0.5]]])  # 0-0 or 1-1
    assert goalreport.totals(grid)[0].tolist() == [0.5, 0, 0.5]
    assert goalreport.differences(grid)[0].tolist() == [0, 1, 0]
    assert goalreport.ranked(np.array([[0.5, 0.0, 0.5]]), np.array([0])).tolist() == [0.5]
    assert goalreport.ranked(np.array([[0.0, 1.0, 0.0]]), np.array([1])).tolist() == [0]
    counts = goalreport.frequencies({"a": (1, 0), "b": (1, 0), "c": (2, 2)}, {"a": 1, "b": 1, "c": 2}, [1])
    assert counts.sum() == pytest.approx(1)
    assert counts[1, 0] == pytest.approx(2 / 3)
    assert counts[2, 2] == counts[0, 0] < 0.01


def test_right_forecasts_of_scores_look_right() -> None:
    random = np.random.default_rng(3)
    base = Scored("", "a", 2022, datetime(2022, 9, 1, tzinfo=UTC), ("P", "Q"), (0.4, 0.3, 0.3), 0)
    means = np.exp(random.normal(0.3, 0.3, (4000, 2)))
    scores = random.poisson(means)
    right = [
        replace(base, ref=str(i), teams=(f"{i % 40}", f"{40 + i % 37}"), goals=(float(a), float(b)))
        for i, (a, b) in enumerate(means)
    ]
    wrong = [replace(one, goals=(one.goals[0] * 1.3, one.goals[1]), rho=-0.2) for one in right if one.goals]
    reference = np.repeat(goalreport.frequencies({"x": (1, 1)}, {"x": 1}, [1])[None], len(scores), axis=0)
    found = goalreport.quality({"right": right, "wrong": wrong}, scores, reference, [("right", "wrong")])
    good, bad = (found["variants"][name] for name in ("right", "wrong"))
    assert good["dispersion"] == pytest.approx([1, 1], abs=0.08)
    assert good["homeGoals"][0] == pytest.approx(good["homeGoals"][1], abs=0.05)
    assert all(abs(given - happened) < 0.02 for given, happened in good["scores"].values())
    for measure in ("scoreLogLoss", "totalRanked", "differenceRanked"):
        assert good[measure] < bad[measure]
    assert found["steps"][-1]["better"] > 0.02
