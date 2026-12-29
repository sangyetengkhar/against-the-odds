"""The reference data and the import manifest, checked against each other (no database)."""

import json
from collections import Counter
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest

from app.canonical import decisions, reference
from app.canonical.availability import ACCEPTED, Availability, QueryMode, as_of_parameters
from app.canonical.identity import clean_name
from app.canonical.reference import ALL_SEASONS, COMPETITIONS, SEASONS, SOURCES, Season
from app.canonical.regulations import CHECKED
from app.canonical.sources import Decision, Operation

MANIFEST: dict[str, Any] = json.loads(
    (Path(reference.__file__).parent / "openfootball_manifest.json").read_text(encoding="utf-8")
)
FILES = {(file["competition"], file["startYear"]): file for file in MANIFEST["files"]}
BY_KEY = {(season.competition, season.start_year): season for season in ALL_SEASONS}


def test_every_competition_has_every_season_once() -> None:
    expected = {(competition.key, year) for competition in COMPETITIONS for year in SEASONS}
    assert len(ALL_SEASONS) == len(expected) == 36
    assert set(BY_KEY) == expected == set(FILES)


def test_the_manifest_totals() -> None:
    """The reconciled totals: a warm-up season, five target seasons, and the missing scores."""
    totals: Counter[str] = Counter()
    for file in MANIFEST["files"]:
        period = "warm-up" if file["startYear"] == 2020 else "target"
        kind = "cup" if file["competition"] == "champions-league" else "leagues"
        totals[f"{period} {kind}"] += file["matches"]
        totals[f"{period} without score"] += file["matches"] - file["withScore"]
    assert totals == {
        "warm-up leagues": 1826,
        "warm-up cup": 125,
        "warm-up without score": 0,
        "target leagues": 8908,
        "target cup": 753,
        "target without score": 11,
    }
    assert sum(file["matches"] for file in MANIFEST["files"]) == 11612


def test_the_manifest_pins_every_file() -> None:
    assert set(MANIFEST["revisions"]) == {file["repository"] for file in MANIFEST["files"]}
    assert all(len(revision) == 40 for revision in MANIFEST["revisions"].values())
    hashes = [file["sha256"] for file in MANIFEST["files"]]
    assert all(len(value) == 64 for value in hashes)
    assert len(set(hashes)) == 36
    assert len({(file["repository"], file["path"]) for file in MANIFEST["files"]}) == 36


@pytest.mark.parametrize("season", ALL_SEASONS, ids=lambda season: f"{season.competition}-{season.start_year}")
def test_the_format_explains_the_number_of_matches(season: Season) -> None:
    """Each season's rules, entered by hand, must produce exactly the matches its file contains."""
    file = FILES[(season.competition, season.start_year)]
    assert season.stages[0].team_count == file["teams"]
    assert sum(stage.match_count for stage in season.stages) == file["matches"]
    if "stages" in file:
        assert {stage.key: stage.match_count for stage in season.stages} == file["stages"]
    else:
        assert (season.starts_on.isoformat(), season.ends_on.isoformat()) == (file["firstDate"], file["lastDate"])


