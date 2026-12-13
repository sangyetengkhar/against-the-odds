"""Unit tests for the prediction engine (pure functions: no database, no network).

The first groups port the 15 JavaScript tests in server/tests/predictionEngine.test.js one
for one; the rest add Python-specific checks. Cross-language equality is in
test_golden_parity.py.
"""

import json
import math
from datetime import UTC, datetime, timedelta
from itertools import count

import pytest

from app.football.dev_fixtures import generate_development_season
from app.js_compat import to_iso_string
from app.prediction import (
    build_team_profile,
    league_averages,
    poisson_probability,
    predict_match,
    relative_difference,
    scoreline_probabilities,
    summarise_head_to_head,
    to_whole_percentages,
)
from app.prediction.engine import kickoff_time
from app.prediction.types import Match

_ids = count(1)


def day(n: int) -> str:
    """Like the JavaScript tests: 1 August 2026 at 15:00 UTC, plus n days."""
    return to_iso_string(datetime(2026, 8, 1, 15, tzinfo=UTC) + timedelta(days=n))


def ms(iso: str) -> float:
    return kickoff_time({"kickoffAt": iso})


def played(home: int, away: int, home_score: int, away_score: int, day_number: int) -> Match:
    return {
        "id": next(_ids),
        "homeTeamId": home,
        "awayTeamId": away,
        "homeTeam": f"Team {home}",
        "awayTeam": f"Team {away}",
        "homeScore": home_score,
        "awayScore": away_score,
        "status": "FT",
        "kickoffAt": day(day_number),
    }


def fixture(home: int, away: int, day_number: int) -> Match:
    return {**played(home, away, 0, 0, day_number), "homeScore": None, "awayScore": None, "status": "NS"}


# Team 1 is strong, team 2 is weak, teams 3 and 4 are filler opponents.
SEASON = [
    played(1, 3, 3, 0, 1),
    played(4, 2, 2, 0, 1),
    played(3, 1, 0, 2, 8),
    played(2, 4, 1, 1, 8),
    played(1, 4, 4, 1, 15),
    played(3, 2, 2, 0, 15),
    played(4, 1, 1, 2, 22),
    played(2, 3, 0, 1, 22),
]
MATCH = fixture(1, 2, 30)


# ---- Helper maths (JavaScript: 4 tests) ----


def test_whole_percentages_always_sum_to_exactly_100() -> None:
    for fractions in ([1 / 3, 1 / 3, 1 / 3], [0.455, 0.275, 0.27], [0.999, 0.0005, 0.0005], [0, 0, 1]):
        assert sum(to_whole_percentages(fractions)) == 100, fractions
    assert to_whole_percentages([1 / 3, 1 / 3, 1 / 3]) == [34, 33, 33]


def test_poisson_probability_matches_known_values_and_handles_lambda_0() -> None:
    assert abs(poisson_probability(0, 1) - math.exp(-1)) < 1e-12
    assert abs(poisson_probability(2, 1.5) - 0.25102) < 1e-4
    assert poisson_probability(0, 0) == 1
    assert poisson_probability(3, 0) == 0


def test_relative_difference_is_bounded_and_safe_with_zeros() -> None:
    assert relative_difference(0, 0) == 0
    assert relative_difference(2, 0) == 1
    assert relative_difference(0, 2) == -1
    assert relative_difference(3, 1) == 0.5


def test_scoreline_probabilities_sum_to_1_and_equal_xg_is_symmetric() -> None:
    p = scoreline_probabilities(1.3, 1.3)
    assert abs(p["home"] + p["draw"] + p["away"] - 1) < 1e-12
    assert abs(p["home"] - p["away"]) < 1e-12


# ---- Team profiles (JavaScript: 2 tests) ----


def test_profiles_use_only_matches_before_kickoff_with_form_newest_first() -> None:
    league = league_averages(SEASON, ms(day(30)))
    profile = build_team_profile(1, SEASON, ms(day(30)), league)
    assert profile["matchesPlayed"] == 4
    assert profile["form"] == ["W", "W", "W", "W"]
    assert profile["goalsFor"] == 11
    assert profile["goalsAgainst"] == 2
    assert profile["goalsForPerGame"] == 2.75

    earlier = build_team_profile(1, SEASON, ms(day(10)), league)
    assert earlier["matchesPlayed"] == 2, "future matches must be ignored"


def test_a_team_with_no_matches_gets_league_average_values_never_nan() -> None:
    now = ms(datetime.now(UTC).isoformat())
    profile = build_team_profile(99, [], now, league_averages([], now))
    assert profile["matchesPlayed"] == 0
    assert profile["goalsForPerGame"] is None
    assert math.isfinite(profile["adjusted"]["goalsForPerGame"])
    assert math.isfinite(profile["adjusted"]["recentPointsPerGame"])


# ---- Head-to-head (JavaScript: 1 test) ----


def test_head_to_head_counts_from_the_home_team_perspective_regardless_of_venue() -> None:
    meetings = [played(1, 2, 2, 0, 1), played(2, 1, 1, 1, 5), played(2, 1, 3, 1, 9)]
    h2h = summarise_head_to_head(meetings, 1, 2)
    assert [h2h["meetings"], h2h["homeWins"], h2h["draws"], h2h["awayWins"]] == [3, 1, 1, 1]


# ---- predict_match (JavaScript: 8 tests) ----


def test_probabilities_are_whole_numbers_totalling_100() -> None:
    probabilities = predict_match(MATCH, SEASON)["probabilities"]
    assert probabilities["homeWin"] + probabilities["draw"] + probabilities["awayWin"] == 100
    for value in probabilities.values():
        assert isinstance(value, int)
        assert value >= 0


