"""Runs experiments on the development database and compares them.

    uv run --locked --group research python -m research.run <family> [<variant>] [--timing <name>] [--confirm]
    uv run --locked --group research python -m research.run <family> <variant> --check
    uv run --locked --group research python -m research.run <family> [<variant>] --compare [--confirm]
    uv run --locked --group research python -m research.run <family> --gate

- A run forecasts 2022-23 and 2023-24. `--confirm` adds 2024-25: only when a milestone decides, because every look
  makes that season less independent. There is no option for 2025-26 (see protocol.py).
- `--check` repeats the last run and compares the forecasts. It writes nothing.
- `--compare` applies the acceptance rules to the comparisons that the family announced (those of the variant).
- `--gate` says whether a family that announced a gate may look at 2024-25. Without it `--confirm` is refused, and a
  family marked as exploratory never gets it.

Every run is written to ledger.jsonl, before it starts and when it ends. The forecasts of each match go to output/,
which Git ignores; the ledger has their hash. A run counts as official only on the expected dataset and from
committed code. The database is only read.
"""

import argparse
import platform
import subprocess
import sys
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from time import perf_counter
from typing import Any, Final, TextIO

import numpy as np
import scipy  # type: ignore[import-untyped]  # SciPy has no type information
from sqlalchemy import Connection

from app.canonical.availability import QueryMode
from app.canonical.dataset import experiment_record
from app.canonical.release import read_expected
from app.canonical.sources import Operation
from app.canonical.ties import Outcome
from research.compare import Scored, Verdict, difference_document, judge
from research.dataset import Dataset, development_data, read_dataset, read_identity, read_outcomes, read_scores
from research.experiment import (
    Family,
    Forecasted,
    digest,
    folds,
    forecast_fold,
    forecasts_document,
    metrics,
    read_family,
    read_forecast,
    score,
)
from research.ledger import LEDGER, Ledger, LedgerError
from research.protocol import UNUSUAL_ACCURACY, WARM_UP, protocol_fingerprint
from research.replay import SENSITIVITY, STANDARD, TIMINGS, Timing

BACKEND: Final = Path(__file__).parents[1]
OUTPUT: Final = Path(__file__).with_name("output")
_CUTOFFS: Final = {
    "standard": "the kick-off, or the start of the match day where the source gives one time for several matches",
    "start-of-day": "the start of the match day",
    "results-a-day-later": "as standard, with results known 24 hours after the kick-off",
}


@dataclass(frozen=True)
class Workspace:
    """What a run reads and where it writes. Tests use their own."""

    connection: Connection
    ledger: Ledger
    output: Path
    expected_dataset: str
    code: Mapping[str, Any]  # code_state()

    def dataset(self, *, confirm: bool) -> Dataset:
        return read_dataset(self.connection, range(WARM_UP, folds(confirm=confirm)[-1].score + 1))

    def outcomes(self, dataset: Dataset, years: Sequence[int]) -> dict[int, Outcome]:
        competitions = sorted({fixture.fixed["competition"] for fixture in dataset.fixtures})
        return read_outcomes(self.connection, competitions, years)

    def scores(self, dataset: Dataset, years: Sequence[int]) -> dict[int, tuple[int, int]]:
        competitions = sorted({fixture.fixed["competition"] for fixture in dataset.fixtures})
        return read_scores(self.connection, competitions, years)


def code_state() -> dict[str, Any]:
    """The code itself, not only the commit: a squash merge gives the same code another commit."""
    files = sorted([*(BACKEND / "app").rglob("*.py"), *(BACKEND / "research").rglob("*.py")])
    content = {path.relative_to(BACKEND).as_posix(): sha256(path.read_bytes()).hexdigest() for path in files}
    changes = _git("status", "--porcelain", "--", ".", f":(exclude){LEDGER.relative_to(BACKEND)}")
    return {
        "code": digest(content),
        "commit": _git("rev-parse", "HEAD"),
        "committed": not changes,
        "lockfile": sha256((BACKEND / "uv.lock").read_bytes()).hexdigest(),
        "python": platform.python_version(),
        "numpy": np.__version__,
        "scipy": scipy.__version__,
        "platform": f"{platform.system()} {platform.machine()}",
    }


def _git(*arguments: str) -> str:
    return subprocess.run(  # noqa: S603 - fixed program, no shell
        ["git", *arguments], cwd=BACKEND, capture_output=True, text=True, check=True  # noqa: S607
    ).stdout.strip()  # fmt: skip


