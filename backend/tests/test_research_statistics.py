"""Metrics and comparisons, checked against values worked out by hand and against invented forecasts whose true
quality is known."""

import math
import random
from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import numpy as np
import pytest

from research.calibration import production_calibration
from research.compare import (
    PREMIER_LEAGUE,
    NotComparableError,
    Relations,
    Scored,
    difference,
    error_parts,
    judge,
    losses,
    pair,
    week_of,
)
from research.metrics import (
    brier_scores,
    log_losses,
    ranked_probability_scores,
    recalibration,
    reliability,
    summary,
)
from research.protocol import FOLDS, LockedSeasonError
from research.simulate import SCENARIOS, Shared, invent, try_acceptance, try_calibration, try_intervals

HOME, DRAW, AWAY = 0, 1, 2


# ---- metrics ----


def test_the_losses_by_hand() -> None:
    probabilities = np.array([[0.5, 0.3, 0.2], [0.5, 0.3, 0.2], [0.5, 0.3, 0.2]])
    outcomes = np.array([HOME, DRAW, AWAY])
    assert log_losses(probabilities, outcomes) == pytest.approx([-math.log(0.5), -math.log(0.3), -math.log(0.2)])
    assert brier_scores(probabilities, outcomes) == pytest.approx([0.38, 0.78, 0.98])
    # Cumulative: 0.5, 0.8 against 1, 1 / 0, 1 / 0, 0.
    assert ranked_probability_scores(probabilities, outcomes) == pytest.approx([0.145, 0.145, 0.445])
    thirds = np.full((1, 3), 1 / 3)
    assert log_losses(thirds, np.array([DRAW])) == pytest.approx([math.log(3)])


def test_the_summary_by_hand() -> None:
    probabilities = np.array([[0.6, 0.3, 0.1], [0.2, 0.3, 0.5], [0.5, 0.3, 0.2], [0.4, 0.3, 0.3]])
    found = summary(probabilities, np.array([HOME, AWAY, DRAW, HOME]))
    assert (found["matches"], found["accuracy"], found["slope"]) == (4, 0.75, None)  # too few for a slope
    home, draw = found["outcomes"]["home"], found["outcomes"]["draw"]
    assert (home["forecast"], home["frequency"], home["named"]) == (pytest.approx(0.425), 0.5, 3)
    assert (home["precision"], home["recall"]) == (pytest.approx(2 / 3), 1.0)
    # A draw was never the most likely outcome: its precision is unknown, not zero.
    assert (draw["named"], draw["precision"], draw["recall"]) == (0, None, 0.0)


def test_equally_likely_outcomes_share_a_match() -> None:
    found = summary(np.full((6, 3), 1 / 3), np.array([HOME, HOME, HOME, DRAW, DRAW, AWAY]))
    assert found["accuracy"] == pytest.approx(1 / 3)  # not the share of home wins
    assert [one["named"] for one in found["outcomes"].values()] == pytest.approx([2, 2, 2])
    assert found["outcomes"]["home"]["precision"] == pytest.approx(1 / 2)


@pytest.mark.parametrize(
    ("probabilities", "outcomes"),
    [
        ([[0.5, 0.3, 0.3]], [0]), ([[1.0, 0.0, 0.0]], [0]), ([[0.5, 0.3, 0.2]], [3]), ([[0.5, 0.3, 0.2]], [0, 1]),
        ([[math.nan, 0.5, 0.5]], [1]),
    ],
)  # fmt: skip
def test_wrong_forecasts_are_refused(probabilities: Any, outcomes: Any) -> None:
    with pytest.raises(ValueError, match=r"probabilities|outcomes"):
        log_losses(np.array(probabilities), np.array(outcomes))


def invented(count: int, seed: int = 1) -> tuple[Any, Any]:
    """True probabilities and outcomes drawn from them."""
    source = np.random.default_rng(seed)
    truth = source.dirichlet([4, 2.5, 3], size=count)
    return truth, (source.random(count)[:, None] > np.cumsum(truth, axis=1)[:, :2]).sum(axis=1)


def sharpened(probabilities: Any, power: float) -> Any:
    raised = probabilities**power
    return raised / raised.sum(axis=1, keepdims=True)


