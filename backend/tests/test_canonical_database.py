"""The canonical foundation on the protected test database: constraints, identity, permissions,
availability, participation and the reference import.

Tests that write commit nothing: each works in a transaction that is rolled back, except those of
the import itself, which commits; the `reference` fixture empties the canonical tables around them.
"""

import io
import threading
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from typing import Any, cast

import psycopg
import pytest
from canonical_support import counts, empty_canonical_tables, rows
from sqlalchemy import Connection, text
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.canonical import import_openfootball, report
from app.canonical import load_reference as loader
from app.canonical.availability import QueryMode
from app.canonical.identity import (
    IdentityConflictError,
    LinkMethod,
    NameMethod,
    TeamReference,
    add_external_id,
    add_name,
    resolve_team,
)
from app.canonical.ingestion import INGESTION_LOCK_KEY, ImportResult, IngestionError, run_import
from app.canonical.load_reference import load_reference
from app.canonical.participation import season_change, season_team_ids
from app.canonical.sources import Operation, SourcePermissionError, require_permission
from app.config import Settings
from app.db import development
from app.db.engine import Database
from app.db.migrations import CANONICAL_TABLES

pytestmark = pytest.mark.database


@pytest.fixture
def connection(reference: Database) -> Iterator[Connection]:
    with reference.connect() as connection:  # closed without commit: rolled back
        yield connection


def link_team(connection: Connection, reference: TeamReference, team_id: int, method: LinkMethod) -> None:
    add_name(connection, reference, team_id, NameMethod.REVIEWED, "test")
    if reference.external_id is not None:
        add_external_id(connection, reference.source, reference.external_id, team_id, method)


def add_team(connection: Connection, name: str, country: str = "ENG") -> int:
    return int(
        connection.execute(
            text("INSERT INTO teams (name, country_code) VALUES (:name, :country) RETURNING id"),
            {"name": name, "country": country},
        ).scalar_one()
    )


def enter(
    connection: Connection,
    team_id: int,
    competition: str,
    year: int,
    availability: str = "reconstructed",
    available_at: datetime | None = None,
) -> None:
    if available_at is None and availability != "unknown":
        available_at = datetime(year, 8, 1, tzinfo=UTC)
    connection.execute(
        text("""
            INSERT INTO season_teams (season_id, team_id, source_id, availability, available_at, availability_basis)
            SELECT s.id, :team, src.id, :availability, :available_at, 'test'
            FROM seasons s JOIN competitions c ON c.id = s.competition_id, data_sources src
            WHERE c.key = :competition AND s.start_year = :year AND src.key = 'openfootball'
        """),
        {
            "team": team_id,
            "availability": availability,
            "available_at": available_at,
            "competition": competition,
            "year": year,
        },
    )


# ---- the reference import ----


