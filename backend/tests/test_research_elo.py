"""Elo ratings: every step against numbers worked out by hand, invented leagues whose truth is known, and the proof that
nothing from the future gets in."""

import json
import math
from collections.abc import Iterator, Sequence
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from itertools import permutations
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
from research_support import fill, reading

from app.canonical.ties import Outcome
from app.db.engine import Database
from research import elo, original
from research.compare import Scored
from research.dataset import Dataset, read_dataset, read_identity, read_outcomes
from research.elo import (
    CUP,
    NEUTRAL_GROUND,
    NO_RESULT,
    START,
    Elo,
    EloForecaster,
    Outcomes,
    Ratings,
    Settings,
    expected_score,
    fit_outcomes,
    from_document,
)
from research.experiment import forecast_fold, forecasts_document, read_family
from research.ledger import Ledger
from research.models import OUTCOMES, Training
from research.protocol import FOLDS
from research.ratings import promoted_teams, recommended, share
from research.replay import SENSITIVITY, STANDARD, TIMINGS, Match, Moment, Result, Season, replay
from research.report import report, tables
from research.run import Workspace, chains_counted, compare, run
from research.slices import Situation

FAMILY = read_family("elo")
VARIANTS = {name: one.create() for name, one in FAMILY.variants.items() if one.model == "elo"}
PLAIN = Settings(speed=20, home=0)
DAY = date(2022, 9, 1)


def result(
    home: int, away: int, goals: tuple[int, int], *, day: date = DAY, where: str = "a", stage: str = "s"
) -> Result:
    return Result(f"{where}/{day}/{home}/{away}", 0, where, 2022, stage, home, away, day, *goals)


def match(home: int, away: int, *, where: str = "a", stage: str = "s", number: int = 0, year: int = 2022) -> Match:
    return Match(f"{where}/{year}/{number}", number, where, year, stage, home, away, None)  # type: ignore[arg-type]


def rated(settings: Settings = PLAIN, **ratings: float) -> Ratings:
    found = Ratings(settings)
    found.of_team = {int(name[1:]): value for name, value in ratings.items()}
    return found


# ---- one match ----


@pytest.mark.parametrize(
    ("goals", "ahead", "change"),
    [
        ((1, 0), 0, 10), ((1, 1), 0, 0), ((0, 1), 0, -10),
        # 400 points ahead: 10 of 11 points are expected, so winning brings 20/11 and losing costs ten times as much.
        ((2, 1), 400, 20 / 11), ((0, 0), 400, 20 * (0.5 - 10 / 11)), ((0, 2), 400, -200 / 11),
        ((1, 0), -400, 200 / 11),
    ],
)  # fmt: skip
def test_updates_by_hand(goals: tuple[int, int], ahead: float, change: float) -> None:
    ratings = rated(t1=1500 + ahead, t2=1500)
    ratings.learn(result(1, 2, goals))
    assert ratings.rating(1) == pytest.approx(1500 + ahead + change)
    assert ratings.rating(2) == pytest.approx(1500 - change)  # what one team gains the other loses


def test_home_advantage_counts_for_the_update_too() -> None:
    ratings = rated(Settings(speed=20, home=100), t1=1500, t2=1600)
    assert ratings.difference(match(1, 2)) == 0
    ratings.learn(result(1, 2, (0, 0)))
    assert ratings.rating(1) == pytest.approx(1500)  # at home against a team 100 points better, a draw is no surprise
    ratings.learn(result(2, 1, (0, 0), day=DAY + timedelta(days=7)))
    assert ratings.rating(1) == pytest.approx(1500 + 20 * (1 / (1 + 10**-0.5) - 0.5))


