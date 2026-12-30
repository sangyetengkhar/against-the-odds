"""What the circumstances of a match are worth, and whether it is them or something that goes along with them.

All of it is exploratory and about association. That teams do worse after a Champions League match than a model
expects would not prove that the match tired them: the model may be wrong about teams of that kind. So each effect is
measured again beside other explanations, and against its own values shuffled within the same team.
"""

from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

import numpy as np
from numpy.typing import NDArray

from research.circumstances import apart
from research.compare import Relations, Scored, losses, week_of
from research.context import corrected, fit_weights, moved_by
from research.metrics import Floats, Integers, log_losses
from research.models import Sides

SHUFFLES: Final = 999
SEED: Final = 20261230
OBSERVED: Final = "observed"
_FEWEST: Final = 100  # matches that a circumstance must make differ before an interval says anything
_FEWEST_ALIKE: Final = 20  # matches of a month or a competition, for a home advantage of its own
_SIGNS: Final = np.array([0.5, 0.0, -0.5])

type Columns = Mapping[str, Floats]


# ---- the size of an effect ----


@dataclass(frozen=True)
class Estimate:
    weight: float
    influence: Floats  # of each match on it, around 0
    gain: float  # lower log loss on the matches it was fitted on: too good by about half a match per number


def estimate(matches: Sequence[Scored], columns: Columns) -> dict[str, Estimate]:
    """The weights that describe these outcomes best, beside the forecasts as they are, without any penalty."""
    given = np.array([one.probabilities for one in matches])
    outcomes = np.array([one.outcome for one in matches])
    table = np.stack(list(columns.values()), axis=1)
    weights = fit_weights(given, table, outcomes, None).values
    now = corrected(given, table @ weights)
    mean = now @ _SIGNS
    curve = (table * (now @ _SIGNS**2 - mean**2)[:, None]).T @ table
    pull = table * (_SIGNS[outcomes] - mean)[:, None]
    influence = len(matches) * pull @ np.linalg.pinv(curve)
    gain = float((log_losses(given, outcomes) - log_losses(now, outcomes)).mean())
    return {name: Estimate(float(weights[i]), influence[:, i], gain) for i, name in enumerate(columns)}


def _described(matches: Sequence[Scored], relations: Relations, one: Estimate, column: Floats) -> dict[str, Any]:
    interval = relations.difference(one.weight + one.influence - one.influence.mean()).interval
    enough = int(np.count_nonzero(column)) >= _FEWEST
    years = np.array([match.start_year for match in matches])
    return {
        "matches": int(np.count_nonzero(column)),
        "weight": one.weight,
        "interval": [interval.low, interval.high] if enough else None,
        "points": moved_by(one.weight),  # percentage points of a home win in an ordinary match, for a difference of 1
        "gain": one.gain,
        "seasons": {str(year): _in_season(matches, column, years == year) for year in sorted(set(years.tolist()))},
    }  # fmt: skip


def _in_season(matches: Sequence[Scored], column: Floats, here: NDArray[np.bool_]) -> float:
    return estimate([one for one, wanted in zip(matches, here, strict=True) if wanted], {"x": column[here]})["x"].weight


def column(matches: Sequence[Scored], name: str) -> tuple[Floats, Integers]:
    """Home minus away, 0 where it is not known or not asked, and where it is not known."""
    values = [apart(one.circumstances.get(name)) for one in matches]
    missing = [name in one.circumstances and value is None for one, value in zip(matches, values, strict=True)]
    return np.array([value or 0.0 for value in values]), np.flatnonzero(missing)


def controls(matches: Sequence[Scored]) -> dict[str, dict[str, Floats]]:
    """Other explanations, as columns beside a circumstance. A column of ones moves home against away: a home advantage
    that the forecasts get wrong."""
    given = np.array([one.probabilities for one in matches])
    found: dict[str, dict[str, Floats]] = {"strength": {"strength": np.log(given[:, 0] / given[:, 2])}}
    leagues = [f"{one.competition} {one.start_year}" for one in matches]
    found["home advantage by competition"] = _dummies(leagues)
    found["home advantage by month"] = _dummies([f"{one.cutoff:%Y-%m}" for one in matches])
    if "cup-season" in matches[0].circumstances or any("cup-season" in one.circumstances for one in matches):
        found["in the Champions League this season"] = {"cup-season": column(matches, "cup-season")[0]}
    return found


def _dummies(labels: Sequence[str]) -> dict[str, Floats]:
    """One column for each label. A label of a few matches gets none: if they all end alike, no number is the best one.
    June, for example, has only the final of the Champions League."""
    large = sorted(label for label, count in Counter(labels).items() if count >= _FEWEST_ALIKE)
    return {label: np.array([float(one == label) for one in labels]) for label in large}