@pytest.mark.parametrize(("power", "slope"), [(1.0, 1.0), (2.0, 0.5), (0.5, 2.0)])
def test_the_slope_shows_too_bold_and_too_cautious_forecasts(power: float, slope: float) -> None:
    truth, outcomes = invented(20_000)
    found = recalibration(sharpened(truth, power), outcomes)
    assert found is not None
    assert found.slope == pytest.approx(slope, abs=4 * found.standard_error)
    assert found.standard_error < 0.06


def test_a_recalibration_repairs_what_was_done_to_the_forecasts() -> None:
    truth, outcomes = invented(20_000)
    wrong = sharpened(truth, 1.5) * np.array([1.3, 0.8, 1.0])
    wrong /= wrong.sum(axis=1, keepdims=True)
    found = recalibration(wrong, outcomes)
    assert found is not None
    assert np.mean(np.abs(found.apply(wrong) - truth)) < 0.01 < 0.05 < np.mean(np.abs(wrong - truth))
    # Independent matches: their influence gives the same uncertainty as the curvature does.
    assert np.mean(found.influence) == pytest.approx(0, abs=1e-4)
    assert np.std(found.influence) / math.sqrt(len(outcomes)) == pytest.approx(found.standard_error, rel=0.05)


def test_no_slope_for_equal_forecasts() -> None:
    _, outcomes = invented(500)
    assert recalibration(np.tile([0.45, 0.25, 0.3], (500, 1)), outcomes) is None


def test_reliability_groups() -> None:
    truth, outcomes = invented(20_000)
    groups = reliability(truth[:, HOME], outcomes == HOME)
    assert [group["matches"] for group in groups] == [2000] * 10
    assert [group["forecast"] for group in groups] == sorted(group["forecast"] for group in groups)
    assert all(abs(group["forecast"] - group["frequency"]) < 0.045 for group in groups)


# ---- comparisons ----


def season_of(year: int, *, seed: int = 0, teams: int = 12) -> list[Scored]:
    """A league and a cup with some of its teams, in the same weeks. The forecasts are the truth."""
    source, matches = random.Random(f"{year}/{seed}"), []  # noqa: S311 - invented matches
    start = datetime(year, 8, 16, 14, tzinfo=UTC)
    names = [f"T{number:02}" for number in range(teams)]
    for week in range(36):
        for competition, size in ((PREMIER_LEAGUE, teams), ("champions-league", 4)):
            chosen = source.sample(names[:size], size)
            for home, away in zip(chosen[::2], chosen[1::2], strict=True):
                first, second, third = (source.uniform(1, 4) for _ in range(3))
                total = first + second + third
                probabilities = (first / total, second / total, third / total)
                [outcome] = source.choices(range(3), probabilities)
                matches.append(
                    Scored(
                        f"{competition}/{year}/{week:02}/{home}/{away}", competition, year,
                        start + timedelta(weeks=week, days=3 * (size == 4)), (home, away), probabilities, outcome,
                    )
                )  # fmt: skip
    return matches


def seasons(seed: int = 0) -> list[Scored]:
    return [match for fold in FOLDS for match in season_of(fold.score, seed=seed)]


def blurred(matches: Sequence[Scored], amount: float) -> list[Scored]:
    """Closer to one third each: worse than the truth."""
    found = []
    for match in matches:
        first, second, third = (p * (1 - amount) + amount / 3 for p in match.probabilities)
        found.append(replace(match, probabilities=(first, second, third)))
    return found


def test_only_the_same_matches_are_compared() -> None:
    matches = seasons()
    first, second = pair(matches, list(reversed(blurred(matches, 0.5))))
    assert [one.ref for one in first] == [one.ref for one in second]
    changed = [replace(matches[0], outcome=(matches[0].outcome + 1) % 3), *matches[1:]]
    for other in (matches[1:], [*matches, matches[0]], changed, []):
        with pytest.raises(NotComparableError):
            pair(matches, other)
    with pytest.raises(NotComparableError):
        pair([*matches, matches[0]], [*matches, matches[0]])


def test_the_locked_season_cannot_be_compared() -> None:
    locked = season_of(2025)
    with pytest.raises(LockedSeasonError):
        pair(locked, locked)


