"""What a report says about rating models: where they are right or wrong, and the ratings themselves.

Everything here describes parts of the matches or examples, chosen before the first run. It explains results and
decides nothing.
"""

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime
from statistics import fmean
from typing import Any, Final

import numpy as np

from research.compare import Scored, difference, losses
from research.dataset import Dataset
from research.elo import ABROAD, CUP, NEUTRAL, START, EloForecaster, Settings, from_document
from research.metrics import recalibration, reliability
from research.protocol import FOLDS
from research.replay import STANDARD, replay
from research.slices import Situation

EVEN: Final = 40.0  # rating points between two teams that count as equal, about 6% of a point
FEWEST: Final = 100  # matches for an interval
_KNOWN: Final[Mapping[str, tuple[int, int]]] = {
    "first match": (0, 0), "after 1 to 4": (1, 4), "after 5 to 9": (5, 9), "after 10 to 19": (10, 19),
    "after 20 or more": (20, 99),
}  # fmt: skip

type Domestic = Mapping[tuple[str, int], str]  # team and season -> its league, of the five in the data


def domestic_leagues(dataset: Dataset) -> dict[tuple[str, int], str]:
    return {
        (dataset.team_refs[row["team_id"]], row["start_year"]): row["competition"]
        for row in dataset.season_teams
        if row["competition"] != CUP
    }


# ---- where the forecasts are right or wrong ----


def parts(
    scored: Mapping[str, Sequence[Scored]], situations: Mapping[str, Situation], core: Mapping[str, Any]
) -> dict[str, dict[str, Any]]:
    """The weak places of the original algorithm (milestone 2.2), for every variant. `core`: what the simplest rating
    model fitted, by fold. It says which teams were equal."""
    matches = next(iter(scored.values()))
    where = [situations[one.ref] for one in matches]
    apart = np.array([abs(one) for one in _rating_differences(core, matches, scored)])
    known = np.array([min(one.known) for one in where])
    promoted = [one.promoted for one in where]
    chosen: dict[str, Any] = {
        "first match of a season": known == 0,
        "later matches": known > 0,
        "promoted team at home": [one == (True, False) for one in promoted],
        "promoted team away": [one == (False, True) for one in promoted],
        "equal teams, 5 results or more": (apart <= EVEN) & (known >= 5),
    }
    return {name: _part(scored, np.flatnonzero(which)) for name, which in chosen.items()}


def _rating_differences(
    core: Mapping[str, Any], matches: Sequence[Scored], scored: Mapping[str, Sequence[Scored]]
) -> list[float]:
    """Home minus away without home advantage, read back from the core's forecasts."""
    names = {fold.score: fold.name for fold in FOLDS}
    found = []
    for one in scored["elo"]:
        model = from_document(core[names[one.start_year]])
        home, _, away = one.probabilities
        strength = (np.log(home / (1 - home)) - np.log(away / (1 - away))) / 2
        points = float(strength / model.outcomes.steepness * 400)
        neutral = (one.competition, one.ref.split("/")[2]) in NEUTRAL
        found.append(points - (0 if neutral else model.ratings.settings.home))
    if [one.ref for one in matches] != [one.ref for one in scored["elo"]]:
        raise ValueError("the variants must be in the same order")
    return found


def _part(scored: Mapping[str, Sequence[Scored]], index: Iterable[int]) -> dict[str, Any]:
    chosen = [int(number) for number in index]
    found: dict[str, Any] = {"matches": len(chosen)}
    if not chosen:
        return found
    outcomes = np.array([next(iter(scored.values()))[number].outcome for number in chosen])
    found["happened"] = [float(np.mean(outcomes == outcome)) for outcome in range(3)]
    for name, matches in scored.items():
        some = [matches[number] for number in chosen]
        given = np.array([one.probabilities for one in some])
        slope = recalibration(given, outcomes)
        found[name] = {
            "forecast": given.mean(axis=0).tolist(),
            "logLoss": float(losses(some).mean()),
            "slope": None if slope is None else [slope.slope, slope.standard_error],  # as if independent
        }
    return found


def share(probabilities: Sequence[float]) -> float:
    """The expected score of the home team: a draw is half a win."""
    return probabilities[0] + probabilities[1] / 2


def score_of(one: Scored) -> float:
    return (1.0, 0.5, 0.0)[one.outcome]


def _surprise(
    scored: Mapping[str, Sequence[Scored]], sides: Sequence[tuple[int, int]]
) -> dict[str, Any]:  # fmt: skip
    """How a kind of team did against what was expected of it. `sides`: match, and 1 if it is the home team, else -1."""
    found: dict[str, Any] = {"matches": len(sides)}
    for name, matches in scored.items():
        if not sides:
            continue
        some = [matches[number] for number, _ in sides]
        side_of = np.array([side for _, side in sides])
        values = side_of * np.array([score_of(one) - share(one.probabilities) for one in some])
        mean, interval = float(values.mean()), None
        if len(sides) >= FEWEST:
            reach = difference(some, values).interval
            interval = [reach.low, reach.high]
        found[name] = {"better": mean, "interval": interval}
    return found


def promoted_teams(
    scored: Mapping[str, Sequence[Scored]], situations: Mapping[str, Situation]
) -> dict[str, dict[str, Any]]:
    """Points of promoted teams against others, compared with the forecasts: above 0 they were underrated. By how
    many results of the promoted team were known."""
    matches = next(iter(scored.values()))
    sides = []
    for number, one in enumerate(matches):
        where = situations[one.ref]
        if where.is_league and sum(where.promoted) == 1:
            side = 1 if where.promoted[0] else -1
            sides.append((number, side, where.known[0 if side == 1 else 1]))
    found = {"all": _surprise(scored, [(number, side) for number, side, _ in sides])}
    for name, (low, high) in _KNOWN.items():
        found[name] = _surprise(scored, [(number, side) for number, side, known in sides if low <= known <= high])
    return found


