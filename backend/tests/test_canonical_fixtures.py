"""Importing fixtures and results into the protected test database.

Most tests use small synthetic files in the source's format, with real team names so that the reviewed
team list applies. The complete import runs when OPENFOOTBALL_FILES names a folder with the 36
pinned files (see import_openfootball.py); CI does not download them.
"""

import json
import os
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from typing import Any, cast

import psycopg
import pytest
from canonical_support import counts, rows
from sqlalchemy import Connection, text
from sqlalchemy.exc import DBAPIError

from app.canonical import import_openfootball as importer
from app.canonical.availability import QueryMode
from app.canonical.fixtures import (
    RESULT,
    SCHEDULE,
    Revision,
    current_season_fixtures,
    record_facts,
    result_observation,
    schedule_observation,
    season_fixtures_as_of,
)
from app.canonical.import_openfootball import import_openfootball, read_teams
from app.canonical.ingestion import ImportResult, IngestionError
from app.canonical.openfootball import SourceFile, read_football_txt, read_manifest
from app.canonical.report import map_existing_matches, season_differences, write_report
from app.canonical.sources import SourcePermissionError
from app.db.engine import Database
from app.db.migrations import CANONICAL_TABLES

pytestmark = pytest.mark.database

Files = list[tuple[SourceFile, bytes]]
LATER = datetime(2030, 1, 1, tzinfo=UTC)
ARSENAL, CHELSEA, EVERTON = "Arsenal FC", "Chelsea FC", "Everton FC"


def entry(day: str, home: str, away: str, score: Any = None, **more: Any) -> dict[str, Any]:
    values = {"round": "Matchday 1", "date": day, "time": "15:00", "team1": home, "team2": away, "score": score}
    return {key: value for key, value in (values | more).items() if value is not None}


def league_file(*entries: dict[str, Any], year: int = 2024, revision: str = "a" * 40) -> tuple[SourceFile, bytes]:
    content = json.dumps({"name": "test", "matches": entries}).encode()
    return describe(
        content,
        competition="premier-league",
        year=year,
        revision=revision,
        teams=len({team for match in entries for team in (match["team1"], match["team2"])}),
        with_score=sum(bool(match.get("score")) for match in entries),
        stages={"regular-season": len(entries)},
    )


def cup_file(text_: str, year: int) -> tuple[SourceFile, bytes]:
    matches = read_football_txt(text_, year)
    stages: dict[str, int] = {}
    for match in matches:
        stages[match.stage] = stages.get(match.stage, 0) + 1
    teams = len({team for match in matches for team in (match.home, match.away)})
    return describe(
        text_.encode(),
        competition="champions-league",
        year=year,
        revision="a" * 40,
        teams=teams,
        with_score=len(matches),
        stages=stages,
    )


def describe(content: bytes, *, year: int, **values: Any) -> tuple[SourceFile, bytes]:
    file = SourceFile(
        start_year=year,
        repository="test",
        committed_at=datetime(2026, 1, 1, tzinfo=UTC),
        path=f"{year}/{values['competition']}",
        sha256=sha256(content).hexdigest(),
        matches=sum(values["stages"].values()),
        **values,
    )
    return file, content


SEASON = (
    entry("2024-08-17", ARSENAL, CHELSEA, {"ht": [1, 0], "ft": [2, 1]}),
    entry("2024-12-14", CHELSEA, EVERTON, [0, 0], round="Matchday 2"),
    entry("2025-01-04", EVERTON, ARSENAL, {"ft": [0, 2]}, status="awarded", round="Matchday 3"),
    entry("2025-02-01", ARSENAL, EVERTON, {}, round="Matchday 4"),
    entry("2025-05-17", CHELSEA, ARSENAL, None, status="canceled", round="Matchday 5"),
)
IDS = {name: number for number, name in enumerate(("played", "goalless", "awarded", "not_reported", "cancelled"))}


def changed(position: str, **values: Any) -> list[dict[str, Any]]:
    entries = [dict(match) for match in SEASON]
    entries[IDS[position]] |= values
    return entries