def test_weeks_begin_on_monday() -> None:
    sunday, monday = datetime(2024, 9, 1, 23, 59, tzinfo=UTC), datetime(2024, 9, 2, tzinfo=UTC)
    assert week_of(monday) == week_of(sunday) + 1 == week_of(monday + timedelta(days=6))


def match_of(ref: str, home: str, away: str, *, week: int = 0, year: int = 2022) -> Scored:
    cutoff = datetime(year, 9, 5, tzinfo=UTC) + timedelta(weeks=week)
    return Scored(ref, "a", year, cutoff, (home, away), (0.4, 0.3, 0.3), 0)


def test_matches_of_nearby_weeks_are_related() -> None:
    values = np.array([2.0, 2.0, -1.0])  # centred: 1, 1, -2

    def total(*weeks: int, years: tuple[int, ...] = (2022, 2022, 2022)) -> float:
        matches = [
            match_of(str(number), f"H{number}", f"A{number}", week=week, year=year)
            for number, (week, year) in enumerate(zip(weeks, years, strict=True))
        ]
        return (Relations(matches).error_by_weeks(values) * 3) ** 2

    assert total(0, 0, 1) == pytest.approx(4 + 4 - 2 * 4 * 23 / 24)
    assert total(0, 1, 2) == pytest.approx(6 + 2 * (1 - 2) * 23 / 24 - 2 * 2 * 22 / 24)
    # A break is no distance: the next week with matches is the next one. Another season is unrelated.
    assert total(0, 1, 9) == total(0, 1, 2)
    assert total(0, 0, 1, years=(2022, 2022, 2023)) == pytest.approx(8)


def test_shared_effects_make_the_mean_less_certain() -> None:
    matches = seasons()
    of_week = np.array([math.sin(week_of(match.cutoff) / 3) for match in matches])
    of_team = np.array([sum(int(team[1:]) for team in match.teams) for match in matches], dtype=float)
    for shared in (of_week, of_team):
        mixed = np.random.default_rng(3).permutation(shared)
        related, alone = (difference(matches, values).interval for values in (shared, mixed))
        assert related.high - related.low > 1.5 * (alone.high - alone.low)


def test_matches_of_a_team_are_related_across_competitions_and_weeks() -> None:
    # By hand: centred values 1, 1, -2. The first two share a team, the third shares none.
    matches = [match_of("1", "A", "B"), match_of("2", "C", "A"), match_of("3", "D", "E")]
    values = np.array([2.0, 2.0, -1.0])
    # Pairs (including each with itself): 1 + 1 + 4, and twice 1 * 1 for the related pair.
    assert Relations(matches).error_by_teams(values) == pytest.approx(math.sqrt(8) / 3)
    # Two matches between the same teams share both and still count once as a pair.
    same = [match_of("1", "A", "B"), match_of("2", "B", "A"), match_of("3", "D", "E")]
    assert Relations(same).error_by_teams(values) == pytest.approx(math.sqrt(8) / 3)
    # Opposite values of a team cancel, but the error never falls below that of independent matches.
    opposite = np.array([1.0, -1.0, 0.0])
    assert Relations(matches).error_by_teams(opposite) == pytest.approx(math.sqrt(2) / 3)


def test_matches_of_a_league_and_season_are_related() -> None:
    # Centred values 1, 1, -2, and two groups of 2 and 1: (2 squared + 2 squared) * 2 / 1.
    matches = [match_of("1", "A", "B"), match_of("2", "C", "D"), match_of("3", "E", "F", year=2023)]
    values = np.array([2.0, 2.0, -1.0])
    assert Relations(matches).error_by_leagues(values) == pytest.approx(4 / 3)
    assert Relations(matches[:2]).error_by_leagues(values[:2]) == 0  # a single group says nothing
    # The interval uses the larger of this and the one for teams, not only the latter.
    shared = seasons()
    by_league = np.array([{2022: 1.0, 2023: -1.0, 2024: 0.0}[match.start_year] for match in shared])
    interval = difference(shared, by_league).interval
    assert interval.high - interval.low > 2 * 1.96 * Relations(shared).error_by_leagues(by_league) > 0
    parts = error_parts(shared, by_league)
    assert parts["leagues"] > 5
    assert parts["leagues"] == pytest.approx(
        Relations(shared).error_by_leagues(by_league) / (np.std(by_league) / len(shared) ** 0.5)
    )
    assert error_parts(shared, np.zeros(len(shared))) == {}


