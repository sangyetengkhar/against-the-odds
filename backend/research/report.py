"""Everything about one family of experiments in one place: tables, the slices, and what the original engine gets wrong.

    uv run --locked --group research python -m research.report <family> [--confirm]

It reads the forecasts of the last finished runs, never makes new ones, and writes tables.md, report.json and charts to
output/<family>/, which Git ignores. Reading outcomes is a look at the data, so it is written to the ledger as well.
"""

import argparse
import json
import sys
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

import numpy as np

from app.canonical.release import read_expected
from app.prediction.engine import EDGE_TO_SHARE, WEIGHTS, poisson_probability, scoreline_probabilities
from research import contextreport, goalreport, ratings
from research.calibration import production_calibration
from research.compare import Scored, difference, error_parts, losses
from research.dataset import Dataset, development_data, read_scores
from research.experiment import Family, digest, folds, metrics, read_family, score
from research.ledger import Ledger, LedgerError
from research.metrics import Floats, recalibration, reliability
from research.protocol import FOLDS, protocol_fingerprint
from research.replay import STANDARD
from research.run import OUTPUT, Workspace, code_state, now, read_forecasts
from research.slices import SLICES, Situation, situations

GOALS: Final = 10  # scores up to 10-10, as in the engine. Only for the original algorithm: goalreport.py has the others
EVEN: Final = 0.05  # how far the engine's edge may be from home advantage alone for two teams to count as equal
FEWEST_FOR_INTERVAL: Final = 100

type Table = list[dict[str, Any]]


@dataclass(frozen=True)
class Material:
    """What a report is made of. All variants on the same matches in the same order."""

    family: Family
    scored: Mapping[str, Sequence[Scored]]
    runs: Mapping[str, Mapping[str, Any]]  # the ledger's entry with the result
    situations: Mapping[str, Situation]
    scores: Mapping[str, tuple[int, int]]  # after 90 minutes, also of the fitted seasons
    years: Mapping[str, int]  # the season of each of those
    dataset: Dataset

    @property
    def matches(self) -> Sequence[Scored]:
        return self.scored[self.family.reference]


def collect(workspace: Workspace, family: Family, *, confirm: bool) -> Material:
    runs = {}
    for name in family.variants:
        found = workspace.ledger.last_finished(family.name, name, STANDARD.name, confirm=confirm)
        if found is None:
            raise LedgerError(f"{family.name}/{name} has not been run")
        runs[name] = found
    entries = workspace.ledger.entries()
    started = [entries[one["run"] - 1] for one in runs.values()]
    if len({(one["data"]["dataset"], one["environment"]["code"]) for one in started}) > 1:
        raise LedgerError("the variants were run on different data or code: run them again")
    if {one["protocol"] for one in started} != {protocol_fingerprint()}:
        raise LedgerError("the variants were run under other rules: run them again")
    dataset = workspace.dataset(confirm=confirm)
    outcomes = workspace.outcomes(dataset, [fold.score for fold in folds(confirm=confirm)])
    scored = {name: score(read_forecasts(workspace, one["forecasts"], dataset), outcomes) for name, one in runs.items()}
    years = sorted({year for fold in folds(confirm=confirm) for year in (*fold.fit, fold.score)})
    return Material(family, scored, runs, situations(dataset), *_scores(workspace, dataset, years), dataset)


def _scores(
    workspace: Workspace, dataset: Dataset, years: Sequence[int]
) -> tuple[dict[str, tuple[int, int]], dict[str, int]]:
    refs = {fixture.id: fixture for fixture in dataset.fixtures}
    competitions = sorted({fixture.fixed["competition"] for fixture in dataset.fixtures})
    found = read_scores(workspace.connection, competitions, years)
    return (
        {refs[number].ref: goals for number, goals in found.items()},
        {refs[number].ref: refs[number].start_year for number in found},
    )


# ---- tables ----


