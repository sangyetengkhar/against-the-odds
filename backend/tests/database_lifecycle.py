"""The protected lifecycle of the shared local test database (against_the_odds_test).

Order of operations:

1. Claim: `connect_to_test_database` validates TEST_DATABASE_URL, connects one dedicated
   read-only session, verifies its identity, takes the integration test lock exclusively and
   refuses if any other session is connected. The role's privileges are then checked.
2. Downgrade: that session takes the same lock in shared mode, then releases its exclusive
   hold, so it is never without the lock.
3. Engine: only now is the SQLAlchemy engine created. Every new pool connection verifies its
   identity and privileges and takes its own shared lock (refusing if it cannot); every
   checkout confirms that the dedicated session and the connection still hold the lock.
4. Reset (destructive): runs only on a connection that passes every check again. It drops the
   application tables and Alembic's version table, then builds the schema with the migrations
   (app.db.migrations.upgrade), as a new database is built. reset_with_schema_sql() builds it
   with database/schema.sql instead, as V1 and the Express tests do: the migration tests use it
   to create the databases that adoption must accept.
5. Stop: dispose of the engine first, then close the dedicated session (releasing its lock).

Why every connection holds the lock itself: a check before each test or checkout cannot
protect statements already running on an open connection, and if only the dedicated session
held the lock, losing it would let another run (Express or Python) claim the database while
this run's open connections keep working. Express and the guard claim the lock exclusively,
which PostgreSQL refuses while any session holds it in shared mode. So as long as any
connection of this run is alive the database stays claimed, and a connection that has lost
its lock no longer exists. Losing the dedicated session is still treated as fatal: no new
connection, checkout or reset is allowed afterwards, and the test fixtures stop the run.
"""

import os
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, Final, LiteralString

import psycopg
from sqlalchemy import Connection

from app.config import Settings
from app.db import migrations
from app.db.engine import Database, create_database_engine
from app.db.safety import DatabaseSession, Resolver, resolve_host, verify_role_privileges
from app.test_database_guard import (
    INTEGRATION_TEST_LOCK_KEY,
    TEST_DATABASE,
    UnsafeTestDatabaseError,
    connect_to_test_database,
    verify_connected_identity,
)

SCHEMA_SQL: Final = Path(__file__).resolve().parents[2] / "database" / "schema.sql"
# Smaller than the application's pool (5 + 5): enough for tests that use several connections.
TEST_POOL_SIZE: Final = 2
TEST_MAX_OVERFLOW: Final = 2

REFUSAL: Final = "Refusing test database setup"

# PostgreSQL stores a bigint advisory key as two 32-bit halves, with objsubid 1.
LOCK_CLASSID: Final = INTEGRATION_TEST_LOCK_KEY >> 32
LOCK_OBJID: Final = INTEGRATION_TEST_LOCK_KEY & 0xFFFFFFFF
LOCK_MODES_QUERY: LiteralString = (
    "SELECT coalesce(string_agg(mode, ',' ORDER BY mode), '') FROM pg_locks "
    "WHERE locktype = 'advisory' AND classid = %s AND objid = %s AND objsubid = 1 AND granted "
    "AND pid = pg_backend_pid()"
)
SHARED_ONLY: Final = "ShareLock"

# Every table the migrations create (module constants), plus Alembic's version table.
DROP_TABLES_SQL: Final = f"DROP TABLE IF EXISTS {', '.join(migrations.MANAGED_TABLES)}, alembic_version CASCADE"


class LostTestDatabaseLockError(UnsafeTestDatabaseError):
    """The run's dedicated lock session is gone: no protected database operation may continue."""


def lock_modes(session: DatabaseSession) -> str:
    """The modes in which this session holds the integration test lock ("" when it holds none)."""
    row = session.execute(LOCK_MODES_QUERY, (LOCK_CLASSID, LOCK_OBJID)).fetchone()
    return "" if row is None else str(row[0])


def hold_shared_lock(session: DatabaseSession) -> None:
    """Turns the exclusive claim into a shared hold without ever releasing the lock."""
    shared = session.execute("SELECT pg_try_advisory_lock_shared(%s)", (INTEGRATION_TEST_LOCK_KEY,)).fetchone()
    released = session.execute("SELECT pg_advisory_unlock(%s)", (INTEGRATION_TEST_LOCK_KEY,)).fetchone()
    if shared != (True,) or released != (True,) or lock_modes(session) != SHARED_ONLY:
        raise UnsafeTestDatabaseError(f"{REFUSAL}: the test database lock could not be held in shared mode.")


def _connect_lock_session(url: str) -> psycopg.Connection[Any]:
    # Read-only: the dedicated session only checks identity and holds the lock.
    return psycopg.connect(url, autocommit=True, options="-c default_transaction_read_only=on")


type EngineFactory = Callable[..., Any]


