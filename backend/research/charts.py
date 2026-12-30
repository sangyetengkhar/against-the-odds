"""The charts of a report. SVG files that are the same for the same numbers."""

from collections.abc import Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any, Final

import matplotlib as mpl
import numpy as np
from matplotlib.axes import Axes
from matplotlib.figure import Figure

from research.metrics import reliability
from research.ratings import recommended
from research.report import CORE, ORIGINAL, Material

SURFACE: Final = "#ffffff"
INK: Final = "#191919"
MUTED: Final = "#666666"
GRID: Final = "#e4e4e4"
# A colour belongs to a model in every chart.
COLOURS: Final = {
    "original-with-meetings": "#257de0", "original-calibrated": "#f47230", "original": "#00b894",
    **dict.fromkeys(("elo", "elo-seasons", "elo-margin", "elo-home", "elo-leagues"), "#7a5cd6"),
    "goals-attack": "#0a9a78", "goals-dixon-coles": "#d9731a", "context": "#0a9a78",
}  # fmt: skip
NAMES: Final = {
    "uniform": "One third each",
    "frequencies": "Outcome frequencies",
    "frequencies-by-competition": "Frequencies by competition",
    "recent-form": "Recent form",
    "original": "Original, without meetings",
    "original-with-meetings": "Original, with meetings",
    "original-calibrated": "Original, calibrated",
    "elo": "Elo",
    "elo-seasons": "Elo + seasons",
    "elo-margin": "Elo + seasons, margin",
    "elo-home": "Elo + seasons, margin, home",
    "elo-leagues": "Elo + all extensions",
    "goals-rates": "Goals, without teams",
    "goals-strength": "Goals + strength",
    "goals-decay": "Goals + strength, time",
    "goals-seasons": "Goals + strength, time, seasons",
    "goals-attack": "Goals + attack and defence",
    "goals-dixon-coles": "Goals, complete (Dixon-Coles)",
    "average": "Average of Elo and goals",
    "context": "Average + form and Champions League",
    "form-alone": "Average + form",
    "cup-alone": "Average + Champions League before",
    "control-week-earlier": "Control: Champions League a week earlier",
    "control-cup-season": "Control: in the Champions League",
    "context-on-elo": "Elo + form and Champions League",
    "context-on-goals": "Goals + form and Champions League",
    "assumed-cup-after": "Champions League after (assumed)",
    "with-new-manager": "New manager",
    "control-manager-unknown": "Control: manager not known",
    "with-relegation": "Relegation within reach",
}
CIRCUMSTANCES: Final = {
    "form": "Form beyond Elo (per 0.1)",
    "cup-before": "Champions League 1-4 days before",
    "cup-week-earlier": "Control: Champions League 8-11 days before",
    "cup-season": "Control: in this season's Champions League",
    "assumed-cup-after": "Champions League 1-4 days after (assumed)",
    "new-manager": "Manager in charge for at most 45 days",
    "manager-unknown": "Control: manager not known",
    "relegation": "Relegation within reach, last 8 matches",
}
_STYLE: Final[Any] = {
    "svg.fonttype": "none", "svg.hashsalt": "against-the-odds", "font.family": "sans-serif", "font.size": 10,
    "axes.edgecolor": GRID, "axes.labelcolor": MUTED, "xtick.color": MUTED, "ytick.color": MUTED, "text.color": INK,
    "axes.spines.top": False, "axes.spines.right": False, "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.8,
    "axes.axisbelow": True, "axes.titlesize": 10, "axes.titlelocation": "left", "figure.facecolor": SURFACE,
    "axes.facecolor": SURFACE, "legend.frameon": False, "xtick.major.size": 0, "ytick.major.size": 0,
}  # fmt: skip