def test_a_wider_interval_for_more_confidence() -> None:
    matches = seasons()
    values = losses(blurred(matches, 0.5)) - losses(matches)
    usual, strict = (difference(matches, values, confidence=level) for level in (0.95, 0.99))
    assert strict.mean == usual.mean > 0
    assert strict.interval.low < usual.interval.low
    assert strict.interval.high > usual.interval.high


# ---- the acceptance rules ----


def verdict(candidate: Sequence[Scored], reference: Sequence[Scored], *, chains: int = 1, **changes: Any) -> Any:
    both = (candidate, reference)
    sensitivity = {"start-of-day": both, "results-a-day-later": both}
    settings: dict[str, Any] = {"chains": chains, "sensitivity": sensitivity}
    return judge(candidate, reference, **(settings | changes))


def failed(found: Any) -> dict[str, bool | None]:
    return {rule.name: rule.passed for rule in found.rules if not rule.passed}


def test_a_clearly_better_model_is_accepted() -> None:
    matches = seasons()
    found = verdict(matches, blurred(matches, 0.9))
    assert failed(found) == {}
    assert found.accepted
    assert found.pooled.mean > 0.03
    assert set(found.slices) == {"2022-23", "2023-24", "2024-25", PREMIER_LEAGUE, "champions-league"}


def test_the_worse_and_the_equal_model_are_not() -> None:
    matches = seasons()
    worse = verdict(blurred(matches, 0.9), matches)
    assert not worse.accepted
    assert set(failed(worse)) >= {
        "minimum improvement", "interval above zero", "most folds improve", "2024-25 not worse",
        "Premier League not worse", "same under other assumptions about time",
    }  # fmt: skip
    equal = verdict(matches, matches)
    assert not equal.accepted
    assert "minimum improvement" in failed(equal)


def test_more_chains_need_stronger_evidence() -> None:
    matches = seasons()
    weaker = blurred(matches, 0.35)
    one, many = (verdict(matches, weaker, chains=chains) for chains in (1, 2000))
    assert many.pooled.interval.low < one.pooled.interval.low
    assert many.pooled.mean == one.pooled.mean
    with pytest.raises(ValueError, match="belongs to a chain"):
        verdict(matches, weaker, chains=0)


def test_a_step_counts_only_after_those_before_it() -> None:
    matches = seasons()
    found = verdict(matches, blurred(matches, 0.9), earlier=False)
    assert failed(found) == {"comparisons before it in its chain": False}
    assert not found.accepted


def test_nothing_is_accepted_without_the_confirming_fold() -> None:
    matches = [match for match in seasons() if match.start_year != 2024]
    found = verdict(matches, blurred(matches, 0.9))
    assert failed(found).items() >= {"all three folds": False, "2024-25 not worse": None}.items()
    assert not found.accepted


def test_nothing_is_accepted_without_the_sensitivity_runs() -> None:
    matches = seasons()
    worse = blurred(matches, 0.9)
    missing = verdict(matches, worse, sensitivity={"start-of-day": (matches, worse), "results-a-day-later": None})
    assert failed(missing) == {"same under other assumptions about time": None}
    other_way = verdict(matches, worse, sensitivity={"start-of-day": (worse, matches)})
    assert failed(other_way) == {"same under other assumptions about time": False}
    assert not missing.accepted
    assert not verdict(matches, worse, sensitivity={}).accepted


def test_a_model_that_ruins_the_premier_league_is_not_accepted() -> None:
    matches = seasons()
    worse = blurred(matches, 0.9)
    league, candidate, reference = PREMIER_LEAGUE, [], []
    for good, bad in zip(matches, worse, strict=True):
        candidate.append(bad if good.competition == league else good)
        reference.append(good if good.competition == league else bad)
    assert "Premier League not worse" in failed(verdict(candidate, reference))


def test_a_model_that_is_far_too_bold_is_not_accepted() -> None:
    matches = seasons()
    bold = []
    for match in matches:
        first, second, third = sharpened(np.array([match.probabilities]), 1.6)[0]
        bold.append(replace(match, probabilities=(float(first), float(second), float(third))))
    assert failed(verdict(bold, blurred(matches, 0.1))).get("calibration") is False


