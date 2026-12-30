"""The charts of a report. SVG files that are the same for the same numbers."""

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Final

import matplotlib as mpl
import numpy as np
from matplotlib.axes import Axes
from matplotlib.figure import Figure

from research.metrics import reliability
from research.report import ORIGINAL, Material

SURFACE: Final = "#ffffff"
INK: Final = "#191919"
MUTED: Final = "#666666"
GRID: Final = "#e4e4e4"
# A colour belongs to a model in every chart.
COLOURS: Final = {"original-with-meetings": "#257de0", "original-calibrated": "#f47230", "original": "#00b894"}
NAMES: Final = {
    "uniform": "One third each",
    "frequencies": "Outcome frequencies",
    "frequencies-by-competition": "Frequencies by competition",
    "recent-form": "Recent form",
    "original": "Original, without meetings",
    "original-with-meetings": "Original, with meetings",
    "original-calibrated": "Original, calibrated",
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
        if compared:
            _save(folder / "improvement.svg", _improvement(material, compared))
        if set(ORIGINAL) <= set(material.scored):
            _save(folder / "calibration.svg", _calibration(material))
            _save(folder / "season-start.svg", _season_start(report["original"]["resultsKnown"]))


def _save(path: Path, figure: Figure) -> None:
    figure.savefig(path, format="svg", metadata={"Date": None, "Creator": None}, bbox_inches="tight", pad_inches=0.15)


def _title(figure: Figure, title: str, detail: str) -> None:
    """Above the figure, in inches: saving cuts to what was drawn, so nothing has to make room."""
    height = figure.get_figheight()
    figure.text(0.01, 1 + 0.34 / height, title, ha="left", fontsize=12, fontweight="bold", in_layout=False)
    figure.text(0.01, 1 + 0.12 / height, detail, ha="left", fontsize=9, color=MUTED, in_layout=False)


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
    share = 1 - 0.05 / shown[0]["tried"]
    _title(figure, "Which models beat plain outcome frequencies?",
           f"{shown[0]['pooled']['matches']:,} matches. Lines: {share:.2%} intervals, corrected for "
           f"{shown[0]['tried']} comparisons")  # fmt: skip
    return figure


def _calibration(material: Material) -> Figure:
    figure = Figure(figsize=(9.2, 3.5), layout="constrained")
    panels: Sequence[Axes] = figure.subplots(1, 3)
    for index, (axes, title, limit) in enumerate(
        zip(panels, ("Home win", "Draw", "Away win"), (0.85, 0.45, 0.85), strict=True)
    ):
        axes.plot([0, limit], [0, limit], color=MUTED, linewidth=1.5, linestyle=(0, (4, 3)))
        for name in ("original-with-meetings", "original-calibrated"):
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
