"""A whole experiment on the protected test database: read, fit, replay, forecast, score, record, compare."""

import json
from collections import Counter
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import pytest
from research_support import fill, reading
from sqlalchemy import Connection, text

from app.canonical.eligibility import Use
from app.canonical.ties import Outcome
from app.db.engine import Database
from research import registry
from research.dataset import read_dataset, read_identity, read_outcomes
from research.experiment import Family, Variant, forecast_fold, score
from research.ledger import Ledger, LedgerError
from research.models import Forecast, Forecaster, Training
from research.protocol import FOLDS, Fold
from research.replay import STANDARD, TIMINGS, Match, Result, Season
from research.run import Workspace, check, compare, comparisons_tried, run

pytestmark = pytest.mark.database

FAMILY = Family(
    "test",
    "Does it work?",
    "everywhere",
    {
        "everywhere": Variant("outcome-frequencies", {"by_competition": False}),
        "by-competition": Variant("outcome-frequencies", {"by_competition": True}),
    },
)
CODE = {"code": "c0de", "commit": "0" * 40, "committed": True}


@pytest.fixture
def seasons(reference: Database) -> Database:
    fill(reference)
    return reference


def workspace(connection: Connection, folder: Path, **code: Any) -> Workspace:
    expected = read_identity(connection).dataset_id
    return Workspace(connection, Ledger(folder / "ledger.jsonl"), folder / "output", expected, CODE | code)


def test_the_frequencies_are_those_of_the_fitted_seasons(seasons: Database) -> None:
    """The forecasts of the first model, worked out again directly from the tables."""
    query = text("""
        SELECT s.start_year, r.full_time_home, r.full_time_away
        FROM fixture_results r JOIN fixtures f ON f.id = r.fixture_id JOIN seasons s ON s.id = f.season_id
        WHERE r.accepted AND r.outcome = 'played' AND s.start_year IN (2021, 2022)
          AND NOT EXISTS (SELECT 1 FROM data_issues i WHERE i.fixture_id = f.id AND i.kind = 'conflict')
    """)
    with reading(seasons) as connection:
        dataset = read_dataset(connection, range(2020, 2024))
        outcomes = read_outcomes(connection, ["premier-league"], [2021, 2022])
        rows = connection.execute(query).all()
    forecasts = forecast_fold(dataset, FAMILY.variants["everywhere"].create(), FOLDS[1], outcomes, STANDARD)
    signs = Counter(
        (row.full_time_home > row.full_time_away) - (row.full_time_home < row.full_time_away) for row in rows
    )
    assert len(rows) == 22  # of 24: one has no score and one is disputed
    expected = tuple((signs[sign] + 1) / (len(rows) + 3) for sign in (1, 0, -1))
    assert {tuple(one.forecast) for one in forecasts} == {expected}
    assert {one.start_year for one in forecasts} == {2023}
    assert len(forecasts) == 12 + 4  # the cup's teams were never seen: they get a forecast too


def test_a_run_is_recorded_and_can_be_repeated(seasons: Database, tmp_path: Path) -> None:
    with reading(seasons) as connection:
        place = workspace(connection, tmp_path)
        finished = run(place, FAMILY, "everywhere", STANDARD, confirm=False)
        assert check(place, FAMILY, "everywhere", STANDARD, confirm=False)
        again = run(place, FAMILY, "everywhere", STANDARD, confirm=False)
    started, first, *_ = place.ledger.entries()
    assert (started["event"], first["event"], first["run"]) == ("started", "finished", 1)
    assert (finished["official"], finished["forecasts"]) == (True, again["forecasts"])
    assert started["data"]["mode"] == "reconstructed"  # never presented as verified
    assert started["data"]["dataset"] == place.expected_dataset
    assert started["environment"] == CODE
    assert set(finished["metrics"]["seasons"]) == {"2022", "2023"}  # 2024-25 was not asked for
    # 12 matches in 2022-23, one without a score; 16 in 2023-24, one decided by a ruling and one awarded later.
    assert (finished["forecast"], finished["notScored"]) == (28, 3)
    lines = (tmp_path / "output" / f"{finished['forecasts']}.jsonl").read_text().splitlines()
    assert len(lines) == 28
    assert all(len(json.loads(line)) == 5 for line in lines)  # match, cutoff, three probabilities: no outcome