def overview(material: Material) -> Table:
    found, reference = [], losses(material.matches)
    for name, scored in material.scored.items():
        one, run = metrics(scored)["all"], material.runs[name]
        found.append(
            {
                "variant": name,
                "matches": one["matches"],
                "logLoss": one["logLoss"],
                "brier": one["brier"],
                "rps": one["rps"],
                "accuracy": one["accuracy"],
                "slope": one["slope"],
                "seconds": run["seconds"],
                "forecast": run["forecast"],
                "notes": run["notes"],
                "related": error_parts(scored, reference - losses(scored)),  # of the difference to the reference
            }
        )
    return found


def by_outcome(material: Material) -> Table:
    """For each outcome: mean forecast against frequency, how often it was named, and the loss when it happened."""
    found = []
    for name, scored in material.scored.items():
        lost, happened = losses(scored), np.array([one.outcome for one in scored])
        for index, (outcome, one) in enumerate(metrics(scored)["all"]["outcomes"].items()):
            found.append({"variant": name, "outcome": outcome, **one, "logLoss": float(lost[happened == index].mean())})
    return found


def always_home(material: Material) -> dict[str, float]:
    """How often naming the home team is right. No forecast: it has no probabilities, so no log loss either."""
    parts = _groups(material.matches)
    return {name: float(np.mean([material.matches[i].outcome == 0 for i in chosen])) for name, chosen in parts.items()}


def _groups(matches: Sequence[Scored]) -> dict[str, list[int]]:
    everything = list(range(len(matches)))
    parts: dict[str, list[int]] = {"all": everything}
    for year in sorted({one.start_year for one in matches}):
        parts[f"{year}-{(year + 1) % 100:02}"] = [i for i in everything if matches[i].start_year == year]
    for name in sorted({one.competition for one in matches}):
        parts[name] = [i for i in everything if matches[i].competition == name]
    return parts


def by_slice(material: Material) -> Table:
    """Each variant against the reference in each part. Exploratory, so with ordinary 95% intervals."""
    parts = _groups(material.matches)
    for name, belongs in SLICES.items():
        parts[name] = [i for i, one in enumerate(material.matches) if belongs(material.situations[one.ref])]
    before = losses(material.matches)
    found = []
    for part, chosen in parts.items():
        if not chosen:
            continue
        for name, scored in material.scored.items():
            some = [scored[i] for i in chosen]
            lost = losses(some)
            row = {
                "part": part,
                "variant": name,
                "matches": len(chosen),
                "logLoss": float(lost.mean()),
                "accuracy": metrics(some)["all"]["accuracy"],
                "homeForecast": float(np.mean([one.probabilities[0] for one in some])),
                "homeFrequency": float(np.mean([one.outcome == 0 for one in some])),
                "drawForecast": float(np.mean([one.probabilities[1] for one in some])),
                "drawFrequency": float(np.mean([one.outcome == 1 for one in some])),
            }
            row["gain"], row["interval"] = _gain(some, before[chosen] - lost)
            found.append(row)
    return found


def _gain(matches: Sequence[Scored], gains: Floats) -> tuple[float, list[float] | None]:
    if len(matches) < FEWEST_FOR_INTERVAL:
        return float(np.mean(gains)), None
    one = difference(matches, gains)
    return one.mean, [one.interval.low, one.interval.high]


def favourites(scored: Sequence[Scored]) -> Table:
    """The most likely outcome of each match, from the least to the most certain: how often was it right?"""
    top = np.array([max(one.probabilities) for one in scored])
    right = np.array([one.probabilities[one.outcome] == max(one.probabilities) for one in scored])
    return [dict(one) for one in reliability(top, right)]


# ---- the original engine ----