def test_the_reference_data_is_loaded(reference: Database) -> None:
    stored = counts(reference)
    assert stored == {
        "data_sources": 7,
        "source_permissions": 35,
        "fixture_events": 0,
        "source_revisions": 0,
        "ingestion_runs": 1,
        "competitions": 6,
        "competition_external_ids": 6,
        "seasons": 36,
        # 30 league stages; Champions League 4 x 5 and 2 x 6
        "stages": 62,
        # leagues: PL, La Liga, Serie A 3 x 6 x 3; Bundesliga 6 x 3; Ligue 1 5 x 3 + 4;
        # Champions League 4 x 3 and 2 x 24
        "stage_outcomes": 54 + 18 + 19 + 12 + 48,
        "teams": 0,
        "team_names": 0,
        "team_external_ids": 0,
        "season_teams": 0,
        # 5 rules per league and group stage, 4 per league phase (no head-to-head), 5 per knockout stage
        "stage_rule_evidence": 60 * 5 + 2 * 4,
        "standings_adjustments": 0,
        "fixture_rulings": 0,
        "stage_groups": 0,
        "fixtures": 0,
        "fixture_schedules": 0,
        "fixture_results": 0,
        "data_issues": 0,
        # managers and grounds come from the Wikidata snapshot
        **dict.fromkeys(
            (
                "managers",
                "manager_external_ids",
                "venues",
                "venue_external_ids",
                "appointments",
                "appointment_versions",
                "venue_details",
                "venue_names",
                "venue_capacities",
                "team_venues",
                "team_venue_versions",
                "home_ground_checks",
                "fixture_venues",
            ),
            0,
        ),
    }
    with reference.connect() as connection:
        assert rows(
            connection,
            """SELECT st.key, st.legs, st.away_goals_rule, st.neutral_venue FROM stages st
               JOIN seasons s ON s.id = st.season_id JOIN competitions c ON c.id = s.competition_id
               WHERE c.key = 'champions-league' AND s.start_year = 2020 ORDER BY st.position""",
        ) == [
            ("group-stage", None, None, None),
            ("round-of-16", 2, True, False),
            ("quarter-finals", 2, True, False),
            ("semi-finals", 2, True, False),
            ("final", 1, False, True),
        ]
        run = rows(connection, "SELECT job, status, inserted, updated, unchanged, error FROM ingestion_runs")
        assert run == [("reference-data", "succeeded", sum(stored.values()) - 1, 0, 0, None)]
        # Formats are assumed known on the first day of the season: never claimed as verified.
        assert rows(connection, "SELECT DISTINCT availability FROM stages") == [("reconstructed",)]


def content(database: Database) -> dict[str, list[tuple[Any, ...]]]:
    with database.connect() as connection:
        return {
            table: rows(connection, f"SELECT xmin::text, t::text FROM {table} t ORDER BY 2")
            for table in CANONICAL_TABLES
            if table != "ingestion_runs"
        }


def test_every_rule_says_how_well_it_is_known(connection: Connection) -> None:
    status = "SELECT status, count(*) FROM stage_rule_evidence GROUP BY 1 ORDER BY 1"
    assert rows(connection, status) == [("assumed", 16), ("official", 272), ("secondary", 20)]
    # Official: the edition that was read, on the organiser's site or an archived copy of it.
    hosts = rows(
        connection,
        """
        SELECT DISTINCT c.key, substring(replace(e.reference_url, 'https://web.archive.org/web/', '')
                                         FROM 'https?://(?:[a-z]+[.])*([a-z]+[.][a-z]+)/')
        FROM stage_rule_evidence e JOIN stages st ON st.id = e.stage_id
        JOIN seasons s ON s.id = st.season_id JOIN competitions c ON c.id = s.competition_id
        WHERE e.status = 'official' AND e.edition IS NOT NULL AND e.checked_on IS NOT NULL ORDER BY 1, 2
        """,
    )
    assert hosts == [
        ("bundesliga", "dfl.de"),
        ("champions-league", "uefa.com"),
        ("la-liga", "rfef.es"),
        ("ligue-1", "lfp.fr"),
        ("premier-league", "premierleague.com"),
        ("premier-league", "pulselive.com"),
        ("serie-a", "figc.it"),
    ]
    # Assumed: only when head-to-head starts to count before a group or season is finished.
    assumed = rows(
        connection,
        """
        SELECT c.key, count(*), min(e.rule), max(e.rule), max(e.reference_url) FROM stage_rule_evidence e
        JOIN stages st ON st.id = e.stage_id JOIN seasons s ON s.id = st.season_id
        JOIN competitions c ON c.id = s.competition_id WHERE e.status = 'assumed' GROUP BY 1 ORDER BY 1
        """,
    )
    timing = ("head_to_head_timing", "head_to_head_timing", None)
    assert assumed == [("champions-league", 4, *timing), ("la-liga", 6, *timing), ("serie-a", 6, *timing)]
    # Every other rule names a neighbouring edition, with a note. Wikipedia is the basis of none.
    [(without,)] = rows(
        connection,
        """SELECT count(*) FROM stage_rule_evidence
           WHERE reference_url LIKE '%wikipedia%' OR (status <> 'official' AND note IS NULL)""",
    )
    assert without == 0