def test_a_clear_win_counts_more_but_not_without_limit() -> None:
    def gained(goals: tuple[int, int]) -> float:
        ratings = Ratings(Settings(speed=20, home=0, margin=1))
        ratings.learn(result(1, 2, goals))
        return ratings.rating(1) - START

    assert gained((1, 0)) == pytest.approx(10)
    assert gained((3, 0)) == pytest.approx(10 * (1 + math.log(3)))
    assert gained((5, 0)) == gained((9, 0)) == pytest.approx(10 * (1 + math.log(5)))
    assert gained((4, 4)) == 0
    assert gained((0, 3)) == pytest.approx(-gained((3, 0)))


def test_simultaneous_matches_in_any_order() -> None:
    settings = Settings(speed=30, home=60, margin=1, shared=0.4)
    results = [
        result(1, 2, (3, 0), where=CUP),
        result(3, 4, (0, 1), where=CUP),
        result(5, 1, (1, 1), where="b", day=DAY - timedelta(days=1)),
    ]

    def after(order: Sequence[int]) -> tuple[dict[int, float], dict[str, float]]:
        ratings = Ratings(settings)
        ratings.start_season(Season("a", 2022, (1, 3), None))
        ratings.start_season(Season("b", 2022, (2, 5), None))
        for number in order:
            ratings.learn(results[number])
        ratings.before_forecasts()
        return ratings.of_team, ratings.of_league

    first, second = after((2, 0, 1)), after((2, 1, 0))
    assert first[0] == second[0]
    assert first[1] == pytest.approx(second[1])
    assert set(first[1]) == {"a", "b", elo.ABROAD}


# ---- seasons ----


def test_seasons_by_hand() -> None:
    ratings = rated(Settings(forget=0.25, promoted=100), t1=1700, t2=1500, t9=1300)
    ratings.start_season(Season("a", 2020, (1, 2, 9), None))
    assert ratings.of_team == {1: 1700, 2: 1500, 9: 1300}  # nothing is known of an earlier season
    ratings.start_season(Season("a", 2021, (1, 2, 3), frozenset({3})))
    # Teams that stayed: mean 1600, a quarter of the way back to it. The new one: 100 below that mean.
    assert ratings.of_team == {1: 1675, 2: 1525, 9: 1300, 3: 1500}
    ratings.start_season(Season("a", 2022, (1, 2, 9), frozenset({9})))
    # Back after two years: 0.75 squared of what it was better or worse than a usual new team.
    mean = (1675 + 1525) / 2
    assert ratings.rating(1) == pytest.approx(mean + 0.75 * 75)
    assert ratings.rating(9) == pytest.approx(mean - 100 + 0.75**2 * (1300 - (mean - 100)))
    assert ratings.rating(3) == 1500  # not in the league any more: untouched


def test_without_the_extension_ratings_are_only_carried_over() -> None:
    ratings = rated(t1=1700, t2=1400)
    ratings.start_season(Season("a", 2020, (1, 2), None))
    ratings.start_season(Season("a", 2021, (1, 2, 3), frozenset({3})))
    assert ratings.of_team == {1: 1700, 2: 1400, 3: 1550}  # a team never seen starts at the mean of its league
    ratings.start_season(Season("a", 2022, (1, 3), frozenset()))
    ratings.start_season(Season("a", 2023, (1, 2), frozenset({2})))
    assert ratings.rating(2) == 1400  # it returns as it left


def test_new_teams_move_faster_for_a_while() -> None:
    ratings = Ratings(Settings(speed=20, home=0, settling=2))
    ratings.start_season(Season("a", 2020, (1,), None))
    ratings.start_season(Season("a", 2021, (1, 2), frozenset({2})))
    ratings.learn(result(1, 2, (0, 1)))
    assert (ratings.rating(1), ratings.rating(2)) == (1490, 1520)
    for number in range(elo.SETTLING - 1):
        ratings.learn(result(1, 2, (1, 1), day=DAY + timedelta(days=number + 1)))
    before = ratings.of_team.copy()
    ratings.learn(result(1, 2, (0, 1), day=DAY + timedelta(days=30)))
    assert ratings.rating(2) - before[2] == pytest.approx(before[1] - ratings.rating(1))


