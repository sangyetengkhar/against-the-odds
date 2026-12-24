"""Python results must equal the golden outputs exported from the JavaScript code.

The golden files were exported from the Express modules (v1.0.0) by generate_golden.mjs before
Express was retired; tests/EXPRESS_RECORDINGS.md explains how to export them again.
"""

import math
from datetime import UTC, datetime, timedelta
from functools import cache
from typing import Any

import pytest
from parity import (
    PREDICTION_RAW,
    assert_matches_js,
    decode_number,
    differences,
    load_golden,
    raw_matching,
    resolve_inputs,
    to_json_value,
)

from app.football.dev_fixtures import (
    build_rounds,
    generate_development_season,
    poisson_sample,
    seeded_random,
)
from app.football.rate_limiter import RateLimiter
from app.js_compat import date_time_ms, math_round, template_value, to_iso_string
from app.prediction import (
    MODEL_CONSTANTS,
    WEIGHTS,
    build_team_profile,
    engine,
    league_averages,
    poisson_probability,
    predict_match,
    relative_difference,
    scoreline_probabilities,
    summarise_head_to_head,
    to_whole_percentages,
)
from app.prediction.engine import _describe_factor, _round
from app.prediction.types import Match

PREDICTIONS = load_golden("prediction_cases.json")
SEASON_PREDICTIONS = load_golden("season_predictions.json")
HELPERS = load_golden("helpers.json")
FIXTURES = load_golden("fixtures.json")
LIMITER_SCRIPTS = load_golden("rate_limiter.json")

EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
SCORELINE_RAW = raw_matching(r"\.(home|draw|away|gridTotal|probability)$")


def parse_time(iso: str) -> datetime:
    return datetime.fromisoformat(iso)


def same_number(actual: float, expected: float) -> bool:
    """Equal, and the same sign of zero."""
    return actual == expected and math.copysign(1, actual) == math.copysign(1, expected)


@cache
def fictional_season() -> list[Match]:
    """The 2025 fictional season as the generator's predictions used it (ids stand in for database ids)."""
    complete = FIXTURES["complete"]
    matches = generate_development_season(complete["season"], parse_time(complete["now"]))
    return [{"id": m["externalMatchId"], **m, "provider": "fixtures"} for m in matches]  # type: ignore[typeddict-unknown-key]


# ---- Predictions ----


def case_inputs(case: dict[str, Any]) -> tuple[list[Match], list[Match] | None]:
    inputs = PREDICTIONS["inputs"]
    season = fictional_season() if case["seasonMatches"] is None else resolve_inputs(case["seasonMatches"], inputs)
    head_to_head = case.get("headToHead")
    return season, fictional_season() if head_to_head == "season" else resolve_inputs(head_to_head, inputs)


@pytest.mark.parametrize("case", PREDICTIONS["cases"], ids=lambda case: case["name"])
def test_predictions_match_javascript(case: dict[str, Any]) -> None:
    season, head_to_head = case_inputs(case)
    assert_matches_js(
        predict_match(case["match"], season, head_to_head), case["expected"], case["name"], PREDICTION_RAW
    )


def season_row(match: Match, season: list[Match]) -> list[object]:
    """The same compact row as seasonPredictions() in the generator."""
    p = predict_match(match, season, season)
    return [
        match["id"],
        p["probabilities"]["homeWin"],
        p["probabilities"]["draw"],
        p["probabilities"]["awayWin"],
        p["expectedGoals"]["home"],
        p["expectedGoals"]["away"],
        p["predictedScore"]["home"],
        p["predictedScore"]["away"],
        p["likelyOutcome"],
        p["edge"],
        p["confidence"]["level"],
        [[f["score"], f["appliedWeight"], f["contribution"]] for f in p["factors"]],
        p["teams"]["home"]["matchesPlayed"],
        p["teams"]["away"]["matchesPlayed"],
        p["headToHead"]["meetings"],
        p["league"]["goalsPerTeam"],
        p["summary"],
    ]


def test_every_match_of_a_fictional_season_matches_javascript() -> None:
    season = fictional_season()
    assert len(SEASON_PREDICTIONS) == len(season) == 380
    for match, expected in zip(season, SEASON_PREDICTIONS, strict=True):
        assert_matches_js(season_row(match, season), expected, f"match {match['id']}")