def test_loading_it_again_changes_nothing(reference: Database) -> None:
    before = content(reference)
    result = load_reference(reference, apply=True)
    assert (result.inserted, result.updated, result.changes) == (0, 0, [])
    assert result.unchanged == sum(len(table) for table in before.values())
    assert content(reference) == before  # not even rewritten: every row keeps its transaction id
    assert counts(reference)["ingestion_runs"] == 2


def test_a_dry_run_writes_nothing(database: Database) -> None:
    empty_canonical_tables(database)
    result = load_reference(database, apply=False)
    assert result.inserted > 200
    assert set(counts(database).values()) == {0}


def test_a_changed_value_is_reported_and_corrected(reference: Database) -> None:
    with reference.transaction() as connection:
        connection.execute(text("UPDATE competitions SET name = 'Renamed' WHERE key = 'la-liga'"))
        competition = connection.execute(text("SELECT id FROM competitions WHERE key = 'la-liga'")).scalar_one()
    result = load_reference(reference, apply=True)
    assert result.updated == 1
    assert result.changes == ["competitions (key=la-liga): name 'Renamed' -> 'La Liga'"]
    with reference.connect() as connection:
        assert rows(connection, "SELECT id, name FROM competitions WHERE key = 'la-liga'") == [(competition, "La Liga")]


def test_a_stored_rule_the_reference_data_lacks_stops_the_import(reference: Database) -> None:
    with reference.transaction() as connection:
        connection.execute(
            text("""
                INSERT INTO stage_outcomes (stage_id, season_id, position, outcome)
                SELECT st.id, st.season_id, 10, 'relegated' FROM stages st
                JOIN seasons s ON s.id = st.season_id JOIN competitions c ON c.id = s.competition_id
                WHERE c.key = 'serie-a' AND s.start_year = 2021
            """)
        )
    before = content(reference)
    with pytest.raises(IngestionError, match=r"position \[10\]"):
        load_reference(reference, apply=True)
    assert content(reference) == before
    with reference.connect() as connection:
        failed = rows(connection, "SELECT status, inserted, error FROM ingestion_runs ORDER BY id DESC LIMIT 1")
    assert failed[0][:2] == ("failed", 0)
    assert "never deleted automatically" in failed[0][2]


# ---- imports in general ----


def test_a_failed_import_leaves_only_its_failure_record(reference: Database) -> None:
    before = content(reference)

    def work(connection: Connection, _result: ImportResult) -> None:
        add_team(connection, "Synthetic Town")
        connection.execute(text("INSERT INTO teams (name, country_code) VALUES ('secret value', 'nowhere')"))

    with pytest.raises(IntegrityError):
        run_import(reference, work, source="openfootball", job="test", scope="synthetic", apply=True)
    assert content(reference) == before
    with reference.connect() as connection:
        recorded = rows(connection, "SELECT job, scope, status, error FROM ingestion_runs ORDER BY id DESC LIMIT 1")
    # The constraint is named; the refused row's values are not repeated.
    assert recorded == [
        ("test", "synthetic", "failed", "CheckViolation sqlstate=23514 constraint=teams_country_code_check")
    ]


def test_an_unexpected_error_is_recorded_without_its_text(reference: Database) -> None:
    def work(_connection: Connection, _result: ImportResult) -> None:
        raise ValueError("a value from the file")

    with pytest.raises(ValueError, match="a value"):
        run_import(reference, work, source="openfootball", job="test", scope="synthetic", apply=True)
    with reference.connect() as connection:
        assert rows(connection, "SELECT error FROM ingestion_runs WHERE job = 'test'") == [("Unexpected ValueError",)]


def test_a_failed_dry_run_records_nothing(reference: Database) -> None:
    def work(_connection: Connection, _result: ImportResult) -> None:
        raise IngestionError("not acceptable")

    with pytest.raises(IngestionError):
        run_import(reference, work, source="openfootball", job="test", scope="synthetic", apply=False)
    assert counts(reference)["ingestion_runs"] == 1


