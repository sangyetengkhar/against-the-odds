"""Against the Odds statistical prediction engine (Python port).

A transparent, deterministic weighted model with a Poisson goal model. It is NOT machine
learning: the same inputs always give the same outputs.

This is a line-by-line port of server/src/services/predictionEngine.js and must give the
same results, including its quirks. Golden outputs exported from the JavaScript engine
(tests/golden/) check that. Do not change the algorithm here without changing it there.

How it works:
1. Team profiles from finished matches that kicked off before the predicted match: form
   (points per game over the last 5), goals scored and conceded per game. Small samples are
   shrunk towards the league average (a prior worth PRIOR_GAMES matches).
2. Five factor scores in [-1, 1] (positive favours the home team), combined with WEIGHTS into
   an "edge". A factor without data passes its weight to the others.
3. Expected goals: the expected total is split between the teams according to the edge.
4. Independent Poisson scorelines from 0-0 to 10-10 give the home, draw and away
   probabilities, shown as whole percentages that total exactly 100.
"""

import math
from collections.abc import Iterable, Mapping, Sequence
from types import MappingProxyType
from typing import Final, Literal, cast

from app.js_compat import (
    collapse_whitespace,
    date_time_ms,
    is_finite_number,
    math_max,
    math_min,
    math_round,
    template_value,
    trim,
)
from app.prediction.types import (
    BestScores,
    Confidence,
    Factor,
    FactorKey,
    HeadToHead,
    LeagueAverages,
    Match,
    Meeting,
    Outcome,
    Prediction,
    RecentResult,
    ScorelineProbabilities,
    TeamId,
    TeamProfile,
)

WEIGHTS: Final[Mapping[FactorKey, float]] = MappingProxyType(
    {"form": 0.35, "attack": 0.25, "defence": 0.2, "home": 0.1, "h2h": 0.1}
)

FORM_WINDOW: Final = 5  # matches used for recent form
PRIOR_GAMES: Final = 3  # strength of the pull towards league average
H2H_WINDOW: Final = 10  # most recent meetings considered
EDGE_TO_SHARE: Final = 0.3  # how strongly the edge shifts expected goals
MIN_TOTAL_GOALS: Final = 1.2
MAX_TOTAL_GOALS: Final = 4.8
MAX_GOALS_GRID: Final = 10
DEFAULT_GOALS_PER_TEAM: Final = 1.4  # used when a league has no finished matches yet
DEFAULT_POINTS_PER_GAME: Final = 1.37

MODEL_CONSTANTS: Final[Mapping[str, float]] = MappingProxyType(
    {
        "FORM_WINDOW": FORM_WINDOW,
        "PRIOR_GAMES": PRIOR_GAMES,
        "H2H_WINDOW": H2H_WINDOW,
        "EDGE_TO_SHARE": EDGE_TO_SHARE,
        "MIN_TOTAL_GOALS": MIN_TOTAL_GOALS,
        "MAX_TOTAL_GOALS": MAX_TOTAL_GOALS,
        "MAX_GOALS_GRID": MAX_GOALS_GRID,
        "DEFAULT_GOALS_PER_TEAM": DEFAULT_GOALS_PER_TEAM,
        "DEFAULT_POINTS_PER_GAME": DEFAULT_POINTS_PER_GAME,
    }
)

DISCLAIMER: Final = (
    "Statistical estimate from a transparent weighted formula and a Poisson goal model. "
    "Not machine learning, and not betting advice."
)

FINISHED_STATUSES: Final = frozenset({"FT", "AET", "PEN"})
_FACTOR_LABELS: Final[Mapping[FactorKey, str]] = MappingProxyType(
    {"form": "Recent form", "attack": "Attack", "defence": "Defence", "home": "Home advantage", "h2h": "Head-to-head"}
)
_EVEN_LABELS: Final[Mapping[FactorKey, str]] = MappingProxyType(
    {"form": "Recent form", "attack": "Attacking output", "defence": "Defensive records", "h2h": "Head-to-head history"}
)
_MISSING: Final = object()


def is_finished(match: Match) -> bool:
    return (
        match.get("status") in FINISHED_STATUSES
        and is_finite_number(match.get("homeScore"))
        and is_finite_number(match.get("awayScore"))
    )


def _clamp(value: float, low: float, high: float) -> float:
    return math_min(high, math_max(low, value))