def test_the_champions_league() -> None:
    ratings = rated(Settings(speed=20, home=0, forget=0.5, abroad=100, shared=0.1), t1=1700, t2=1500)
    ratings.start_season(Season("a", 2022, (1,), None))
    ratings.start_season(Season("b", 2022, (2,), None))
    ratings.start_season(Season(CUP, 2022, (1, 2, 7), None))
    assert ratings.of_team == {1: 1700, 2: 1500, 7: 1500}  # 100 below the mean of the leagues; the others keep theirs
    before = ratings.difference(match(1, 2))
    ratings.learn(result(7, 1, (1, 0), where=CUP))
    surprise = 20 * (1 - expected_score(-200))
    assert ratings.rating(1) == pytest.approx(1700 - surprise)  # it counts for the league matches of team 1 as well
    assert ratings.difference(match(1, 2)) == pytest.approx(before - surprise - 0)  # leagues move when the day is over
    ratings.before_forecasts()
    assert ratings.of_league == pytest.approx({"a": -surprise / 10, elo.ABROAD: surprise / 10})
    assert ratings.difference(match(1, 2)) == pytest.approx(before - 1.1 * surprise)
    ratings.start_season(Season("a", 2023, (1, 3), frozenset({3})))
    ratings.start_season(Season(CUP, 2023, (1, 7), None))
    rest = 1500 + surprise
    level = (ratings.rating(1) + ratings.rating(3)) / 2 - 100
    assert ratings.rating(7) == pytest.approx(level + (rest - level) / 2)


def test_only_finals_are_neutral() -> None:
    ratings = Ratings(Settings(home=60, home_in={CUP: 20.0}))
    assert ratings.difference(match(1, 2)) == 60
    assert ratings.difference(match(1, 2, where=CUP, stage="semi-finals")) == 80
    assert ratings.difference(match(1, 2, where=CUP, stage="final")) == 0
    model = EloForecaster(Settings(), Outcomes(2, 0.6))
    final = model.forecast(match(1, 2, where=CUP, stage="final"))
    assert final.home == pytest.approx(final.away)
    assert final.notes == (NO_RESULT, NEUTRAL_GROUND)
    assert model.forecast(match(1, 2)).home > final.home


# ---- probabilities ----


def test_probabilities() -> None:
    model = Outcomes(2.0, 0.6)
    found = model.forecasts(np.linspace(-1500, 1500, 301))
    assert np.allclose(found.sum(axis=1), 1, atol=1e-12)
    assert np.all(found > 0)
    assert np.all(np.diff(found[:, 0]) > 0)
    assert np.all(np.diff(found[:, 2]) < 0)
    assert int(found[:, 1].argmax()) == 150  # draws are likeliest between equal teams
    home, draw, away = model.forecast(0)
    assert home == pytest.approx(1 / (1 + math.exp(0.6)))
    assert home == pytest.approx(away)
    # An expected score is not the probability of a win: between equal teams it is a half.
    assert expected_score(0) == 0.5 == pytest.approx(share((home, draw, away)))
    assert home < 0.36


def test_the_fit_finds_the_truth_and_the_lowest_loss() -> None:
    random, truth = np.random.default_rng(5), Outcomes(2.2, 0.55)
    differences = random.normal(60, 150, 40_000)
    outcomes = (random.random((40_000, 1)) > np.cumsum(truth.forecasts(differences), axis=1)).sum(axis=1)
    found, loss = fit_outcomes(differences, outcomes)
    assert found.steepness == pytest.approx(2.2, abs=0.1)
    assert found.threshold == pytest.approx(0.55, abs=0.03)

    def total(model: Outcomes) -> float:
        return -float(np.log(model.forecasts(differences)[np.arange(len(outcomes)), outcomes]).sum())

    assert loss == pytest.approx(total(found))
    for steepness, threshold in ((0.02, 0), (-0.02, 0), (0, 0.01), (0, -0.01)):
        assert total(Outcomes(found.steepness + steepness, found.threshold + threshold)) > loss


