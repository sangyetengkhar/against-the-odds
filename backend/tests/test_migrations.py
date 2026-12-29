"""Alembic migrations and the adoption of databases created by schema.sql (Stage 6).

Every database test runs on the protected test database. Most work inside one transaction that
starts by dropping the application tables and is always rolled back (`scratch`), so the shared
test database is left exactly as the session reset built it: PostgreSQL's DDL is transactional.
The tests that need real commits (a failed revision, simultaneous upgrades) open their own
protected lifecycle (standalone_database) and run before the shared one, which resets afterwards.
"""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, cast

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from database_lifecycle import ProtectedTestDatabase, apply_schema_sql
from express_parity import start_protected_lifecycle
from sqlalchemy import Connection, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from write_catalog_snapshot import read_snapshots

from app.config import Settings
from app.db import migrations
from app.db.engine import Database
from app.db.migrations import BASELINE, SchemaError, SchemaState
from app.matches.repository import UPSERT_MATCH

BACKEND = Path(__file__).resolve().parents[1]
MIGRATIONS = BACKEND / "migrations"
HEAD = migrations.head_revision()
BASELINE_FILE = MIGRATIONS / "versions" / "20261218_0001_baseline.py"
# The baseline is immutable: existing databases are stamped with it on the strength of its
# snapshot. Never update this hash; change the schema with a new revision.
BASELINE_SHA256 = "ea71698b246b1a920123217346da276a03f2bfc8cdeb425eedc75a068d1ac407"
# database/schema.sql as first committed (c2777b3, before multi-provider support): a database
# created then was upgraded in place by every later deploy's schema.sql.
INITIAL_SCHEMA = Path(__file__).parent / "migrations_support" / "schema_c2777b3.sql"


# ---- helpers ----


@pytest.fixture
def lifecycle(test_database: ProtectedTestDatabase, database: Database) -> ProtectedTestDatabase:
    """The shared protected lifecycle; requesting `database` checks the lock around each test."""
    return test_database


@contextmanager
def scratch(lifecycle: ProtectedTestDatabase) -> Iterator[Connection]:
    """A transaction on the test database, without the application tables, always rolled back."""
    with lifecycle.database.connect() as connection:
        transaction = connection.begin()
        try:
            lifecycle.verify_before_destructive_setup(connection)
            lifecycle.drop_application_tables(connection)
            yield connection
        finally:
            transaction.rollback()


def run_sql(connection: Connection, sql: str) -> None:
    connection.execution_options(no_parameters=True).exec_driver_sql(sql)


def build(connection: Connection, how: str) -> None:
    if how == "schema.sql":
        apply_schema_sql(connection)
    elif how == "migrations":
        migrations.upgrade(connection)
    elif how != "empty":
        raise ValueError(how)


def version_rows(connection: Connection) -> list[str] | None:
    if connection.execute(text("SELECT to_regclass('public.alembic_version')")).scalar_one() is None:
        return None
    return [row[0] for row in connection.execute(text("SELECT version_num FROM alembic_version ORDER BY 1"))]


def fingerprint(connection: Connection) -> dict[str, Any]:
    """Every row of the application tables and the state of their id sequences."""
    result: dict[str, Any] = {}
    for table in migrations.APPLICATION_TABLES:
        rows = connection.execute(
            text(f"SELECT count(*), md5(coalesce(string_agg(t::text, '|' ORDER BY id), '')) FROM {table} t")  # noqa: S608 - constant names
        ).one()
        sequence = connection.execute(text(f"SELECT last_value, is_called FROM {table}_id_seq")).one()  # noqa: S608
        result[table] = (rows[0], rows[1], sequence[0], sequence[1])
    return result


def state(connection: Connection) -> dict[str, Any]:
    """Everything a refused or failed migration must leave unchanged."""
    return {"catalog": migrations.read_catalog(connection), "versions": version_rows(connection)}


V1_ROWS = """
    INSERT INTO users (name, email, password_hash) VALUES
      ('Ada Synthetic', 'ada@example.com', '$2b$12$syntheticsyntheticsyntheticsyntheticsyntheticsynthe'),
      ('Bo Synthetic', 'Bo@Example.com', '$2b$12$syntheticsyntheticsyntheticsyntheticsyntheticsynthe'),
      ('Cy Synthetic', 'cy@example.com', '$2b$12$syntheticsyntheticsyntheticsyntheticsyntheticsynthe');
    DELETE FROM users WHERE email = 'ada@example.com';  -- a gap: ids are never reused
    INSERT INTO matches (provider, external_match_id, league_id, season, competition, round, venue,
      home_team_id, home_team, away_team_id, away_team, kickoff_at, status, home_score, away_score) VALUES
      ('football-data', 610001, 2021, 2026, 'Premier League', 'Matchweek 1', 'Ground A',
       71, 'Synthetic Athletic', 72, 'Example Rovers', '2026-08-21T15:00:00Z', 'FT', 2, 1),
      ('football-data', 610002, 2021, 2026, 'Premier League', 'Matchweek 2', NULL,
       72, 'Example Rovers', 71, 'Synthetic Athletic', '2026-08-28T15:00:00Z', 'NS', NULL, NULL),
      ('api-football', 610001, 39, 2024, 'Premier League', NULL, NULL,
       33, 'Old A', 34, 'Old B', '2024-08-16T19:00:00Z', 'FT', 0, 0),
      ('fixtures', 900001, 9999, 2026, 'Development League (sample data)', 'Matchweek 1', NULL,
       9001, 'Northbridge FC', 9002, 'Ashford Rovers', '2026-08-15T12:00:00Z', 'NS', NULL, NULL);
    INSERT INTO predictions (user_id, match_id, predicted_outcome, predicted_home_score, predicted_away_score)
      SELECT u.id, m.id, 'HOME', 2, 1 FROM users u, matches m
      WHERE u.email = 'cy@example.com' AND m.external_match_id = 610001 AND m.provider = 'football-data';
    INSERT INTO predictions (user_id, match_id, predicted_outcome)
      SELECT u.id, m.id, 'DRAW' FROM users u, matches m WHERE m.external_match_id = 610002;
"""


