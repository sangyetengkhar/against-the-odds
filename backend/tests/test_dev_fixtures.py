"""Unit tests for the fictional development fixtures (fixed timestamps; nothing is stored)."""

from collections import Counter
from datetime import UTC, datetime, timedelta

import pytest

from app.football.dev_fixtures import (
    CLUBS,
    DEV_LEAGUE_ID,
    DEV_LEAGUE_NAME,
    fixtures_provider,
    generate_development_season,
)

SEASON_OVER = datetime(2026, 7, 1, tzinfo=UTC)
FIRST_KICKOFF = datetime(2025, 8, 16, 12, tzinfo=UTC)  # the third Saturday of August 2025


def test_the_same_season_is_generated_on_every_run() -> None:
    assert generate_development_season(2025, SEASON_OVER) == generate_development_season(2025, SEASON_OVER)
    assert generate_development_season(2025, SEASON_OVER) != generate_development_season(2024, SEASON_OVER)


def test_a_season_is_a_double_round_robin_of_20_clubs() -> None:
    matches = generate_development_season(2025, SEASON_OVER)
    assert len(matches) == 380
    assert Counter(m["round"] for m in matches) == {f"Matchday {n}": 10 for n in range(1, 39)}
    home = Counter(m["homeTeamId"] for m in matches)
    away = Counter(m["awayTeamId"] for m in matches)
    assert home == away == {9001 + i: 19 for i in range(len(CLUBS))}
    pairs = Counter((m["homeTeamId"], m["awayTeamId"]) for m in matches)
    assert set(pairs.values()) == {1}
    assert all((a, h) in pairs for h, a in pairs)


def test_identifiers_names_and_fields() -> None:
    matches = generate_development_season(2025, SEASON_OVER)
    assert [m["externalMatchId"] for m in matches] == [900000 + r * 10 + s for r in range(38) for s in range(10)]
    first = matches[0]
    assert first["leagueId"] == DEV_LEAGUE_ID
    assert first["competition"] == DEV_LEAGUE_NAME
    assert first["competitionLogo"] is None
    assert first["homeTeamLogo"] is None
    assert first["homeTeam"] == CLUBS[first["homeTeamId"] - 9001]
    venues = {m["homeTeam"]: m["venue"] for m in matches}
    assert venues["Northbridge FC"] == "Northbridge Ground"
    assert venues["Harbour City"] == "Harbour Ground"
    assert venues["Saltmarsh Wanderers"] == "Saltmarsh Wanderers Ground"


def test_kickoffs_are_on_weekends_at_fixed_times() -> None:
    matches = generate_development_season(2025, SEASON_OVER)
    assert matches[0]["kickoffAt"] == "2025-08-16T12:00:00.000Z"
    for match in matches:
        kickoff = datetime.fromisoformat(match["kickoffAt"])
        assert kickoff.weekday() in {5, 6}  # Saturday or Sunday
        assert (kickoff.hour, kickoff.minute) in {(12, 0), (12, 30), (14, 0), (14, 30), (17, 0), (17, 30)}
        assert match["kickoffAt"].endswith(".000Z")


def test_matches_finish_two_hours_after_kickoff() -> None:
    at_boundary = generate_development_season(2025, FIRST_KICKOFF + timedelta(hours=2))
    assert at_boundary[0]["status"] == "NS"
    assert at_boundary[0]["homeScore"] is None
    just_after = generate_development_season(2025, FIRST_KICKOFF + timedelta(hours=2, milliseconds=1))
    assert just_after[0]["status"] == "FT"
    assert isinstance(just_after[0]["homeScore"], int)
    before = generate_development_season(2025, datetime(2025, 7, 1, tzinfo=UTC))
    assert {m["status"] for m in before} == {"NS"}
    over = generate_development_season(2025, SEASON_OVER)
    assert {m["status"] for m in over} == {"FT"}
    assert all(m["homeScore"] is not None and m["homeScore"] >= 0 for m in over)


def test_scores_do_not_depend_on_the_time_of_generation() -> None:
    mid = generate_development_season(2025, datetime(2025, 12, 1, tzinfo=UTC))
    over = generate_development_season(2025, SEASON_OVER)
    for partial, complete in zip(mid, over, strict=True):
        if partial["status"] == "FT":
            assert (partial["homeScore"], partial["awayScore"]) == (complete["homeScore"], complete["awayScore"])


def test_two_digit_seasons_keep_the_javascript_year_quirk() -> None:
    # Date.UTC(25, ...) means 1925; the random seed still uses 25.
    assert generate_development_season(25, SEASON_OVER)[0]["kickoffAt"].startswith("1925-08-")


@pytest.mark.parametrize("season", [-1, 9999, 10000])  # JavaScript would reach year 10000 and beyond
def test_seasons_outside_the_supported_years_are_refused(season: int) -> None:
    with pytest.raises(ValueError, match="season"):
        generate_development_season(season, SEASON_OVER)


def test_the_fixtures_provider_labels_its_data() -> None:
    assert fixtures_provider.id == "fixtures"
    assert fixtures_provider.is_configured() is True
    assert fixtures_provider.missing_config_message() == ""
    assert fixtures_provider.quota() is None
    assert fixtures_provider.fetch_head_to_head is None
    assert "not real football results" in fixtures_provider.attribution
    assert fixtures_provider.active_competition(2025) == {"leagueId": 9999, "code": "DEV", "season": 2025}
    matches = fixtures_provider.fetch_season(2025, SEASON_OVER)
    assert all(m["provider"] == "fixtures" for m in matches)
    assert list(matches[0])[-1] == "provider"
    assert [{k: v for k, v in m.items() if k != "provider"} for m in matches] == generate_development_season(
        2025, SEASON_OVER
    )