def test_an_import_needs_a_registered_source(reference: Database) -> None:
    def work(connection: Connection, _result: ImportResult) -> None:
        add_team(connection, "Synthetic Town")

    with pytest.raises(IngestionError, match="not a registered source"):
        run_import(reference, work, source="somewhere", job="test", scope="synthetic", apply=True)
    assert counts(reference)["teams"] == 0


def test_only_one_import_runs_at_a_time(reference: Database) -> None:
    with reference.transaction() as holder:
        holder.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": INGESTION_LOCK_KEY})
        errors: list[BaseException] = []

        def attempt() -> None:
            try:
                load_reference(reference, apply=False)
            except BaseException as error:
                errors.append(error)

        thread = threading.Thread(target=attempt)
        thread.start()
        thread.join(timeout=30)
    assert [str(error) for error in errors] == ["Another import is running"]


def test_a_competition_number_of_another_source_stops_the_load(reference: Database) -> None:
    with reference.transaction() as connection:
        connection.execute(
            text("INSERT INTO competition_external_ids (source_id, external_id, competition_id)"
                 " SELECT d.id, '1', c.id FROM data_sources d, competitions c"
                 " WHERE d.key = 'football-data-org' AND c.key = 'premier-league'")
        )  # fmt: skip
    with pytest.raises(IngestionError, match=r"competition_external_ids .* holds rows"):
        load_reference(reference, apply=True)


def test_an_import_refuses_a_schema_that_is_not_current(reference: Database) -> None:
    with reference.transaction() as connection:
        connection.execute(text("DROP INDEX season_teams_team_idx"))
    try:
        with pytest.raises(IngestionError, match="not at the latest revision"):
            load_reference(reference, apply=False)
    finally:
        with reference.transaction() as connection:
            connection.execute(text("CREATE INDEX season_teams_team_idx ON season_teams (team_id)"))


@pytest.mark.parametrize("app_env", ["test", "production"])
def test_the_commands_only_run_in_development(app_env: str) -> None:
    settings = Settings.model_construct(app_env=cast(Any, app_env))
    output = io.StringIO()
    assert loader.main(["--apply"], settings=settings, stdout=output) == 1
    assert development.main(["upgrade", "--confirm", "against_the_odds"], settings=settings, stdout=output) == 1
    assert report.main([], settings=settings, stdout=output) == 1
    assert import_openfootball.main(["--files", "x", "--apply"], settings=settings, stdout=output) == 1
    assert output.getvalue().count("only for APP_ENV=development") == 4


# ---- permissions ----


def test_permissions_are_decided_per_operation(connection: Connection) -> None:
    for operation in Operation:
        require_permission(connection, operation, ["openfootball"])
    require_permission(connection, Operation.STORE, ["openligadb"])
    with pytest.raises(SourcePermissionError, match=r"display data from: openligadb \(denied\)"):
        require_permission(connection, Operation.DISPLAY, ["openligadb"])
    require_permission(connection, Operation.COLLECT, ["football-data-org"])
    for operation in (Operation.STORE, Operation.DISPLAY, Operation.DERIVE, Operation.TRAIN):
        with pytest.raises(SourcePermissionError, match=r"football-data-org \(unknown\)"):
            require_permission(connection, operation, ["football-data-org"])


def test_a_combined_value_needs_every_source_to_allow_it(connection: Connection) -> None:
    require_permission(connection, Operation.TRAIN, ["openfootball", "wikidata"])
    with pytest.raises(SourcePermissionError) as refused:
        require_permission(connection, Operation.TRAIN, ["openfootball", "openligadb", "football-data-org"])
    assert str(refused.value) == "Not allowed to train data from: football-data-org (unknown), openligadb (denied)"


def test_missing_permissions_and_sources_are_refused(connection: Connection) -> None:
    connection.execute(text("DELETE FROM source_permissions WHERE operation = 'display'"))
    with pytest.raises(SourcePermissionError, match="not recorded"):
        require_permission(connection, Operation.DISPLAY, ["openfootball"])
    with pytest.raises(SourcePermissionError, match="not registered"):
        require_permission(connection, Operation.DISPLAY, ["somewhere"])
    with pytest.raises(SourcePermissionError, match="without a source"):
        require_permission(connection, Operation.DISPLAY, [])


