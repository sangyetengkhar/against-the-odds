"""What the goal models say about scores, beside win, draw and loss. All of it is exploratory.

Whole distributions are judged, not the most likely score: that one is right in about one match of eight, whatever the
model. Expected goals are forecasts from earlier scores, not measured from shots.
"""

from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any, Final

import numpy as np

from research.compare import Scored, difference, losses
from research.dataset import Dataset
from research.goals import from_document
from research.metrics import Floats, Integers, reliability
from research.ratings import Domestic
from research.replay import STANDARD, replay
from research.scorelines import conditioned_losses, conditioned_table, score_losses, table

SHOWN: Final = ((0, 0), (1, 0), (0, 1), (1, 1), (2, 0), (0, 2), (2, 1), (1, 2), (2, 2))
MOST: Final = 20  # goals of a team in a table. For what is expected of teams here, less than 1e-9 is beyond it
LOW: Final = SHOWN[:4]  # what the correction of Dixon and Coles changes
OVER: Final = 2  # more goals than this: the usual question about a total


class Scorelines:
    """The complete distribution of one variant for every match."""

    def __init__(self, scored: Sequence[Scored]) -> None:
        self._goals = np.array([one.goals for one in scored], dtype=np.float64)
        self.rho = np.array([one.rho or 0.0 for one in scored])
        self._wanted = np.array([one.probabilities for one in scored])
        self._conditioned = all(one.conditioned for one in scored)
        rows = zip(self._goals.tolist(), self.rho.tolist(), self._wanted.tolist(), strict=True)
        self.tables = np.array(
            [
                conditioned_table(home, away, wanted, rho, MOST) if self._conditioned else table(home, away, rho, MOST)
                for (home, away), rho, wanted in rows
            ]
        )
        self.expected = self._means() if self._conditioned else self._goals

    def _means(self) -> Floats:
        """Goals of each team. Rescaling the scores changes them."""
        goals = np.arange(MOST + 1)
        found: Floats = np.stack([self.tables.sum(axis=2) @ goals, self.tables.sum(axis=1) @ goals], axis=1)
        return found

    def losses(self, scores: Integers) -> Floats:
        found = np.empty(len(scores))
        for rho in np.unique(self.rho):
            here = self.rho == rho
            home, away = self._goals[here, 0], self._goals[here, 1]
            if self._conditioned:
                found[here] = conditioned_losses(home, away, scores[here], self._wanted[here], float(rho))
            else:
                found[here] = score_losses(home, away, scores[here], float(rho))
        return found


def totals(tables: Floats) -> Floats:
    """The probability of 0, 1, 2, ... goals together, for each match."""
    size = tables.shape[1]
    number = np.add.outer(np.arange(size), np.arange(size)).ravel()
    return _gathered(tables, number, 2 * size - 1)


def differences(tables: Floats) -> Floats:
    """The probability of each difference, home minus away, from -MOST to MOST."""
    size = tables.shape[1]
    number = np.subtract.outer(np.arange(size), np.arange(size)).ravel() + size - 1
    return _gathered(tables, number, 2 * size - 1)


def _gathered(tables: Floats, number: Integers, count: int) -> Floats:
    to = np.zeros((len(number), count))
    to[np.arange(len(number)), number] = 1
    found: Floats = tables.reshape(len(tables), -1) @ to
    return found


def ranked(distribution: Floats, happened: Integers) -> Floats:
    """The ranked probability score of a number: the squared distance of the two cumulated distributions. It is 0 for
    certainty about the right number, and forgives being close."""
    below = np.arange(distribution.shape[1]) >= happened[:, None]
    found: Floats = ((np.cumsum(distribution, axis=1) - below) ** 2).sum(axis=1)
    return found


def frequencies(scores: Mapping[str, tuple[int, int]], years: Mapping[str, int], fitted: Sequence[int]) -> Floats:
    """How often each score happened in the seasons fitted on: what is left when nothing is known about the teams. All
    scores that never happened share the weight of one match."""
    counts = Counter(goals for ref, goals in scores.items() if years[ref] in fitted)
    found = np.zeros((MOST + 1, MOST + 1))
    for (home, away), number in counts.items():
        found[home, away] = number
    never = found == 0
    found[never] = 1 / never.sum()
    result: Floats = found / found.sum()
    return result


def quality(
    scored: Mapping[str, Sequence[Scored]], scores: Integers, reference: Floats, steps: Sequence[tuple[str, str]]
) -> dict[str, Any]:
    """Every variant with scores on the same matches. `reference`: a table of scores for each match."""
    matches, rows = next(iter(scored.values())), np.arange(len(scores))
    total, lead = scores.sum(axis=1), scores[:, 0] - scores[:, 1]
    lost = {"frequencies": -np.log(reference[rows, scores[:, 0], scores[:, 1]])}
    found: dict[str, Any] = {"variants": {"frequencies": _distribution(reference, lost["frequencies"], scores)}}
    for name, one in scored.items():
        lines = Scorelines(one)
        lost[name] = lines.losses(scores)
        expected = lines.expected
        apart = (scores - expected) ** 2 / expected
        found["variants"][name] = {
            **_distribution(lines.tables, lost[name], scores),
            "homeGoals": [float(expected[:, 0].mean()), float(scores[:, 0].mean())],
            "awayGoals": [float(expected[:, 1].mean()), float(scores[:, 1].mean())],
            "totalError": float(np.abs(expected.sum(axis=1) - total).mean()),
            "differenceError": float(np.abs(expected[:, 0] - expected[:, 1] - lead).mean()),
            # 1 if goals vary around the forecast as a Poisson distribution does; above 1 they vary more
            "dispersion": [float(value) for value in apart.mean(axis=0)],
            "expectedRange": [float(expected.min()), float(expected.max())],
        }
    pairs = [(name, "frequencies") for name in scored] + [step for step in steps if set(step) <= set(scored)]
    found["steps"] = []
    for name, other in pairs:
        interval = difference(matches, lost[other] - lost[name]).interval
        found["steps"].append(
            {"variant": name, "against": other, "better": float((lost[other] - lost[name]).mean()),
             "interval": [interval.low, interval.high]}
        )  # fmt: skip
    return found