def draw_all(
    folder: Path, material: Material, report: Mapping[str, Any], compared: Sequence[Mapping[str, Any]]
) -> None:
    with mpl.rc_context(_STYLE):
        if compared and material.family.chains:  # nothing is compared where a gate was not passed
            _save(folder / "comparisons.svg", _comparisons(material, compared))
        elif compared:
            _save(folder / "improvement.svg", _improvement(material, compared))
        if "context" in report:
            found = report["context"]
            if CORE in material.scored and "context" in material.scored:
                _save(folder / "calibration.svg", _calibration(material, (CORE, "context")))
            _save(folder / "gains.svg", _gains(found["steps"]))
            if "effects" in found:
                _save(folder / "effects.svg", _effects(found["effects"]))
        elif "goalModels" in report:
            found = report["goalModels"]
            # A family need not have every model that a chart can show: each draws those that are there.
            _save(folder / "calibration.svg", _calibration(material, _there(material, (CORE, "goals-dixon-coles"))))
            _save(folder / "scores.svg", _scores(found["scorelines"]["variants"]))
            _save(folder / "strengths.svg", _strengths(found["strengths"]["teams"]))
            _save(folder / "half-life.svg", _half_life(found["settings"]))
        elif CORE in material.scored:
            shown = recommended(material.family.chains["extensions"], compared) or CORE
            ratings, pair = report["ratings"], ("original-calibrated", shown)
            _save(folder / "calibration.svg", _calibration(material, pair))
            _save(folder / "parts.svg", _parts(ratings["parts"], ("original-with-meetings", shown)))
            _save(folder / "history.svg", _history(ratings["history"][shown], shown))
        if set(ORIGINAL) <= set(material.scored):
            _save(folder / "calibration.svg", _calibration(material, ("original-with-meetings", "original-calibrated")))
            _save(folder / "season-start.svg", _season_start(report["original"]["resultsKnown"]))


def _there(material: Material, names: Sequence[str]) -> list[str]:
    return [name for name in names if name in material.scored]


def _save(path: Path, figure: Figure) -> None:
    figure.savefig(path, format="svg", metadata={"Date": None, "Creator": None}, bbox_inches="tight", pad_inches=0.15)


def _title(figure: Figure, title: str, detail: str) -> None:
    """Above the figure, in inches: saving cuts to what was drawn, so nothing has to make room."""
    height = figure.get_figheight()
    figure.text(0.01, 1 + 0.34 / height, title, ha="left", fontsize=12, fontweight="bold")
    figure.text(0.01, 1 + 0.12 / height, detail, ha="left", fontsize=9, color=MUTED)


def _improvement(material: Material, compared: Sequence[Mapping[str, Any]]) -> Figure:
    """How much better or worse than the reference, with the interval of the decision."""
    last = {one["variant"]: one for one in compared if one["reference"] == material.family.reference}
    shown = sorted(last.values(), key=lambda one: one["pooled"]["mean"])
    figure = Figure(figsize=(7.4, 0.5 * len(shown) + 0.9), layout="constrained")
    axes = figure.subplots()
    axes.axvline(0, color=MUTED, linewidth=1.5, linestyle=(0, (4, 3)))
    for row, one in enumerate(shown):
        low, high = one["pooled"]["interval"]
        axes.plot([low, high], [row, row], color="#257de0", linewidth=2, solid_capstyle="round")
        axes.plot(one["pooled"]["mean"], row, "o", color="#257de0", markersize=9, markeredgecolor=SURFACE,
                  markeredgewidth=2)  # fmt: skip
        axes.annotate(f"{one['pooled']['mean']:+.4f}", (one["pooled"]["mean"], row), (0, 8), textcoords="offset points",
                      ha="center", fontsize=9)  # fmt: skip
    axes.set_yticks(range(len(shown)), [NAMES.get(one["variant"], one["variant"]) for one in shown], color=INK)
    axes.set_ylim(-0.6, len(shown) - 0.3)
    axes.grid(axis="y", visible=False)
    axes.set_xlabel("Log loss per match below that of the outcome frequencies (right: better)")
    share = 1 - 0.05 / shown[0]["chains"]
    _title(figure, "Which models beat plain outcome frequencies?",
           f"{shown[0]['pooled']['matches']:,} matches. Lines: {share:.2%} intervals, corrected for "
           f"{shown[0]['chains']} comparisons")  # fmt: skip
    return figure