# ---- identity ----


def test_a_team_is_found_by_identifier_then_by_exact_name(connection: Connection) -> None:
    town = add_team(connection, "Synthetic Town")
    known = TeamReference("wikidata", "ENG", "Synthetic Town F.C.", external_id="Q1")
    assert resolve_team(connection, known) is None
    link_team(connection, known, town, LinkMethod.REVIEWED)
    assert resolve_team(connection, known) == town
    # The identifier decides even when the source renames the club.
    assert resolve_team(connection, TeamReference("wikidata", "ENG", "Town 1899", external_id="Q1")) == town
    # Without an identifier the exact name does, whatever its spacing or accent encoding.
    assert resolve_team(connection, TeamReference("wikidata", "ENG", " Synthetic  Town F.C. ")) == town
    for other in (
        TeamReference("wikidata", "ENG", "Synthetic Town"),  # similar is not the same
        TeamReference("wikidata", "WAL", "Synthetic Town F.C."),  # another country
        TeamReference("openfootball", "ENG", "Synthetic Town F.C."),  # another source's spelling
    ):
        assert resolve_team(connection, other) is None


def test_several_names_and_identifiers_may_mean_one_team(connection: Connection) -> None:
    monaco = add_team(connection, "AS Monaco", "FRA")
    for name, country in (("AS Monaco", "FRA"), ("AS Monaco FC", "FRA"), ("AS Monaco", "MCO")):
        link_team(connection, TeamReference("openfootball", country, name), monaco, LinkMethod.REVIEWED)
        assert resolve_team(connection, TeamReference("openfootball", country, name)) == monaco
    for external_id in ("91", "6601"):
        link_team(connection, TeamReference("openligadb", "FRA", "Monaco", external_id), monaco, LinkMethod.REVIEWED)
    assert rows(connection, "SELECT count(*) FROM team_external_ids") == [(2,)]


def test_linking_twice_changes_nothing_and_never_moves_a_link(connection: Connection) -> None:
    town, city = add_team(connection, "Synthetic Town"), add_team(connection, "Synthetic City")
    reference = TeamReference("wikidata", "ENG", "Synthetic", external_id="Q1")
    link_team(connection, reference, town, LinkMethod.REVIEWED)
    link_team(connection, reference, town, LinkMethod.EXACT_NAME)
    assert rows(connection, "SELECT method FROM team_external_ids") == [("reviewed",)]
    with pytest.raises(IdentityConflictError, match="already belongs to team"):
        link_team(connection, reference, city, LinkMethod.REVIEWED)
    with pytest.raises(IdentityConflictError, match="identifier Q1 already belongs"):
        link_team(connection, TeamReference("wikidata", "ENG", "City", external_id="Q1"), city, LinkMethod.REVIEWED)
    assert resolve_team(connection, reference) == town
    with pytest.raises(IdentityConflictError, match="not a registered source"):
        link_team(connection, TeamReference("somewhere", "ENG", "Synthetic"), town, LinkMethod.REVIEWED)


def test_a_name_and_identifier_of_different_teams_is_a_conflict(connection: Connection) -> None:
    town, city = add_team(connection, "Synthetic Town"), add_team(connection, "Synthetic City")
    link_team(connection, TeamReference("wikidata", "ENG", "Town", external_id="Q1"), town, LinkMethod.REVIEWED)
    link_team(connection, TeamReference("wikidata", "ENG", "City", external_id="Q2"), city, LinkMethod.REVIEWED)
    with pytest.raises(IdentityConflictError, match="identifier Q1 is team"):
        resolve_team(connection, TeamReference("wikidata", "ENG", "City", external_id="Q1"))


# ---- participation and availability ----

LATER = datetime(2026, 12, 1, tzinfo=UTC)