def effects(matches: Sequence[Scored]) -> dict[str, Any]:
    """Each recorded circumstance alone, beside form, and beside each other explanation."""
    relations, others = Relations(matches), controls(matches)
    names = sorted({name for one in matches for name in one.circumstances})
    form = column(matches, "form")[0]
    found = {}
    for name in names:
        values, _ = column(matches, name)
        if not values.any():
            continue
        ways: dict[str, dict[str, Floats]] = {"alone": {}}
        if name != "form":
            ways["beside form"] = {"form": form}
        for label, more in others.items():
            if name not in more:
                ways[f"beside {label}"] = {**({} if name == "form" else {"form": form}), **more}
        rows = {}
        for label, more in ways.items():
            one = estimate(matches, {name: values, **more})[name]
            rows[label] = _described(matches, relations, one, values)
        found[name] = {"ways": rows, "sides": _sides(matches, relations, name)}
    return found


def _sides(matches: Sequence[Scored], relations: Relations, name: str) -> dict[str, Any]:
    """The home team and the away team by themselves. A real circumstance should matter for both."""
    known = [one.circumstances.get(name, (0.0, 0.0)) for one in matches]
    clean = [(0.0, 0.0) if None in pair else pair for pair in known]
    columns = {
        "home team": np.array([float(pair[0] or 0.0) for pair in clean]),
        "away team": -np.array([float(pair[1] or 0.0) for pair in clean]),
    }
    if not all(one.any() for one in columns.values()):
        return {}
    found = estimate(matches, columns)
    return {side: _described(matches, relations, found[side], columns[side]) for side in columns}


# ---- shuffled values ----


def shuffled(
    matches: Sequence[Scored], name: str, stratum: Callable[[Scored, int], tuple[Any, ...]], seed: int
) -> dict[str, Any] | None:
    """The effect of a circumstance beside form, against the same after its values were exchanged between matches of the
    same stratum, team by team. `stratum`: of a match and a side, 0 for the home team.

    If the effect belongs to the teams and not to the moment, the shuffled values have it as well: `shuffledMean` is
    then as far from 0. This answers one other explanation only, that of lasting differences between teams.

    It says something only about what does not depend on results, like the calendar. Form, a new manager and the table
    follow from results: exchanging them gives a match a value that its own result has shaped, and finds an effect
    where there is none.
    """
    sides = np.array([_numbers(one.circumstances.get(name)) for one in matches])
    form = column(matches, "form")[0]
    keys: dict[tuple[Any, ...], list[tuple[int, int]]] = {}
    for number, one in enumerate(matches):
        if not np.isnan(sides[number]).any():
            for side in (0, 1):
                keys.setdefault((one.teams[side], *stratum(one, side)), []).append((number, side))
    groups = [tuple(np.array(places).T) for places in keys.values() if len(places) > 1]
    groups = [(rows, side) for rows, side in groups if np.ptp(sides[rows, side]) > 0]
    if not groups:
        return None

    def weight(values: Floats) -> float:
        apart_ = np.nan_to_num(values[:, 0] - values[:, 1])
        beside = {} if name == "form" else {"form": form}
        return estimate(matches, {name: apart_, **beside})[name].weight

    random, real, invented = np.random.default_rng([SEED, seed]), weight(sides), np.empty(SHUFFLES)
    for turn in range(SHUFFLES):
        moved = sides.copy()
        for rows, side in groups:
            moved[rows, side] = random.permutation(sides[rows, side])
        invented[turn] = weight(moved)
    middle = float(invented.mean())
    further = int(np.sum(np.abs(invented - middle) >= abs(real - middle)))
    return {
        "weight": real, "shuffledMean": middle, "shuffledSpread": float(invented.std()),
        "asFar": (1 + further) / (1 + SHUFFLES), "groups": len(groups),
    }  # fmt: skip


def _numbers(sides: Sides | None) -> tuple[float, float]:
    if sides is None or None in sides:
        return np.nan, np.nan
    return float(sides[0] or 0.0), float(sides[1] or 0.0)


def _half(one: Scored) -> int:
    return int(one.cutoff.month < 7)


def shuffles(matches: Sequence[Scored]) -> dict[str, Any]:
    """The strata: the same team, season and half of the season, and for a rare circumstance also at home or away."""
    return {
        "cup-before": shuffled(matches, "cup-before", lambda one, side: (one.start_year, _half(one), side), 1),
        "form, within a team's season": shuffled(matches, "form", lambda one, _: (one.start_year,), 2),
        "form, within half a season": shuffled(matches, "form", lambda one, _: (one.start_year, _half(one)), 3),
        "new-manager": shuffled(matches, "new-manager", lambda one, side: (one.start_year, side), 4),
        "relegation": shuffled(matches, "relegation", lambda one, side: (one.start_year, side), 5),
    }


# ---- the runs ----


