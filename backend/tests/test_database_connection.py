"""The connection layer against the real local test database (marked `database`).

These tests use the shared protected lifecycle (the `database` fixture), which reset the
application tables with database/schema.sql when the run started. Only synthetic rows are
written, and only in against_the_odds_test.
"""

import threading
from typing import Any

import psycopg
import pytest
from database_lifecycle import ProtectedTestDatabase, lock_modes
from sqlalchemy import Connection, text
from sqlalchemy.exc import IntegrityError

from app.db import migrations
from app.db.engine import APPLICATION_NAME, Database
from app.db.migrations import SchemaState
from app.test_database_guard import TEST_DATABASE, TEST_ROLE

pytestmark = pytest.mark.database

SYNTHETIC_EMAIL = "synthetic.person.7f3a@example.invalid"
INSERT_USER = text("INSERT INTO users (name, email, password_hash) VALUES (:name, :email, :hash)")


def user_count(database: Database) -> int:
    with database.connect() as connection:
        return int(connection.execute(text("SELECT count(*) FROM users")).scalar_one())


def checked_out(database: Database) -> int:
    pool: Any = database.engine.pool
    return int(pool.checkedout())


@pytest.fixture(autouse=True)
def empty_users(database: Database) -> None:
    with database.transaction() as connection:
        connection.execute(text("DELETE FROM users"))


def test_the_run_built_the_application_tables_with_the_migrations(database: Database) -> None:
    with database.connect() as connection:
        tables = connection.execute(
            text("SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY tablename")
        ).scalars()
        assert list(tables) == ["alembic_version", "matches", "predictions", "users"]
        report = migrations.inspect_schema(connection)
        assert (report.state, report.revision) == (SchemaState.MANAGED, migrations.head_revision())
        indexes = set(
            connection.execute(text("SELECT indexname FROM pg_indexes WHERE schemaname = 'public'")).scalars()
        )
        assert {"users_email_lower_key", "matches_provider_external_id_key", "predictions_user_idx"} <= indexes
        counts = connection.execute(
            text("SELECT (SELECT count(*) FROM matches), (SELECT count(*) FROM predictions)")
        ).one()
        assert tuple(counts) == (0, 0)


def test_the_session_time_zone_is_the_one_the_recordings_were_made_in(database: Database) -> None:
    """The recorded Express results contain PostgreSQL's own timestamp text (a prediction's nested
    match kick-off), which is written in the session time zone. They were recorded with the
    local server's zone, America/New_York, so every test database must use it (CI sets it as the
    database default). The application never sets the session time zone itself."""
    with database.connect() as connection:
        zone = connection.execute(text("SHOW timezone")).scalar_one()
    assert zone == "America/New_York", f"the test database's time zone is {zone}, not America/New_York"


def test_connections_reach_the_test_database_as_the_test_role_with_explicit_settings(database: Database) -> None:
    with database.connect() as connection:
        row = connection.execute(
            text(
                "SELECT current_database(), current_user, inet_server_port(), "
                "current_setting('application_name'), current_setting('default_transaction_read_only')"
            )
        ).one()
    assert tuple(row) == (TEST_DATABASE, TEST_ROLE, 5433, APPLICATION_NAME, "off")


def test_the_lock_session_and_every_connection_hold_the_shared_lock(
    test_database: ProtectedTestDatabase, database: Database
) -> None:
    assert lock_modes(test_database.lock_session) == "ShareLock"
    with database.connect() as first, database.connect() as second, database.connect() as third:
        pids = set()
        for connection in (first, second, third):
            raw: Any = connection.connection.dbapi_connection
            assert lock_modes(raw) == "ShareLock"
            pids.add(raw.info.backend_pid)
        assert len(pids) == 3  # pool (2) plus overflow, each with its own lock


def test_a_transaction_commits_when_the_block_ends(database: Database) -> None:
    with database.transaction() as connection:
        connection.execute(INSERT_USER, {"name": "Synthetic", "email": SYNTHETIC_EMAIL, "hash": "x"})
    assert user_count(database) == 1
    assert checked_out(database) == 0


