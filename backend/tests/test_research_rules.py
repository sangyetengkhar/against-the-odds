"""The fixed rules: which seasons may be read, what an experiment may say, and a ledger that only grows."""

import ast
import json
import subprocess
from hashlib import sha256
from pathlib import Path
from typing import Any

import pytest

from research import protocol
from research.dataset import read_dataset, read_outcomes
from research.experiment import EXPERIMENTS, folds, forecast_fold, read_family, score
from research.ledger import LEDGER, Ledger, LedgerError, looks_at_confirming_fold
from research.models import Forecast, OutcomeFrequencies
from research.protocol import (
    APPROVED_FREEZES,
    CONFIRMING_FOLD,
    FINAL_TEST,
    FOLDS,
    WARM_UP,
    Fold,
    LockedSeasonError,
    protocol_fingerprint,
    require_readable,
)
from research.registry import create_model
from research.replay import STANDARD
from research.run import main

RESEARCH = Path(protocol.__file__).parent


def test_the_protocol_has_not_changed() -> None:
    """Experiments name the rules by this fingerprint. A change on purpose needs a new PROTOCOL_VERSION, a reason in
    docs/prediction-evaluation.md, and every comparison made again."""
    assert protocol.PROTOCOL_VERSION == 3
    assert protocol_fingerprint() == "f970d1a2b59cc9f0745c0c5e20654a4409582826144832ecb879d38ebfdf6a48"


def test_every_fold_learns_from_the_past_only() -> None:
    assert [fold.score for fold in FOLDS] == [2022, 2023, 2024]
    for fold in FOLDS:
        assert WARM_UP not in fold.fit  # it only builds up what is known about the teams
        assert list(fold.fit) == list(range(2021, fold.score))
        assert fold.score < FINAL_TEST
    assert folds(confirm=False) == FOLDS[:2]
    assert folds(confirm=True) == FOLDS
    assert CONFIRMING_FOLD.score == 2024


# ---- the locked season ----


class Untouched:
    """A database that must not be asked."""

    def __getattr__(self, name: str) -> Any:
        raise AssertionError("the database was used")


def test_no_freeze_has_been_approved() -> None:
    assert dict(APPROVED_FREEZES) == {}


@pytest.mark.parametrize("years", [[2025], [2020, 2025], range(2020, 2027), [2031]])
def test_no_way_to_the_locked_season(years: Any) -> None:
    database: Any = Untouched()
    with pytest.raises(LockedSeasonError):
        read_dataset(database, years)
    with pytest.raises(LockedSeasonError):
        read_outcomes(database, ["premier-league"], years)
    dataset: Any = Untouched()
    with pytest.raises(LockedSeasonError):
        forecast_fold(dataset, OutcomeFrequencies(True), Fold("x", (2021,), max(years)), {}, STANDARD)
    with pytest.raises(LockedSeasonError):
        forecast_fold(dataset, OutcomeFrequencies(True), Fold("x", tuple(years), 2024), {}, STANDARD)


def test_forecasts_of_the_locked_season_cannot_be_scored() -> None:
    class Late:
        start_year = 2025

    forecasts: Any = [Late()]
    with pytest.raises(LockedSeasonError):
        score(forecasts, {1: "home"})  # type: ignore[dict-item]