def _distribution(tables: Floats, lost: Floats, scores: Integers) -> dict[str, Any]:
    rows = np.arange(len(scores))
    total, lead = scores.sum(axis=1), scores[:, 0] - scores[:, 1]
    many, level = totals(tables), differences(tables)
    over = 1 - many[:, : OVER + 1].sum(axis=1)
    flat = tables.reshape(len(tables), -1)
    likeliest = flat.argmax(axis=1)
    size = tables.shape[1]
    cells = {
        f"{home}-{away}": [
            float(tables[:, home, away].mean()), float(np.mean((scores[:, 0] == home) & (scores[:, 1] == away)))
        ]
        for home, away in SHOWN
    }  # fmt: skip
    low = sum(tables[:, home, away] for home, away in LOW)
    is_low = np.isin(scores[:, 0], (0, 1)) & np.isin(scores[:, 1], (0, 1))
    return {
        "scoreLogLoss": float(lost.mean()),
        "totalRanked": float(ranked(many, total).mean()),
        "differenceRanked": float(ranked(level, lead + size - 1).mean()),
        "scores": cells,
        "lowScores": [dict(one) for one in reliability(np.asarray(low), is_low)],
        "over": [float(over.mean()), float(np.mean(total > OVER))],
        "overGroups": [dict(one) for one in reliability(over, total > OVER)],
        "totals": [[float(many[:, n].mean()), float(np.mean(total == n))] for n in range(8)],
        "likeliestScore": [float(flat[rows, likeliest].mean()),
                           float(np.mean(likeliest == scores[:, 0] * size + scores[:, 1]))],
        "beyondTable": float(1 - flat.sum(axis=1).min()),
    }  # fmt: skip


def goals_by_part(scored: Sequence[Scored], scores: Integers) -> dict[str, dict[str, Any]]:
    """Expected and scored goals by competition and by season."""
    expected = np.array([one.goals for one in scored])
    parts = {one.competition: [i for i, x in enumerate(scored) if x.competition == one.competition] for one in scored}
    parts |= {str(one.start_year): [i for i, x in enumerate(scored) if x.start_year == one.start_year]
              for one in scored}  # fmt: skip
    return {
        name: {
            "matches": len(index),
            "expected": expected[index].mean(axis=0).tolist(),
            "scored": scores[index].mean(axis=0).tolist(),
        }
        for name, index in sorted(parts.items())
    }


def agreement(scored: Mapping[str, Sequence[Scored]], pairs: Sequence[tuple[str, str]]) -> list[dict[str, Any]]:
    """How different two models are, which decides what their mean can win."""
    found = []
    for one, other in pairs:
        first, second = (np.array([x.probabilities for x in scored[name]]) for name in (one, other))
        lost = losses(scored[one]), losses(scored[other])
        found.append(
            {
                "variants": [one, other],
                "apart": float(np.abs(first - second).mean()),  # of a probability
                "homeCorrelation": float(np.corrcoef(first[:, 0], second[:, 0])[0, 1]),
                "lossCorrelation": float(np.corrcoef(*lost)[0, 1]),
                "sameLikeliest": float(np.mean(first.argmax(axis=1) == second.argmax(axis=1))),
            }
        )
    return found


def settings_table(runs: Mapping[str, Mapping[str, Any]]) -> list[dict[str, Any]]:
    """What was chosen in each fold."""
    names = ("matches", "logLoss", "scoreLogLoss", "refits", "failedRefits", "mostSteps", "around")
    return [
        {"variant": variant, "fold": fold, **one["settings"], "rho": one["rho"], **{name: one[name] for name in names}}
        for variant, run in runs.items()
        for fold, one in run.get("fitted", {}).items()
        if "rho" in one
    ]


def strengths(dataset: Dataset, fitted: Mapping[str, Any], domestic: Domestic) -> dict[str, Any]:
    """Attack and defence of all teams at the end of the data, under the settings of one fold. An illustration: these
    seasons were partly fitted on, and the forecasts of the other folds used other settings."""
    model, shared = from_document(fitted), dict[str, Any]()
    for moment in replay(dataset, STANDARD):
        for season in moment.seasons:
            model.start_season(season)
        for result in moment.results:
            model.learn(result)
        for match in moment.matches:
            model.strengths.before_forecast(match, moment.cutoff.date())
        shared[_season_of(moment.cutoff)] = model.strengths.shared()  # as the season ended
    final, found = max(dataset.years), list[dict[str, Any]]()
    for team, name in sorted(dataset.team_refs.items(), key=lambda one: one[1]):
        if (name, final) in domestic:
            strength, openness = model.strengths.strength(team), model.strengths.openness(team)
            found.append(
                {"team": name, "league": domestic[name, final], "strength": strength,
                 "attack": (strength + openness) / 2, "defence": (strength - openness) / 2}
            )  # fmt: skip
    found.sort(key=lambda one: -one["strength"])
    return {"teams": found, "shared": shared}


def _season_of(moment: datetime) -> str:
    return str(moment.year if moment.month >= 7 else moment.year - 1)
