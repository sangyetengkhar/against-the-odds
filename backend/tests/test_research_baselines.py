"""The baselines: the original engine as the application runs it, its calibration, recent form, and the report."""

import json
import math
from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from research_support import fill, reading
from test_golden_parity import PREDICTIONS, case_inputs

from app.canonical.ties import Outcome
from app.db.engine import Database
from app.prediction import engine
from app.prediction.engine import predict_match
from app.prediction.types import Match as EngineMatch
from research import original
from research.dataset import Dataset, read_dataset, read_outcomes, read_scores
from research.experiment import Forecasted, forecast_fold, forecasts_document, read_family, read_forecast
from research.form import LIMITS, RecentForm, _FormForecaster
from research.ledger import Ledger
from research.models import Forecast, Training, Uniform
from research.original import (
    NO_MATCHES,
    NO_MEETINGS,
    NOT_CALIBRATED,
    CalibratedEngine,
    CalibratedForecaster,
    DifferentAnswerError,
    EngineForecaster,
    OriginalEngine,
    unrounded,
)
from research.protocol import FOLDS
from research.replay import SENSITIVITY, STANDARD, Result, replay
from research.report import main as _main
from research.report import report, tables
from research.run import Workspace, compare, run
from research.slices import SLICES, situations

BASELINES = read_family("baselines")


# ---- the original engine, without a database ----


def exact(monkeypatch: pytest.MonkeyPatch, *arguments: Any) -> tuple[Any, tuple[float, ...], tuple[float, float]]:
    """The engine's answer, and what it really had before rounding, caught inside."""
    caught: list[Any] = []
    real = engine.scoreline_probabilities

    def catching(home: float, away: float) -> Any:
        caught.append((found := real(home, away), (home, away)))
        return found

    with monkeypatch.context() as patch:
        patch.setattr(engine, "scoreline_probabilities", catching)
        answer = predict_match(*arguments)
    [(found, goals)] = caught
    return answer, (found["home"], found["draw"], found["away"]), goals


def test_the_unrounded_values_are_those_inside_the_engine(monkeypatch: pytest.MonkeyPatch) -> None:
    """All recorded answers of the original JavaScript, as far as they are predictions."""
    checked = 0
    for case in PREDICTIONS["cases"]:
        season, meetings = case_inputs(case)
        arguments = (case["match"], season, meetings)
        answer, probabilities, goals = exact(monkeypatch, *arguments)
        assert answer["probabilities"] == case["expected"]["probabilities"], case["name"]
        found, found_goals = unrounded(answer)
        assert found == pytest.approx(probabilities, abs=1e-12), case["name"]
        assert found_goals == pytest.approx(goals, abs=1e-12), case["name"]
        checked += 1
    assert checked == 45


def test_an_answer_that_does_not_fit_is_refused() -> None:
    answer = predict_match({"homeTeamId": 1, "awayTeamId": 2, "kickoffAt": datetime(2024, 1, 1, tzinfo=UTC)}, [])
    unrounded(answer)
    answer["probabilities"]["homeWin"] += 1
    with pytest.raises(DifferentAnswerError):
        unrounded(answer)


# ---- recent form, without a database ----


def result(home: int, away: int, home_goals: int, away_goals: int) -> Result:
    return Result("r", 1, "a", 2022, "regular-season", home, away, date(2022, 9, 1), home_goals, away_goals)


class Fixed:
    """Only what these models read of a match."""

    def __init__(self, home: int, away: int) -> None:
        self.home_team_id, self.away_team_id = home, away


def test_the_groups_of_recent_form() -> None:
    everywhere, strong = Forecast(0.4, 0.3, 0.3), Forecast(0.7, 0.2, 0.1)
    model = _FormForecaster(everywhere, {4: strong, 2: Forecast(0.5, 0.25, 0.25)})
    match: Any = Fixed(1, 2)
    assert model.forecast(match) == replace(everywhere, notes=("too-few-matches",))
    for _ in range(2):
        model.learn(result(1, 9, 1, 0))
        model.learn(result(2, 8, 0, 2))
    assert model.forecast(match).notes == ("too-few-matches",)  # three matches of each team are needed
    model.learn(result(1, 9, 1, 0))
    model.learn(result(8, 2, 1, 0))
    assert model.forecast(match) == strong  # 3 points per match against 0
    reverse: Any = Fixed(2, 1)
    assert model.forecast(reverse).notes == ("too-few-matches",)  # a group without a match in the fitted seasons
    for _ in range(5):  # only the last five count: draws now, for both
        model.learn(result(1, 2, 0, 0))
    assert model.forecast(match) == Forecast(0.5, 0.25, 0.25)
    # No difference that five matches each can give lies on a limit.
    assert not {limit for limit in LIMITS if any(math.isclose(limit * 5, points) for points in range(-15, 16))}