@pytest.mark.parametrize("arguments", [["--final"], ["--season", "2025"], ["--fold", "2025-26"], ["--freeze", "x"]])
def test_the_command_has_no_option_for_it(arguments: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        main(["pipeline-check", *arguments])
    assert "unrecognized arguments" in capsys.readouterr().err


def test_only_a_committed_and_approved_freeze_opens_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def git(*arguments: str) -> None:
        name = ("-c", "user.name=Test", "-c", "user.email=test@example.org", "-c", "commit.gpgsign=false")
        subprocess.run(["git", *name, *arguments], cwd=tmp_path, check=True, capture_output=True)  # noqa: S607

    freeze = tmp_path / "freeze.json"
    freeze.write_text('{"model": "chosen"}')
    git("init")
    monkeypatch.setattr(protocol, "_REPOSITORY", tmp_path.resolve())

    def refused(message: str, years: Any = (2025,)) -> None:
        with pytest.raises(LockedSeasonError, match=message):
            require_readable(years, freeze)

    refused("not been approved")
    monkeypatch.setattr(protocol, "APPROVED_FREEZES", {sha256(freeze.read_bytes()).hexdigest(): "2027-01-01"})
    refused("not committed")
    git("add", ".")
    refused("not committed")
    git("commit", "-m", "freeze")
    require_readable([2025], freeze)
    require_readable([2020, 2025], freeze)
    refused("Only 2025", (2025, 2026))
    with pytest.raises(LockedSeasonError):  # approval does not open it for a reader that names no file
        require_readable([2025])
    freeze.write_text('{"model": "another"}')
    refused("not been approved")
    outside = tmp_path.parent / "elsewhere.json"
    outside.write_text('{"model": "chosen"}')
    with pytest.raises(LockedSeasonError, match="not committed"):
        require_readable([2025], outside)


def test_earlier_seasons_need_nothing() -> None:
    require_readable(range(2020, 2025))
    require_readable([])


def imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found = {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            found |= {node.module, *(f"{node.module}.{alias.name}" for alias in node.names)}
    return found


def test_only_the_reader_can_reach_results() -> None:
    """Another module that opened the database or read labels itself would go around the lock."""
    for path in RESEARCH.rglob("*.py"):
        used = imports(path)
        if path.name == "dataset.py":
            continue
        assert not {name for name in used if name.startswith(("app.db", "app.config", "psycopg"))}, path
        assert "app.canonical.training" not in used, path
        assert not {name for name in used if name.startswith("sqlalchemy")} - {"sqlalchemy", "sqlalchemy.Connection"}
        assert ".execute(" not in path.read_text(encoding="utf-8"), path
    outcomes = {path.name for path in RESEARCH.rglob("*.py") if "research.dataset.read_outcomes" in imports(path)}
    assert outcomes == {"run.py"}  # no model reads them
    scores = {path.name for path in RESEARCH.rglob("*.py") if "research.dataset.read_scores" in imports(path)}
    assert scores == {"report.py", "run.py"}  # the runner hands them to a fit, for the seasons fitted on only


# ---- experiments ----


def test_every_experiment_can_be_read() -> None:
    names = [path.stem for path in EXPERIMENTS.glob("*.toml")]
    assert "pipeline-check" in names
    for name in names:
        family = read_family(name)
        assert family.question.endswith("?")
        assert len({variant.fingerprint for variant in family.variants.values()}) == len(family.variants)


GOOD = """
question = "?"
reference = "a"
[variants.a]
model = "outcome-frequencies"
settings = { by_competition = false }
"""


MORE = """
[variants.b]
model = "uniform"
"""


def test_chains_of_comparisons(tmp_path: Path) -> None:
    chains = '[chains]\none = [["b", "a"]]\ntwo = [["a", "b"]]\n['
    (tmp_path / "three.toml").write_text(GOOD.replace("[", chains, 1) + MORE)
    family = read_family("three", tmp_path)
    assert family.comparisons == (("b", "a"), ("a", "b"))
    assert family.ordered == ((("b", "a"),), (("a", "b"),))
    (tmp_path / "three.toml").write_text(GOOD.replace("[", chains.replace("two", 'x = [["a", "b"], ["b", "a"]]\ny'), 1))
    with pytest.raises(ValueError, match="cannot be compared"):
        read_family("three", tmp_path)
    mixed = GOOD.replace("[", 'comparisons = [["a", "b"]]\n' + chains, 1) + MORE
    (tmp_path / "three.toml").write_text(mixed)
    with pytest.raises(ValueError, match="belongs to one"):
        read_family("three", tmp_path)
    # Without chains, every comparison is one: the level is divided by their number, as before.
    baselines = read_family("baselines")
    assert len(baselines.ordered) == len(baselines.comparisons) == 9
    assert baselines.before("original-calibrated", "recent-form") == ()
    elo = read_family("elo")
    assert (len(elo.ordered), len(elo.comparisons)) == (2, 8)
    assert elo.before("elo-margin", "elo-seasons") == (("elo", "recent-form"), ("elo-seasons", "elo"))


def test_what_2024_25_was_looked_at_for() -> None:
    def look(event: str, **more: Any) -> dict[str, Any]:
        return {"event": event, "confirm": True, **more}

    run = look("finished", timing="standard", forecasts="x")
    decision = look("compared", variant="a", reference="b", pooled={"mean": 0.1}, accepted=True)
    entries = [
        look("started"), run, run, look("finished", timing="start-of-day", forecasts="y"), decision, decision,
        look("reported", report="r"), look("failed"), {**run, "confirm": False},
    ]  # fmt: skip
    assert looks_at_confirming_fold(entries) == {
        "decisions": 1, "exploratory": 2, "sensitivity": 1, "identical repeats": 2, "failed": 1,
    }  # fmt: skip


def test_announced_comparisons(tmp_path: Path) -> None:
    (tmp_path / "three.toml").write_text(GOOD.replace("[", 'comparisons = [["b", "a"]]\n[', 1) + MORE)
    with pytest.raises(ValueError, match="twice"):
        read_family("three", tmp_path)  # b against the reference is announced anyway
    (tmp_path / "three.toml").write_text(GOOD.replace("[", 'comparisons = [["a", "b"]]\n[', 1) + MORE)
    assert read_family("three", tmp_path).comparisons == (("b", "a"), ("a", "b"))
    for wrong in ('["a", "a"]', '["a", "c"]'):
        (tmp_path / "three.toml").write_text(GOOD.replace("[", f"comparisons = [{wrong}]\n[", 1) + MORE)
        with pytest.raises(ValueError, match="cannot be compared"):
            read_family("three", tmp_path)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (('reference = "a"', 'reference = "b"'), "not one of the variants"),
        (('question = "?"', 'question = "?"\nseasons = [2025]'), "may have comparisons or chains"),
        (('model = "outcome-frequencies"', 'model = "outcome-frequencies"\nseason = 2025'), "more than a model"),
        (('"outcome-frequencies"', '"os.system"'), "no model"),
        (("by_competition", "by_team"), "unexpected keyword"),
    ],
)
def test_a_wrong_experiment_is_refused_before_it_runs(tmp_path: Path, change: tuple[str, str], message: str) -> None:
    (tmp_path / "good.toml").write_text(GOOD)
    assert read_family("good", tmp_path).reference == "a"
    (tmp_path / "bad.toml").write_text(GOOD.replace(*change))
    with pytest.raises((ValueError, TypeError), match=message):
        read_family("bad", tmp_path)
    with pytest.raises(ValueError, match="Not a name"):
        read_family("../bad", tmp_path)