def row_hashes(database: Database) -> dict[str, str]:
    """The content of every canonical table except the log of runs."""
    with database.connect() as connection:
        return {
            table: connection.execute(
                text(f"SELECT coalesce(md5(string_agg(t::text, '|' ORDER BY t::text)), '') FROM {table} t")  # noqa: S608 - module constant
            ).scalar_one()
            for table in CANONICAL_TABLES
            if table != "ingestion_runs"
        }


# ---- a normal import ----


def test_an_import_stores_teams_fixtures_facts_and_gaps(reference: Database) -> None:
    result = import_openfootball(reference, [league_file(*SEASON)], apply=True)
    stored = counts(reference)
    assert {table: stored[table] for table in result.inserted_by_table} == dict(result.inserted_by_table)
    assert (stored["teams"], stored["team_names"]) == (177, 202)
    assert (stored["season_teams"], stored["fixtures"]) == (3, 5)
    assert stored["fixture_schedules"] == stored["fixture_results"] == 5
    with reference.connect() as connection:
        assert rows(connection, "SELECT outcome, full_time_home, full_time_away FROM fixture_results ORDER BY id") == [
            ("played", 2, 1),
            ("played", 0, 0),
            ("awarded", 0, 2),
            ("not_reported", None, None),
            ("cancelled", None, None),
        ]
        assert rows(connection, "SELECT kind, resolved_at FROM data_issues ORDER BY id") == [
            ("awarded", None),
            ("missing_score", None),
            ("cancelled", None),
        ]
        # The goalless match: the source gives no half-time score, so there is none here either.
        assert rows(connection, "SELECT count(*) FROM fixture_results WHERE half_time_home IS NOT NULL") == [(1,)]
        assert rows(connection, "SELECT locator, licence_name, length(content_sha256) FROM source_revisions") == [
            ("test/2024/premier-league", "CC0-1.0", 64)
        ]
        assert rows(connection, "SELECT status, job FROM ingestion_runs ORDER BY id DESC LIMIT 1") == [
            ("succeeded", "historical-fixtures")
        ]


def test_importing_again_changes_nothing(reference: Database) -> None:
    import_openfootball(reference, [league_file(*SEASON)], apply=True)
    before = row_hashes(reference)
    result = import_openfootball(reference, [league_file(*SEASON)], apply=True)
    assert (result.inserted, result.updated, result.changes) == (0, 0, [])
    assert row_hashes(reference) == before


def test_a_new_revision_with_the_same_matches_adds_only_itself(reference: Database) -> None:
    import_openfootball(reference, [league_file(*SEASON)], apply=True)
    result = import_openfootball(reference, [league_file(*SEASON, revision="b" * 40)], apply=True)
    assert dict(result.inserted_by_table) == {"source_revisions": 1}


def test_a_dry_run_writes_nothing(reference: Database) -> None:
    before = counts(reference)
    result = import_openfootball(reference, [league_file(*SEASON)], apply=False)
    assert result.inserted > 0
    assert counts(reference) == before


# ---- failures ----


def break_last_season(files: Files) -> None:
    file, _content = files[-1]
    files[-1] = league_file(entry("2023-08-12", ARSENAL, "Unknown Town FC", [1, 0]), year=file.start_year)


def break_checksum(files: Files) -> None:
    files[-1] = (files[-1][0], files[-1][1] + b" ")


def break_dates(files: Files) -> None:
    files[-1] = league_file(entry("2024-08-12", ARSENAL, CHELSEA, [1, 0]), year=2023)


@pytest.mark.parametrize(
    ("damage", "message"),
    [
        (break_last_season, "need a decision.*Unknown Town FC"),
        (break_checksum, "checksum"),
        (break_dates, "outside the season's dates"),
    ],
)
def test_a_problem_in_the_last_file_undoes_the_whole_import(
    reference: Database, damage: Callable[[Files], None], message: str
) -> None:
    before = counts(reference)
    files = [league_file(*SEASON), league_file(entry("2023-08-12", ARSENAL, CHELSEA, [1, 0]), year=2023)]
    damage(files)
    with pytest.raises(IngestionError, match=message):
        import_openfootball(reference, files, apply=True)
    assert counts(reference) == before | {"ingestion_runs": before["ingestion_runs"] + 1}
    with reference.connect() as connection:
        assert rows(connection, "SELECT status FROM ingestion_runs ORDER BY id DESC LIMIT 1") == [("failed",)]