def make_forecasts(
    workspace: Workspace, family: Family, variant: str, timing: Timing, *, confirm: bool
) -> tuple[Dataset, list[Forecasted], dict[str, Any]]:
    """Also what was fitted in each fold, from models that say it."""
    dataset, fitted = workspace.dataset(confirm=confirm), dict[str, Any]()
    model, found = family.variants[variant].create(), []
    for fold in folds(confirm=confirm):
        outcomes, scores = workspace.outcomes(dataset, fold.fit), workspace.scores(dataset, fold.fit)
        found += forecast_fold(dataset, model, fold, outcomes, timing, fitted, scores)
    return dataset, found, fitted


class NotToBeConfirmedError(LedgerError):
    """The family may not look at 2024-25: it is exploratory, or its gate was not passed."""


def measure_gate(workspace: Workspace, family: Family) -> dict[str, Any]:
    """The gate against the last runs. They must be official and by the present code, rules and data."""
    if family.gate is None:
        raise ValueError(f"{family.name} announced no gate")
    gate, entries, found = family.gate, workspace.ledger.entries(), {}
    for name in (gate.variant, gate.reference):
        last = _last(workspace.ledger, family, name, STANDARD, confirm=False)
        started = entries[last["run"] - 1]
        same = (started["environment"]["code"], started["protocol"], started["data"]["dataset"])
        if not last["official"] or same != (
            workspace.code["code"], protocol_fingerprint(), workspace.expected_dataset
        ):  # fmt: skip
            raise NotToBeConfirmedError(f"{family.name}/{name} has no official run by the present code, rules and data")
        found[name] = last["metrics"]["all"]
    matches = {one["matches"] for one in found.values()}
    if len(matches) != 1:
        raise NotToBeConfirmedError("the two runs scored different matches")
    improvement = found[gate.reference]["logLoss"] - found[gate.variant]["logLoss"]
    return {
        "variant": gate.variant, "reference": gate.reference, "matches": matches.pop(), "needed": gate.improvement,
        "improvement": improvement, "passed": improvement >= gate.improvement,
    }  # fmt: skip


def _require_confirmable(workspace: Workspace, family: Family, *, confirm: bool) -> None:
    if not confirm:
        return
    if family.exploratory:
        raise NotToBeConfirmedError(f"{family.name} is exploratory: it never looks at 2024-25")
    if family.gate and not measure_gate(workspace, family)["passed"]:
        raise NotToBeConfirmedError(f"{family.name} did not pass its gate: 2024-25 stays closed")


def run(workspace: Workspace, family: Family, variant: str, timing: Timing, *, confirm: bool) -> dict[str, Any]:
    """One run, from the entry that it starts to the entry with its result."""
    _require_confirmable(workspace, family, confirm=confirm)
    identity = read_identity(workspace.connection)
    chosen = family.variants[variant]
    setup = {
        "family": family.name,
        "variant": variant,
        "variantFingerprint": chosen.fingerprint,
        "timing": timing.name,
        "confirm": confirm,
    }
    record = {
        **setup,
        "at": now(),
        "model": chosen.model,
        "settings": dict(chosen.settings),
        "protocol": protocol_fingerprint(),
        "data": experiment_record(
            identity, mode=QueryMode.RECONSTRUCTED, purpose=Operation.TRAIN, cutoffs=_CUTOFFS[timing.name]
        ),
        "environment": dict(workspace.code),
        "official": workspace.code["committed"] and identity.dataset_id == workspace.expected_dataset,
    }
    started = workspace.ledger.add("started", record)
    try:
        clock = perf_counter()
        dataset, forecasts, fitted = make_forecasts(workspace, family, variant, timing, confirm=confirm)
        seconds = perf_counter() - clock
        # Outcomes of the scored seasons are read only now, when every forecast has been made.
        outcomes = workspace.outcomes(dataset, [fold.score for fold in folds(confirm=confirm)])
        scored = score(forecasts, outcomes)
        document = forecasts_document(forecasts)
        workspace.output.mkdir(exist_ok=True)
        (workspace.output / f"{digest(document)}.jsonl").write_text(document, encoding="utf-8")
        result = {
            "forecasts": digest(document),
            "forecast": len(forecasts),
            "notScored": len(forecasts) - len(scored),
            "seconds": round(seconds, 1),  # to read the data, fit and forecast
            "notes": dict(sorted(Counter(note for one in scored for note in one.notes).items())),
            "metrics": metrics(scored),
            **({"fitted": fitted} if fitted else {}),
        }
    except BaseException as error:
        workspace.ledger.add("failed", {**setup, "at": now(), "run": started["number"], "error": type(error).__name__})
        raise
    return workspace.ledger.add(
        "finished", {**setup, "at": now(), "run": started["number"], "official": record["official"], **result}
    )