# ---- Helpers and constants ----


def test_weights_and_constants_match_javascript() -> None:
    assert_matches_js(dict(WEIGHTS), HELPERS["weights"], "WEIGHTS")
    assert_matches_js(dict(MODEL_CONSTANTS), HELPERS["modelConstants"], "MODEL_CONSTANTS")


def test_poisson_probabilities_match_javascript() -> None:
    for row in HELPERS["poisson"]:
        actual = [poisson_probability(k, row["lambda"]) for k in range(len(row["values"]))]
        assert_matches_js(actual, row["values"], f"lambda {row['lambda']}", raw_matching(r"\]$"))


def test_relative_difference_matches_javascript() -> None:
    for row in HELPERS["relativeDifference"]:
        a = math.nan if row["a"] == "NaN" else row["a"]
        assert same_number(relative_difference(a, row["b"]), decode_number(row["value"])), row


def test_scoreline_probabilities_match_javascript() -> None:
    for row in HELPERS["scorelines"]:
        actual = scoreline_probabilities(row["home"], row["away"])
        assert_matches_js(actual, row["value"], f"xG {row['home']}-{row['away']}", SCORELINE_RAW)


def test_whole_percentages_match_javascript() -> None:
    for row in HELPERS["wholePercentages"]:
        assert to_whole_percentages(row["fractions"]) == row["value"], row


def test_math_round_and_negative_zero_match_javascript() -> None:
    for row in HELPERS["mathRound"]:
        assert same_number(math_round(decode_number(row["x"])), decode_number(row["value"])), row
    for row in HELPERS["roundToPlaces"]:
        assert same_number(_round(decode_number(row["x"]), row["places"]), decode_number(row["value"])), row


def test_date_parsing_and_iso_strings_match_javascript() -> None:
    for row in HELPERS["dateParsing"]:
        actual = date_time_ms(row["input"])
        assert math.isnan(actual) if row["value"] == "NaN" else actual == row["value"], row
    for row in HELPERS["isoStrings"]:
        assert to_iso_string(EPOCH + timedelta(milliseconds=row["ms"])) == row["value"], row


def test_explanation_phrases_match_javascript() -> None:
    for row in HELPERS["describeFactor"]:
        text = _describe_factor(row["key"], decode_number(row["score"]), "Home  Side", "Away\u00a0Side")
        assert text == row["value"], row


def test_profiles_averages_and_head_to_head_match_javascript() -> None:
    test_season = HELPERS["testSeason"]
    for row in HELPERS["leagueAverages"]:
        actual = league_averages(test_season if row["useTestSeason"] else [], row["before"])
        assert_matches_js(actual, row["value"], "leagueAverages", raw_matching(r"\.(goalsPerTeam|pointsPerGame)$"))
    for row in HELPERS["teamProfiles"]:
        league = league_averages(test_season, row["before"])
        actual_profile = build_team_profile(row["teamId"], test_season, row["before"], league)
        assert_matches_js(actual_profile, row["value"], f"team {row['teamId']}", PREDICTION_RAW)
    for row in HELPERS["headToHead"]:
        assert_matches_js(summarise_head_to_head(row["meetings"], 1, 2), row["value"], "head-to-head")


# ---- Fictional fixtures ----


def test_a_complete_fictional_season_matches_javascript() -> None:
    golden = FIXTURES["complete"]
    matches = generate_development_season(golden["season"], parse_time(golden["now"]))
    assert len(matches) == len(golden["rows"]) == 380
    for match, row in zip(matches, golden["rows"], strict=True):
        assert list(match) == golden["fields"]
        assert {key: match[key] for key in golden["constant"]} == golden["constant"]  # type: ignore[literal-required]
        assert [match[key] for key in golden["varying"]] == row  # type: ignore[literal-required]
        assert match["homeTeam"] == golden["teams"][str(match["homeTeamId"])]["name"]
        assert match["venue"] == golden["teams"][str(match["homeTeamId"])]["venue"]
        assert match["awayTeam"] == golden["teams"][str(match["awayTeamId"])]["name"]