# ---- structure (no database) ----


def test_the_baseline_revision_is_immutable() -> None:
    assert hashlib.sha256(BASELINE_FILE.read_bytes()).hexdigest() == BASELINE_SHA256, (
        "the baseline revision changed: restore it and add a new revision instead"
    )


def test_the_revisions_form_one_line_from_the_baseline_and_each_has_a_snapshot() -> None:
    script = ScriptDirectory.from_config(migrations.alembic_config())
    assert len(script.get_heads()) == 1
    assert script.get_bases() == [BASELINE]
    for revision in script.walk_revisions():
        snapshot = json.loads((MIGRATIONS / "catalog" / f"{revision.revision}.json").read_text(encoding="utf-8"))
        assert "Never edit by hand" in snapshot["description"]
        assert set(snapshot) == {"description", "tables", "otherRelations", "constraints", "indexes", "sequences"} | {
            "triggers",
            "functions",
            "types",
        }


def test_the_configuration_names_no_database() -> None:
    ini = (BACKEND / "alembic.ini").read_text(encoding="utf-8")
    assert "sqlalchemy.url" not in ini
    source = (BACKEND / "app" / "db" / "migrations.py").read_text(encoding="utf-8")
    for forbidden in ("app.config", "create_engine", "create_database_engine", "os.environ", "Settings"):
        assert forbidden not in source, forbidden


def copy_migrations(destination: Path) -> Path:
    """A copy of alembic.ini and the migrations folder, so tests may add revisions to it."""
    shutil.copy(BACKEND / "alembic.ini", destination / "alembic.ini")
    shutil.copytree(MIGRATIONS, destination / "migrations", ignore=shutil.ignore_patterns("__pycache__"))
    return destination