def _round(value: float, decimals: int = 2) -> float:
    """Math.round(value * 10 ** decimals) / 10 ** decimals"""
    scale = 10.0**decimals
    return math_round(value * scale) / scale


def kickoff_time(match: Match) -> float:
    """new Date(match.kickoffAt).getTime(); NaN when it is missing or invalid."""
    return date_time_ms(match.get("kickoffAt", _MISSING))


def _score(match: Match, key: Literal["homeScore", "awayScore"]) -> float:
    """A finished match's score (is_finished() has already checked it is a finite number)."""
    value = match.get(key)
    if not is_finite_number(value):
        raise TypeError(f"{key} must be a finite number for a finished match")
    return value


def _team_name(match: Match, key: Literal["homeTeam", "awayTeam"]) -> str:
    """The name as a JavaScript template literal shows it ("undefined" when missing)."""
    return template_value(match[key]) if key in match else "undefined"


def relative_difference(a: float, b: float) -> float:
    """Safe ratio-difference in [-1, 1]: (a - b) / (a + b), or 0 when both are 0."""
    total = a + b
    if not math.isfinite(total) or total <= 0:
        return 0
    return _clamp((a - b) / total, -1, 1)


def poisson_probability(k: int, lam: float) -> float:
    """Poisson probability of exactly k events when the average is lam."""
    if lam <= 0:
        return 1 if k == 0 else 0
    factorial = 1.0
    for i in range(2, k + 1):
        factorial *= i
    return (math.exp(-lam) * lam**k) / factorial


def to_whole_percentages(fractions: Sequence[float]) -> list[int]:
    """Whole percentages that always add up to exactly 100 (largest remainder method)."""
    raw = [fraction * 100 for fraction in fractions]
    floored = [math.floor(value) for value in raw]
    remaining = 100
    for value in floored:
        remaining -= value
    # Largest remainder first; equal remainders keep their original order.
    order = sorted(range(len(raw)), key=lambda index: (-(raw[index] - math.floor(raw[index])), index))
    for index in order:
        if remaining <= 0:
            break
        floored[index] += 1
        remaining -= 1
    return floored


def _finished_before(matches: Iterable[Match], before: float) -> list[Match]:
    return [m for m in matches if is_finished(m) and kickoff_time(m) < before]


def _newest_first(matches: list[Match]) -> list[Match]:
    # A stable sort, like Array.prototype.sort: matches with the same kickoff keep their order.
    return sorted(matches, key=kickoff_time, reverse=True)


def league_averages(matches: Iterable[Match], before: float) -> LeagueAverages:
    """Average goals per team per match across all finished league matches before `before`."""
    finished = _finished_before(matches, before)
    if not finished:
        return {
            "goalsPerTeam": DEFAULT_GOALS_PER_TEAM,
            "pointsPerGame": DEFAULT_POINTS_PER_GAME,
            "sampleSize": 0,
        }
    goals: float = 0
    points = 0
    for m in finished:
        home_score, away_score = _score(m, "homeScore"), _score(m, "awayScore")
        goals += home_score + away_score
        points += 2 if home_score == away_score else 3  # a draw hands out 2 points, a win 3
    return {
        "goalsPerTeam": goals / (len(finished) * 2),
        "pointsPerGame": points / (len(finished) * 2),
        "sampleSize": len(finished),
    }


def _copy_if_present(target: dict[str, object], key: str, source: Match, source_key: str) -> None:
    """Copies a field only when the input has it: JavaScript leaves undefined fields out of JSON."""
    if source_key in source:
        target[key] = cast(Mapping[str, object], source)[source_key]


def _recent_result(match: Match, team_id: TeamId) -> RecentResult:
    is_home = match.get("homeTeamId") == team_id
    scored = _score(match, "homeScore" if is_home else "awayScore")
    conceded = _score(match, "awayScore" if is_home else "homeScore")
    result: dict[str, object] = {}  # keys in the JavaScript order, which JSON output keeps
    _copy_if_present(result, "matchId", match, "id")
    _copy_if_present(result, "opponent", match, "awayTeam" if is_home else "homeTeam")
    _copy_if_present(result, "opponentLogo", match, "awayTeamLogo" if is_home else "homeTeamLogo")
    result["venue"] = "H" if is_home else "A"
    result["scored"] = scored
    result["conceded"] = conceded
    result["result"] = "W" if scored > conceded else "D" if scored == conceded else "L"
    _copy_if_present(result, "kickoffAt", match, "kickoffAt")
    return cast(RecentResult, result)