def test_what_does_not_count_as_official(seasons: Database, tmp_path: Path) -> None:
    with reading(seasons) as connection:
        uncommitted = workspace(connection, tmp_path, committed=False)
        assert run(uncommitted, FAMILY, "everywhere", STANDARD, confirm=False)["official"] is False
        other_data = replace(workspace(connection, tmp_path), expected_dataset="another")
        assert run(other_data, FAMILY, "everywhere", STANDARD, confirm=False)["official"] is False


@dataclass
class Broken:
    def fit(self, training: Training) -> Forecaster:
        raise RuntimeError("secret detail")


def test_a_failed_attempt_stays_in_the_ledger(
    seasons: Database, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(registry, "MODELS", {**registry.MODELS, "broken": Broken})
    family = replace(FAMILY, variants={**FAMILY.variants, "broken": Variant("broken", {})})
    with reading(seasons) as connection:
        place = workspace(connection, tmp_path)
        with pytest.raises(RuntimeError):
            run(place, family, "broken", STANDARD, confirm=False)
    started, failed = place.ledger.entries()
    assert (failed["event"], failed["run"], failed["error"]) == ("failed", started["number"], "RuntimeError")
    assert place.ledger.variants_tried("test") == {started["variantFingerprint"]}


def test_a_comparison_needs_equal_conditions(seasons: Database, tmp_path: Path) -> None:
    with reading(seasons) as connection:
        place = workspace(connection, tmp_path)
        with pytest.raises(LedgerError, match="no finished run"):
            compare(place, FAMILY, "by-competition", "everywhere", confirm=True)
        for name in FAMILY.variants:
            for timing in TIMINGS.values():
                run(place, FAMILY, name, timing, confirm=True)
        verdict, entry = compare(place, FAMILY, "by-competition", "everywhere", confirm=True)
        assert (entry["event"], entry["accepted"], entry["tried"]) == ("compared", False, 1)
        assert set(entry["slices"]) == {"2022-23", "2023-24", "2024-25", "champions-league", "premier-league"}
        assert verdict.pooled.matches == 11 + 14 + 12
        # A variant tried earlier still counts after it has been removed from the file.
        smaller = replace(FAMILY, variants={"everywhere": FAMILY.variants["everywhere"], "new": Variant(
            "outcome-frequencies", {"by_competition": True})})  # fmt: skip
        assert place.ledger.variants_tried("test") >= {one.fingerprint for one in smaller.variants.values()}
        assert comparisons_tried(place.ledger, FAMILY) == 1
        assert comparisons_tried(place.ledger, replace(smaller, name="test")) == 2
        with pytest.raises(ValueError, match="did not announce"):
            compare(place, FAMILY, "everywhere", "by-competition", confirm=True)
        # Another version of the code: the two sides are no longer comparable.
        run(replace(place, code=CODE | {"code": "other"}), FAMILY, "everywhere", STANDARD, confirm=True)
        with pytest.raises(LedgerError, match="differ in"):
            compare(place, FAMILY, "by-competition", "everywhere", confirm=True)


def test_changed_forecasts_are_noticed(seasons: Database, tmp_path: Path) -> None:
    with reading(seasons) as connection:
        place = workspace(connection, tmp_path)
        for name in FAMILY.variants:
            finished = run(place, FAMILY, name, STANDARD, confirm=False)
        path = place.output / f"{finished['forecasts']}.jsonl"
        path.write_text(path.read_text().replace("0.", "0.0", 1))
        with pytest.raises(LedgerError, match="missing or were changed"):
            compare(place, FAMILY, "by-competition", "everywhere", confirm=False)


@dataclass
class Diary:
    """Writes down everything it is told."""

    lines: list[tuple[str, Any]] = field(default_factory=list)

    def fit(self, training: Training) -> Forecaster:
        self.lines.append(("fit", training))
        return self

    def start_season(self, season: Season) -> None:
        self.lines.append(("season", season.start_year))

    def learn(self, result: Result) -> None:
        self.lines.append(("learn", result.ref))

    def forecast(self, match: Match) -> Forecast:
        past = match.facts.team_matches(match.home_team_id).value or ()
        assert match.fixture_id not in {one.fixture_id for one in past}
        self.lines.append(("forecast", match.ref))
        return Forecast(0.4, 0.3, 0.3)


def test_what_a_model_is_told_and_when(seasons: Database) -> None:
    with reading(seasons) as connection:
        dataset = read_dataset(connection, range(2020, 2025))
        outcomes = read_outcomes(connection, ["premier-league", "champions-league"], [2021, 2022])
        scored = read_outcomes(connection, ["premier-league", "champions-league"], [2023])
    diary = Diary()
    forecasts = forecast_fold(dataset, diary, FOLDS[1], outcomes | scored, STANDARD)
    (first, training), *rest = diary.lines
    assert first == "fit"
    # Fitting sees neither the scored season nor its outcomes, even when it is handed them.
    assert set(training.outcomes) == set(outcomes)
    assert {match.start_year for moment in training.replay() for match in moment.matches} == {2020, 2021, 2022}
    assert [year for kind, year in rest if kind == "season"] == [2020, 2021, 2022, 2023, 2023]
    told = [ref for kind, ref in rest if kind == "learn"]
    asked = [ref for kind, ref in rest if kind == "forecast"]
    assert len(told) == len(set(told))
    assert len(asked) == len(set(asked)) == 16
    for ref in set(told) & set(asked):  # its own result comes only after the forecast
        assert rest.index(("learn", ref)) > rest.index(("forecast", ref))
    assert not [ref for ref in told if "/2024/" in ref]
    # Every match that may be scored has to be there.
    assert len(score(forecasts, scored)) == len(scored)
    with pytest.raises(ValueError, match="no forecast"):
        score(forecasts[1:], scored)


def test_a_fold_cannot_be_fitted_on_what_it_is_scored_on(seasons: Database) -> None:
    with reading(seasons) as connection:
        dataset = read_dataset(connection, range(2020, 2024))
    for fit in ((2021, 2023), (2023,), (2024,)):
        with pytest.raises(ValueError, match="or a later one"):
            forecast_fold(dataset, Diary(), Fold("x", fit, 2023), {}, STANDARD)


def test_outcomes_are_only_those_that_may_be_learned_from(seasons: Database) -> None:
    with reading(seasons) as connection:
        dataset = read_dataset(connection, range(2020, 2025))
        found = read_outcomes(connection, ["premier-league", "champions-league"], range(2020, 2025))
    refs = {fixture.id: fixture for fixture in dataset.fixtures}
    assert set(found) <= set(refs)
    assert not [one for one in found if refs[one].fixed["disputed"] or refs[one].rulings or not refs[one].results]
    assert len(found) == 64 - 4
    assert set(found.values()) <= set(Outcome)
    assert Use.TRAINING_LABEL  # the policy decides, not this package


def test_a_source_that_forbids_training_stops_everything(seasons: Database) -> None:
    from app.canonical.sources import SourcePermissionError

    with seasons.transaction() as connection:
        connection.execute(text("UPDATE source_permissions SET decision = 'unknown' WHERE operation = 'train'"))
    with reading(seasons) as connection, pytest.raises(SourcePermissionError):
        read_dataset(connection, range(2020, 2025))


def test_reading_cannot_write(seasons: Database) -> None:
    with reading(seasons) as connection, pytest.raises(Exception, match="read-only transaction"):
        connection.execute(text("DELETE FROM fixture_results"))