def test_a_forecast_is_three_probabilities() -> None:
    assert tuple(Forecast(0.5, 0.3, 0.2)) == (0.5, 0.3, 0.2)
    for wrong in ((0.5, 0.3, 0.3), (1.0, 0.0, 0.0), (1.2, -0.1, -0.1), (float("nan"), 0.5, 0.5)):
        with pytest.raises(ValueError, match="three probabilities"):
            Forecast(*wrong)
    with pytest.raises(ValueError, match="no model"):
        create_model("another", {})


# ---- the ledger ----


def entry(**changes: Any) -> dict[str, Any]:
    return {"family": "f", "variant": "a", "variantFingerprint": "1", "timing": "standard", "confirm": False} | changes


def test_the_ledger_only_grows(tmp_path: Path) -> None:
    ledger = Ledger(tmp_path / "ledger.jsonl")
    assert ledger.entries() == []
    started = ledger.add("started", entry())
    ledger.add("failed", entry(run=started["number"]))
    ledger.add("started", entry(variant="b", variantFingerprint="2"))
    ledger.add("started", entry(family="g", variantFingerprint="3"))
    assert [one["number"] for one in ledger.entries()] == [1, 2, 3, 4]
    assert ledger.variants_tried("f") == {"1", "2"}  # the failed one counts as well
    lines = ledger.path.read_text().splitlines()
    changed = json.dumps(json.loads(lines[1]) | {"variant": "other"})
    for wrong in ([*lines[:1], *lines[2:]], [lines[0], changed, *lines[2:]], lines[1:], [lines[1], lines[0]]):
        ledger.path.write_text("\n".join(wrong) + "\n")
        with pytest.raises(LedgerError, match="does not follow"):
            ledger.entries()


def test_committed_lines_must_stay(tmp_path: Path) -> None:
    def git(*arguments: str) -> None:
        name = ("-c", "user.name=Test", "-c", "user.email=test@example.org", "-c", "commit.gpgsign=false")
        subprocess.run(["git", *name, *arguments], cwd=tmp_path, check=True, capture_output=True)  # noqa: S607

    git("init")
    ledger = Ledger(tmp_path / "ledger.jsonl")
    ledger.add("started", entry())
    ledger.require_committed_beginning()  # nothing committed yet
    git("add", ".")
    git("commit", "-m", "ledger")
    ledger.add("started", entry(variant="b"))
    ledger.require_committed_beginning()
    ledger.path.unlink()  # a complete new chain, but the committed attempt is gone
    ledger.add("started", entry(variant="b"))
    assert len(ledger.entries()) == 1
    with pytest.raises(LedgerError, match="committed lines"):
        ledger.require_committed_beginning()


def test_the_final_season_is_refused_by_the_ledger(tmp_path: Path) -> None:
    ledger = Ledger(tmp_path / "ledger.jsonl")
    with pytest.raises(LedgerError, match="final test"):
        ledger.add("finished", entry(metrics={"seasons": {"2025": {}}}))
    assert ledger.entries() == []


def test_the_real_ledger_is_complete() -> None:
    ledger = Ledger(LEDGER)
    entries = ledger.entries()
    ended = {one["run"] for one in entries if one["event"] in ("finished", "failed")}
    assert ended <= {one["number"] for one in entries if one["event"] == "started"}
    # Nothing about the machine or its owner.
    assert not [line for line in LEDGER.read_text().splitlines() if "/Users/" in line or "@" in line]