def build_team_profile(team_id: TeamId, matches: Iterable[Match], before: float, league: LeagueAverages) -> TeamProfile:
    """Builds one team's statistical profile from its finished matches before the kickoff time."""
    played = _newest_first(
        [
            m
            for m in _finished_before(matches, before)
            if m.get("homeTeamId") == team_id or m.get("awayTeamId") == team_id
        ]
    )

    goals_for: float = 0
    goals_against: float = 0
    results: list[RecentResult] = []
    for m in played:
        result = _recent_result(m, team_id)
        goals_for += result["scored"]
        goals_against += result["conceded"]
        results.append(result)

    recent = results[:FORM_WINDOW]
    recent_points = 0
    for r in recent:
        recent_points += 3 if r["result"] == "W" else 1 if r["result"] == "D" else 0
    k = PRIOR_GAMES
    count = len(played)

    return {
        "teamId": team_id,
        "matchesPlayed": count,
        "wins": sum(1 for r in results if r["result"] == "W"),
        "draws": sum(1 for r in results if r["result"] == "D"),
        "losses": sum(1 for r in results if r["result"] == "L"),
        "goalsFor": goals_for,
        "goalsAgainst": goals_against,
        # Raw per-game numbers (None when there is no data) for display...
        "goalsForPerGame": _round(goals_for / count) if count else None,
        "goalsAgainstPerGame": _round(goals_against / count) if count else None,
        "recentPointsPerGame": _round(recent_points / len(recent)) if recent else None,
        # ...and shrunk values (never None, never divide by zero) for the model.
        "adjusted": {
            "goalsForPerGame": (goals_for + league["goalsPerTeam"] * k) / (count + k),
            "goalsAgainstPerGame": (goals_against + league["goalsPerTeam"] * k) / (count + k),
            "recentPointsPerGame": (recent_points + league["pointsPerGame"] * k) / (len(recent) + k),
        },
        "form": [r["result"] for r in recent],  # newest first
        "recentMatches": recent,
    }


def _meeting(match: Match) -> Meeting:
    meeting: dict[str, object] = {}
    for key in ("kickoffAt", "homeTeam", "awayTeam", "homeScore", "awayScore", "competition"):
        _copy_if_present(meeting, key, match, key)
    return cast(Meeting, meeting)


def summarise_head_to_head(meetings: Iterable[Match] | None, home_team_id: TeamId, away_team_id: TeamId) -> HeadToHead:
    """Summarises head-to-head meetings from the home team's point of view."""
    relevant = _newest_first(
        [
            m
            for m in (meetings or [])
            if is_finished(m)
            and (
                (m.get("homeTeamId") == home_team_id and m.get("awayTeamId") == away_team_id)
                or (m.get("homeTeamId") == away_team_id and m.get("awayTeamId") == home_team_id)
            )
        ]
    )[:H2H_WINDOW]

    home_wins = away_wins = draws = 0
    for m in relevant:
        home_is_home = m.get("homeTeamId") == home_team_id
        home_side = _score(m, "homeScore" if home_is_home else "awayScore")
        away_side = _score(m, "awayScore" if home_is_home else "homeScore")
        if home_side > away_side:
            home_wins += 1
        elif home_side < away_side:
            away_wins += 1
        else:
            draws += 1

    return {
        "meetings": len(relevant),
        "homeWins": home_wins,
        "awayWins": away_wins,
        "draws": draws,
        "recent": [_meeting(m) for m in relevant],
    }


def scoreline_probabilities(home_xg: float, away_xg: float) -> ScorelineProbabilities:
    """Turns two expected-goal values into outcome probabilities and the best score per outcome."""
    home = draw = away = 0.0
    best: BestScores = {"HOME": None, "DRAW": None, "AWAY": None}

    for h in range(MAX_GOALS_GRID + 1):
        for a in range(MAX_GOALS_GRID + 1):
            p = poisson_probability(h, home_xg) * poisson_probability(a, away_xg)
            outcome: Outcome = "HOME" if h > a else "DRAW" if h == a else "AWAY"
            if outcome == "HOME":
                home += p
            elif outcome == "DRAW":
                draw += p
            else:
                away += p
            current = best[outcome]
            if current is None or p > current["probability"]:
                best[outcome] = {"home": h, "away": a, "probability": p}

    # The grid stops at 10 goals, so rescale to make the three outcomes sum to 1.
    total = home + draw + away
    return {
        "home": home / total,
        "draw": draw / total,
        "away": away / total,
        "bestScoreByOutcome": best,
        "gridTotal": total,
    }