def _comparisons(material: Material, compared: Sequence[Mapping[str, Any]]) -> Figure:
    """Every announced comparison, chain by chain, with the interval of the decision."""
    last = {(one["variant"], one["reference"]): one for one in compared}
    rows = [step for chain in material.family.chains.values() for step in chain if step in last]
    figure = Figure(figsize=(7.8, 0.55 * len(rows) + 0.9), layout="constrained")
    axes = figure.subplots()
    axes.axvline(0, color=MUTED, linewidth=1.5, linestyle=(0, (4, 3)))
    for row, step in enumerate(reversed(rows)):
        one, colour = last[step], COLOURS["elo"]
        (low, high), mean = one["pooled"]["interval"], one["pooled"]["mean"]
        axes.plot([low, high], [row, row], color=colour, linewidth=2, solid_capstyle="round")
        axes.plot(mean, row, "o", color=colour if one["accepted"] else SURFACE, markersize=9, markeredgecolor=colour,
                  markeredgewidth=2)  # fmt: skip
        axes.annotate(f"{mean:+.4f}", (mean, row), (0, 8), textcoords="offset points", ha="center", fontsize=9)
    labels = [f"{NAMES.get(one, one)}\nagainst {NAMES.get(other, other).lower()}" for one, other in reversed(rows)]
    axes.set_yticks(range(len(rows)), labels, color=INK, fontsize=9)
    axes.set_ylim(-0.6, len(rows) - 0.3)
    axes.grid(axis="y", visible=False)
    axes.set_xlabel("Log loss per match below that of the other model (right: better)")
    chains = last[rows[0]]["chains"]
    asked = "Are the ratings better" if "extensions" in material.family.chains else "Do goal models or an average win"
    title = "Do circumstances add anything?" if "context" in last[rows[0]]["variant"] else ""
    _title(figure, title or f"{asked}, and what does each part add?",
           f"{last[rows[0]]['pooled']['matches']:,} matches. Lines: {1 - 0.05 / chains:.1%} intervals. "
           "Filled: accepted by all rules")  # fmt: skip
    return figure


def _gains(steps: Sequence[Mapping[str, Any]]) -> Figure:
    """What each variant wins against the one it extends. Ordinary intervals: nothing is decided with them."""
    return _intervals(
        [
            (f"{NAMES.get(one['variant'], one['variant'])}\nagainst: {NAMES.get(one['against'], one['against'])}",
             one["gain"], one["interval"], f"{one['gain']:+.4f}")
            for one in steps if one["against"] not in ("elo-seasons", "elo") or one["variant"] != "context"
        ],
        "What does each circumstance add to a forecast?",
        f"{steps[0]['matches']:,} matches. Lines: 95% intervals, exploratory",
        "Log loss per match below that of the other model (right: better)",
    )  # fmt: skip


def _effects(effects: Mapping[str, Mapping[str, Any]]) -> Figure:
    """The size of each circumstance in the scored seasons, beside form: what a fit without penalty finds."""
    rows = []
    for name, label in CIRCUMSTANCES.items():
        ways = effects.get(name, {}).get("ways", {})
        one = ways.get("beside form", ways.get("alone"))
        if one and one["interval"]:
            size = 0.1 if name == "form" else 1.0
            interval = [size * end for end in one["interval"]]
            rows.append((f"{label}\n{one['matches']:,} matches", size * one["weight"], interval,
                         f"{size * one['weight']:+.2f}"))  # fmt: skip
    return _intervals(
        rows, "How much does the team with the circumstance do better or worse than forecast?",
        "Scored seasons, beside form. Lines: 95% intervals, exploratory. 0.1 is about 1.9 points for a home win",
        "Shift of the logarithm of the odds, for the team it applies to (left: worse)",
    )  # fmt: skip