def across_leagues(scored: Mapping[str, Sequence[Scored]], domestic: Domestic) -> dict[str, dict[str, Any]]:
    """Champions League matches between teams of different leagues: did a league do better than expected?"""
    sides: dict[str, list[tuple[int, int]]] = defaultdict(list)
    for number, one in enumerate(next(iter(scored.values()))):
        if one.competition != CUP:
            continue
        home, away = (domestic.get((team, one.start_year), ABROAD) for team in one.teams)
        if home != away:
            sides[home].append((number, 1))
            sides[away].append((number, -1))
    return {league: _surprise(scored, sides[league]) for league in sorted(sides)}


def draws(scored: Mapping[str, Sequence[Scored]]) -> dict[str, Any]:
    found = {}
    for name, matches in scored.items():
        given = np.array([one.probabilities[1] for one in matches])
        happened = np.array([one.outcome == 1 for one in matches])
        found[name] = {
            "spread": float(given.std()),
            "lowest": float(given.min()),
            "highest": float(given.max()),
            "groups": reliability(given, happened),
        }
    return found


def against(scored: Mapping[str, Sequence[Scored]], candidates: Sequence[str], others: Sequence[str]) -> list[Any]:
    """Every pair with an ordinary 95% interval: a table to read, not a decision."""
    found = []
    for candidate in candidates:
        for other in others:
            if candidate != other:
                one = difference(scored[candidate], losses(scored[other]) - losses(scored[candidate]))
                interval = [one.interval.low, one.interval.high]
                found.append({"variant": candidate, "against": other, "better": one.mean, "interval": interval})
    return found


# ---- the ratings ----


def history(dataset: Dataset, fitted: Mapping[str, Any], domestic: Domestic) -> dict[str, Any]:
    """The ratings of all seasons under the settings of one fold, at the start of each month. An illustration: the
    settings were fitted on some of these seasons, so these are not the ratings behind every forecast."""
    model, months = from_document(fitted), list[tuple[datetime, dict[str, float]]]()
    promoted: dict[tuple[str, int], tuple[float, int]] = {}
    levels: dict[int, dict[str, float]] = {}
    starting: set[int] = set()
    for moment in replay(dataset, STANDARD):
        if not months or (moment.cutoff.year, moment.cutoff.month) != (months[-1][0].year, months[-1][0].month):
            months.append((moment.cutoff, _by_name(model, dataset)))
        for season in moment.seasons:
            model.start_season(season)
            if season.competition != CUP and season.joined:
                mean = fmean(model.ratings.rating(team) for team in season.teams)
                promoted |= {
                    (dataset.team_refs[team], season.start_year): (model.ratings.rating(team) - mean, team)
                    for team in sorted(season.joined)
                }
            starting.add(season.start_year)
        for result in moment.results:
            model.learn(result)
        model.ratings.before_forecasts()
        year = max(starting)
        levels[year] = dict(model.ratings.of_league)
    last = _by_name(model, dataset)
    final_year = max(dataset.years)
    everywhere = {team for team, year in domestic if all((team, one) in domestic for one in dataset.years)}
    change = {team: last[team] - months[0][1].get(team, START) for team in everywhere}
    ranked = sorted(last, key=lambda team: (-last[team], team))
    current = [team for team in ranked if (team, final_year) in domestic]
    settled = sorted(change, key=lambda team: (change[team], team))
    leagues = sorted({league for league in domestic.values()})
    return {
        "best": [{"team": team, "league": domestic[team, final_year], "rating": last[team]} for team in current[:10]],
        "weakest": [
            {"team": team, "league": domestic[team, final_year], "rating": last[team]} for team in current[-5:]
        ],
        "months": [cutoff.date().isoformat() for cutoff, _ in months],
        "shown": {
            team: [ratings.get(team, START) for _, ratings in months]
            for team in dict.fromkeys((settled[-1], settled[-2], settled[1], settled[0]))
        },  # the two largest rises and falls of teams that were there in every season
        "leagues": {
            league: fmean(last[team] for team in current if domestic[team, final_year] == league) for league in leagues
        },
        "leagueLevels": {str(year): found for year, found in sorted(levels.items())},
        "promotedAtEntry": {
            str(year): fmean(rating for (_, one), (rating, _) in promoted.items() if one == year)
            for year in sorted({year for _, year in promoted})
        },
    }


def _by_name(model: EloForecaster, dataset: Dataset) -> dict[str, float]:
    return {dataset.team_refs[team]: rating for team, rating in model.ratings.of_team.items()}


def settings_table(runs: Mapping[str, Mapping[str, Any]]) -> list[dict[str, Any]]:
    """What was chosen in each fold."""
    names = [*Settings.__dataclass_fields__]
    return [
        {"variant": variant, "fold": fold, **{name: one["settings"][name] for name in names}, **one["outcomes"]}
        for variant, run in runs.items()
        for fold, one in run.get("fitted", {}).items()
        if "outcomes" in one  # a rating model
    ]


def recommended(steps: Sequence[tuple[str, str]], compared: Iterable[Mapping[str, Any]]) -> str | None:
    """The last accepted step of the chain of extensions. None if not even the first was accepted."""
    accepted = {(one["variant"], one["reference"]) for one in compared if one["accepted"]}
    found = None
    for variant, reference in steps:
        if (variant, reference) not in accepted:
            break
        found = variant
    return found