# ---- on seasons of the test database ----


@pytest.fixture
def data(reference: Database) -> tuple[Dataset, dict[int, Outcome]]:
    fill(reference)
    with reading(reference) as connection:
        dataset = read_dataset(connection, range(2020, 2025))
        return dataset, read_outcomes(connection, ["premier-league", "champions-league"], range(2021, 2025))


type Played = dict[int, EngineMatch]  # by fixture


def as_the_application(dataset: Dataset) -> dict[tuple[str, int], Played]:
    """Whole seasons with their future, as the live application passes them to the engine: exact kick-off times,
    everything that has been played marked as finished. Built from the rows, not from the replay."""
    usable = {one.fixture_id for moment in replay(dataset, STANDARD) for one in moment.results}
    seasons: dict[tuple[str, int], Played] = {}
    for fixture in dataset.fixtures:
        if (kickoff := STANDARD.cutoff(fixture)) is None:
            continue
        match: EngineMatch = {
            "homeTeamId": fixture.fixed["home_team_id"], "awayTeamId": fixture.fixed["away_team_id"],
            "kickoffAt": kickoff, "status": "NS", "homeScore": None, "awayScore": None,
        }  # fmt: skip
        if fixture.id in usable:
            last = fixture.results[-1]
            home, away = last["full_time_home"], last["full_time_away"]
            for ruling in fixture.rulings:  # what was played, not what was decided about it later
                if ruling["before_home"] is not None:
                    home, away = ruling["before_home"], ruling["before_away"]
            match |= {"status": "FT", "homeScore": home, "awayScore": away}
        seasons.setdefault((fixture.fixed["competition"], fixture.start_year), {})[fixture.id] = match
    return seasons


def assert_same_as_the_application(dataset: Dataset, years: Sequence[int]) -> tuple[int, int]:
    """Every forecast of the adapter against the engine called the way the application calls it. Returns how many
    there were, and in how many another match was still being played: its later score is left out by hand here."""
    seasons = as_the_application(dataset)
    by_pair: dict[frozenset[Any], Played] = {}
    for played in seasons.values():
        for number, one in played.items():
            by_pair.setdefault(frozenset((one["homeTeamId"], one["awayTeamId"])), {})[number] = one
    adapters = {meetings: EngineForecaster(head_to_head=meetings) for meetings in (False, True)}
    known: set[int] = set()
    asked_about = running = 0

    def unfinished(played: Played, cutoff: datetime) -> set[int]:
        """Kicked off, but the result is not known yet: the one intended difference."""
        found = {number for number, one in played.items() if one["status"] == "FT" and number not in known}
        found = {number for number in found if played[number]["kickoffAt"] < cutoff}  # type: ignore[operator]
        assert all(played[n]["kickoffAt"] > cutoff - timedelta(days=1.2) for n in found)  # type: ignore[operator]
        return found

    for moment in replay(dataset, STANDARD):
        for learned in moment.results:
            known.add(learned.fixture_id)
            for adapter in adapters.values():
                adapter.learn(learned)
        for asked in moment.matches:
            if asked.start_year not in years:
                continue
            season = seasons[asked.competition, asked.start_year]
            pair = by_pair[frozenset((asked.home_team_id, asked.away_team_id))]
            without = unfinished(season, moment.cutoff) | unfinished(pair, moment.cutoff)
            running += bool(without)
            asked_about += 1
            target: EngineMatch = {
                "homeTeamId": asked.home_team_id, "awayTeamId": asked.away_team_id, "kickoffAt": moment.cutoff,
            }  # fmt: skip
            for meetings, adapter in adapters.items():
                season_matches, pair_matches = (
                    [one for number, one in some.items() if number not in without] for some in (season, pair)
                )
                answer = predict_match(target, season_matches, pair_matches if meetings else None)
                probabilities, goals = unrounded(answer)
                found = adapter.forecast(asked)
                assert tuple(found) == pytest.approx(probabilities, abs=1e-12), (asked.ref, meetings)
                assert found.goals == pytest.approx(goals, abs=1e-12)
    return asked_about, running