def _intervals(
    rows: Sequence[tuple[str, float, Sequence[float], str]], title: str, detail: str, measured: str
) -> Figure:
    figure = Figure(figsize=(7.8, 0.52 * len(rows) + 0.9), layout="constrained")
    axes, colour = figure.subplots(), "#257de0"
    axes.axvline(0, color=MUTED, linewidth=1.5, linestyle=(0, (4, 3)))
    for row, (_, value, (low, high), text) in enumerate(reversed(rows)):
        axes.plot([low, high], [row, row], color=colour, linewidth=2, solid_capstyle="round")
        axes.plot(value, row, "o", color=colour, markersize=8, markeredgecolor=SURFACE, markeredgewidth=1.5)
        axes.annotate(text, (value, row), (0, 7), textcoords="offset points", ha="center", fontsize=8.5,
                      bbox={"facecolor": SURFACE, "edgecolor": "none", "pad": 0.6})  # fmt: skip
    axes.set_yticks(range(len(rows)), [label for label, *_ in reversed(rows)], color=INK, fontsize=8.5)
    axes.set_ylim(-0.6, len(rows) - 0.3)
    axes.grid(axis="y", visible=False)
    axes.set_xlabel(measured)
    _title(figure, title, detail)
    return figure


def _parts(parts: Mapping[str, Mapping[str, Any]], variants: tuple[str, str]) -> Figure:
    names = [name for name, one in parts.items() if one["matches"]]
    figure = Figure(figsize=(7.8, 3.6), layout="constrained")
    axes = figure.subplots()
    place = np.arange(len(names))[::-1]
    for variant, shift in zip(variants, (0.16, -0.16), strict=True):
        axes.plot([parts[name][variant]["forecast"][0] for name in names], place + shift, "o",
                  color=COLOURS[variant], markersize=9, markeredgecolor=SURFACE, markeredgewidth=1.5,
                  label=f"Forecast: {NAMES[variant]}")  # fmt: skip
    rates = [parts[name]["happened"][0] for name in names]
    errors = [1.96 * (r * (1 - r) / parts[name]["matches"]) ** 0.5 for r, name in zip(rates, names, strict=True)]
    axes.errorbar(rates, place, xerr=errors, fmt="s", color=INK, markersize=7, elinewidth=1, label="Happened (95%)")
    axes.set_yticks(place, [f"{name}\n({parts[name]['matches']:,})" for name in names], color=INK)
    axes.xaxis.set_major_formatter("{x:.0%}")
    axes.grid(axis="y", visible=False)
    axes.set_xlabel("Home wins")
    figure.legend(*axes.get_legend_handles_labels(), loc="outside lower center", ncols=3)
    _title(figure, "Where the original algorithm was wrong",
           "Mean forecast of a home win and share of home wins. Bars: matches taken as independent")  # fmt: skip
    return figure


def _history(history: Mapping[str, Any], variant: str) -> Figure:
    """The largest rises and falls among teams that were there in every season. Each line has its name at its end."""
    figure = Figure(figsize=(7.8, 3.9), layout="constrained")
    axes = figure.subplots()
    months = np.array(history["months"], dtype="datetime64[D]").astype(datetime)
    colours = ("#257de0", "#00b894", "#f47230", "#7a5cd6")
    ends = sorted((values[-1], team) for team, values in history["shown"].items())
    heights: dict[str, float] = {}
    for value, team in ends:  # labels at least 22 points apart
        heights[team] = max(value, max(heights.values(), default=-np.inf) + 22)
    for (team, values), colour in zip(history["shown"].items(), colours, strict=False):
        axes.plot(months, values, color=colour, linewidth=2)
        axes.plot(months[-1], values[-1], "o", color=colour, markersize=7, markeredgecolor=SURFACE)
        axes.annotate(f"{team.split(maxsplit=1)[1]} {values[-1]:.0f}", (months[-1], heights[team]), (9, 0),
                      textcoords="offset points", va="center", fontsize=9, annotation_clip=False)  # fmt: skip
    axes.axhline(1500, color=MUTED, linewidth=1, linestyle=(0, (4, 3)))
    axes.set_ylabel("Rating")
    _title(figure, "Four ratings over five seasons",
           f"{NAMES[variant]}. The two largest rises and falls among teams in every season")  # fmt: skip
    return figure