def test_a_team_takes_part_in_several_competitions_and_seasons(connection: Connection) -> None:
    town, city, rovers = (add_team(connection, name) for name in ("Town", "City", "Rovers"))
    for team, year in ((town, 2021), (city, 2021), (town, 2022), (rovers, 2022)):
        enter(connection, team, "premier-league", year)
    enter(connection, town, "champions-league", 2022)
    mode = QueryMode.RECONSTRUCTED
    assert season_team_ids(connection, "premier-league", 2022, as_of=LATER, mode=mode) == {town, rovers}
    assert season_team_ids(connection, "champions-league", 2022, as_of=LATER, mode=mode) == {town}
    change = season_change(connection, "premier-league", 2022, as_of=LATER, mode=mode)
    assert change is not None
    assert change.joined == {rovers}  # promoted
    assert change.left == {city}  # relegated
    # The first stored season has nothing before it: unknown, not twenty promotions.
    assert season_change(connection, "premier-league", 2021, as_of=LATER, mode=mode) is None


def test_a_past_date_sees_only_what_was_available_then(connection: Connection) -> None:
    known_at = datetime(2022, 7, 1, 12, tzinfo=UTC)
    verified, assumed, undated = (add_team(connection, name) for name in ("Verified", "Assumed", "Undated"))
    enter(connection, verified, "la-liga", 2022, "verified", known_at)
    enter(connection, assumed, "la-liga", 2022, "reconstructed", known_at)
    enter(connection, undated, "la-liga", 2022, "unknown")

    def seen(as_of: datetime, mode: QueryMode) -> frozenset[int]:
        return season_team_ids(connection, "la-liga", 2022, as_of=as_of, mode=mode)

    before = known_at - timedelta(microseconds=1)
    assert seen(before, QueryMode.STRICT) == seen(before, QueryMode.RECONSTRUCTED) == frozenset()
    assert seen(known_at, QueryMode.STRICT) == {verified}
    assert seen(known_at, QueryMode.RECONSTRUCTED) == {verified, assumed}
    # An undated fact is never used, however late the question.
    assert undated not in seen(LATER, QueryMode.RECONSTRUCTED)


# ---- constraints ----
# ruff: noqa: S608 - the statements below are built from constants of this module only

SEASON = "(SELECT s.id FROM seasons s JOIN competitions c ON c.id = s.competition_id WHERE c.key = '{}' AND s.start_year = {})"  # noqa: E501
CUP = SEASON.format("champions-league", 2021)
LEAGUE = SEASON.format("premier-league", 2021)
STAGE = "(SELECT id FROM stages WHERE season_id = {} AND key = '{}')"
TABLE_STAGE = (
    "INSERT INTO stages (season_id, key, name, kind, position, team_count, group_count, matches_per_team, points_win, "
    "points_draw, tiebreakers, head_to_head_after_all_meetings, reference_url, availability, available_at, "
    f"availability_basis) VALUES ({LEAGUE}, "
)
TABLE_END = "'https://example.org', 'reconstructed', now(), 'test')"
KNOCKOUT = (
    "INSERT INTO stages (season_id, key, name, kind, position, team_count, legs, away_goals_rule, extra_time, "
    f"penalties, neutral_venue, reference_url, availability, available_at, availability_basis) VALUES ({LEAGUE}, "
)