class ProtectedTestDatabase:
    """Owns the dedicated lock session and the engine for one test run (or one lifecycle test)."""

    def __init__(
        self,
        settings: Settings,
        *,
        connect_lock_session: Callable[[str], DatabaseSession] = _connect_lock_session,
        engine_factory: EngineFactory = create_database_engine,
        environ: Mapping[str, str] = os.environ,
        resolve: Resolver = resolve_host,
    ) -> None:
        self._settings = settings
        self._connect_lock_session = connect_lock_session
        self._engine_factory = engine_factory
        self._environ = environ
        self._resolve = resolve
        self._lock_session: DatabaseSession | None = None
        self._database: Database | None = None
        self._lost = False

    # ---- lifecycle ----

    def start(self) -> None:
        if self._lock_session is not None:
            raise UnsafeTestDatabaseError(f"{REFUSAL}: this test database lifecycle has already started.")
        self._lock_session = connect_to_test_database(
            self._settings, self._connect_lock_session, environ=self._environ, resolve=self._resolve
        )
        try:
            verify_role_privileges(self._lock_session, refusal=REFUSAL, error=UnsafeTestDatabaseError)
            hold_shared_lock(self._lock_session)
            engine = self._engine_factory(
                self._settings,
                pool_size=TEST_POOL_SIZE,
                max_overflow=TEST_MAX_OVERFLOW,
                environ=self._environ,
                resolve=self._resolve,
                on_connect=self._prepare_new_connection,
                on_checkout=self._check_out_connection,
            )
            self._database = Database(engine)
        except BaseException:
            self.stop()
            raise

    def stop(self) -> None:
        """Disposes of every database connection, then releases the lock by closing its session."""
        database, self._database = self._database, None
        session, self._lock_session = self._lock_session, None
        try:
            if database is not None:
                database.dispose()
                if database.engine.pool.checkedout():  # type: ignore[attr-defined]
                    # Those connections hold their own shared locks, so the database stays claimed
                    # until they close; report it so the leaking test is fixed.
                    raise UnsafeTestDatabaseError("Test database connections were still in use when the run ended.")
        finally:
            if session is not None:
                session.close()

    @property
    def database(self) -> Database:
        if self._database is None:
            raise UnsafeTestDatabaseError(f"{REFUSAL}: the test database lifecycle is not running.")
        return self._database

    @property
    def lock_session(self) -> DatabaseSession:
        if self._lock_session is None:
            raise UnsafeTestDatabaseError(f"{REFUSAL}: the test database lifecycle is not running.")
        return self._lock_session

    # ---- lock checks ----

    def ensure_lock_held(self) -> None:
        """Raises LostTestDatabaseLockError unless the dedicated session is alive and holds the lock."""
        if self._lost:
            raise LostTestDatabaseLockError(self._lost_message())
        try:
            modes = lock_modes(self.lock_session)
        except psycopg.Error:
            modes = ""
        if modes != SHARED_ONLY:
            self._lost = True  # permanent: a lost lock is never trusted again in this run
            raise LostTestDatabaseLockError(self._lost_message())

    @staticmethod
    def _lost_message() -> str:
        return (
            "Lost the test database lock session. Stopping the test run so that no database test "
            "continues without the shared lock."
        )

    def _prepare_new_connection(self, session: DatabaseSession) -> None:
        # The engine has already verified the identity and privileges of this connection.
        self.ensure_lock_held()
        taken = session.execute("SELECT pg_try_advisory_lock_shared(%s)", (INTEGRATION_TEST_LOCK_KEY,)).fetchone()
        if taken != (True,):
            raise UnsafeTestDatabaseError(
                "Another test run holds the test database lock. Wait for it to finish before running database tests."
            )

    def _check_out_connection(self, session: DatabaseSession) -> None:
        self.ensure_lock_held()
        if lock_modes(session) != SHARED_ONLY:
            raise LostTestDatabaseLockError(self._lost_message())

    # ---- destructive setup ----

    def reset_schema(self) -> None:
        """Drops the application tables and builds them with the migrations, in one transaction."""
        with self.database.transaction() as connection:
            self.verify_before_destructive_setup(connection)
            self._run_reset(connection)

    def reset_with_schema_sql(self) -> None:
        """Drops the application tables and recreates them with database/schema.sql (as V1 does)."""
        with self.database.transaction() as connection:
            self.verify_before_destructive_setup(connection)
            self.drop_application_tables(connection)
            apply_schema_sql(connection)

    def drop_application_tables(self, connection: Connection) -> None:
        """The destructive step, on a connection that has just passed verify_before_destructive_setup."""
        connection.exec_driver_sql(DROP_TABLES_SQL)

    def verify_before_destructive_setup(self, connection: Connection) -> None:
        session: Any = connection.connection.dbapi_connection
        verify_connected_identity(session)
        verify_role_privileges(session, refusal=REFUSAL, error=UnsafeTestDatabaseError)
        self.ensure_lock_held()
        if lock_modes(session) != SHARED_ONLY:
            raise LostTestDatabaseLockError(self._lost_message())
        row = session.execute("SELECT current_database()").fetchone()
        if row != (TEST_DATABASE,):  # the same last check as the Express setup
            raise UnsafeTestDatabaseError(f"{REFUSAL}: connected to a database other than {TEST_DATABASE}.")

    def _run_reset(self, connection: Connection) -> None:
        self.drop_application_tables(connection)
        migrations.upgrade(connection)


def apply_schema_sql(connection: Connection, path: Path = SCHEMA_SQL) -> None:
    """Runs a schema file as V1's `npm run db:init` does, on a connection the caller has checked."""
    # no_parameters: psycopg then uses PostgreSQL's simple query protocol, which runs the
    # several statements of the file in one call.
    connection.execution_options(no_parameters=True).exec_driver_sql(path.read_text(encoding="utf-8"))