def check(workspace: Workspace, family: Family, variant: str, timing: Timing, *, confirm: bool) -> bool:
    """Whether a repeated run gives the forecasts in the ledger, to the last digit."""
    last = _last(workspace.ledger, family, variant, timing, confirm=confirm)
    _, forecasts, _ = make_forecasts(workspace, family, variant, timing, confirm=confirm)
    return bool(digest(forecasts_document(forecasts)) == last["forecasts"])


def compare(
    workspace: Workspace, family: Family, variant: str, reference: str, *, confirm: bool
) -> tuple[Verdict, dict[str, Any]]:
    """The variant against another one, by the rules of the protocol. Only what was announced can be compared."""
    if (variant, reference) not in family.comparisons:
        raise ValueError(f"{family.name} did not announce a comparison of {variant!r} with {reference!r}")
    _require_confirmable(workspace, family, confirm=confirm)
    dataset = workspace.dataset(confirm=confirm)
    outcomes = workspace.outcomes(dataset, [fold.score for fold in folds(confirm=confirm)])
    entries = workspace.ledger.entries()
    used: list[dict[str, Any]] = []

    def scored(name: str, timing: Timing) -> list[Scored]:
        last = _last(workspace.ledger, family, name, timing, confirm=confirm)
        used.append(entries[last["run"] - 1])
        return score(read_forecasts(workspace, last["forecasts"], dataset), outcomes)

    def both(timing: Timing) -> tuple[list[Scored], list[Scored]] | None:
        try:
            return scored(variant, timing), scored(reference, timing)
        except LedgerError:
            return None

    first, second = scored(variant, STANDARD), scored(reference, STANDARD)
    sensitivity = {timing.name: both(timing) for timing in SENSITIVITY}
    same = {(one["protocol"], one["data"]["dataset"], one["environment"]["code"]) for one in used}
    if len(same) > 1:
        raise LedgerError("the runs differ in protocol, data or code: run both variants again")
    if used[0]["protocol"] != protocol_fingerprint():
        raise LedgerError("the runs were made under other rules: run both variants again")
    chains = chains_counted(workspace.ledger, family)
    earlier = all(
        _accepted(entries, family, step, workspace, confirm=confirm) for step in family.before(variant, reference)
    )
    verdict = judge(first, second, chains=chains, earlier=earlier, sensitivity=sensitivity)
    official = all(one["official"] for one in used)
    entry = workspace.ledger.add(
        "compared",
        {
            "at": now(),
            "family": family.name,
            "variant": variant,
            "reference": reference,
            "confirm": confirm,
            "official": official,
            "protocol": protocol_fingerprint(),
            "code": workspace.code["code"],
            "chains": chains,
            "accepted": verdict.accepted and official,
            "pooled": difference_document(verdict.pooled),
            "slices": {name: difference_document(found) for name, found in verdict.slices.items()},
            "rules": [{"rule": rule.name, "passed": rule.passed, "detail": rule.detail} for rule in verdict.rules],
        },
    )
    return verdict, entry


def chains_counted(ledger: Ledger, family: Family) -> int:
    """How many share the level. What was announced counts even if it was never run. What was run counts even if it was
    removed since: every variant or comparison outside the chains is one more."""
    removed = ledger.variants_tried(family.name) - {one.fingerprint for one in family.variants.values()}
    others = ledger.comparisons_made(family.name) - set(family.comparisons)
    return len(family.ordered) + len(others) + len(removed)


def _accepted(
    entries: Sequence[Mapping[str, Any]], family: Family, step: tuple[str, str], workspace: Workspace, *, confirm: bool
) -> bool:
    """Whether the last decision on this comparison, by the same code and rules, was to accept."""
    wanted = {
        "event": "compared", "family": family.name, "variant": step[0], "reference": step[1], "confirm": confirm,
        "code": workspace.code["code"], "protocol": protocol_fingerprint(),
    }  # fmt: skip
    found = [entry for entry in entries if wanted.items() <= entry.items()]
    return bool(found and found[-1]["accepted"])


def _last(ledger: Ledger, family: Family, variant: str, timing: Timing, *, confirm: bool) -> dict[str, Any]:
    found = ledger.last_finished(family.name, variant, timing.name, confirm=confirm)
    if found is None:
        raise LedgerError(f"{family.name}/{variant} has no finished run with timing {timing.name}")
    return found


def read_forecasts(workspace: Workspace, name: str, dataset: Dataset) -> list[Forecasted]:
    path = workspace.output / f"{name}.jsonl"
    content = path.read_text(encoding="utf-8") if path.exists() else ""
    if digest(content) != name:
        raise LedgerError(f"the forecasts {name[:12]} are missing or were changed: run the variant again")
    fixtures = {fixture.ref: fixture for fixture in dataset.fixtures}
    found = []
    for line in content.splitlines():
        ref, cutoff, forecast = read_forecast(line)
        fixed = fixtures[ref].fixed
        teams = (dataset.team_refs[fixed["home_team_id"]], dataset.team_refs[fixed["away_team_id"]])
        found.append(
            Forecasted(
                ref, fixed["fixture_id"], fixed["competition"], fixed["start_year"], cutoff, teams, forecast,
            )
        )  # fmt: skip
    return found


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