def _describe_factor(key: FactorKey, score: float, home_name: str, away_name: str) -> str:
    favoured = home_name if score > 0 else away_name
    strength = abs(score)
    if key == "home":
        return f"{home_name} play at home, which historically adds a small edge."
    if strength < 0.05:
        return f"{_EVEN_LABELS[key]} is evenly matched."
    degree = "clearly" if strength > 0.4 else "" if strength > 0.15 else "slightly"
    phrases: Mapping[FactorKey, str] = {
        "form": f"{favoured} {degree} have the better recent form.",
        "attack": f"{favoured} {degree} score more goals per game.",
        "defence": f"{favoured} {degree} concede fewer goals per game.",
        "h2h": f"{favoured} {degree} have the better record in recent meetings.",
    }
    return collapse_whitespace(phrases[key])


def _confidence(home: TeamProfile, away: TeamProfile, top_probability: float) -> Confidence:
    sample = min(home["matchesPlayed"], away["matchesPlayed"])
    if sample < 3:
        return {"level": "low", "reason": "Fewer than 3 matches of data for at least one team."}
    if sample >= 8 and top_probability >= 0.5:
        return {"level": "high", "reason": "Good sample size and a clear favourite."}
    return {"level": "medium", "reason": "Reasonable data, but the outcome is fairly open."}


def _factor_scores(home: TeamProfile, away: TeamProfile, h2h: HeadToHead) -> list[tuple[FactorKey, bool, float]]:
    """Step 2: (key, available, raw score) per factor, from the home team's perspective."""
    has_team_data = home["matchesPlayed"] > 0 and away["matchesPlayed"] > 0
    meetings = h2h["meetings"]
    return [
        (
            "form",
            has_team_data,
            (home["adjusted"]["recentPointsPerGame"] - away["adjusted"]["recentPointsPerGame"]) / 3,
        ),
        (
            "attack",
            has_team_data,
            relative_difference(home["adjusted"]["goalsForPerGame"], away["adjusted"]["goalsForPerGame"]),
        ),
        (
            "defence",
            has_team_data,
            relative_difference(away["adjusted"]["goalsAgainstPerGame"], home["adjusted"]["goalsAgainstPerGame"]),
        ),
        ("home", True, 1),
        ("h2h", meetings > 0, (h2h["homeWins"] - h2h["awayWins"]) / meetings if meetings > 0 else 0),
    ]


def _display_values(
    key: FactorKey, home: TeamProfile, away: TeamProfile, h2h: HeadToHead
) -> tuple[float | int | None, float | int | None, str]:
    if key == "form":
        return home["recentPointsPerGame"], away["recentPointsPerGame"], "pts / game (last 5)"
    if key == "attack":
        return home["goalsForPerGame"], away["goalsForPerGame"], "goals scored / game"
    if key == "defence":
        return home["goalsAgainstPerGame"], away["goalsAgainstPerGame"], "goals conceded / game"
    if key == "home":
        return None, None, ""
    return h2h["homeWins"], h2h["awayWins"], f"wins in last {h2h['meetings']} meetings"


def _build_factors(match: Match, home: TeamProfile, away: TeamProfile, h2h: HeadToHead) -> tuple[list[Factor], float]:
    """The factors with weights and explanations, and the clamped edge."""
    scores = _factor_scores(home, away, h2h)
    # Redistribute weight from unavailable factors so used weights still sum to 1.
    available_weight = 0.0
    for key, available, _ in scores:
        if available:
            available_weight += WEIGHTS[key]

    home_name, away_name = _team_name(match, "homeTeam"), _team_name(match, "awayTeam")
    factors: list[Factor] = []
    edge = 0.0
    for key, available, raw_score in scores:
        score = _round(_clamp(raw_score, -1, 1), 3)
        home_value, away_value, unit = _display_values(key, home, away, h2h)
        contribution = _round(score * (WEIGHTS[key] / available_weight if available else 0), 3)
        factors.append(
            {
                "key": key,
                "label": _FACTOR_LABELS[key],
                "available": available,
                "score": score,
                "homeValue": home_value,
                "awayValue": away_value,
                "unit": unit,
                "baseWeight": WEIGHTS[key],
                "appliedWeight": _round(WEIGHTS[key] / available_weight, 3) if available else 0,
                "contribution": contribution,
                "explanation": _describe_factor(key, score, home_name, away_name)
                if available
                else f"{_FACTOR_LABELS[key]} data is not available, so its weight was shared among the other factors.",
            }
        )
        edge += contribution
    return factors, _clamp(edge, -1, 1)