@pytest.mark.parametrize(
    "arguments",
    [
        ["upgrade", "head"],
        ["downgrade", "base"],
        ["stamp", "head"],
        ["current"],
        ["check"],
        ["upgrade", "head", "--sql"],
        ["revision", "--autogenerate", "-m", "anything"],
    ],
    ids=lambda arguments: " ".join(arguments),
)
def test_the_alembic_command_line_cannot_reach_a_database(tmp_path: Path, arguments: list[str]) -> None:
    folder = copy_migrations(tmp_path)
    before = sorted(path.name for path in (folder / "migrations" / "versions").iterdir())
    # Even with database URLs in the environment, env.py connects to nothing.
    environment = {**os.environ, "DATABASE_URL": "postgresql://synthetic:synthetic@localhost:5433/synthetic"}
    completed = subprocess.run(
        [sys.executable, "-m", "alembic", "-c", str(folder / "alembic.ini"), *arguments],
        cwd=folder,
        env=environment,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert completed.returncode != 0
    assert "MigrationTargetError" in completed.stderr
    assert "synthetic" not in completed.stderr
    after = sorted(path.name for path in (folder / "migrations" / "versions").iterdir() if path.name != "__pycache__")
    assert after == before  # autogenerate wrote nothing


def test_catalog_differences_are_described() -> None:
    expected: dict[str, Any] = {
        "tables": {
            "users": {
                "rowSecurity": False,
                "columns": {"id": {"type": "integer", "notNull": True}, "email": {"type": "text", "notNull": True}},
            },
            "matches": {"rowSecurity": False, "columns": {}},
        },
        "otherRelations": {},
        "constraints": {"users.users_pkey": "PRIMARY KEY (id)"},
        "indexes": {"users_pkey": "CREATE UNIQUE INDEX users_pkey ON public.users USING btree (id)"},
        "sequences": {"users_id_seq": {"increment": 1}},
        "triggers": [],
        "functions": [],
        "types": [],
    }
    actual = json.loads(json.dumps(expected))
    del actual["tables"]["matches"]
    actual["tables"]["notes"] = {"rowSecurity": False, "columns": {}}
    actual["tables"]["users"]["rowSecurity"] = True
    actual["tables"]["users"]["columns"]["email"]["notNull"] = False
    actual["tables"]["users"]["columns"]["nickname"] = {"type": "text", "notNull": False}
    actual["constraints"] = {}
    actual["indexes"]["users_pkey"] = "CREATE INDEX users_pkey ON public.users USING btree (id)"
    actual["sequences"]["users_id_seq"]["increment"] = 2
    actual["triggers"] = ["users.touch"]
    actual["otherRelations"] = {"recent": "v"}

    assert migrations.compare_catalogs(expected, actual) == [
        "missing table matches",
        "unexpected table notes",
        "table users: row security is True, expected False",
        "unexpected column of users: nickname",
        "column users.email: notNull is False, expected True",
        "unexpected relation recent",
        "missing constraint users.users_pkey",
        "index users_pkey is 'CREATE INDEX users_pkey ON public.users USING btree (id)', "
        "expected 'CREATE UNIQUE INDEX users_pkey ON public.users USING btree (id)'",
        "sequence users_id_seq is {'increment': 2}, expected {'increment': 1}",
        "unexpected trigger users.touch",
    ]
    assert migrations.compare_catalogs(expected, json.loads(json.dumps(expected))) == []


# ---- building and adopting (database, rolled back) ----


@pytest.mark.database
def test_the_catalog_snapshots_are_current(lifecycle: ProtectedTestDatabase) -> None:
    config = migrations.alembic_config()
    snapshots = read_snapshots(lifecycle)
    assert set(snapshots) == migrations.known_revisions(config)
    for revision, catalog in snapshots.items():
        assert migrations.catalog_snapshot(revision, config) == catalog, (
            f"{revision}: run tests/write_catalog_snapshot.py and review the change"
        )


@pytest.mark.database
def test_an_empty_database_is_built_by_the_migrations(lifecycle: ProtectedTestDatabase) -> None:
    with scratch(lifecycle) as connection:
        assert migrations.inspect_schema(connection).state is SchemaState.EMPTY
        report = migrations.upgrade(connection)
        assert (report.state, report.revision, report.problems) == (SchemaState.MANAGED, HEAD, ())
        assert version_rows(connection) == [HEAD]
        assert migrations.read_catalog(connection) == migrations.catalog_snapshot(HEAD, migrations.alembic_config())
        # New sequences start at 1.
        assert fingerprint(connection)["users"] == (0, "d41d8cd98f00b204e9800998ecf8427e", 1, False)


@pytest.mark.database
def test_schema_sql_creates_exactly_the_baseline(lifecycle: ProtectedTestDatabase) -> None:
    with scratch(lifecycle) as connection:
        apply_schema_sql(connection)
        apply_schema_sql(connection)  # schema.sql runs on every V1 deploy
        snapshot = migrations.catalog_snapshot(BASELINE, migrations.alembic_config())
        assert snapshot is not None
        assert migrations.compare_catalogs(snapshot, migrations.read_catalog(connection)) == []
        assert migrations.inspect_schema(connection) == migrations.SchemaReport(SchemaState.UNMANAGED)


RULE_CHECKS: list[tuple[str, str, tuple[str, str | None]]] = [
    ("short name", "INSERT INTO users (name, email, password_hash) VALUES (' a ', 'x@example.com', 'h')",
     ("23514", "users_name_check")),
    ("email in other case", "INSERT INTO users (name, email, password_hash) VALUES ('Dup', 'BO@example.COM', 'h')",
     ("23505", "users_email_lower_key")),
    ("same teams", "INSERT INTO matches (provider, external_match_id, league_id, season, competition, home_team_id, "
     "home_team, away_team_id, away_team, kickoff_at, status) VALUES ('fixtures', 1, 1, 2026, 'X', 5, 'A', 5, 'A', "
     "NOW(), 'NS')", ("23514", "matches_check")),
    ("negative score", "UPDATE matches SET home_score = -1 WHERE external_match_id = 610002",
     ("23514", "matches_home_score_check")),
    ("unknown provider", "INSERT INTO matches (provider, external_match_id, league_id, season, competition, "
     "home_team_id, home_team, away_team_id, away_team, kickoff_at, status) VALUES ('made-up', 1, 1, 2026, 'X', 1, "
     "'A', 2, 'B', NOW(), 'NS')", ("23514", "matches_provider_check")),
    ("same external id", "INSERT INTO matches (provider, external_match_id, league_id, season, competition, "
     "home_team_id, home_team, away_team_id, away_team, kickoff_at, status) VALUES ('football-data', 610001, 1, "
     "2026, 'X', 1, 'A', 2, 'B', NOW(), 'NS')", ("23505", "matches_provider_external_id_key")),
    ("other provider, same external id", "INSERT INTO matches (provider, external_match_id, league_id, season, "
     "competition, home_team_id, home_team, away_team_id, away_team, kickoff_at, status) VALUES ('fixtures', 610001, "
     "1, 2026, 'X', 1, 'A', 2, 'B', NOW(), 'NS')", ("accepted", None)),
    ("unknown outcome", "UPDATE predictions SET predicted_outcome = 'WIN'",
     ("23514", "predictions_predicted_outcome_check")),
    ("score over 20", "UPDATE predictions SET predicted_home_score = 21, predicted_away_score = 0 WHERE "
     "predicted_outcome = 'HOME'", ("23514", "predictions_predicted_home_score_check")),
    ("one score", "UPDATE predictions SET predicted_home_score = NULL WHERE predicted_outcome = 'HOME'",
     ("23514", "predictions_score_pair_check")),
    ("score against outcome", "UPDATE predictions SET predicted_home_score = 0, predicted_away_score = 1 WHERE "
     "predicted_outcome = 'HOME'", ("23514", "predictions_score_matches_outcome_check")),
    ("second prediction", "INSERT INTO predictions (user_id, match_id, predicted_outcome) SELECT user_id, match_id, "
     "'AWAY' FROM predictions LIMIT 1", ("23505", "predictions_user_match_key")),
    ("unknown user", "INSERT INTO predictions (user_id, match_id, predicted_outcome) SELECT 999999, id, 'HOME' FROM "
     "matches LIMIT 1", ("23503", "predictions_user_id_fkey")),
    ("unknown match", "INSERT INTO predictions (user_id, match_id, predicted_outcome) SELECT id, 999999, 'HOME' FROM "
     "users LIMIT 1", ("23503", "predictions_match_id_fkey")),
]  # fmt: skip


def enforce_rules(connection: Connection) -> dict[str, Any]:
    run_sql(connection, V1_ROWS)
    results: dict[str, Any] = {}
    for name, statement, _expected in RULE_CHECKS:
        savepoint = connection.begin_nested()
        try:
            connection.exec_driver_sql(statement)
            results[name] = ("accepted", None)
        except IntegrityError as error:
            original = cast(psycopg.Error, error.orig)
            results[name] = (original.sqlstate, original.diag.constraint_name)
        savepoint.rollback()
    # Deleting a user or a match removes its predictions; new ids continue after the highest.
    savepoint = connection.begin_nested()
    connection.execute(text("DELETE FROM users WHERE email = 'cy@example.com'"))
    connection.execute(text("DELETE FROM matches WHERE external_match_id = 610002"))
    results["predictions left after deletes"] = connection.execute(text("SELECT count(*) FROM predictions")).scalar()
    savepoint.rollback()
    results["next user id"] = connection.execute(
        text("INSERT INTO users (name, email, password_hash) VALUES ('Dee', 'dee@example.com', 'h') RETURNING id")
    ).scalar()
    return results


@pytest.mark.database
def test_the_migrations_and_schema_sql_enforce_the_same_rules(lifecycle: ProtectedTestDatabase) -> None:
    observed = {}
    for how in ("schema.sql", "migrations"):
        with scratch(lifecycle) as connection:
            build(connection, how)
            observed[how] = enforce_rules(connection)
    assert observed["migrations"] == observed["schema.sql"]
    for name, _statement, expected in RULE_CHECKS:
        assert observed["migrations"][name] == expected, name
    assert observed["migrations"]["predictions left after deletes"] == 0
    # Ids 1-3 used (1 deleted); the two refused user inserts still used up 4 and 5.
    assert observed["migrations"]["next user id"] == 6


@pytest.mark.database
def test_a_v1_database_is_adopted_with_its_data_unchanged(lifecycle: ProtectedTestDatabase) -> None:
    with scratch(lifecycle) as connection:
        apply_schema_sql(connection)
        run_sql(connection, V1_ROWS)
        before = fingerprint(connection)
        assert before["users"][0] == 2
        assert before["predictions"][0] == 3

        report = migrations.upgrade(connection, adopt=True)

        assert (report.state, report.revision) == (SchemaState.MANAGED, HEAD)
        assert version_rows(connection) == [HEAD]
        assert fingerprint(connection) == before  # rows and sequences exactly as they were
        new_id = connection.execute(
            text("INSERT INTO users (name, email, password_hash) VALUES ('Eve', 'eve@example.com', 'h') RETURNING id")
        ).scalar()
        assert new_id == 4


@pytest.mark.database
def test_a_v1_database_is_adopted_only_when_asked(lifecycle: ProtectedTestDatabase) -> None:
    with scratch(lifecycle) as connection:
        apply_schema_sql(connection)
        run_sql(connection, V1_ROWS)
        before = state(connection) | {"rows": fingerprint(connection)}
        with pytest.raises(SchemaError, match="adopt it explicitly") as refused:
            migrations.upgrade(connection)
        assert refused.value.report.state is SchemaState.UNMANAGED
        assert state(connection) | {"rows": fingerprint(connection)} == before


@pytest.mark.database
def test_a_database_created_before_multi_provider_support_is_adopted(lifecycle: ProtectedTestDatabase) -> None:
    """The real V1 history: the first schema.sql, its rows, then the current schema.sql's in-place upgrade."""
    with scratch(lifecycle) as connection:
        apply_schema_sql(connection, INITIAL_SCHEMA)
        run_sql(
            connection,
            """
            INSERT INTO users (name, email, password_hash) VALUES ('Old Synthetic', 'old@example.com', 'h');
            INSERT INTO matches (id, external_match_id, league_id, season, competition, home_team_id, home_team,
              away_team_id, away_team, kickoff_at, status, home_score, away_score) VALUES
              (7, 1208021, 39, 2024, 'Premier League', 33, 'A', 34, 'B', '2024-08-16T19:00:00Z', 'FT', 1, 0),
              (8, 900000, 9999, 2026, 'Development League (sample data)', 9001, 'C', 9002, 'D',
               '2026-08-15T12:00:00Z', 'NS', NULL, NULL);
            SELECT setval('matches_id_seq', 8);
            INSERT INTO predictions (user_id, match_id, predicted_outcome, predicted_home_score, predicted_away_score)
              VALUES (1, 7, 'HOME', 1, 0);
            """,
        )
        apply_schema_sql(connection)  # what the next deploy ran
        apply_schema_sql(connection)
        assert migrations.inspect_schema(connection).state is SchemaState.UNMANAGED
        before = fingerprint(connection)

        migrations.upgrade(connection, adopt=True)

        assert version_rows(connection) == [HEAD]
        assert fingerprint(connection) == before
        providers = connection.execute(text("SELECT id, provider FROM matches ORDER BY id")).all()
        assert [tuple(row) for row in providers] == [(7, "api-football"), (8, "fixtures")]


@pytest.mark.database
def test_the_schema_sql_upgrade_from_the_single_provider_version(lifecycle: ProtectedTestDatabase) -> None:
    """Port of Express's footballService.test.js "schema upgrade from the single-provider version".

    Its simplified old tables lack several constraints, so after schema.sql has upgraded them
    the database is also checked to be refused by adoption, unchanged.
    """
    with scratch(lifecycle) as connection:
        run_sql(
            connection,
            """
            CREATE TABLE users (id SERIAL PRIMARY KEY, name VARCHAR(60) NOT NULL, email VARCHAR(255) NOT NULL, password_hash VARCHAR(255) NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW());
            CREATE TABLE matches (
              id SERIAL PRIMARY KEY, external_match_id INTEGER NOT NULL UNIQUE, league_id INTEGER NOT NULL, season INTEGER NOT NULL,
              competition VARCHAR(120) NOT NULL, competition_logo TEXT, round VARCHAR(80), venue VARCHAR(160),
              home_team_id INTEGER NOT NULL, home_team VARCHAR(120) NOT NULL, home_team_logo TEXT,
              away_team_id INTEGER NOT NULL, away_team VARCHAR(120) NOT NULL, away_team_logo TEXT,
              kickoff_at TIMESTAMPTZ NOT NULL, status VARCHAR(10) NOT NULL, home_score SMALLINT, away_score SMALLINT,
              updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), CHECK (home_team_id <> away_team_id));
            CREATE INDEX matches_league_season_kickoff_idx ON matches (league_id, season, kickoff_at);
            INSERT INTO users (name, email, password_hash) VALUES ('Old User', 'old@example.com', 'x');
            INSERT INTO matches (id, external_match_id, league_id, season, competition, home_team_id, home_team, away_team_id, away_team, kickoff_at, status)
            VALUES (7, 1208021, 39, 2024, 'Premier League', 33, 'A', 34, 'B', '2024-08-16T19:00:00Z', 'FT'),
                   (8, 900000, 9999, 2026, 'Development League (sample data)', 9001, 'C', 9002, 'D', '2026-08-15T12:00:00Z', 'NS');
            SELECT setval('matches_id_seq', 8);
            CREATE TABLE predictions (id SERIAL PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users (id) ON DELETE CASCADE,
              match_id INTEGER NOT NULL REFERENCES matches (id) ON DELETE CASCADE, predicted_outcome VARCHAR(4) NOT NULL,
              predicted_home_score SMALLINT, predicted_away_score SMALLINT, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW());
            INSERT INTO predictions (user_id, match_id, predicted_outcome) VALUES (1, 7, 'HOME');
            """,  # noqa: E501 - Express's statements, unchanged
        )

        apply_schema_sql(connection)
        apply_schema_sql(connection)  # running it twice must be harmless

        matches = connection.execute(text("SELECT id, provider FROM matches ORDER BY id")).all()
        assert [tuple(row) for row in matches] == [(7, "api-football"), (8, "fixtures")]
        assert connection.execute(text("SELECT match_id FROM predictions")).scalars().all() == [7]
        # The old global unique key is gone: another provider may now reuse the same external id.
        connection.execute(
            UPSERT_MATCH,
            {
                "provider": "football-data", "externalMatchId": 1208021, "leagueId": 2021, "season": 2026,
                "competition": "Premier League", "competitionLogo": None, "round": "Matchweek 3", "venue": None,
                "homeTeamId": 57, "homeTeam": "Synthetic Home", "homeTeamLogo": None, "awayTeamId": 61,
                "awayTeam": "Synthetic Away", "awayTeamLogo": None, "kickoffAt": "2026-09-01T15:00:00Z",
                "status": "NS", "homeScore": None, "awayScore": None,
            },
        )  # fmt: skip
        same = connection.execute(text("SELECT count(*) FROM matches WHERE external_match_id = 1208021")).scalar()
        assert same == 2
        # Unknown provider names are rejected by the database.
        savepoint = connection.begin_nested()
        with pytest.raises(IntegrityError, match="matches_provider_check"):
            connection.exec_driver_sql(
                "INSERT INTO matches (provider, external_match_id, league_id, season, competition, home_team_id, "
                "home_team, away_team_id, away_team, kickoff_at, status) "
                "VALUES ('made-up', 1, 1, 2026, 'X', 1, 'A', 2, 'B', NOW(), 'NS')"
            )
        savepoint.rollback()

        # Not the schema the baseline describes: adoption refuses it and changes nothing.
        before = state(connection) | {"rows": fingerprint(connection)}
        report = migrations.inspect_schema(connection)
        assert report.state is SchemaState.INCOMPATIBLE
        for missing in ("users.users_name_check", "predictions.predictions_user_match_key"):
            assert f"missing constraint {missing}" in report.problems
        with pytest.raises(SchemaError, match="not one these migrations can manage"):
            migrations.upgrade(connection, adopt=True)
        assert state(connection) | {"rows": fingerprint(connection)} == before


@pytest.mark.database
def test_a_database_at_the_baseline_is_upgraded_with_its_data_unchanged(lifecycle: ProtectedTestDatabase) -> None:
    """The state production has been in since the v2.0.0 release: adopted, at the baseline."""
    with scratch(lifecycle) as connection:
        migrations.run_alembic(connection, lambda config: command.upgrade(config, BASELINE))
        run_sql(connection, V1_ROWS)
        at_baseline = migrations.inspect_schema(connection)
        assert (at_baseline.state, at_baseline.revision) == (SchemaState.MANAGED, BASELINE)
        before = fingerprint(connection)

        assert migrations.upgrade(connection).revision == HEAD

        assert fingerprint(connection) == before
        baseline = migrations.catalog_snapshot(BASELINE, migrations.alembic_config())
        assert baseline is not None
        upgraded = migrations.read_catalog(connection)
        for table in migrations.APPLICATION_TABLES:  # nothing about the existing tables changed
            assert upgraded["tables"][table] == baseline["tables"][table]
        for kind in ("constraints", "indexes", "sequences"):
            assert {name: upgraded[kind][name] for name in baseline[kind]} == baseline[kind]


@pytest.mark.database
def test_the_listed_tables_are_the_ones_the_migrations_create(lifecycle: ProtectedTestDatabase) -> None:
    """The test reset and the release command's row counts rely on this list."""
    with scratch(lifecycle) as connection:
        migrations.upgrade(connection)
        assert set(migrations.read_catalog(connection)["tables"]) == set(migrations.MANAGED_TABLES)


@pytest.mark.database
def test_the_canonical_constraints_survive_a_dump_and_restore(lifecycle: ProtectedTestDatabase) -> None:
    """pg_restore re-creates constraints from PostgreSQL's own definitions. Those of the baseline's
    VARCHAR columns come back worded differently (issue 15); the canonical tables' must not."""
    with scratch(lifecycle) as connection:
        migrations.upgrade(connection)
        before = migrations.read_catalog(connection)["constraints"]
        for full_name, definition in before.items():
            table, name = full_name.split(".")
            if table in migrations.CANONICAL_TABLES and definition.startswith("CHECK"):
                run_sql(connection, f"ALTER TABLE {table} DROP CONSTRAINT {name}")
                run_sql(connection, f"ALTER TABLE {table} ADD CONSTRAINT {name} {definition}")
        assert migrations.read_catalog(connection)["constraints"] == before


INCOMPATIBLE = [
    ("missing table", "schema.sql", "DROP TABLE predictions", "missing table predictions"),
    ("only users", "schema.sql", "DROP TABLE predictions, matches", "missing table matches"),
    ("missing index", "schema.sql", "DROP INDEX matches_home_team_idx", "missing index matches_home_team_idx"),
    ("extra column", "schema.sql", "ALTER TABLE users ADD COLUMN nickname TEXT",
     "unexpected column of users: nickname"),
    ("changed type", "schema.sql", "ALTER TABLE matches ALTER COLUMN venue TYPE VARCHAR(200)",
     "column matches.venue: type is 'character varying(200)'"),
    ("missing check", "schema.sql", "ALTER TABLE predictions DROP CONSTRAINT predictions_score_pair_check",
     "missing constraint predictions.predictions_score_pair_check"),
    ("changed check", "schema.sql", "ALTER TABLE matches DROP CONSTRAINT matches_provider_check; ALTER TABLE matches "
     "ADD CONSTRAINT matches_provider_check CHECK (provider IN ('football-data', 'fixtures'))",
     "constraint matches.matches_provider_check is"),
    ("dropped default", "schema.sql", "ALTER TABLE users ALTER COLUMN created_at DROP DEFAULT",
     "column users.created_at: default is None"),
    ("nullable column", "schema.sql", "ALTER TABLE users ALTER COLUMN email DROP NOT NULL",
     "column users.email: notNull is False"),
    ("extra table", "schema.sql", "CREATE TABLE notes (id INTEGER)", "unexpected table notes"),
    ("extra view", "schema.sql", "CREATE VIEW recent_matches AS SELECT id FROM matches",
     "unexpected relation recent_matches"),
    ("extra trigger", "schema.sql", "CREATE FUNCTION touch() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RETURN NEW; "
     "END $$; CREATE TRIGGER users_touch BEFORE UPDATE ON users FOR EACH ROW EXECUTE FUNCTION touch()",
     "unexpected trigger users.users_touch"),
    ("extra type", "schema.sql", "CREATE TYPE mood AS ENUM ('ok')", "unexpected type mood"),
    ("row security", "schema.sql", "ALTER TABLE users ENABLE ROW LEVEL SECURITY",
     "table users: row security is True, expected False"),
    ("changed sequence", "schema.sql", "ALTER SEQUENCE users_id_seq INCREMENT BY 2", "sequence users_id_seq is"),
    ("other objects only", "empty", "CREATE TABLE notes (id INTEGER)",
     "none of the application tables exist, but other objects do"),
    ("unknown revision", "migrations", "UPDATE alembic_version SET version_num = '9999_future'",
     "unknown revision '9999_future'"),
    ("two revisions", "migrations", "INSERT INTO alembic_version VALUES ('0002_other')",
     "alembic_version holds 2 rows, expected 1"),
    ("emptied version table", "migrations", "DELETE FROM alembic_version", "alembic_version holds 0 rows, expected 1"),
    ("version without tables", "migrations", "DROP TABLE predictions, matches, users",
     "none of the application tables exist, but other objects do"),
    ("managed but changed", "migrations", "DROP INDEX predictions_user_idx", "missing index predictions_user_idx"),
]  # fmt: skip


@pytest.mark.database
@pytest.mark.parametrize(
    ("how", "change", "problem"), [case[1:] for case in INCOMPATIBLE], ids=[c[0] for c in INCOMPATIBLE]
)
def test_an_incompatible_database_is_refused_unchanged(
    lifecycle: ProtectedTestDatabase, how: str, change: str, problem: str
) -> None:
    with scratch(lifecycle) as connection:
        build(connection, how)
        run_sql(connection, change)
        before = state(connection)

        report = migrations.inspect_schema(connection)
        assert report.state is SchemaState.INCOMPATIBLE
        assert any(found.startswith(problem) for found in report.problems), report.problems
        for adopt in (False, True):
            with pytest.raises(SchemaError, match="not one these migrations can manage") as refused:
                migrations.upgrade(connection, adopt=adopt)
            assert problem in str(refused.value)  # the error lists what to look at
        assert state(connection) == before


@pytest.mark.database
def test_repeated_upgrades_change_nothing(lifecycle: ProtectedTestDatabase) -> None:
    with scratch(lifecycle) as connection:
        migrations.upgrade(connection)
        run_sql(connection, V1_ROWS)
        before = state(connection) | {"rows": fingerprint(connection)}
        for adopt in (False, True, False):
            report = migrations.upgrade(connection, adopt=adopt)
            assert (report.state, report.revision) == (SchemaState.MANAGED, HEAD)
        assert state(connection) | {"rows": fingerprint(connection)} == before


@pytest.mark.database
def test_downgrade_to_base_removes_everything_on_a_disposable_database(lifecycle: ProtectedTestDatabase) -> None:
    """Destructive: downgrade() drops the tables and their rows. Only ever on a disposable database."""
    with scratch(lifecycle) as connection:
        migrations.upgrade(connection)
        run_sql(connection, V1_ROWS)
        migrations.run_alembic(connection, lambda config: command.downgrade(config, "base"))
        assert migrations.inspect_schema(connection).state is SchemaState.EMPTY
        assert version_rows(connection) == []  # Alembic keeps its empty table
        assert migrations.upgrade(connection).state is SchemaState.MANAGED
        assert fingerprint(connection)["users"][0] == 0


# ---- real commits (own lifecycle) ----


def write_revision(folder: Path, revision: str, statements: list[str]) -> None:
    body = "".join(f"    op.execute({statement!r})\n" for statement in statements)
    source = (
        "from alembic import op\n\n"
        f"revision = {revision!r}\ndown_revision = {HEAD!r}\nbranch_labels = None\ndepends_on = None\n\n\n"
        f"def upgrade() -> None:\n{body}\n\ndef downgrade() -> None:\n    raise NotImplementedError\n"
    )
    (folder / "migrations" / "versions" / f"{revision}.py").write_text(source, encoding="utf-8")


def scripts_with(tmp_path: Path, name: str, revision: str, statements: list[str]) -> Config:
    folder = tmp_path / name
    folder.mkdir()
    copy_migrations(folder)
    write_revision(folder, revision, statements)
    return Config(str(folder / "alembic.ini"))


def committed_state(database: Database, config: Config) -> dict[str, Any]:
    with database.connect() as connection:
        report = migrations.inspect_schema(connection, config)
        return state(connection) | {"rows": fingerprint(connection), "report": (report.state, report.revision)}


@contextmanager
def own_lifecycle(settings: Settings) -> Iterator[ProtectedTestDatabase]:
    lifecycle = start_protected_lifecycle(settings)
    try:
        yield lifecycle
    finally:
        lifecycle.stop()


def migrate(lifecycle: ProtectedTestDatabase, *, config: Config | None = None, adopt: bool = False) -> None:
    with lifecycle.database.transaction() as connection:
        lifecycle.verify_before_destructive_setup(connection)
        migrations.upgrade(connection, adopt=adopt, config=config)


def drop_notes(lifecycle: ProtectedTestDatabase) -> None:
    """Removes the table the test revisions create: the reset drops only the application tables."""
    with lifecycle.database.transaction() as connection:
        lifecycle.verify_before_destructive_setup(connection)
        connection.exec_driver_sql("DROP TABLE IF EXISTS notes")


def rebuild_with_schema_sql_and_rows(lifecycle: ProtectedTestDatabase) -> None:
    lifecycle.reset_with_schema_sql()
    with lifecycle.database.transaction() as connection:
        run_sql(connection, V1_ROWS)


@pytest.mark.database
@pytest.mark.standalone_database
def test_a_failed_upgrade_leaves_the_committed_database_unchanged(database_settings: Settings, tmp_path: Path) -> None:
    failing = scripts_with(
        tmp_path,
        "failing",
        "9000_failing",
        ["CREATE TABLE notes (id INTEGER)", "ALTER TABLE users ADD COLUMN nickname TEXT", "SELECT 1 / 0"],
    )
    # Runs without error but produces a schema its snapshot (a copy of the previous one's) does not describe.
    unexpected = scripts_with(tmp_path, "unexpected", "9000_unexpected", ["CREATE TABLE notes (id INTEGER)"])
    shutil.copy(
        MIGRATIONS / "catalog" / f"{HEAD}.json", tmp_path / "unexpected/migrations/catalog/9000_unexpected.json"
    )

    with own_lifecycle(database_settings) as lifecycle:
        for starting_point in ("migrations", "schema.sql"):
            if starting_point == "migrations":
                lifecycle.reset_schema()
                with lifecycle.database.transaction() as connection:
                    run_sql(connection, V1_ROWS)
            else:
                rebuild_with_schema_sql_and_rows(lifecycle)
            before = committed_state(lifecycle.database, migrations.alembic_config())

            with pytest.raises(DBAPIError, match="division by zero"):
                migrate(lifecycle, config=failing, adopt=True)
            assert committed_state(lifecycle.database, migrations.alembic_config()) == before

            with pytest.raises(SchemaError, match="did not produce the expected schema"):
                migrate(lifecycle, config=unexpected, adopt=True)
            assert committed_state(lifecycle.database, migrations.alembic_config()) == before


@pytest.mark.database
@pytest.mark.standalone_database
def test_a_later_revision_upgrades_managed_and_adopted_databases(database_settings: Settings, tmp_path: Path) -> None:
    later = scripts_with(
        tmp_path, "later", "9000_notes", ["CREATE TABLE notes (id SERIAL PRIMARY KEY, body TEXT NOT NULL)"]
    )
    with own_lifecycle(database_settings) as lifecycle:
        # The snapshot is read from PostgreSQL, as tests/write_catalog_snapshot.py does.
        with lifecycle.database.connect() as connection:
            transaction = connection.begin()
            lifecycle.verify_before_destructive_setup(connection)
            lifecycle.drop_application_tables(connection)
            migrations.run_alembic(connection, lambda config: command.upgrade(config, "head"), later)
            catalog = migrations.read_catalog(connection)
            transaction.rollback()
        (tmp_path / "later/migrations/catalog/9000_notes.json").write_text(json.dumps(catalog), encoding="utf-8")

        try:
            for starting_point in ("migrations", "schema.sql"):
                drop_notes(lifecycle)
                if starting_point == "migrations":
                    lifecycle.reset_schema()
                    with lifecycle.database.transaction() as connection:
                        run_sql(connection, V1_ROWS)
                else:
                    rebuild_with_schema_sql_and_rows(lifecycle)
                rows = committed_state(lifecycle.database, migrations.alembic_config())["rows"]

                migrate(lifecycle, config=later, adopt=True)

                after = committed_state(lifecycle.database, later)
                assert after["report"] == (SchemaState.MANAGED, "9000_notes")
                assert after["versions"] == ["9000_notes"]
                assert after["rows"] == rows
        finally:
            drop_notes(lifecycle)


@pytest.mark.database
@pytest.mark.standalone_database
def test_simultaneous_upgrades_run_one_at_a_time(database_settings: Settings) -> None:
    with own_lifecycle(database_settings) as lifecycle:
        for starting_point in ("empty", "schema.sql"):
            with lifecycle.database.transaction() as connection:
                lifecycle.verify_before_destructive_setup(connection)
                lifecycle.drop_application_tables(connection)
                build(connection, starting_point)

            # While another migration holds the lock, an upgrade waits and changes nothing.
            finished = threading.Event()
            errors: list[BaseException] = []

            def upgrade_in_thread(done: threading.Event = finished, failures: list[BaseException] = errors) -> None:
                try:
                    migrate(lifecycle, adopt=True)
                except BaseException as error:  # reported by the main thread
                    failures.append(error)
                finally:
                    done.set()

            with lifecycle.database.transaction() as holder:
                migrations.take_migration_lock(holder)
                waiting = threading.Thread(target=upgrade_in_thread)
                waiting.start()
                time.sleep(0.5)
                assert not finished.is_set()
                with lifecycle.database.connect() as observer:
                    assert version_rows(observer) is None
            # The holder's transaction ended: the waiting upgrade runs.
            waiting.join(timeout=60)
            assert finished.is_set()
            assert errors == []

            # Two at once: one builds or adopts, the other then finds the work done.
            barrier = threading.Barrier(2)
            outcomes: list[Any] = []
            with lifecycle.database.transaction() as connection:
                lifecycle.verify_before_destructive_setup(connection)
                lifecycle.drop_application_tables(connection)
                build(connection, starting_point)

            def race(results: list[Any] = outcomes, start: threading.Barrier = barrier) -> None:
                try:
                    start.wait(timeout=10)
                    migrate(lifecycle, adopt=True)
                    results.append("ok")
                except BaseException as error:
                    results.append(error)

            threads = [threading.Thread(target=race) for _ in range(2)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=60)
            assert outcomes == ["ok", "ok"]
            with lifecycle.database.connect() as connection:
                assert version_rows(connection) == [HEAD]
                assert migrations.inspect_schema(connection).state is SchemaState.MANAGED