# ---- the command ----


def write_result(entry: Mapping[str, Any], out: TextIO) -> None:
    print(f"{entry['family']}/{entry['variant']}, {entry['timing']}", file=out)
    print("  reconstructed: result times are partly assumed, so not proven free of leakage", file=out)
    if not entry["official"]:
        print("  NOT OFFICIAL: uncommitted code, or not the expected dataset", file=out)
    found = entry["metrics"]
    lines = [("all", found["all"]), *found["seasons"].items(), *found["competitions"].items()]
    print(f"  {'':18}{'matches':>8}{'log loss':>10}{'RPS':>8}{'Brier':>8}{'accuracy':>10}", file=out)
    for name, one in lines:
        print(
            f"  {name:18}{one['matches']:>8}{one['logLoss']:>10.4f}{one['rps']:>8.4f}{one['brier']:>8.4f}"
            f"{one['accuracy']:>10.1%}",
            file=out,
        )
    if any(one["accuracy"] > UNUSUAL_ACCURACY for _, one in lines):
        print("  UNUSUALLY ACCURATE: repeat the leakage checks before believing it", file=out)
    print(f"  {entry['seconds']} seconds" + "".join(f", {name}: {n}" for name, n in entry["notes"].items()), file=out)
    for outcome, one in found["all"]["outcomes"].items():
        print(f"  {outcome:5} forecast {one['forecast']:.3f}, happened {one['frequency']:.3f}", file=out)


def write_verdict(entry: Mapping[str, Any], out: TextIO) -> None:
    print(f"{entry['family']}: {entry['variant']} against {entry['reference']} (positive: better)", file=out)
    for name, one in [("all", entry["pooled"]), *entry["slices"].items()]:
        low, high = one["interval"]
        print(f"  {name:18}{one['matches']:>6}  {one['mean']:+.4f}  ({low:+.4f} to {high:+.4f})", file=out)
    for rule in entry["rules"]:
        mark = {True: "yes", False: "NO", None: "not checked"}[rule["passed"]]
        print(f"  {rule['rule']}: {mark} ({rule['detail']})", file=out)
    print("accepted" if entry["accepted"] else "not accepted: the reference stays", file=out)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m research.run", description=__doc__.split("\n")[0])
    parser.add_argument("family")
    parser.add_argument("variant", nargs="?", help="default: every variant of the family")
    parser.add_argument("--timing", choices=sorted(TIMINGS), default=STANDARD.name)
    parser.add_argument("--confirm", action="store_true", help="add 2024-25, to decide")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--check", action="store_true", help="repeat the last run and compare")
    action.add_argument("--compare", action="store_true", help="apply the acceptance rules")
    action.add_argument("--gate", action="store_true", help="whether 2024-25 may be looked at")
    chosen = parser.parse_args(argv)
    family, timing = read_family(chosen.family), TIMINGS[chosen.timing]
    names = [chosen.variant] if chosen.variant else list(family.variants)
    if unknown := set(names) - set(family.variants):
        parser.error(f"{family.name} has no variant {', '.join(sorted(unknown))}")
    ledger = Ledger()
    ledger.require_committed_beginning()
    with development_data() as connection:
        workspace = Workspace(connection, ledger, OUTPUT, read_expected().dataset_id, code_state())
        if chosen.gate:
            found = measure_gate(workspace, family)
            ledger.add("gate", {"at": now(), "family": family.name, "code": workspace.code["code"], **found})
            verdict = "passed" if found["passed"] else "NOT passed: 2024-25 stays closed"
            print(
                f"{found['variant']} against {found['reference']}, {found['matches']} matches: "
                f"{found['improvement']:+.5f}, needed {found['needed']:+.5f}: {verdict}"
            )
            return 0
        for name in names if not chosen.compare else ():
            if chosen.check:
                same = check(workspace, family, name, timing, confirm=chosen.confirm)
                print(f"{family.name}/{name}: {'the same forecasts' if same else 'DIFFERENT forecasts'}")
                if not same:
                    return 1
            else:
                write_result(run(workspace, family, name, timing, confirm=chosen.confirm), sys.stdout)
        for one, other in family.comparisons if chosen.compare else ():
            if one in names:  # in the order of the chains: a step counts only if those before it were accepted
                write_verdict(compare(workspace, family, one, other, confirm=chosen.confirm)[1], sys.stdout)
    return 0


if __name__ == "__main__":
    sys.exit(main())