def steps(scored: Mapping[str, Sequence[Scored]], pairs: Sequence[tuple[str, str]]) -> list[dict[str, Any]]:
    """What each variant wins against another, in all matches and in those whose forecast it moves by itself."""
    found = []
    for name, other in pairs:
        if not {name, other} <= set(scored):
            continue
        matches = scored[name]
        gains = losses(scored[other]) - losses(matches)
        relations = Relations(matches)
        whole = relations.difference(gains)
        first, second = (np.array([one.probabilities for one in scored[x]]) for x in (name, other))
        moved = np.abs(first - second).max(axis=1)
        years = np.array([one.start_year for one in matches])
        found.append(
            {
                "variant": name, "against": other, "matches": len(gains), "gain": whole.mean,
                "interval": [whole.interval.low, whole.interval.high],
                "seasons": {str(year): float(gains[years == year].mean()) for year in sorted(set(years.tolist()))},
                "moved": {
                    "mean": float(moved.mean()), "most": float(moved.max()),
                    "moreThanOnePoint": int((moved > 0.01).sum()),
                },
            }
        )  # fmt: skip
    return found


def weights(runs: Mapping[str, Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The fitted weights of every fold."""
    found = []
    for variant, run in runs.items():
        for fold, one in run.get("fitted", {}).items():
            for name, row in one.get("weights", {}).items():
                found.append(
                    {"variant": variant, "fold": fold, "circumstance": name, "fitted": one["matches"], **row,
                     "points": moved_by(row["weight"]), "pointsOfSpread": moved_by(row["weight"] * row["spread"])}
                )  # fmt: skip
    return found


def coverage(matches: Sequence[Scored]) -> list[dict[str, Any]]:
    """How often each circumstance is asked about, known, and different for the two teams."""
    names = sorted({name for one in matches for name in one.circumstances})
    parts = {"all": list(matches)}
    for label in sorted({str(one.start_year) for one in matches}):
        parts[label] = [one for one in matches if str(one.start_year) == label]
    for label in sorted({one.competition for one in matches}):
        parts[label] = [one for one in matches if one.competition == label]
    found = []
    for name in names:
        for part, some in parts.items():
            asked = [one for one in some if name in one.circumstances]
            known = [one for one in asked if apart(one.circumstances[name]) is not None]
            differ = [one for one in known if apart(one.circumstances[name])]
            teams = {
                team for one in differ for team, x in zip(one.teams, one.circumstances[name], strict=True) if x
            }  # fmt: skip
            both = [one for one in known if one not in differ and all(one.circumstances[name])]
            found.append(
                {
                    "circumstance": name, "part": part, "matches": len(some), "asked": len(asked),
                    "notKnown": len(asked) - len(known), "differ": len(differ), "both": len(both),
                    "teams": len(teams),
                    "weeks": len({(one.start_year, week_of(one.cutoff)) for one in differ}),
                }
            )  # fmt: skip
    return found


def company(matches: Sequence[Scored]) -> dict[str, Any]:
    """What goes along with a circumstance: how strong the team that has it is according to the forecast, its form, and
    how the match ended for it. Of the matches where only one of the two teams has it."""
    found = {}
    for name in sorted({name for one in matches for name in one.circumstances} - {"form"}):
        rows = []
        for one in matches:
            value = apart(one.circumstances.get(name))
            if not value:
                continue
            side = 0 if value > 0 else 1
            share = (1.0, 0.5, 0.0)[one.outcome]
            expected = one.probabilities[0] + one.probabilities[1] / 2
            forms = one.circumstances.get("form", (None, None))
            rows.append(
                (side == 0, expected if side == 0 else 1 - expected, share if side == 0 else 1 - share,
                 forms[side] or 0.0, forms[1 - side] or 0.0)
            )  # fmt: skip
        if rows:
            means = np.array(rows, dtype=np.float64).mean(axis=0)
            labels = ("atHome", "expectedShare", "share", "form", "formOfOpponent")
            found[name] = {"matches": len(rows), **dict(zip(labels, (float(x) for x in means), strict=True))}
    return found


PAIRS: Final = (
    ("context", "average"), ("form-alone", "average"), ("cup-alone", "average"), ("context", "cup-alone"),
    ("context", "form-alone"), ("control-week-earlier", "form-alone"), ("control-cup-season", "context"),
    ("context-on-elo", "elo"), ("context-on-goals", "goals-dixon-coles"), ("assumed-cup-after", "context"),
    ("with-new-manager", "context"), ("control-manager-unknown", "context"), ("with-relegation", "context"),
    ("context", "elo-seasons"), ("context", "elo"),
)  # fmt: skip


def findings(scored: Mapping[str, Sequence[Scored]], runs: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    found: dict[str, Any] = {"weights": weights(runs), "steps": steps(scored, PAIRS)}
    if OBSERVED in scored:
        matches = scored[OBSERVED]
        found |= {
            "coverage": coverage(matches), "effects": effects(matches), "shuffles": shuffles(matches),
            "company": company(matches),
        }  # fmt: skip
    return found