def engine_findings(material: Material, plain: str, meetings: str, corrected: str) -> dict[str, Any]:
    """The weaknesses that reading the algorithm suggested, measured. `plain` is the variant without meetings."""
    scored, matches = material.scored[plain], material.matches
    known = [material.situations[one.ref].known for one in scored]
    lowest = np.array([min(one) for one in known])
    years = np.array([one.start_year for one in scored])

    def part(chosen: Iterable[int], variants: Sequence[str] = (plain, meetings, corrected)) -> dict[str, Any]:
        index = list(chosen)
        found: dict[str, Any] = {"matches": len(index)}
        if not index:
            return found
        for outcome, name in enumerate(("home", "draw", "away")):
            found[f"{name}Frequency"] = float(np.mean([scored[i].outcome == outcome for i in index]))
        reference = [matches[i] for i in index]
        found["referenceLogLoss"] = float(losses(reference).mean())
        for variant in variants:
            some = [material.scored[variant][i] for i in index]
            means = np.mean([one.probabilities for one in some], axis=0)
            gain, interval = _gain(some, losses(reference) - losses(some))
            slope = recalibration(
                np.array([one.probabilities for one in some]), np.array([one.outcome for one in some])
            )
            found[variant] = {
                "slope": None if slope is None else [slope.slope, slope.standard_error],  # as if independent
                "home": float(means[0]), "draw": float(means[1]), "away": float(means[2]),
                "logLoss": float(losses(some).mean()), "gain": gain, "interval": interval,
            }  # fmt: skip
        return found

    start = {
        "0": lowest == 0, "1": lowest == 1, "2": lowest == 2, "3": lowest == 3, "4": lowest == 4,
        "5 to 9": (lowest >= 5) & (lowest <= 9), "10 or more": lowest >= 10,
        "1 or more": lowest >= 1,  # this one and startBySeason were added after the first look at the results
    }  # fmt: skip
    # Without meetings, home advantage has this part of the edge as soon as both teams have played.
    at_home = round(WEIGHTS["home"] / (1 - WEIGHTS["h2h"]), 3)
    edges = np.array([_edge(one) for one in scored])
    even = [int(i) for i in np.flatnonzero((np.abs(edges - at_home) <= EVEN) & (lowest >= 5))]
    goals = np.array([material.scores[scored[i].ref] for i in even])
    expected = np.array([scored[i].goals for i in even])
    counts = np.array([material.situations[one.ref].meetings for one in scored])
    with_meetings, without = material.scored[meetings], losses(scored)
    gained = without - losses(with_meetings)
    return {
        "resultsKnown": {name: part(np.flatnonzero(chosen)) for name, chosen in start.items()},
        "startBySeason": {
            str(year): part(np.flatnonzero((lowest == 0) & (years == year))) for year in sorted(set(years.tolist()))
        },
        "evenTeams": {
            **part(even),
            "expectedGoals": [float(value) for value in expected.mean(axis=0)] if even else None,
            "goals": [float(value) for value in goals.mean(axis=0)] if even else None,
        },
        "drawNamed": {name: _named_draws(material.scored[name]) for name in (plain, meetings, corrected)},
        "draws": {
            name: [dict(one) for one in reliability(
                np.array([one.probabilities[1] for one in material.scored[name]]),
                np.array([one.outcome == 1 for one in material.scored[name]]),
            )]
            for name in (plain, meetings, corrected)
        },
        "meetings": {
            label: _meeting_effect(with_meetings, gained, np.flatnonzero(chosen))
            for label, chosen in {
                "none": counts == 0, "1": counts == 1, "2 to 3": (counts >= 2) & (counts <= 3),
                "4 to 6": (counts >= 4) & (counts <= 6), "7 or more": counts >= 7, "any": counts > 0,
            }.items()
        },
        "favourites": {name: favourites(material.scored[name]) for name in (plain, meetings, corrected)},
    }  # fmt: skip


def _edge(one: Scored) -> float:
    """What the engine's factors added up to, from how it split the goals."""
    if one.goals is None:
        raise ValueError("this variant forecasts no goals")
    return (one.goals[0] / sum(one.goals) - 0.5) / EDGE_TO_SHARE


def _named_draws(scored: Sequence[Scored]) -> int:
    return sum(one.probabilities[1] == max(one.probabilities) for one in scored)