def test_a_database_error_after_the_first_rows_undoes_the_whole_import(
    reference: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = counts(reference)
    stored = 0

    def fail_on_the_second_season(connection: Connection, *args: Any, **kwargs: Any) -> None:
        nonlocal stored
        stored += 1
        record_facts(connection, *args, **kwargs)
        if stored == 3:
            assert rows(connection, "SELECT count(*) FROM fixtures") == [(6,)]  # written so far
            connection.execute(text("INSERT INTO fixtures (season_id) VALUES (NULL)"))

    monkeypatch.setattr(importer, "record_facts", fail_on_the_second_season)
    files = [league_file(*SEASON), league_file(entry("2023-08-12", ARSENAL, CHELSEA, [1, 0]), year=2023)]
    with pytest.raises(DBAPIError):
        import_openfootball(reference, files, apply=True)
    assert counts(reference) == before | {"ingestion_runs": before["ingestion_runs"] + 1}


def test_a_revision_that_loses_a_match_or_a_team_is_refused(reference: Database) -> None:
    import_openfootball(reference, [league_file(*SEASON)], apply=True)
    before = row_hashes(reference)
    with pytest.raises(IngestionError, match="lacks 1 fixtures"):
        import_openfootball(reference, [league_file(*SEASON[:-1], revision="b" * 40)], apply=True)
    with pytest.raises(IngestionError, match="lacks 1 teams"):
        import_openfootball(reference, [league_file(SEASON[0], revision="b" * 40)], apply=True)
    assert row_hashes(reference) == before


def test_the_same_revision_with_other_content_is_refused(reference: Database) -> None:
    import_openfootball(reference, [league_file(*SEASON)], apply=True)
    with pytest.raises(IngestionError, match="other content"):
        import_openfootball(reference, [league_file(*changed("goalless", score=[1, 1]))], apply=True)


def test_a_source_that_may_not_be_stored_is_refused(reference: Database) -> None:
    with reference.transaction() as connection:
        connection.execute(
            text("""
                UPDATE source_permissions SET decision = 'unknown'
                WHERE operation = 'store' AND source_id = (SELECT id FROM data_sources WHERE key = 'openfootball')
            """)
        )
    with pytest.raises(SourcePermissionError):
        import_openfootball(reference, [league_file(*SEASON)], apply=True)
    assert counts(reference)["fixtures"] == 0


def test_a_missing_season_asks_for_the_reference_data(reference: Database) -> None:
    with pytest.raises(IngestionError, match="load_reference"):
        import_openfootball(reference, [league_file(entry("2010-08-14", ARSENAL, CHELSEA), year=2010)], apply=True)


# ---- team identity ----


def test_spellings_that_belong_to_two_teams_are_never_merged(reference: Database) -> None:
    def club(name: str, *spellings: str) -> dict[str, Any]:
        names = [{"country": "ENG", "name": s, "method": "reviewed", "evidence": "test"} for s in spellings]
        return {"name": name, "country": "ENG", "spellings": names}

    def teams(*clubs: dict[str, Any]) -> dict[str, Any]:
        return read_teams() | {"teams": list(clubs)}

    first = teams(club(ARSENAL, ARSENAL), club(CHELSEA, CHELSEA))
    files = [league_file(SEASON[0])]
    import_openfootball(reference, files, apply=True, teams=first)
    before = row_hashes(reference)
    with pytest.raises(IngestionError, match="different teams"):
        import_openfootball(reference, files, apply=True, teams=teams(club(ARSENAL, ARSENAL, CHELSEA)))
    assert row_hashes(reference) == before
    # A new spelling joins the team that a person listed it under.
    import_openfootball(reference, files, apply=True, teams=teams(club(ARSENAL, ARSENAL, "Arsenal")))
    with reference.connect() as connection:
        assert rows(connection, "SELECT count(DISTINCT team_id) FROM team_names WHERE name LIKE 'Arsenal%'") == [(1,)]


def test_one_club_is_one_team_in_every_competition(reference: Database) -> None:
    cup = "\u25aa Group E\n  Tue Oct 20 2020\n    21:00  Chelsea FC (ENG)  v Sevilla FC (ESP)  0-0\n"
    files = [league_file(entry("2020-09-14", ARSENAL, CHELSEA, [0, 3]), year=2020), cup_file(cup, 2020)]
    import_openfootball(reference, files, apply=True)
    with reference.connect() as connection:
        found = rows(
            connection,
            """
            SELECT c.key FROM season_teams st JOIN teams t ON t.id = st.team_id JOIN seasons s ON s.id = st.season_id
            JOIN competitions c ON c.id = s.competition_id WHERE t.name = 'Chelsea FC' ORDER BY 1
            """,
        )
    assert found == [("champions-league",), ("premier-league",)]


# ---- corrections and disagreements ----


def test_a_correction_keeps_the_first_version_and_is_known_only_from_now(reference: Database) -> None:
    import_openfootball(reference, [league_file(*SEASON)], apply=True)
    corrected = changed("played", score={"ht": [1, 0], "ft": [3, 1]})
    result = import_openfootball(reference, [league_file(*corrected, revision="b" * 40)], apply=True)
    assert dict(result.inserted_by_table) == {"source_revisions": 1, "fixture_results": 1, "data_issues": 1}
    assert "full_time_home 2 -> 3" in result.changes[0]

    again = import_openfootball(reference, [league_file(*corrected, revision="b" * 40)], apply=True)
    assert (again.inserted, again.updated) == (0, 0)

    with reference.connect() as connection:
        assert rows(connection, "SELECT full_time_home, availability FROM fixture_results WHERE outcome = 'played' "
                    "AND half_time_home = 1 ORDER BY id") == [(2, "reconstructed"), (3, "verified")]  # fmt: skip
        assert rows(connection, "SELECT count(*) FROM data_issues WHERE kind = 'correction'") == [(1,)]
        now = connection.execute(text("SELECT now()")).scalar_one()

        def goals(as_of: datetime, mode: QueryMode = QueryMode.RECONSTRUCTED) -> int:
            found = season_fixtures_as_of(connection, "premier-league", 2024, as_of=as_of, mode=mode)
            return cast(int, found[0]["full_time_home"])

        assert goals(now - timedelta(hours=1)) == 2  # what the source said before
        assert goals(now) == 3
        assert current_season_fixtures(connection, "premier-league", 2024)[0]["full_time_home"] == 3


def test_a_moved_match_keeps_its_identity_and_its_first_date(reference: Database) -> None:
    import_openfootball(reference, [league_file(*SEASON)], apply=True)
    moved = changed("goalless", date="2025-03-05", time="20:00")
    import_openfootball(reference, [league_file(*moved, revision="b" * 40)], apply=True)
    with reference.connect() as connection:
        assert rows(connection, "SELECT count(*) FROM fixtures") == [(5,)]
        dates = rows(
            connection,
            "SELECT kickoff_date::text FROM fixture_schedules WHERE matchday = 2 ORDER BY id",
        )
    assert dates == [("2024-12-14",), ("2025-03-05",)]


def test_a_score_that_arrives_later_closes_the_gap(reference: Database) -> None:
    import_openfootball(reference, [league_file(*SEASON)], apply=True)
    completed = changed("not_reported", score={"ht": [0, 0], "ft": [1, 1]})
    result = import_openfootball(reference, [league_file(*completed, revision="b" * 40)], apply=True)
    assert (result.updated, result.changes) == (1, [])  # the first score, not a correction
    with reference.connect() as connection:
        [(resolution, resolved)] = rows(
            connection, "SELECT resolution, resolved_at IS NOT NULL FROM data_issues WHERE kind = 'missing_score'"
        )
        assert resolved
        assert resolution.startswith("Stated by source revision")
        assert rows(connection, "SELECT count(*) FROM data_issues WHERE kind = 'correction'") == [(0,)]


def other_source(connection: Connection, key: str = "openligadb") -> Revision:
    row = connection.execute(
        text("""
            INSERT INTO source_revisions
              (source_id, locator, revision, content_sha256, licence_name, retrieved_at)
            SELECT id, 'test', '1', repeat('a', 64), licence_name, now() FROM data_sources WHERE key = :key
            RETURNING id, source_id, retrieved_at
        """),
        {"key": key},
    ).one()
    return Revision(row.id, row.source_id, key, row.retrieved_at, may_be_accepted=True)


def test_another_source_never_replaces_a_value(reference: Database) -> None:
    import_openfootball(reference, [league_file(*SEASON)], apply=True)
    with reference.connect() as connection:
        found = current_season_fixtures(connection, "premier-league", 2024)
        played, goalless, _awarded, not_reported = (row["fixture_id"] for row in found[:4])
        [(season_id,)] = rows(connection, "SELECT season_id FROM fixtures LIMIT 1")
        day = found[0]["kickoff_date"]
        kickoff = schedule_observation(
            day=day, clock=None, carried=False, time_zone="Europe/London", round_label="1. Spieltag", matchday=1,
            group_label=None,
        )  # fmt: skip

        def says(home: int, away: int) -> Any:
            return result_observation("played", kickoff, time_zone="Europe/London", full_time=(home, away))

        revision, result = other_source(connection), ImportResult()
        record_facts(connection, result, SCHEDULE, revision, season_id, {played: kickoff})
        observations = {played: says(2, 2), goalless: says(0, 0), not_reported: says(4, 0)}
        record_facts(connection, result, RESULT, revision, season_id, observations)

        # One real disagreement: the other result, not the differently named round, the missing
        # half-time score or the score our source does not have.
        conflicts = rows(connection, "SELECT fixture_id, detail FROM data_issues WHERE kind = 'conflict'")
        assert conflicts == [(played, "fixture_results: openligadb says full_time_away 1 -> 2")]
        assert current_season_fixtures(connection, "premier-league", 2024) == found
        stored = rows(connection, "SELECT accepted FROM fixture_results WHERE source_id = :id", id=revision.source_id)
        assert stored == [(False,)] * 3

        record_facts(connection, repeated := ImportResult(), RESULT, revision, season_id, observations)
        assert (repeated.inserted, repeated.unchanged) == (0, 3)


def test_a_source_without_the_permissions_is_never_the_accepted_one(reference: Database) -> None:
    with reference.transaction() as connection:
        connection.execute(
            text("""
                UPDATE source_permissions SET decision = 'unknown'
                WHERE operation = 'display' AND source_id = (SELECT id FROM data_sources WHERE key = 'openfootball')
            """)
        )
    import_openfootball(reference, [league_file(*SEASON)], apply=True)
    with reference.connect() as connection:
        assert rows(connection, "SELECT DISTINCT accepted FROM fixture_results") == [(False,)]
        assert current_season_fixtures(connection, "premier-league", 2024) == []


# ---- what was known when ----


def test_a_past_date_never_sees_later_facts(reference: Database) -> None:
    import_openfootball(reference, [league_file(*SEASON)], apply=True)
    with reference.connect() as connection:

        def known(as_of: datetime, mode: QueryMode = QueryMode.RECONSTRUCTED) -> list[tuple[str, str | None]]:
            found = season_fixtures_as_of(connection, "premier-league", 2024, as_of=as_of, mode=mode)
            return [(str(row["kickoff_date"]), row["outcome"]) for row in found]

        kickoff = datetime(2024, 8, 17, 14, tzinfo=UTC)
        assert known(kickoff - timedelta(days=1)) == []  # the final date is not assumed to be known earlier
        assert known(kickoff) == [("2024-08-17", None)]
        assert known(kickoff + timedelta(hours=2, minutes=59)) == [("2024-08-17", None)]
        assert known(kickoff + timedelta(hours=3)) == [("2024-08-17", "played")]
        # An award, a cancellation and a missing score never appear: nobody knows when they were known.
        assert known(LATER) == [
            ("2024-08-17", "played"),
            ("2024-12-14", "played"),
            ("2025-01-04", None),
            ("2025-02-01", None),
            ("2025-05-17", None),
        ]
        assert known(LATER, QueryMode.STRICT) == []  # nothing here was observed at the time
        current = current_season_fixtures(connection, "premier-league", 2024)
        assert [row["outcome"] for row in current] == list(IDS_OUTCOMES)


IDS_OUTCOMES = ("played", "played", "awarded", "not_reported", "cancelled")

CUP = """\u25aa Group, Matchday 1
  Tue Sep 19 2023
    18:45  AC Milan (ITA)  v Newcastle United FC (ENG)  0-0
           RB Leipzig (GER)  v AC Milan (ITA)  1-3 (1-1)
\u25aa Round of 16
  Tue Mar 12
    21:00  Arsenal FC (ENG)  v FC Porto (POR)  4-2 pen. 1-0 a.e.t. (1-0, 1-0)
  Wed Mar 13
    21:00  RB Leipzig (GER)  v AC Milan (ITA)  3-2 a.e.t. (2-1, 0-1)
"""


def test_extra_time_and_penalties_are_separate_scores(reference: Database) -> None:
    import_openfootball(reference, [cup_file(CUP, 2023)], apply=True)
    with reference.connect() as connection:
        found = current_season_fixtures(connection, "champions-league", 2023)
        scores = [
            tuple(row[f"{part}_{side}"] for part in ("half_time", "full_time", "extra_time", "penalties")
                  for side in ("home", "away"))
            for row in found
        ]  # fmt: skip
        assert scores == [
            (None, None, 0, 0, None, None, None, None),
            (1, 1, 1, 3, None, None, None, None),
            (1, 0, 1, 0, 1, 0, 4, 2),
            (0, 1, 2, 1, 3, 2, None, None),
        ]
        # The same two teams met twice at the same ground, in two stages: two fixtures.
        assert len({row["fixture_id"] for row in found}) == 4
        assert rows(connection, "SELECT kickoff_precision, count(*) FROM fixture_schedules GROUP BY 1 ORDER BY 1") == [
            ("time", 3),
            ("time_carried", 1),
        ]
        # The knockout matches are not visible during the group stage.
        september = season_fixtures_as_of(
            connection, "champions-league", 2023, as_of=datetime(2023, 9, 30, tzinfo=UTC), mode=QueryMode.RECONSTRUCTED
        )
        assert {row["stage"] for row in september} == {"group-stage"}
        # The groups themselves are missing in this season's file, which is recorded once.
        assert rows(connection, "SELECT kind, fixture_id FROM data_issues") == [("group_not_stated", None)]
    again = import_openfootball(reference, [cup_file(CUP, 2023)], apply=True)
    assert again.inserted == 0


# ---- constraints ----

FIXTURE = (
    "INSERT INTO fixtures (season_id, stage_id, home_team_id, away_team_id) "
    "SELECT season_id, stage_id, {} FROM fixtures ORDER BY id LIMIT 1"
)
REFUSED: list[tuple[str, str, str]] = [
    ("a team against itself", FIXTURE.format("home_team_id, home_team_id"), "fixtures_teams_check"),
    ("the same fixture twice", FIXTURE.format("home_team_id, away_team_id"), "fixtures_identity_key"),
    ("a team outside the season", FIXTURE.format(
        "home_team_id, (SELECT id FROM teams WHERE name = 'FC Bayern M\u00fcnchen')"), "fixtures_away_team_fkey"),
    ("a stage of another season", "UPDATE fixtures SET stage_id = (SELECT max(id) FROM stages)",
     "fixtures_stage_fkey"),
    ("deleting a team that played", "DELETE FROM season_teams", "fixtures_home_team_fkey"),
    ("a date without precision", "UPDATE fixture_schedules SET kickoff_precision = 'unknown'",
     "fixture_schedules_date_check"),
    ("a day with a time", "UPDATE fixture_schedules SET kickoff_precision = 'date'", "fixture_schedules_time_check"),
    ("an instant without a time", "UPDATE fixture_schedules SET kickoff_precision = 'date', kickoff_time = NULL",
     "fixture_schedules_time_check"),
    ("a negative score", "UPDATE fixture_results SET half_time_home = -1 WHERE half_time_home = 1",
     "fixture_results_scores_check"),
    ("half a score", "UPDATE fixture_results SET full_time_away = NULL WHERE outcome = 'played'",
     "fixture_results_pairs_check"),
    ("a cancelled match with a score", "UPDATE fixture_results SET outcome = 'cancelled' WHERE outcome = 'played'",
     "fixture_results_outcome_scores_check"),
    ("a played match without a score", "UPDATE fixture_results SET outcome = 'played' WHERE outcome = 'cancelled'",
     "fixture_results_outcome_scores_check"),
    ("an awarded match with a half-time score", "UPDATE fixture_results SET half_time_home = 0, half_time_away = 0 "
     "WHERE outcome = 'awarded'", "fixture_results_awarded_check"),
    ("fewer goals than at half-time", "UPDATE fixture_results SET half_time_home = 9 WHERE half_time_home = 1",
     "fixture_results_order_check"),
    ("goals lost in extra time", "UPDATE fixture_results SET extra_time_home = 0, extra_time_away = 0 "
     "WHERE half_time_home = 1", "fixture_results_order_check"),
    ("a drawn shoot-out", "UPDATE fixture_results SET penalties_home = 3, penalties_away = 3 WHERE outcome = 'played'",
     "fixture_results_penalties_check"),
    ("known but undated", "UPDATE fixture_results SET available_at = NULL", "fixture_results_available_at_check"),
    ("a date for the unknown", "UPDATE fixture_schedules SET availability = 'unknown'",
     "fixture_schedules_available_at_check"),
    ("two versions from one revision", "INSERT INTO fixture_results (fixture_id, source_id, source_revision_id, "
     "accepted, outcome, availability, availability_basis) SELECT fixture_id, source_id, source_revision_id, true, "
     "'cancelled', 'unknown', 'x' FROM fixture_results LIMIT 1", "fixture_results_revision_key"),
    ("another source's revision", "UPDATE fixture_results SET source_id = "
     "(SELECT id FROM data_sources WHERE key = 'wikidata')", "fixture_results_source_revision_fkey"),
    ("a resolution without a date", "UPDATE data_issues SET resolution = 'x'", "data_issues_resolution_check"),
    ("an unknown kind of issue", "UPDATE data_issues SET kind = 'odd'", "data_issues_kind_check"),
]  # fmt: skip


def test_the_database_refuses_impossible_data(reference: Database) -> None:
    import_openfootball(reference, [league_file(*SEASON)], apply=True)
    for case, statement, constraint in REFUSED:
        with reference.connect() as connection, pytest.raises(DBAPIError) as refused:
            connection.exec_driver_sql(statement)
        assert cast(psycopg.Error, refused.value.orig).diag.constraint_name == constraint, case


def test_a_replay_is_a_second_occurrence(reference: Database) -> None:
    import_openfootball(reference, [league_file(*SEASON)], apply=True)
    with reference.connect() as connection:
        connection.execute(
            text("""
                INSERT INTO fixtures (season_id, stage_id, home_team_id, away_team_id, occurrence)
                SELECT season_id, stage_id, home_team_id, away_team_id, 2 FROM fixtures ORDER BY id LIMIT 1
            """)
        )
        assert rows(connection, "SELECT count(*) FROM fixtures") == [(6,)]


# ---- the application's matches ----


def test_existing_matches_are_mapped_but_never_changed(reference: Database) -> None:
    import_openfootball(reference, [league_file(*SEASON)], apply=True)
    matches = [
        # provider, league, season, home, away, kick-off, expected
        ("football-data", 2021, 2024, ARSENAL, CHELSEA, "2024-08-17T14:00:00Z", "linked"),
        ("football-data", 2021, 2024, CHELSEA, EVERTON, "2024-12-14T17:30:00Z", "linked, other kick-off"),
        ("football-data", 2021, 2024, EVERTON, CHELSEA, "2024-12-01T15:00:00Z", "0 fixtures fit"),
        (
            "football-data",
            2021,
            2024,
            "Arsenal Reserves",
            CHELSEA,
            "2024-12-01T15:00:00Z",
            "team name not known exactly",
        ),
        ("football-data", 2021, 2026, ARSENAL, CHELSEA, "2026-08-21T19:00:00Z", "season not imported"),
        ("fixtures", 2021, 2024, ARSENAL, CHELSEA, "2024-08-17T14:00:00Z", "competition not in the canonical data"),
    ]
    with reference.connect() as connection:  # rolled back
        ids = [
            connection.execute(
                text("""
                    INSERT INTO matches (provider, external_match_id, league_id, competition, season, home_team_id,
                      home_team, away_team_id, away_team, kickoff_at, status)
                    VALUES (:provider, :external_id, :league, 'x', :season, 1, :home, 2, :away, :kickoff, 'NS')
                    RETURNING id
                """),
                {
                    "provider": provider, "external_id": 990_000 + number, "league": league, "season": season,
                    "home": home, "away": away, "kickoff": kickoff,
                },
            ).scalar_one()
            for number, (provider, league, season, home, away, kickoff, _expected) in enumerate(matches)
        ]  # fmt: skip
        before = rows(connection, "SELECT m::text FROM matches m ORDER BY id")
        mapping = map_existing_matches(connection)
        assert list(mapping.linked) == ids[:2]
        assert mapping.different_kickoff == [ids[1]]
        assert mapping.not_linked == {expected: 1 for *_rest, expected in matches[2:]}
        assert mapping.unknown_teams == {"Arsenal Reserves"}
        assert rows(connection, "SELECT m::text FROM matches m ORDER BY id") == before
        # Two fixtures fit: no link, because choosing one would be a guess.
        connection.execute(
            text("""
                INSERT INTO fixtures (season_id, stage_id, home_team_id, away_team_id, occurrence)
                SELECT season_id, stage_id, home_team_id, away_team_id, 2 FROM fixtures ORDER BY id LIMIT 1
            """)
        )
        assert map_existing_matches(connection).not_linked["2 fixtures fit"] == 1


def test_the_report_names_seasons_that_differ_from_the_manifest(reference: Database) -> None:
    import_openfootball(reference, [league_file(*SEASON)], apply=True)
    lines: list[str] = []
    with reference.connect() as connection:
        problems = season_differences(connection)
        assert write_report(connection, lines.append) == 1
    assert len(problems) == 36  # this small season differs, and the others are missing
    assert "premier-league 2024: (5, 3, 3, 0), expected (380, 20, 380, 0)" in problems
    assert any(line.startswith("storage: tables") for line in lines)


# ---- the complete import ----


@pytest.mark.skipif("OPENFOOTBALL_FILES" not in os.environ, reason="needs the pinned files (OPENFOOTBALL_FILES)")
def test_the_complete_import_matches_the_manifest(reference: Database) -> None:
    folder = Path(os.environ["OPENFOOTBALL_FILES"])
    files = [(file, (folder / file.repository / file.path).read_bytes()) for file in read_manifest()]
    dry = import_openfootball(reference, files, apply=False)
    assert counts(reference)["fixtures"] == 0
    result = import_openfootball(reference, files, apply=True)
    assert result.inserted_by_table == dry.inserted_by_table
    expected = {
        "teams": 177,
        "team_names": 202,
        "source_revisions": 36,
        "season_teams": 782,  # the sum of the manifest's team counts
        "fixtures": 11_612,
        "fixture_schedules": 11_612,
        "fixture_results": 11_612,
        "data_issues": 15,
    }
    assert dict(result.inserted_by_table) == expected
    before = row_hashes(reference)
    again = import_openfootball(reference, files, apply=True)
    assert (again.inserted, again.updated, again.changes) == (0, 0, [])
    assert row_hashes(reference) == before

    with reference.connect() as connection:
        assert season_differences(connection) == []
        assert rows(connection, "SELECT outcome, count(*) FROM fixture_results GROUP BY 1 ORDER BY 1") == [
            ("awarded", 3),
            ("cancelled", 1),
            ("not_reported", 10),
            ("played", 11_598),
        ]
        extra = "SELECT count(extra_time_home), count(penalties_home) FROM fixture_results"
        assert rows(connection, extra) == [(11, 6)]
        # Every league is a full double round robin: each ordered pair of teams exactly once.
        incomplete = rows(
            connection,
            """
            SELECT f.season_id FROM fixtures f JOIN stages s ON s.id = f.stage_id WHERE s.kind = 'league'
            AND s.key = 'regular-season' GROUP BY f.season_id, s.team_count
            HAVING count(*) <> s.team_count * (s.team_count - 1)
            """,
        )
        assert incomplete == []