# ---- the standards for production ----


def recorded(count: int, power: float, shift: float = 0) -> list[Scored]:
    """The calendar of season_of(), often enough for `count` matches, with forecasts that are wrong in a known way."""
    matches = [match for seed in range(-(-count // 800)) for match in seasons(seed)][:count]
    truth, outcomes = invented(len(matches), seed=5)
    given = sharpened(truth, power) * (1 - shift) + np.array([shift, 0, 0])
    return [
        replace(one, ref=f"{number}", probabilities=(float(h), float(d), float(a)), outcome=int(outcome))
        for number, (one, (h, d, a), outcome) in enumerate(zip(matches, given, outcomes, strict=True))
    ]


def passes(scored: Sequence[Scored]) -> dict[str, bool]:
    rules = production_calibration(scored)["three folds"]
    return {rule.name: rule.passed is True for rule in rules}


def test_the_standards_for_production() -> None:
    names = ["home: mean forecast", "draw: mean forecast", "away: mean forecast", "slope", "groups from low to high"]
    assert passes(recorded(5000, 1.0)) == dict.fromkeys(names, True)
    assert not passes(recorded(5000, 1.4))["slope"]
    assert not passes(recorded(5000, 0.7))["slope"]
    shifted = passes(recorded(5000, 1.0, shift=0.08))
    assert not shifted["home: mean forecast"]
    # Good averages that rest on few matches are not enough: the interval has to be narrow as well.
    assert not all(passes(recorded(300, 1.0)).values())


def test_equal_forecasts_cannot_pass() -> None:
    same = [replace(one, probabilities=(0.42, 0.26, 0.32)) for one in recorded(2000, 1.0)]
    [slope] = [rule for rule in production_calibration(same)["three folds"] if rule.name == "slope"]
    assert slope.passed is None


# ---- the simulations ----


def test_invented_differences() -> None:
    matches = seasons()
    for name, shared in SCENARIOS.items():
        first, again = (invent(matches, shared, np.random.default_rng(4)) for _ in range(2))
        assert np.array_equal(first, again), name
    week = invent(matches, Shared(weeks=1), np.random.default_rng(4))
    alone = invent(matches, Shared(), np.random.default_rng(4))
    assert np.std(week) > 5 * np.std(alone)


def test_the_interval_is_wrong_less_often_than_the_first_plan() -> None:
    found = try_intervals(seasons(), 60, ("weeks, half gone after 4", 0))
    assert found["now"] < found["first plan"] < found["ordinary"]
    assert found["now"] <= 12  # of 60: about 5 are expected, and the calendar here is a small one
    assert try_intervals(seasons(), 60, ("weeks, half gone after 4", 0)) == found


def test_the_whole_decision_on_invented_seasons() -> None:
    matches, name = seasons(), "weeks, half gone after 14"
    kind = "two different models"
    equal = try_acceptance(matches, 12, ((name, kind, 0.0), 0))
    assert equal == try_acceptance(matches, 12, ((name, kind, 0.0), 0))
    assert equal["now"] <= equal["now, interval"] <= 3
    better = try_acceptance(matches, 6, (("as the models assume", kind, 0.1), 0))
    assert better["now"] >= 5
    assert better["mean"] / 6 == pytest.approx(0.1, abs=0.03)


def test_the_standards_for_production_kept_their_interval() -> None:
    """Version 3 widened the interval of comparisons, not that of the calibration standards."""
    matches = seasons()
    [rule] = [one for one in production_calibration(matches)["three folds"] if one.name.startswith("draw")]
    off = np.array([one.probabilities[1] - (one.outcome == 1) for one in matches])
    before = difference(matches, off, confidence=0.9, related=16).interval
    assert f"({before.low:+.3f} to {before.high:+.3f})" in rule.detail


def test_who_passes_the_standards() -> None:
    small = [match for seed in range(6) for match in seasons(seed)]
    right, bold = (try_calibration(small, 5, (name, 0)) for name in ("right", "too bold (slope 0.8)"))
    assert right["three folds"] >= 4
    assert bold["three folds"] == 0