def _calibration(material: Material, variants: Sequence[str]) -> Figure:
    figure = Figure(figsize=(9.2, 3.5), layout="constrained")
    panels: Sequence[Axes] = figure.subplots(1, 3)
    for index, (axes, title, limit) in enumerate(
        zip(panels, ("Home win", "Draw", "Away win"), (0.85, 0.45, 0.85), strict=True)
    ):
        axes.plot([0, limit], [0, limit], color=MUTED, linewidth=1.5, linestyle=(0, (4, 3)))
        for name in variants:
            colour = COLOURS[name]
            scored = material.scored[name]
            groups = reliability(
                np.array([one.probabilities[index] for one in scored]),
                np.array([one.outcome == index for one in scored]),
            )  # fmt: skip
            x, y = ([one[key] for one in groups] for key in ("forecast", "frequency"))
            errors = [1.96 * (one["frequency"] * (1 - one["frequency"]) / one["matches"]) ** 0.5 for one in groups]
            axes.errorbar(x, y, yerr=errors, fmt="o", color=colour, markersize=7, markeredgecolor=SURFACE,
                          markeredgewidth=1.2, elinewidth=1, label=NAMES[name])  # fmt: skip
        axes.set(title=title, xlim=(0, limit), ylim=(0, limit), xlabel="Forecast", aspect="equal")
        axes.set_xticks(np.arange(0, limit, 0.2 if limit > 0.5 else 0.1))
        axes.set_yticks(np.arange(0, limit, 0.2 if limit > 0.5 else 0.1))
        axes.xaxis.set_major_formatter("{x:.0%}")
        axes.yaxis.set_major_formatter("{x:.0%}")
    panels[0].set_ylabel("How often it happened")
    figure.legend(*panels[0].get_legend_handles_labels(), loc="outside lower center", ncols=2)
    _title(figure, "Do the probabilities come true?",
           "Ten equal groups from low to high forecasts. On the dashed line a forecast is right. Bars: 95%, matches "
           "taken as independent")  # fmt: skip
    return figure


def _scores(variants: Mapping[str, Mapping[str, Any]]) -> Figure:
    """The most common scores: how likely with and without the correction, and how often they happened."""
    labels = {"goals-attack": "independent goals", "goals-dixon-coles": "with Dixon-Coles"}
    names = [name for name in labels if name in variants]
    figure = Figure(figsize=(7.8, 3.5), layout="constrained")
    axes = figure.subplots()
    cells = variants[names[0]]["scores"]
    place = np.arange(len(cells))
    for name, shift in zip(names, (-0.14, 0.14) if len(names) > 1 else (0.0,), strict=True):
        axes.plot(place + shift, [one[0] for one in variants[name]["scores"].values()], "o", color=COLOURS[name],
                  markersize=9, markeredgecolor=SURFACE, markeredgewidth=1.5,
                  label=f"Forecast: {labels[name]}")  # fmt: skip
    rates = [one[1] for one in cells.values()]
    matches = sum(one["matches"] for one in variants[names[0]]["overGroups"])
    errors = [1.96 * (rate * (1 - rate) / matches) ** 0.5 for rate in rates]
    axes.errorbar(place, rates, yerr=errors, fmt="s", color=INK, markersize=6, elinewidth=1, label="Happened (95%)")
    axes.set_xticks(place, list(cells), color=INK)
    axes.set_ylim(0)
    axes.yaxis.set_major_formatter("{x:.0%}")
    axes.grid(axis="x", visible=False)
    figure.legend(*axes.get_legend_handles_labels(), loc="outside lower center", ncols=3)
    _title(figure, "How often do the common scores happen?",
           "Mean probability of each score after 90 minutes. The correction changes the first four only")  # fmt: skip
    return figure