@pytest.mark.database
def test_the_adapter_asks_the_engine_what_the_application_would(data: tuple[Dataset, Any]) -> None:
    found = assert_same_as_the_application(data[0], range(2020, 2025))
    assert found == (64, 1)  # a match without a time: the other one of that day may still be going on


@pytest.mark.database
def test_what_the_engine_had_to_do_without(data: tuple[Dataset, Any]) -> None:
    dataset, outcomes = data
    found = {
        meetings: forecast_fold(dataset, OriginalEngine(head_to_head=meetings), FOLDS[0], outcomes, STANDARD)
        for meetings in (False, True)
    }
    first = [one for one in found[True] if NO_MATCHES in one.forecast.notes]
    assert len(first) >= 2
    new_pairs = [one for one in found[True] if NO_MEETINGS in one.forecast.notes]
    assert {frozenset(one.teams) for one in new_pairs} >= {frozenset(("ENG Fulham FC", "ENG Leicester City FC"))}
    assert not [one for one in found[False] if NO_MEETINGS in one.forecast.notes]
    # Without any match of the season only home advantage is left, which is what the live application shows.
    alone = next(one for one in found[False] if NO_MATCHES in one.forecast.notes)
    assert alone.forecast.home > 0.6


MODELS = {name: variant.create() for name, variant in BASELINES.variants.items()}