@pytest.mark.parametrize("variant", FIXTURES["statusVariants"], ids=lambda variant: variant["name"])
def test_match_statuses_at_a_given_time_match_javascript(variant: dict[str, Any]) -> None:
    matches = generate_development_season(variant["season"], parse_time(variant["now"]))
    assert "".join("F" if m["status"] == "FT" else "N" for m in matches) == variant["statuses"]


@pytest.mark.parametrize("golden", FIXTURES["otherSeasons"], ids=lambda golden: str(golden["season"]))
def test_other_seasons_match_javascript(golden: dict[str, Any]) -> None:
    matches = generate_development_season(golden["season"], datetime(9999, 1, 1, tzinfo=UTC))
    assert (matches[0]["kickoffAt"], matches[-1]["kickoffAt"]) == (golden["firstKickoff"], golden["lastKickoff"])
    scores = ",".join(f"{template_value(m['homeScore'])}-{template_value(m['awayScore'])}" for m in matches)
    assert scores == golden["scores"]


def test_schedule_random_numbers_and_samples_match_javascript() -> None:
    for team_count, rounds in FIXTURES["rounds"].items():
        assert to_json_value(build_rounds(int(team_count))) == rounds
    for row in FIXTURES["mulberry32"]:
        random = seeded_random(row["seed"])
        assert [random() for _ in row["values"]] == row["values"], row["seed"]
    random = seeded_random(42)
    for row in FIXTURES["poissonSamples"]:
        assert [poisson_sample(row["lambda"], random) for _ in row["samples"]] == row["samples"], row["lambda"]


# ---- Rate limiter ----


def run_limiter_script(script: dict[str, Any]) -> list[object]:
    """Replays a generator script against the Python limiter with the same fake clock."""
    time = [1_000_000.0]
    window = {"window_ms": script["windowMs"]} if "windowMs" in script else {}
    limiter = RateLimiter(script["limit"], now=lambda: time[0], **window)
    results: list[object] = []
    for step in script["steps"]:
        op: str = step[0]
        arg: Any = step[1] if len(step) > 1 else None
        if op == "advance":
            time[0] += arg
            results.append(None)
        elif op == "tryAcquire":
            results.append(limiter.try_acquire() if arg is None else limiter.try_acquire(reserve=arg))
        elif op == "retryAfterSeconds":
            results.append(limiter.retry_after_seconds())
        elif op == "updateFromProvider":
            arg = arg or {}
            limiter.update_from_provider(remaining=arg.get("remaining"), reset_seconds=arg.get("resetSeconds"))
            results.append(None)
        elif op == "blockFor":
            limiter.block_for(arg)
            results.append(None)
        elif op == "snapshot":
            results.append(limiter.snapshot())
        elif op == "reset":
            limiter.reset()
            results.append(None)
        else:
            raise AssertionError(f"unknown step {op}")
    return results


@pytest.mark.parametrize("script", LIMITER_SCRIPTS, ids=lambda script: script["name"])
def test_rate_limiter_scripts_match_javascript(script: dict[str, Any]) -> None:
    assert_matches_js(run_limiter_script(script), script["expected"], script["name"])


# ---- The comparison itself ----


@pytest.mark.parametrize(
    ("constant", "value"),
    [
        ("EDGE_TO_SHARE", 0.31),
        ("PRIOR_GAMES", 4),
        ("WEIGHTS", {**WEIGHTS, "form": 0.36, "attack": 0.24}),
        # A change of one part in ten billion is still found: the tolerance is far tighter.
        ("DEFAULT_GOALS_PER_TEAM", 1.4 * (1 + 1e-10)),
    ],
)
def test_the_comparison_detects_a_changed_algorithm(
    monkeypatch: pytest.MonkeyPatch, constant: str, value: object
) -> None:
    monkeypatch.setattr(engine, constant, value)
    changed = 0
    for case in PREDICTIONS["cases"]:
        season, head_to_head = case_inputs(case)
        actual = to_json_value(predict_match(case["match"], season, head_to_head))
        changed += bool(differences(actual, case["expected"], "$", PREDICTION_RAW))
    assert changed > 0
