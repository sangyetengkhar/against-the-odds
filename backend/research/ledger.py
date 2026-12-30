"""The list of everything that was tried: ledger.jsonl, one line per event, only ever added to.

A run writes a line before it starts and another when it has finished or failed, so an attempt that crashed, or that
nobody liked, stays visible. Each line contains the hash of the line before: changing or removing one breaks the chain,
and the committed lines must still be the beginning of the file.

    uv run --locked --group research python -m research.ledger          # check it and list the runs
"""

import json
import subprocess
import sys
from collections.abc import Mapping, Sequence
from hashlib import sha256
from pathlib import Path
from typing import Any, Final, TextIO

from research.protocol import FINAL_TEST

LEDGER: Final = Path(__file__).with_name("ledger.jsonl")
_START: Final = "0" * 64


class LedgerError(RuntimeError):
    """The ledger was changed instead of extended, or an entry does not belong in it."""


class Ledger:
    def __init__(self, path: Path = LEDGER) -> None:
        self.path = path

    def entries(self) -> list[dict[str, Any]]:
        """Every entry, after checking the chain."""
        before, found = _START, []
        for number, line in enumerate(self._lines(), start=1):
            entry = json.loads(line)
            if entry.get("previous") != before or entry.get("number") != number:
                raise LedgerError(f"line {number} of {self.path.name} does not follow from the line before it")
            before = _hash(line)
            found.append(entry)
        return found

    def add(self, event: str, content: Mapping[str, Any]) -> dict[str, Any]:
        if any(str(year) >= str(FINAL_TEST) for year in content.get("metrics", {}).get("seasons", {})):
            raise LedgerError("the final test season has no place in an ordinary run")
        entries, lines = self.entries(), self._lines()
        entry = {
            "number": len(entries) + 1,
            "event": event,
            **content,
            "previous": _hash(lines[-1]) if lines else _START,
        }
        with self.path.open("a", encoding="utf-8") as file:
            file.write(json.dumps(entry, ensure_ascii=False, allow_nan=False) + "\n")
        return entry

    def variants_tried(self, family: str) -> set[str]:
        """The fingerprints of all variants that were ever started for this question."""
        return {e["variantFingerprint"] for e in self.entries() if e["event"] == "started" and e["family"] == family}

    def comparisons_made(self, family: str) -> set[tuple[str, str]]:
        return {
            (e["variant"], e["reference"]) for e in self.entries() if e["event"] == "compared" and e["family"] == family
        }

    def last_finished(self, family: str, variant: str, timing: str, *, confirm: bool) -> dict[str, Any] | None:
        wanted = {"event": "finished", "family": family, "variant": variant, "timing": timing, "confirm": confirm}
        found = [entry for entry in self.entries() if wanted.items() <= entry.items()]
        return found[-1] if found else None

    def require_committed_beginning(self) -> None:
        """The version in the last commit must be the beginning of the file."""
        committed = subprocess.run(  # noqa: S603 - fixed program, no shell
            ["git", "show", f"HEAD:./{self.path.name}"],  # noqa: S607
            cwd=self.path.parent, capture_output=True, check=False,
        )  # fmt: skip
        if committed.returncode == 0 and not self.path.read_bytes().startswith(committed.stdout):
            raise LedgerError("committed lines of the ledger were changed or removed")

    def _lines(self) -> list[str]:
        return self.path.read_text(encoding="utf-8").splitlines() if self.path.exists() else []


def _hash(line: str) -> str:
    return sha256(line.encode()).hexdigest()


def write_list(entries: Sequence[Mapping[str, Any]], out: TextIO) -> None:
    ended = {entry["run"] for entry in entries if entry["event"] in ("finished", "failed")}
    for entry in entries:
        name = f"{entry['number']:>4}  {entry['at'][:16]}  {entry['family']}/{entry.get('variant', '')}"
        match entry["event"]:
            case "started" if entry["number"] not in ended:
                print(f"{name}  started and never ended", file=out)
            case "finished":
                scores = entry["metrics"]["all"]
                looked = "with 2024-25" if entry["confirm"] else "2022-23 and 2023-24"
                official = "" if entry["official"] else "  NOT OFFICIAL"
                print(
                    f"{name}  {entry['timing']}, {looked}: {scores['matches']} matches, log loss "
                    f"{scores['logLoss']:.4f}{official}",
                    file=out,
                )
            case "failed":
                print(f"{name}  failed: {entry['error']}", file=out)
            case "compared":
                verdict = "accepted" if entry["accepted"] else "not accepted"
                print(f"{name} against {entry['reference']}: {entry['pooled']['mean']:+.4f}, {verdict}", file=out)
            case "gate":
                verdict = "passed" if entry["passed"] else "not passed"
                print(f"{name}gate against {entry['reference']}: {entry['improvement']:+.5f}, {verdict}", file=out)
            case "reported":
                print(f"{name}report on {len(entry['variants'])} variants", file=out)


def looks_at_confirming_fold(entries: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    """How often the outcomes of 2024-25 have been read, by what for. Only decisions choose between models. What gave
    exactly the numbers of an earlier look told nobody anything new, whatever it was for."""
    found = dict.fromkeys(("decisions", "exploratory", "sensitivity", "identical repeats", "failed"), 0)
    seen: set[str] = set()
    for entry in entries:
        if not entry.get("confirm") or entry["event"] == "started":
            continue
        match entry["event"]:
            case "failed":
                found["failed"] += 1
                continue
            case "finished":
                numbers = f"{entry['timing']} {entry['forecasts']}"
                kind = "exploratory" if entry["timing"] == "standard" else "sensitivity"
            case "compared":
                numbers = f"{entry['variant']} {entry['reference']} {entry['pooled']['mean']} {entry['accepted']}"
                kind = "decisions"
            case _:
                numbers, kind = entry["report"], "exploratory"
        found["identical repeats" if numbers in seen else kind] += 1
        seen.add(numbers)
    return found


def main() -> int:
    ledger = Ledger()
    entries = ledger.entries()
    ledger.require_committed_beginning()
    write_list(entries, sys.stdout)
    looks = looks_at_confirming_fold(entries)
    print(
        f"2024-25 was looked at {sum(looks.values())} times: " + ", ".join(f"{n} {kind}" for kind, n in looks.items())
    )
    print(f"{len(entries)} entries, the chain is complete")
    return 0


if __name__ == "__main__":
    sys.exit(main())