REFUSED: list[tuple[str, str, str]] = [
    ("source key style", "INSERT INTO data_sources (key, name, homepage_url, licence_name, share_alike, "
     "delete_on_termination, terms_reviewed_on) VALUES ('Bad Key', 'x', 'x', 'x', false, false, now())",
     "data_sources_key_check"),
    ("unknown operation", "UPDATE source_permissions SET operation = 'sell' WHERE operation = 'train'",
     "source_permissions_operation_check"),
    ("unknown decision", "UPDATE source_permissions SET decision = 'maybe'", "source_permissions_decision_check"),
    ("two seasons in one year", "INSERT INTO seasons (competition_id, start_year, end_year) "
     "SELECT competition_id, start_year, end_year FROM seasons LIMIT 1", "seasons_competition_start_year_key"),
    ("season of three years", "UPDATE seasons SET end_year = start_year + 2", "seasons_end_year_check"),
    ("season ends before it starts", "UPDATE seasons SET ends_on = starts_on - 1", "seasons_dates_check"),
    ("league without a country", "UPDATE competitions SET country_code = NULL WHERE key = 'la-liga'",
     "competitions_country_check"),
    ("one identifier, two competitions", "INSERT INTO competition_external_ids SELECT source_id, external_id, "
     "competition_id FROM competition_external_ids LIMIT 1", "competition_external_ids_pkey"),
    ("league without points", TABLE_STAGE + "'x', 'x', 'league', 2, 20, NULL, 38, NULL, NULL, ARRAY['wins'], true, "
     + TABLE_END, "stages_table_rules_check"),
    ("groups without a group count", TABLE_STAGE + "'x', 'x', 'groups', 2, 32, NULL, 6, 3, 1, ARRAY['wins'], true, "
     + TABLE_END, "stages_groups_check"),
    ("groups of unequal size", TABLE_STAGE + "'x', 'x', 'groups', 2, 32, 5, 6, 3, 1, ARRAY['wins'], true, "
     + TABLE_END, "stages_group_count_check"),
    ("half a match", TABLE_STAGE + "'x', 'x', 'league', 2, 19, NULL, 5, 3, 1, ARRAY['wins'], true, " + TABLE_END,
     "stages_matches_per_team_check"),
    ("a draw worth a win", TABLE_STAGE + "'x', 'x', 'league', 2, 20, NULL, 38, 1, 1, ARRAY['wins'], true, "
     + TABLE_END, "stages_points_check"),
    ("unknown tie-breaker", TABLE_STAGE + "'x', 'x', 'league', 2, 20, NULL, 38, 3, 1, ARRAY['coin_toss'], true, "
     + TABLE_END, "stages_tiebreakers_check"),
    ("no tie-breakers", TABLE_STAGE + "'x', 'x', 'league', 2, 20, NULL, 38, 3, 1, ARRAY[]::text[], true, "
     + TABLE_END, "stages_tiebreakers_check"),
    ("a missing tie-breaker", TABLE_STAGE + "'x', 'x', 'league', 2, 20, NULL, 38, 3, 1, ARRAY['wins', NULL], true, "
     + TABLE_END, "stages_tiebreakers_check"),
    ("two first stages", TABLE_STAGE + "'x', 'x', 'league', 1, 20, NULL, 38, 3, 1, ARRAY['wins'], true, " + TABLE_END,
     "stages_season_position_key"),
    ("away goals in a single match", KNOCKOUT + "'x', 'x', 'knockout', 2, 2, 1, true, true, true, true, " + TABLE_END,
     "stages_away_goals_check"),
    ("three legs", KNOCKOUT + "'x', 'x', 'knockout', 2, 2, 3, false, true, true, true, " + TABLE_END,
     "stages_legs_check"),
    ("odd number in a knockout", KNOCKOUT + "'x', 'x', 'knockout', 2, 3, 2, false, true, true, false, " + TABLE_END,
     "stages_knockout_teams_check"),
    ("points in a knockout", "UPDATE stages SET points_win = 3 WHERE kind = 'knockout'", "stages_table_rules_check"),
    ("known but undated", "UPDATE stages SET available_at = NULL", "stages_available_at_check"),
    ("unknown but dated", "UPDATE stages SET availability = 'unknown'", "stages_available_at_check"),
    ("advancing to nowhere", "UPDATE stage_outcomes SET next_stage_id = NULL WHERE outcome = 'advances'",
     "stage_outcomes_next_stage_check"),
    ("advancing into another season", "UPDATE stage_outcomes SET next_stage_id = "
     + STAGE.format(SEASON.format("champions-league", 2022), "final") + " WHERE season_id = " + CUP
     + " AND outcome = 'advances'", "stage_outcomes_next_stage_fkey"),
    ("two outcomes for one position", "INSERT INTO stage_outcomes (stage_id, season_id, position, outcome) "
     "SELECT stage_id, season_id, position, 'relegated' FROM stage_outcomes LIMIT 1", "stage_outcomes_pkey"),
    ("same club twice", "INSERT INTO teams (name, country_code) VALUES ('Town', 'ENG'), ('Town', 'ENG')",
     "teams_country_name_key"),
    ("untrimmed name", "INSERT INTO teams (name, country_code) VALUES (' Town', 'ENG')", "teams_name_check"),
    ("deleting a source in use", "DELETE FROM data_sources WHERE key = 'openfootball'",
     "source_permissions_source_id_fkey"),
    ("deleting a season in use", "DELETE FROM seasons", "stages_season_id_fkey"),
    ("failure without a reason", "UPDATE ingestion_runs SET status = 'failed'", "ingestion_runs_error_check"),
    ("official without a reference", "UPDATE stage_rule_evidence SET status = 'official', reference_url = NULL",
     "stage_rule_evidence_basis_check"),
    ("assumed without a note", "UPDATE stage_rule_evidence SET status = 'assumed', note = NULL",
     "stage_rule_evidence_basis_check"),
    ("a time zone without its basis", "UPDATE competition_external_ids SET time_zone_basis = NULL",
     "competition_external_ids_time_zone_check"),
    ("a shortened checksum", "INSERT INTO source_revisions (source_id, locator, revision, content_sha256, "
     "licence_name, retrieved_at) SELECT id, 'a', 'b', 'abc', 'CC0-1.0', now() FROM data_sources LIMIT 1",
     "source_revisions_content_sha256_check"),
]  # fmt: skip