def _summary(match: Match, factors: list[Factor], has_team_data: bool, likely: Outcome, top_probability: float) -> str:
    if not has_team_data:
        return (
            "Neither team has played enough matches this season, "
            "so this estimate relies on league averages and home advantage."
        )
    outcome_text = {
        "HOME": f"{_team_name(match, 'homeTeam')} win",
        "DRAW": "a draw",
        "AWAY": f"{_team_name(match, 'awayTeam')} win",
    }[likely]
    # The first of the largest absolute contributions (a stable sort, as in JavaScript).
    candidates = [f for f in factors if f["available"] and f["key"] != "home"]
    strongest = sorted(candidates, key=lambda f: -abs(f["contribution"]))[0] if candidates else None
    summary = f"The model leans towards {outcome_text} ({template_value(math_round(top_probability * 100))}%). "
    if strongest is not None:
        summary += f"The biggest single factor is {strongest['label'].lower()}: {strongest['explanation']}"
    return summary


def predict_match(
    match: Match, season_matches: Sequence[Match], head_to_head_matches: Sequence[Match] | None = None
) -> Prediction:
    """Main entry point.

    match: the fixture to predict (needs team ids, names and kickoffAt).
    season_matches: all league fixtures we know about (used for form, attack and defence).
    head_to_head_matches: past meetings between the two teams (None if unavailable).
    """
    before = kickoff_time(match)
    home_id, away_id = match["homeTeamId"], match["awayTeamId"]
    league = league_averages(season_matches, before)
    home = build_team_profile(home_id, season_matches, before, league)
    away = build_team_profile(away_id, season_matches, before, league)
    h2h = summarise_head_to_head(
        [m for m in (head_to_head_matches or []) if kickoff_time(m) < before], home_id, away_id
    )

    factors, edge = _build_factors(match, home, away, h2h)

    # Step 3: expected goals.
    home_expected = (home["adjusted"]["goalsForPerGame"] + away["adjusted"]["goalsAgainstPerGame"]) / 2
    away_expected = (away["adjusted"]["goalsForPerGame"] + home["adjusted"]["goalsAgainstPerGame"]) / 2
    total_goals = _clamp(home_expected + away_expected, MIN_TOTAL_GOALS, MAX_TOTAL_GOALS)
    home_share = _clamp(0.5 + EDGE_TO_SHARE * edge, 0.15, 0.85)
    home_xg = total_goals * home_share
    away_xg = total_goals * (1 - home_share)

    # Step 4: probabilities.
    probs = scoreline_probabilities(home_xg, away_xg)
    home_win, draw, away_win = to_whole_percentages([probs["home"], probs["draw"], probs["away"]])
    ordered: list[tuple[Outcome, float]] = sorted(
        [("HOME", probs["home"]), ("DRAW", probs["draw"]), ("AWAY", probs["away"])], key=lambda o: -o[1]
    )
    likely, top_probability = ordered[0]
    predicted = probs["bestScoreByOutcome"][likely]
    if predicted is None:  # unreachable: every outcome has scorelines in the 0-10 grid
        raise RuntimeError("no scoreline for the likely outcome")

    has_team_data = home["matchesPlayed"] > 0 and away["matchesPlayed"] > 0
    summary = _summary(match, factors, has_team_data, likely, top_probability)

    return {
        "probabilities": {"homeWin": home_win, "draw": draw, "awayWin": away_win},
        "expectedGoals": {"home": _round(home_xg), "away": _round(away_xg)},
        "predictedScore": {"home": predicted["home"], "away": predicted["away"]},
        "likelyOutcome": likely,
        "edge": _round(edge, 3),
        "confidence": _confidence(home, away, top_probability),
        "factors": factors,
        "summary": trim(summary),
        "teams": {"home": home, "away": away},
        "headToHead": h2h,
        "league": {"goalsPerTeam": _round(league["goalsPerTeam"]), "matchesSampled": league["sampleSize"]},
        "disclaimer": DISCLAIMER,
    }