@pytest.mark.database
@pytest.mark.parametrize("timing", [STANDARD, *SENSITIVITY], ids=lambda timing: timing.name)
def test_changed_results_of_the_future_change_no_baseline(
    data: tuple[Dataset, dict[int, Outcome]], monkeypatch: pytest.MonkeyPatch, timing: Any
) -> None:
    monkeypatch.setattr(original, "MINIMUM_FOR_CALIBRATION", 10)
    monkeypatch.setattr("research.metrics._MINIMUM_FOR_SLOPE", 10)
    dataset, outcomes = data
    cutoffs = sorted(filter(None, (timing.cutoff(one) for one in dataset.fixtures if one.start_year == 2023)))
    moment = cutoffs[len(cutoffs) // 2]

    def changed(fixture: Any) -> Any:
        if (cutoff := timing.cutoff(fixture)) is None or cutoff < moment:
            return fixture
        rows = tuple({**row, "full_time_home": 0, "full_time_away": 9} for row in fixture.results)
        return replace(fixture, results=rows)

    later = replace(dataset, fixtures=tuple(changed(one) for one in dataset.fixtures))
    # The outcomes of the scored season and of the one after it are wrong too: nobody may look.
    years = {one.id: one.start_year for one in dataset.fixtures}
    wrong = {number: Outcome.AWAY if years[number] >= 2023 else one for number, one in outcomes.items()}
    for name, model in MODELS.items():
        before, after = (forecast_fold(d, model, FOLDS[1], o, timing) for d, o in ((dataset, outcomes), (later, wrong)))
        first, second = ([one for one in some if one.cutoff <= moment] for some in (before, after))
        assert first == second, name
        assert len(first) >= 8
        if name.startswith("original"):  # the change is one that the model would notice
            assert before != after, name


@pytest.mark.database
def test_calibration_is_fitted_on_earlier_forecasts_only(
    data: tuple[Dataset, dict[int, Outcome]], monkeypatch: pytest.MonkeyPatch
) -> None:
    dataset, outcomes = data
    years = {one.id: one.start_year for one in dataset.fixtures}
    model = CalibratedEngine(head_to_head=True)
    fitted = {number: one for number, one in outcomes.items() if years[number] in (2021, 2022)}
    training = Training(dataset.through(2022), (2021, 2022), fitted, STANDARD)
    # Far too few matches here: the engine's own forecasts, and they say so.
    few = model.fit(training)
    assert isinstance(few, CalibratedForecaster)
    assert few.correction is None
    forecasts = forecast_fold(dataset, model, FOLDS[1], outcomes, STANDARD)
    plain = forecast_fold(dataset, OriginalEngine(head_to_head=True), FOLDS[1], outcomes, STANDARD)
    assert [tuple(one.forecast) for one in forecasts] == [tuple(one.forecast) for one in plain]
    assert all(NOT_CALIBRATED in one.forecast.notes and one.forecast.goals is None for one in forecasts)
    # What it is fitted on, caught: the engine's forecasts for the fitted seasons as a run of its own gives them.
    caught: list[Any] = []
    monkeypatch.setattr(original, "MINIMUM_FOR_CALIBRATION", 1)
    monkeypatch.setattr(original, "recalibration", lambda given, happened: caught.append((given, happened)))
    model.fit(training)
    [(given, happened)] = caught
    earlier = [
        tuple(one.forecast)
        for fold in (replace(FOLDS[0], fit=(2020,), score=2021), FOLDS[0])
        for one in forecast_fold(dataset, OriginalEngine(head_to_head=True), fold, outcomes, STANDARD)
        if one.fixture_id in fitted
    ]
    assert sorted(map(tuple, given.tolist())) == sorted(earlier)
    assert len(happened) == len(fitted) == 22


@pytest.mark.database
def test_the_correction_is_applied(data: tuple[Dataset, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(original, "MINIMUM_FOR_CALIBRATION", 1)
    monkeypatch.setattr("research.metrics._MINIMUM_FOR_SLOPE", 10)
    dataset, outcomes = data
    model = CalibratedEngine(head_to_head=False)
    fold = FOLDS[2]
    found = forecast_fold(dataset, model, fold, outcomes, STANDARD)
    plain = forecast_fold(dataset, OriginalEngine(head_to_head=False), fold, outcomes, STANDARD)
    kept = {one.id: outcomes[one.id] for one in dataset.fixtures if one.id in outcomes and one.start_year in fold.fit}
    fitted = model.fit(Training(dataset.through(2023), fold.fit, kept, STANDARD))
    assert isinstance(fitted, CalibratedForecaster)
    assert fitted.correction is not None
    slope, home, draw = fitted.correction.slope, fitted.correction.home, fitted.correction.draw
    for one, before in zip(found, plain, strict=True):
        h, d, a = (p**slope for p in before.forecast)
        weights = np.array([h * math.exp(home), d * math.exp(draw), a])
        assert tuple(one.forecast) == pytest.approx(tuple(weights / weights.sum()))
        assert one.forecast.goals is None  # the engine's goals no longer belong to these probabilities


@pytest.mark.database
def test_form_and_thirds_on_real_replays(data: tuple[Dataset, dict[int, Outcome]]) -> None:
    dataset, outcomes = data
    thirds = forecast_fold(dataset, Uniform(), FOLDS[1], outcomes, STANDARD)
    assert {tuple(one.forecast) for one in thirds} == {(1 / 3, 1 / 3, 1 / 3)}
    form = forecast_fold(dataset, RecentForm(), FOLDS[1], outcomes, STANDARD)
    assert [one.ref for one in form] == [one.ref for one in thirds]
    everton = [one for one in form if "too-few-matches" in one.forecast.notes]
    assert everton  # cup teams without three matches in the data
    assert len({tuple(one.forecast) for one in form}) >= 3


def test_notes_and_goals_survive_the_file() -> None:
    plain = Forecasted("a", 1, "c", 2022, datetime(2022, 9, 1, tzinfo=UTC), ("x", "y"), Forecast(0.5, 0.3, 0.2))
    rich = replace(plain, ref="b", forecast=Forecast(0.5, 0.3, 0.2, (1.5, 0.25), ("no-meetings",)))
    first, second = forecasts_document([rich, plain]).splitlines()
    assert first == '["a", "2022-09-01T00:00:00+00:00", 0.5, 0.3, 0.2]'  # as before: old fingerprints stay valid
    assert read_forecast(first) == ("a", plain.cutoff, plain.forecast)
    assert read_forecast(second) == ("b", plain.cutoff, rich.forecast)


@pytest.mark.database
def test_scores_belong_to_the_outcomes(reference: Database) -> None:
    fill(reference)
    leagues = ["premier-league", "champions-league"]
    with reading(reference) as connection:
        scores = read_scores(connection, leagues, range(2020, 2025))
        outcomes = read_outcomes(connection, leagues, range(2020, 2025))
        with pytest.raises(RuntimeError, match="locked"):
            read_scores(connection, leagues, [2025])
    assert set(scores) == set(outcomes)
    for number, (home, away) in scores.items():
        expected = Outcome.HOME if home > away else Outcome.DRAW if home == away else Outcome.AWAY
        assert outcomes[number] is expected


@pytest.mark.database
def test_the_situations(data: tuple[Dataset, Any]) -> None:
    dataset, _ = data
    found = situations(dataset)
    assert len(found) == sum(STANDARD.cutoff(one) is not None for one in dataset.fixtures)
    league = [
        (ref, one) for ref, one in found.items() if one.competition == "premier-league" and one.start_year == 2022
    ]
    assert {ref for ref, one in league if one.promoted[0]} == {
        ref for ref, _ in league if "/ENG Leicester City FC/" in ref
    }
    assert min(one.matchday for _, one in league) == 1
    assert max(one.matchday for _, one in league) == 5  # the invented calendar lets a team play twice at once
    # Leicester was in the data in 2020-21; Southampton appears in 2024-25 for the first time.
    assert not any(any(one.new) for _, one in league)
    last = [one for one in found.values() if one.start_year == 2024]
    assert sum(any(one.new) for one in last) == 6
    assert all(sum(belongs(one) for belongs in list(SLICES.values())[3:8]) == 1 for one in found.values())


@pytest.mark.database
def test_the_report(reference: Database, tmp_path: Path) -> None:
    from research.charts import draw_all

    fill(reference)
    with reading(reference) as connection:
        from research.dataset import read_identity

        code = {"code": "c0de", "commit": "0" * 40, "committed": True}
        place = Workspace(
            connection,
            Ledger(tmp_path / "ledger.jsonl"),
            tmp_path / "output",
            read_identity(connection).dataset_id,
            code,
        )
        for name in BASELINES.variants:
            run(place, BASELINES, name, STANDARD, confirm=True)
        entries = [compare(place, BASELINES, one, other, confirm=True)[1] for one, other in BASELINES.comparisons]
        material, found = report(place, BASELINES, confirm=True)
        again = report(place, BASELINES, confirm=True)[1]
    assert {entry["chains"] for entry in entries} == {9}
    assert not any(entry["accepted"] for entry in entries)
    assert json.dumps(found) == json.dumps(again)
    last = place.ledger.entries()[-1]
    assert (last["event"], last["confirm"], last["official"]) == ("reported", True, True)
    home = [one.outcome == 0 for one in material.matches]
    assert found["alwaysHome"]["all"] == pytest.approx(sum(home) / len(home))
    [thirds] = [row for row in found["overview"] if row["variant"] == "uniform"]
    assert (thirds["logLoss"], thirds["accuracy"]) == (pytest.approx(math.log(3)), pytest.approx(1 / 3))
    text = tables(found)
    assert "Reconstructed evaluation" in text
    assert "/Users/" not in text + json.dumps(found)
    grid = found["goals"]["original"]["scores"]["0-0"]
    zero = [material.scores[one.ref] == (0, 0) for one in material.matches]
    assert grid["frequency"] == pytest.approx(sum(zero) / len(zero))
    assert set(found["goals"]) == {"original", "original-with-meetings"}  # the corrected one forecasts no goals
    for folder in ("one", "two"):
        (tmp_path / folder).mkdir()
        draw_all(tmp_path / folder, material, found, entries)
    charts = sorted(path.name for path in (tmp_path / "one").iterdir())
    assert charts == ["calibration.svg", "improvement.svg", "season-start.svg"]
    for name in charts:
        assert (tmp_path / "one" / name).read_bytes() == (tmp_path / "two" / name).read_bytes()


def test_the_report_has_no_way_to_the_locked_season(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        _main(["baselines", "--final"])
    assert "unrecognized" in capsys.readouterr().err