@pytest.mark.parametrize(("statement", "constraint"), [case[1:] for case in REFUSED], ids=[case[0] for case in REFUSED])
def test_the_database_refuses(connection: Connection, statement: str, constraint: str) -> None:
    with pytest.raises(DBAPIError) as refused:
        connection.exec_driver_sql(statement)
    assert cast(psycopg.Error, refused.value.orig).diag.constraint_name == constraint


def test_a_team_enters_a_season_once(connection: Connection) -> None:
    town = add_team(connection, "Town")
    enter(connection, town, "serie-a", 2023)
    with pytest.raises(IntegrityError, match="season_teams_pkey"):
        enter(connection, town, "serie-a", 2023)


def test_provenance_cannot_name_another_sources_revision(connection: Connection) -> None:
    connection.execute(
        text("""
            INSERT INTO source_revisions (source_id, locator, revision, content_sha256, licence_name, retrieved_at)
            SELECT id, 'file.json', 'abc', repeat('a', 64), licence_name, now() FROM data_sources WHERE key = 'wikidata'
        """)
    )
    enter(connection, add_team(connection, "Town"), "serie-a", 2023)  # recorded as openfootball's
    with pytest.raises(IntegrityError, match="season_teams_source_revision_fkey"):
        connection.execute(text("UPDATE season_teams SET source_revision_id = (SELECT id FROM source_revisions)"))


def test_the_same_revision_of_a_file_cannot_change_content(connection: Connection) -> None:
    insert = text("""
        INSERT INTO source_revisions (source_id, locator, revision, content_sha256, licence_name, retrieved_at)
        SELECT id, 'file.json', 'abc', repeat(:digit, 64), licence_name, now()
        FROM data_sources WHERE key = 'openfootball'
    """)
    connection.execute(insert, {"digit": "a"})
    with pytest.raises(IntegrityError, match="source_revisions_locator_revision_key"):
        connection.execute(insert, {"digit": "b"})


def test_seasons_within_one_calendar_year_and_more_stages_are_possible(connection: Connection) -> None:
    """Formats outside the six competitions: a calendar-year league, and a season that splits."""
    connection.execute(
        text("""
            INSERT INTO seasons (competition_id, start_year, end_year, starts_on)
            SELECT id, 2030, 2030, :starts_on FROM competitions WHERE key = 'la-liga'
        """),
        {"starts_on": date(2030, 3, 1)},
    )
    connection.exec_driver_sql(
        TABLE_STAGE + "'championship-round', 'x', 'league', 2, 6, NULL, 5, 3, 1, ARRAY['wins'], true, " + TABLE_END
    )