# ---- an invented country ----

TRUE = Outcomes(2.0, 0.6)


class Country:
    """Leagues whose strengths are known and stay the same. As a Training: the outcomes of the later seasons."""

    def __init__(self, *, years: int = 4, teams: int = 16, seed: int = 1, home: float = 60) -> None:
        random = np.random.default_rng(seed)
        self.strength = {team: float(random.normal(0, 130)) for team in range(teams)}
        self.years, self.outcomes, self.moments = tuple(range(2021, 2020 + years)), {}, list[Moment]()
        number, before = 0, tuple[Result, ...]()
        for year in range(2020, 2020 + years):
            pairs = [tuple(pair) for pair in permutations(range(teams), 2)]
            random.shuffle(pairs)
            seasons = (Season("a", year, tuple(range(teams)), frozenset() if year > 2020 else None),)
            for week in range(len(pairs) // (teams // 2)):
                matches, results = [], []
                for pair in pairs[week * (teams // 2) : (week + 1) * (teams // 2)]:
                    one, other = int(pair[0]), int(pair[1])
                    number += 1
                    chances = TRUE.forecast(self.strength[one] - self.strength[other] + home)
                    outcome = int(random.choice(3, p=chances))
                    day = date(year, 8, 10) + timedelta(days=7 * week)
                    matches.append(match(one, other, number=number, year=year))
                    results.append(replace(result(one, other, ((1, 0), (0, 0), (0, 1))[outcome], day=day)))
                    if year in self.years:
                        self.outcomes[number] = OUTCOMES[outcome]
                cutoff = datetime(year, 8, 10, tzinfo=UTC) + timedelta(days=7 * week)
                self.moments.append(Moment(cutoff, seasons if week == 0 else (), before, tuple(matches)))
                before = tuple(results)

    def replay(self) -> Iterator[Moment]:
        return iter(self.moments)


def test_known_strengths_are_recovered() -> None:
    country: Any = Country()
    model = Elo().fit(country)
    assert isinstance(model, EloForecaster)
    for moment in country.moments:
        for season in moment.seasons:
            model.start_season(season)
        for one in moment.results:
            model.learn(one)
    truth = np.array(list(country.strength.values()))
    found = np.array([model.ratings.rating(team) for team in country.strength])
    assert np.corrcoef(truth, found)[0, 1] > 0.9
    # Slow ratings do not reach the full differences in time, and a larger steepness makes up for it. So only products
    # can be compared with the truth. Chance moves the effect of playing at home by 0.05 here.
    steepness = model.outcomes.steepness
    assert steepness * np.polyfit(truth, found, 1)[0] == pytest.approx(TRUE.steepness, rel=0.2)
    assert steepness * model.ratings.settings.home / 400 == pytest.approx(TRUE.steepness * 60 / 400, abs=0.1)
    assert model.outcomes.threshold == pytest.approx(0.6, abs=0.08)
    assert model.ratings.settings.speed <= 20  # strengths that never change: slow ratings are best


def test_extensions_stay_off_without_a_reason() -> None:
    country: Any = Country(seed=2)
    model = Elo(seasons=True, margin=True, home_by_competition=True, leagues=True).fit(country)
    assert isinstance(model, EloForecaster)
    settings = model.ratings.settings
    # Every win here is by one goal, there is one league and nobody joins it: nothing to learn about these.
    assert (settings.margin, settings.shared, settings.promoted, settings.abroad, settings.settling) == (0, 0, 0, 0, 1)
    assert settings.forget <= 0.1
    assert settings.home_in == {}


def test_fitting_uses_the_labelled_seasons_only_and_repeats_exactly() -> None:
    country: Any = Country(years=3)
    first, again = (Elo(seasons=True).fit(country) for _ in range(2))
    assert isinstance(first, EloForecaster)
    assert isinstance(again, EloForecaster)
    assert first.fitted == again.fitted
    assert first.fitted["matches"] == len(country.outcomes)
    fewer = SimpleNamespace(replay=country.replay, outcomes=dict(list(country.outcomes.items())[:240]))
    assert Elo().fit(fewer).fitted["matches"] == 240  # type: ignore[arg-type, attr-defined]


def test_a_fitted_model_can_be_written_down() -> None:
    country: Any = Country(years=3)
    model = VARIANTS["elo-leagues"].fit(country)
    assert isinstance(model, EloForecaster)
    copy = from_document(json.loads(json.dumps(model.fitted)))
    for one in (model, copy):
        for moment in country.moments:
            for played in moment.results:
                one.learn(played)
    assert copy.forecast(match(1, 2)) == model.forecast(match(1, 2))


# ---- with the whole path ----


@pytest.fixture
def data(reference: Database) -> tuple[Dataset, dict[int, Outcome]]:
    fill(reference)
    with reading(reference) as connection:
        dataset = read_dataset(connection, range(2020, 2025))
        outcomes = read_outcomes(connection, ["premier-league", CUP], range(2021, 2025))
    return dataset, outcomes


@pytest.mark.database
@pytest.mark.parametrize("timing", [STANDARD, *SENSITIVITY], ids=lambda timing: timing.name)
def test_changed_results_of_the_future_change_no_rating(data: tuple[Dataset, dict[int, Outcome]], timing: Any) -> None:
    dataset, outcomes = data
    cutoffs = sorted(filter(None, (timing.cutoff(one) for one in dataset.fixtures if one.start_year == 2023)))
    moment = cutoffs[len(cutoffs) // 2]

    def changed(fixture: Any) -> Any:
        if (cutoff := timing.cutoff(fixture)) is None or cutoff < moment:
            return fixture
        rows = tuple({**row, "full_time_home": 0, "full_time_away": 9} for row in fixture.results)
        return replace(fixture, results=rows)

    later = replace(dataset, fixtures=tuple(changed(one) for one in dataset.fixtures))
    years = {one.id: one.start_year for one in dataset.fixtures}
    wrong = {number: Outcome.AWAY if years[number] >= 2023 else one for number, one in outcomes.items()}
    for name, model in VARIANTS.items():
        fitted: list[dict[str, Any]] = [{}, {}]
        before, after = (
            forecast_fold(d, model, FOLDS[1], o, timing, found)
            for (d, o), found in zip(((dataset, outcomes), (later, wrong)), fitted, strict=True)
        )
        first, second = ([one for one in some if one.cutoff <= moment] for some in (before, after))
        assert first == second, name
        assert len(first) >= 8
        assert before != after, name  # the change is one that the model would notice
        assert fitted[0] == fitted[1], name  # and nothing was fitted on it


@pytest.mark.database
def test_disputed_and_missing_results_move_nothing(data: tuple[Dataset, Any]) -> None:
    dataset, _ = data
    disputed = {one.id for one in dataset.fixtures if one.fixed["disputed"]}
    without = {one.id for one in dataset.fixtures if not one.results}
    awarded = {one.id for one in dataset.fixtures if one.rulings and not one.results}
    assert disputed
    assert without >= awarded
    learned = [one for moment in replay(dataset, STANDARD) for one in moment.results]
    assert not {one.fixture_id for one in learned} & (disputed | without)
    # After extra time and penalties, what counts is the score after 90 minutes.
    cup = {(one.home_goals, one.away_goals) for one in learned if one.competition == CUP}
    assert cup == {(1, 1), (1, 0)}


@pytest.mark.database
def test_the_report_on_ratings(reference: Database, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from research.charts import draw_all

    monkeypatch.setattr(original, "MINIMUM_FOR_CALIBRATION", 10)
    monkeypatch.setattr("research.metrics._MINIMUM_FOR_SLOPE", 10)
    fill(reference)
    with reading(reference) as connection:
        code = {"code": "c0de", "commit": "0" * 40, "committed": True}
        expected = read_identity(connection).dataset_id
        place = Workspace(connection, Ledger(tmp_path / "ledger.jsonl"), tmp_path / "output", expected, code)
        for name in FAMILY.variants:
            for timing in TIMINGS.values():
                entry = run(place, FAMILY, name, timing, confirm=True)
                assert ("fitted" in entry) == name.startswith("elo")
        entries = [compare(place, FAMILY, *step, confirm=True)[1] for step in FAMILY.comparisons]
        material, found = report(place, FAMILY, confirm=True)
        assert json.dumps(report(place, FAMILY, confirm=True)[1]) == json.dumps(found)
    assert {entry["chains"] for entry in entries} == {2} == {chains_counted(place.ledger, FAMILY)}
    # Nothing is accepted on so few matches, so no later step of a chain can count.
    before = [entry["rules"][-1] for entry in entries]
    assert [one["passed"] for one in before] == [True, False, False, True, False, False, False, False]
    assert len(found["ratings"]["settings"]) == 5 * 3
    history = found["ratings"]["history"]["elo-seasons"]
    assert len(history["best"]) == 4
    assert all(len(values) == len(history["months"]) for values in history["shown"].values())
    assert set(found["ratings"]["acrossLeagues"]) == {elo.ABROAD, "premier-league"}
    assert "/Users/" not in tables(found) + json.dumps(found)
    for folder in ("one", "two"):
        (tmp_path / folder).mkdir()
        draw_all(tmp_path / folder, material, found, entries)
    charts = sorted(path.name for path in (tmp_path / "one").iterdir())
    assert charts == ["calibration.svg", "comparisons.svg", "history.svg", "parts.svg"]
    for name in charts:
        assert (tmp_path / "one" / name).read_bytes() == (tmp_path / "two" / name).read_bytes()


@pytest.mark.database
def test_forecasts_repeat_exactly(data: tuple[Dataset, dict[int, Outcome]]) -> None:
    dataset, outcomes = data
    model = VARIANTS["elo-leagues"]
    first, again = (forecasts_document(forecast_fold(dataset, model, FOLDS[2], outcomes, STANDARD)) for _ in range(2))
    assert first == again
    assert Training(dataset, (2021,), outcomes, STANDARD).outcomes.keys() < outcomes.keys()


# ---- the findings ----


def test_underrated_promoted_teams_are_noticed() -> None:
    where = Situation("a", 2022, "s", 3, (2, 2), (True, False), (False, False), 0)
    other = replace(where, promoted=(False, True), known=(2, 12))
    base = Scored("x", "a", 2022, datetime(2022, 9, 1, tzinfo=UTC), ("P", "Q"), (0.4, 0.2, 0.4), 0)
    matches = [replace(base, ref=f"{number}") for number in range(4)]
    situations = {"0": where, "1": where, "2": other, "3": replace(where, promoted=(False, False))}
    found = promoted_teams({"m": matches}, situations)
    # Expected half a point in every match. At home it won twice, away it lost once.
    assert found["all"]["m"]["better"] == pytest.approx((0.5 + 0.5 - 0.5) / 3)
    assert found["after 1 to 4"]["m"]["better"] == pytest.approx(0.5)
    assert found["after 10 to 19"]["m"] == {"better": -0.5, "interval": None}
    assert found["first match"] == {"matches": 0}


def test_the_recommendation_is_the_last_accepted_step() -> None:
    steps = FAMILY.chains["extensions"]

    def entry(number: int, accepted: bool) -> dict[str, Any]:
        return {"variant": steps[number][0], "reference": steps[number][1], "accepted": accepted}

    assert recommended(steps, [entry(0, True), entry(1, True), entry(2, False), entry(3, True)]) == "elo-seasons"
    assert recommended(steps, [entry(0, False), entry(1, True)]) is None