@pytest.mark.parametrize("season", ALL_SEASONS, ids=lambda season: f"{season.competition}-{season.start_year}")
def test_outcomes_lead_to_the_right_number_of_teams(season: Season) -> None:
    stages = {stage.key: stage for stage in season.stages}
    entering: Counter[str] = Counter()
    for stage in season.stages:
        positions = [position for outcome in stage.outcomes for position in outcome.positions]
        assert len(positions) == len(set(positions))
        assert all(1 <= position <= stage.team_count // (stage.group_count or 1) for position in positions)
        for outcome in stage.outcomes:
            if outcome.next_stage is not None:
                entering[outcome.next_stage] += len(outcome.positions) * (stage.group_count or 1)
        if stage.kind == "knockout":
            following = season.stages.index(stage) + 1
            if following < len(season.stages):
                entering[season.stages[following].key] += stage.team_count // 2
    assert all(stages[key].team_count == count for key, count in entering.items())


def test_the_rules_that_changed_between_seasons() -> None:
    def first_stage(competition: str, year: int) -> reference.Stage:
        return BY_KEY[(competition, year)].stages[0]

    # Away goals decided Champions League ties for the last time in 2020-21, never the final.
    for year in SEASONS:
        for stage in BY_KEY[("champions-league", year)].stages:
            if stage.kind == "knockout":
                assert stage.away_goals_rule is (year == 2020 and stage.key != "final"), (year, stage.key)
                assert stage.legs == (1 if stage.key == "final" else 2)
    # Eight groups until 2023-24, then one league phase.
    assert [first_stage("champions-league", year).key for year in SEASONS] == ["group-stage"] * 4 + ["league-phase"] * 2
    # Ligue 1: smaller from 2023-24, four relegated the season before.
    assert [first_stage("ligue-1", year).team_count for year in SEASONS] == [20, 20, 20, 18, 18, 18]
    relegated = {
        year: [p for o in first_stage("ligue-1", year).outcomes if o.outcome == "relegated" for p in o.positions]
        for year in SEASONS
    }
    assert relegated == {
        2020: [19, 20], 2021: [19, 20], 2022: [17, 18, 19, 20], 2023: [17, 18], 2024: [17, 18], 2025: [17, 18],
    }  # fmt: skip
    # Ligue 1: goals in the matches between the clubs, and away goals, no longer count from 2025-26.
    assert "away_goals_for" in (first_stage("ligue-1", 2024).tiebreakers or ())
    assert not {"away_goals_for", "head_to_head_goals_for"} & set(first_stage("ligue-1", 2025).tiebreakers or ())
    # Serie A: a deciding match for the title or relegation from 2022-23.
    deciders = [
        "play_off_for_title_or_relegation" in (first_stage("serie-a", year).tiebreakers or ()) for year in SEASONS
    ]
    assert deciders == [False, False, True, True, True, True]


def test_every_checked_rule_belongs_to_a_stage() -> None:
    stages = {
        (season.competition, season.start_year, stage.key): stage for season in ALL_SEASONS for stage in season.stages
    }
    for key, rules in CHECKED.items():
        assert set(rules) <= set(stages[key].rules), key
        for evidence in rules.values():
            assert evidence.status in ("official", "secondary")
            assert evidence.url.startswith("https://")
            assert evidence.status == "official" or evidence.note


def test_every_source_states_a_decision_for_every_operation() -> None:
    sources = {source.key: source for source in SOURCES}
    for source in SOURCES:
        assert set(source.permissions) == set(Operation), source.key
        assert all(basis for _decision, basis in source.permissions.values())
        assert source.terms_reviewed_on <= date(2026, 12, 28)
    # The approved policy: history from public domain data; OpenLigaDB checks it and nothing more;
    # football-data.org stays blocked until its provider answers.
    assert {decision for decision, _ in sources["openfootball"].permissions.values()} == {Decision.ALLOWED}
    for operation in (Operation.DISPLAY, Operation.DERIVE, Operation.TRAIN):
        assert sources["openligadb"].permissions[operation][0] is Decision.DENIED
        assert sources["football-data-org"].permissions[operation][0] is Decision.UNKNOWN
    assert sources["football-data-org"].permissions[Operation.STORE][0] is Decision.UNKNOWN
    # UEFA's match reports are linked where they contradict a result, and nothing of them may be kept or used.
    for operation in (Operation.COLLECT, Operation.STORE, Operation.DERIVE, Operation.TRAIN):
        assert sources["uefa"].permissions[operation][0] is Decision.DENIED
    assert "CC0" not in sources["uefa"].licence_name
    # Wikipedia only confirms or contradicts: no value comes from it, and nothing may be computed from it.
    for operation in (Operation.STORE, Operation.DISPLAY, Operation.DERIVE, Operation.TRAIN):
        assert sources["wikipedia"].permissions[operation][0] is Decision.DENIED


def test_no_value_rests_on_wikipedia() -> None:
    urls = [entry.reference_url for entry in decisions.POINTS]
    urls += [entry.reference_url for entry in decisions.RULINGS]
    urls += [entry.reference_url for entry in decisions.GROUPS]
    urls += [entry.reference_url for entry in decisions.REPORTS]
    urls += [entry.reference_url for entry in decisions.EVENTS]
    assert urls
    assert not [url for url in urls if "wikipedia" in url]
    assert not [url for rules in CHECKED.values() for url in (e.url for e in rules.values()) if "wikipedia" in url]
    for season in ALL_SEASONS:
        for stage in season.stages:
            checked = CHECKED.get((season.competition, season.start_year, stage.key), {})
            assert set(stage.rules) <= set(checked) | set(stage.assumptions), (season.competition, stage.key)


def test_strict_mode_never_accepts_a_reconstructed_time() -> None:
    assert ACCEPTED[QueryMode.STRICT] == (Availability.VERIFIED,)
    assert set(ACCEPTED[QueryMode.RECONSTRUCTED]) == {Availability.VERIFIED, Availability.RECONSTRUCTED}
    assert all(Availability.UNKNOWN not in accepted for accepted in ACCEPTED.values())
    assert as_of_parameters(datetime(2024, 1, 1, tzinfo=UTC), QueryMode.STRICT)["accepted"] == ["verified"]
    with pytest.raises(ValueError, match="time zone"):
        as_of_parameters(datetime(2024, 1, 1), QueryMode.STRICT)


def test_names_are_cleaned_but_never_simplified() -> None:
    assert clean_name("  Atle\u0301tico \u00a0 Madrid ") == "Atl\u00e9tico Madrid"
    assert clean_name("AS Monaco FC") != clean_name("AS Monaco")
    assert clean_name("Atletico Madrid") != clean_name("Atl\u00e9tico Madrid")