def insert_then_fail(database: Database) -> None:
    with database.transaction() as connection:
        connection.execute(INSERT_USER, {"name": "Synthetic", "email": SYNTHETIC_EMAIL, "hash": "x"})
        raise RuntimeError("synthetic failure")


def insert_valid_then_invalid(database: Database) -> None:
    with database.transaction() as connection:
        connection.execute(INSERT_USER, {"name": "Synthetic", "email": SYNTHETIC_EMAIL, "hash": "x"})
        connection.execute(INSERT_USER, {"name": "X", "email": "second@example.invalid", "hash": "x"})  # name too short


def test_a_transaction_rolls_back_everything_when_the_block_raises(database: Database) -> None:
    with pytest.raises(RuntimeError, match="synthetic failure"):
        insert_then_fail(database)
    assert user_count(database) == 0
    assert checked_out(database) == 0


def test_a_constraint_violation_rolls_back_the_whole_transaction_and_keeps_its_error_code(database: Database) -> None:
    with pytest.raises(IntegrityError) as caught:
        insert_valid_then_invalid(database)

    original: Any = caught.value.orig
    assert isinstance(original, psycopg.errors.CheckViolation)
    assert original.sqlstate == "23514"  # Express maps this code to 400
    assert user_count(database) == 0
    assert checked_out(database) == 0


def test_a_unique_violation_keeps_its_error_code_and_hides_the_parameters(database: Database) -> None:
    with database.transaction() as connection:
        connection.execute(INSERT_USER, {"name": "Synthetic", "email": SYNTHETIC_EMAIL, "hash": "x"})
    with pytest.raises(IntegrityError) as caught, database.transaction() as connection:
        connection.execute(INSERT_USER, {"name": "Other", "email": SYNTHETIC_EMAIL.upper(), "hash": "x"})

    original: Any = caught.value.orig
    assert original.sqlstate == "23505"  # Express maps this code to 409
    # hide_parameters: SQLAlchemy's message does not repeat the values that were sent.
    assert "[parameters hidden" in str(caught.value) or "SQL parameters hidden" in str(caught.value)
    assert user_count(database) == 1


def test_uncommitted_changes_on_a_read_connection_are_rolled_back(database: Database) -> None:
    with database.connect() as connection:
        connection.execute(INSERT_USER, {"name": "Synthetic", "email": SYNTHETIC_EMAIL, "hash": "x"})
    assert user_count(database) == 0
    assert checked_out(database) == 0


def test_a_failed_statement_returns_the_connection_to_the_pool_in_a_clean_state(database: Database) -> None:
    with pytest.raises(Exception, match="no_such_table"), database.connect() as connection:
        connection.execute(text("SELECT * FROM no_such_table"))
    assert checked_out(database) == 0
    with database.connect() as connection:  # the next user of the pool is unaffected
        assert connection.execute(text("SELECT 1")).scalar_one() == 1


def test_connections_are_used_safely_from_several_threads(database: Database) -> None:
    # FastAPI runs synchronous endpoints in a thread pool; each thread gets its own connection.
    errors: list[BaseException] = []
    seen: list[tuple[Any, ...]] = []
    barrier = threading.Barrier(4)

    def work() -> None:
        try:
            with database.connect() as connection:
                barrier.wait(timeout=10)
                seen.append(tuple(connection.execute(text("SELECT current_database(), pg_backend_pid()")).one()))
        except BaseException as error:  # reported below, in the test's own thread
            errors.append(error)

    threads = [threading.Thread(target=work) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert errors == []
    assert len({pid for _, pid in seen}) == 4
    assert {name for name, _ in seen} == {TEST_DATABASE}
    assert checked_out(database) == 0


def test_the_destructive_setup_checks_pass_on_a_pool_connection(test_database: ProtectedTestDatabase) -> None:
    connection: Connection
    with test_database.database.connect() as connection:
        test_database.verify_before_destructive_setup(connection)