def _meeting_effect(matches: Sequence[Scored], gained: Floats, chosen: Any) -> dict[str, Any]:
    if len(chosen) == 0:
        return {"matches": 0}
    gain, interval = _gain([matches[i] for i in chosen], gained[chosen])
    return {"matches": len(chosen), "gain": gain, "interval": interval}


# ---- goals ----


def goal_metrics(material: Material, name: str) -> dict[str, Any]:
    """Exact scores and numbers of goals, beside how often each score happened in the fitted seasons."""
    scored = material.scored[name]
    grids = np.array([_grid(one.goals) for one in scored if one.goals is not None])
    goals = np.array([material.scores[one.ref] for one in scored])
    expected = np.array([one.goals for one in scored])
    inside = np.flatnonzero(goals.max(axis=1) <= GOALS)
    tables = {fold.score: _frequencies_of_scores(material, fold.fit) for fold in folds(confirm=True)}
    reference = np.array([tables[one.start_year] for one in scored])

    def loss(table: Floats) -> float:
        return float(-np.log(table[inside, goals[inside, 0], goals[inside, 1]]).mean())

    def error(forecast: Floats, actual: Floats) -> float:
        return float(np.abs(forecast - actual).mean())

    singles = {
        f"{h}-{a}": {
            "forecast": float(grids[:, h, a].mean()),
            "frequency": float(np.mean((goals[:, 0] == h) & (goals[:, 1] == a))),
        }
        for h, a in ((0, 0), (1, 0), (0, 1), (1, 1), (2, 1), (2, 2))
    }
    return {
        "matches": len(inside),
        "scoreLogLoss": loss(grids),
        "scoreLogLossReference": loss(reference),
        "homeGoals": [float(expected[:, 0].mean()), float(goals[:, 0].mean())],
        "awayGoals": [float(expected[:, 1].mean()), float(goals[:, 1].mean())],
        "totalError": error(expected.sum(axis=1), goals.sum(axis=1)),
        "totalErrorOfMean": error(np.full(len(goals), goals.sum(axis=1).mean()), goals.sum(axis=1)),
        "differenceError": error(expected[:, 0] - expected[:, 1], goals[:, 0] - goals[:, 1]),
        "differenceErrorOfMean": error(
            np.full(len(goals), (goals[:, 0] - goals[:, 1]).mean()), goals[:, 0] - goals[:, 1]
        ),
        "scores": singles,
    }


def _grid(goals: tuple[float, float]) -> Floats:
    home, away = ([poisson_probability(k, mean) for k in range(GOALS + 1)] for mean in goals)
    table: Floats = np.outer(home, away) / scoreline_probabilities(*goals)["gridTotal"]
    return table


def _frequencies_of_scores(material: Material, years: Sequence[int]) -> Floats:
    """All scores that never happened share the weight of one match."""
    counts = Counter(goals for ref, goals in material.scores.items() if material.years[ref] in years)
    table = np.zeros((GOALS + 1, GOALS + 1))
    for (home, away), number in counts.items():
        if max(home, away) <= GOALS:
            table[home, away] = number
    missing = table == 0
    table[missing] = 1 / missing.sum()
    found: Floats = table / table.sum()
    return found


# ---- the whole report ----

ORIGINAL: Final = ("original", "original-with-meetings", "original-calibrated")


def build(material: Material) -> dict[str, Any]:
    found: dict[str, Any] = {
        "family": material.family.name,
        "protocol": protocol_fingerprint(),
        "reconstructed": True,
        "overview": overview(material),
        "outcomes": by_outcome(material),
        "alwaysHome": always_home(material),
        "slices": by_slice(material),
        "productionCalibration": {
            name: {
                part: [{"rule": rule.name, "passed": rule.passed, "detail": rule.detail} for rule in rules]
                for part, rules in production_calibration(scored).items()
            }
            for name, scored in material.scored.items()
        },
        "goals": {
            name: goal_metrics(material, name)
            for name, scored in material.scored.items()
            if name.startswith("original") and all(one.goals is not None for one in scored)
        },
    }
    if set(ORIGINAL) <= set(material.scored):
        found["original"] = engine_findings(material, *ORIGINAL)
    if CORE in material.scored:
        found["ratings"] = rating_findings(material)
    if any(name.startswith(GOAL_MODELS) for name in material.scored):
        found["goalModels"] = goal_findings(material)
    if any("weights" in fold for run in material.runs.values() for fold in run.get("fitted", {}).values()):
        found["context"] = contextreport.findings(material.scored, material.runs)
    return found