def test_a_strong_home_team_is_favoured_and_the_predicted_score_agrees() -> None:
    result = predict_match(MATCH, SEASON)
    assert result["likelyOutcome"] == "HOME"
    assert result["probabilities"]["homeWin"] > result["probabilities"]["awayWin"]
    assert result["predictedScore"]["home"] > result["predictedScore"]["away"]
    assert result["expectedGoals"]["home"] > result["expectedGoals"]["away"]


def test_swapping_venues_favours_the_strong_team_as_the_away_side() -> None:
    assert predict_match(fixture(2, 1, 30), SEASON)["likelyOutcome"] == "AWAY"


def test_is_deterministic() -> None:
    assert predict_match(MATCH, SEASON) == predict_match(MATCH, SEASON)


def test_missing_head_to_head_redistributes_its_weight() -> None:
    factors = predict_match(MATCH, SEASON, None)["factors"]
    h2h = next(f for f in factors if f["key"] == "h2h")
    assert h2h["available"] is False
    assert h2h["appliedWeight"] == 0
    assert abs(sum(f["appliedWeight"] for f in factors) - 1) < 0.005


def test_head_to_head_is_used_when_meetings_exist() -> None:
    meetings = [played(1, 2, 2, 0, -300), played(2, 1, 0, 3, -200)]
    result = predict_match(MATCH, SEASON, meetings)
    assert result["headToHead"]["meetings"] == 2
    assert next(f for f in result["factors"] if f["key"] == "h2h")["score"] == 1


def test_handles_teams_with_no_data_at_all_without_nan() -> None:
    result = predict_match(fixture(50, 51, 0), [])
    p = result["probabilities"]
    assert p["homeWin"] + p["draw"] + p["awayWin"] == 100
    assert p["homeWin"] > p["awayWin"], "home advantage alone should tip it"
    assert result["confidence"]["level"] == "low"
    assert "NaN" not in json.dumps(result)


def test_returns_a_human_readable_explanation_and_a_disclaimer() -> None:
    result = predict_match(MATCH, SEASON)
    assert "Team 1 win" in result["summary"]
    assert "Not machine learning" in result["disclaimer"]
    for factor in result["factors"]:
        assert len(factor["explanation"]) > 10


# ---- Python-specific checks ----


def test_output_keys_and_types_follow_the_api_shape() -> None:
    result = predict_match(MATCH, SEASON)
    assert list(result) == [
        "probabilities",
        "expectedGoals",
        "predictedScore",
        "likelyOutcome",
        "edge",
        "confidence",
        "factors",
        "summary",
        "teams",
        "headToHead",
        "league",
        "disclaimer",
    ]
    assert all(isinstance(v, int) for v in result["predictedScore"].values())
    assert isinstance(result["league"]["matchesSampled"], int)
    assert [f["key"] for f in result["factors"]] == ["form", "attack", "defence", "home", "h2h"]


def test_valid_ranges_across_a_whole_fictional_season() -> None:
    season = generate_development_season(2025, datetime(2026, 7, 1, tzinfo=UTC))
    matches: list[Match] = [{"id": m["externalMatchId"], **m} for m in season]  # type: ignore[typeddict-unknown-key]
    for match in matches:
        result = predict_match(match, matches, matches)
        p = result["probabilities"]
        assert p["homeWin"] + p["draw"] + p["awayWin"] == 100
        assert all(0 <= v <= 100 for v in (p["homeWin"], p["draw"], p["awayWin"]))
        assert -1 <= result["edge"] <= 1
        assert 0 < result["expectedGoals"]["home"] < 4.8
        assert 0 < result["expectedGoals"]["away"] < 4.8
        assert result["confidence"]["level"] in {"low", "medium", "high"}
        for factor in result["factors"]:
            assert -1 <= factor["score"] <= 1


def test_does_not_change_its_inputs() -> None:
    season = [dict(m) for m in SEASON]
    before = json.dumps(season)
    predict_match(MATCH, season)  # type: ignore[arg-type]
    assert json.dumps(season) == before


def test_incomplete_matches_are_ignored_rather_than_failing() -> None:
    incomplete: list[Match] = [
        {**SEASON[0], "homeScore": None},
        {**SEASON[1], "status": "PST"},
        {**SEASON[2], "kickoffAt": "not a date"},
        {"homeTeamId": 1, "awayTeamId": 2, "status": "FT"},
    ]
    result = predict_match(MATCH, incomplete)
    assert result["teams"]["home"]["matchesPlayed"] == 0
    assert result["league"]["matchesSampled"] == 0


@pytest.mark.parametrize("statuses", [("AET",), ("PEN",)])
def test_extra_time_and_penalty_results_count_as_finished(statuses: tuple[str]) -> None:
    season = [{**m, "status": statuses[0]} for m in SEASON]
    assert predict_match(MATCH, season)["teams"]["home"]["matchesPlayed"] == 4  # type: ignore[arg-type]


def test_total_expected_goals_stay_within_the_limits() -> None:
    goals = [played(1, 3, 10, 9, d) for d in range(1, 6)] + [played(4, 2, 9, 10, d) for d in range(1, 6)]
    high = predict_match(MATCH, goals)["expectedGoals"]
    assert high["home"] + high["away"] == pytest.approx(4.8, abs=0.011)
    nil = [played(1, 3, 0, 0, d) for d in range(1, 6)] + [played(4, 2, 0, 0, d) for d in range(1, 6)]
    low = predict_match(MATCH, nil)["expectedGoals"]
    assert low["home"] + low["away"] == pytest.approx(1.2, abs=0.011)