def _strengths(teams: Sequence[Mapping[str, Any]]) -> Figure:
    """Attack against defence, with the names of the strongest and weakest teams."""
    figure = Figure(figsize=(7.8, 5.2), layout="constrained")
    axes = figure.subplots()
    axes.axhline(0, color=MUTED, linewidth=1, linestyle=(0, (4, 3)))
    axes.axvline(0, color=MUTED, linewidth=1, linestyle=(0, (4, 3)))
    axes.plot([one["attack"] for one in teams], [one["defence"] for one in teams], "o", color=COLOURS["goals-attack"],
              markersize=8, markeredgecolor=SURFACE, markeredgewidth=1.5)  # fmt: skip
    for one in (*teams[:7], *teams[-3:]):
        axes.annotate(one["team"].split(maxsplit=1)[1], (one["attack"], one["defence"]), (7, 0),
                      textcoords="offset points", va="center", fontsize=8.5, annotation_clip=False)  # fmt: skip
    axes.set_xlabel("Attack (right: more goals)")
    axes.set_ylabel("Defence (up: fewer goals against)")
    _title(figure, "Attack and defence at the end of 2024-25",
           "The complete goal model, teams of the five leagues. 0: the middle of all teams")  # fmt: skip
    return figure


def _half_life(settings: Sequence[Mapping[str, Any]]) -> Figure:
    """What each half-life costs against the best, in the seasons that each fold was fitted on."""
    rows = [one for one in settings if one["variant"] == "goals-dixon-coles"]
    figure = Figure(figsize=(7.4, 3.2), layout="constrained")
    axes = figure.subplots()
    for row, colour in zip(rows, ("#0a9a78", "#7a5cd6", "#d9731a"), strict=False):
        costs = {float(days): price for days, price in row["around"]["half_life"].items()}
        lowest = min(costs.values())
        axes.plot(range(len(costs)), [price - lowest for price in costs.values()], "-o", color=colour, linewidth=2,
                  markersize=8, markeredgecolor=SURFACE, markeredgewidth=1.5,
                  label=f"Fitted for {row['fold']} ({row['matches']:,} matches)")  # fmt: skip
        axes.set_xticks(range(len(costs)), [f"{days:.0f}" for days in costs])
    axes.set_xlabel("Half-life in days")
    axes.set_ylabel("Log loss above the best")
    axes.set_ylim(0)
    axes.legend(loc="upper center")
    _title(figure, "How fast does an old match lose its value?",
           "Forecasts of the seasons that were learned from, the other settings as chosen")  # fmt: skip
    return figure


def _season_start(parts: Mapping[str, Mapping[str, Any]]) -> Figure:
    names = [name for name, one in parts.items() if one["matches"] and name != "1 or more"]
    figure = Figure(figsize=(7.4, 3.6), layout="constrained")
    axes = figure.subplots()
    place = np.arange(len(names))
    for variant in ("original", "original-with-meetings"):
        means = [parts[name][variant]["home"] for name in names]
        axes.plot(place, means, "-o", color=COLOURS[variant], linewidth=2, markersize=8, markeredgecolor=SURFACE,
                  markeredgewidth=2, label=f"Forecast: {NAMES[variant].lower()}")  # fmt: skip
    rates = [parts[name]["homeFrequency"] for name in names]
    errors = [1.96 * (r * (1 - r) / parts[name]["matches"]) ** 0.5 for r, name in zip(rates, names, strict=True)]
    axes.errorbar(
        place, rates, yerr=errors, fmt="s", color=INK, markersize=7, elinewidth=1, label="What happened (95%)"
    )
    axes.set_xticks(place, [f"{name}\n({parts[name]['matches']:,})" for name in names])
    axes.set_ylim(0.2, 0.85)
    axes.yaxis.set_major_formatter("{x:.0%}")
    axes.grid(axis="x", visible=False)
    axes.set_xlabel("Results known this season for the team with fewer (number of matches)")
    axes.legend(loc="upper right")
    _title(
        figure,
        "Home wins at the start of a season",
        "Mean forecast of a home win and share of home wins, all competitions",
    )
    return figure