CORE: Final = "elo"  # the simplest rating model of a family
GOAL_MODELS: Final = "goals-"


def rating_findings(material: Material) -> dict[str, Any]:
    scored, runs = material.scored, material.runs
    rated = [name for name in scored if all("outcomes" in one for one in runs[name].get("fitted", {"": {}}).values())]
    domestic = ratings.domestic_leagues(material.dataset)
    return {
        "settings": ratings.settings_table(runs),
        "against": ratings.against(scored, rated, [name for name in scored if name not in rated]),
        "steps": ratings.against(scored, rated, [CORE]),
        "parts": ratings.parts(scored, material.situations, runs[CORE]["fitted"]),
        "promoted": ratings.promoted_teams(scored, material.situations),
        "acrossLeagues": ratings.across_leagues(scored, domestic),
        "draws": ratings.draws(scored),
        "favourites": {name: favourites(one) for name, one in scored.items()},
        "history": {
            name: ratings.history(material.dataset, list(runs[name]["fitted"].values())[-1], domestic) for name in rated
        },
    }


def goal_findings(material: Material) -> dict[str, Any]:
    scored, family = material.scored, material.family
    with_scores = {name: one for name, one in scored.items() if all(x.goals is not None for x in one)}
    models = [name for name in with_scores if name.startswith(GOAL_MODELS)]
    goals = np.array([material.scores[one.ref] for one in material.matches])
    seasons = {
        year: goalreport.frequencies(material.scores, material.years, next(f.fit for f in FOLDS if f.score == year))
        for year in {one.start_year for one in material.matches}
    }
    reference = np.array([seasons[one.start_year] for one in material.matches])
    complete = models[-1]
    rescaled = [(name, complete) for name, one in with_scores.items() if all(x.conditioned for x in one)]
    if {"context", contextreport.OBSERVED} <= set(with_scores):  # rescaled by the correction, and without it
        rescaled.append(("context", contextreport.OBSERVED))
    fitted = list(material.runs[complete]["fitted"].values())[-1]
    return {
        "settings": goalreport.settings_table(material.runs),
        "scorelines": goalreport.quality(with_scores, goals, reference, (*family.chains.get("parts", ()), *rescaled)),
        "byPart": {name: goalreport.goals_by_part(with_scores[name], goals) for name in models},
        "agreement": goalreport.agreement(scored, [(one, other) for one in (CORE, "elo-seasons") for other in models
                                                   if one in scored]),
        "strengths": goalreport.strengths(material.dataset, fitted, ratings.domestic_leagues(material.dataset)),
        "against": ratings.against(scored, list(scored), list(scored)),
    }  # fmt: skip


def tables(report: Mapping[str, Any]) -> str:
    """The main numbers as Markdown."""
    lines = [f"# {report['family']}", "", "Reconstructed evaluation: not proven free of leakage.", ""]

    def table(title: str, rows: Table, columns: Mapping[str, Callable[[dict[str, Any]], str]]) -> None:
        lines.extend([f"## {title}", "", "| " + " | ".join(columns) + " |", "|" + " --- |" * len(columns)])
        lines.extend("| " + " | ".join(show(row) for show in columns.values()) + " |" for row in rows)
        lines.append("")

    def interval(row: dict[str, Any]) -> str:
        return f"{row['interval'][0]:+.4f} to {row['interval'][1]:+.4f}" if row["interval"] else "too few"

    table("Overview", report["overview"], {
        "Variant": lambda r: r["variant"], "Matches": lambda r: str(r["matches"]),
        "Log loss": lambda r: f"{r['logLoss']:.4f}", "Brier": lambda r: f"{r['brier']:.4f}",
        "RPS": lambda r: f"{r['rps']:.4f}", "Accuracy": lambda r: f"{r['accuracy']:.1%}",
        "Slope": lambda r: "" if r["slope"] is None else f"{r['slope']:.2f}",
        "Error against independent": lambda r: ", ".join(f"{name} {x:.1f}" for name, x in r["related"].items()),
        "Seconds": lambda r: str(r["seconds"]), "Notes": lambda r: json.dumps(r["notes"]),
    })  # fmt: skip
    table("Outcomes", report["outcomes"], {
        "Variant": lambda r: r["variant"], "Outcome": lambda r: r["outcome"],
        "Mean forecast": lambda r: f"{r['forecast']:.3f}", "Frequency": lambda r: f"{r['frequency']:.3f}",
        "Mean gap of groups": lambda r: f"{r['groupGap']:.3f}", "Named": lambda r: f"{r['named']:.0f}",
        "Precision": lambda r: "" if r["precision"] is None else f"{r['precision']:.1%}",
        "Recall": lambda r: f"{r['recall']:.1%}", "Log loss when it happened": lambda r: f"{r['logLoss']:.3f}",
    })  # fmt: skip
    table("Always home", [{"part": name, "rate": rate} for name, rate in report["alwaysHome"].items()], {
        "Part": lambda r: r["part"], "Right": lambda r: f"{r['rate']:.1%}",
    })  # fmt: skip
    table("Parts (exploratory)", report["slices"], {
        "Part": lambda r: r["part"], "Variant": lambda r: r["variant"], "Matches": lambda r: str(r["matches"]),
        "Log loss": lambda r: f"{r['logLoss']:.4f}", "Better by": lambda r: f"{r['gain']:+.4f}", "95%": interval,
        "Accuracy": lambda r: f"{r['accuracy']:.1%}",
        "Home": lambda r: f"{r['homeForecast']:.3f} / {r['homeFrequency']:.3f}",
        "Draw": lambda r: f"{r['drawForecast']:.3f} / {r['drawFrequency']:.3f}",
    })  # fmt: skip
    return "\n".join(lines)


def report(workspace: Workspace, family: Family, *, confirm: bool) -> tuple[Material, dict[str, Any]]:
    material = collect(workspace, family, confirm=confirm)
    found = build(material)
    workspace.ledger.add(
        "reported",
        {
            "at": now(),
            "family": family.name,
            "variants": list(material.scored),
            "confirm": confirm,
            "alwaysHome": found["alwaysHome"],
            "report": digest(found),
            "code": workspace.code["code"],
            "official": all(one["official"] for one in material.runs.values()) and workspace.code["committed"],
        },
    )
    return material, found


def main(argv: Sequence[str] | None = None) -> int:
    from research.charts import draw_all  # Matplotlib takes a second to load, and only this command needs it

    parser = argparse.ArgumentParser(prog="python -m research.report", description=__doc__.split("\n")[0])
    parser.add_argument("family")
    parser.add_argument("--confirm", action="store_true", help="with 2024-25")
    chosen = parser.parse_args(argv)
    family, ledger = read_family(chosen.family), Ledger()
    ledger.require_committed_beginning()
    with development_data() as connection:
        workspace = Workspace(connection, ledger, OUTPUT, read_expected().dataset_id, code_state())
        material, found = report(workspace, family, confirm=chosen.confirm)
    folder: Path = OUTPUT / family.name
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "report.json").write_text(json.dumps(found, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    (folder / "tables.md").write_text(tables(found), encoding="utf-8")
    compared = [
        entry for entry in ledger.entries()
        if entry["event"] == "compared" and entry["family"] == family.name and entry["confirm"] == chosen.confirm
    ]  # fmt: skip
    draw_all(folder, material, found, compared)
    print(f"written to {folder.relative_to(Path.cwd()) if folder.is_relative_to(Path.cwd()) else folder.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
