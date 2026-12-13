"""The protected test database lifecycle: lock acquisition, lock loss and failed initialisation.

The unit tests use fake sessions. The standalone tests (marked `database` and
`standalone_database`) use the real local test database through their own lifecycle, with
non-destructive probes only: they never reset tables, and the reset step is replaced by a recorder.
"""

from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from typing import Any, LiteralString

import psycopg
import pytest
from conftest import stop_run_if_lock_lost
from database_lifecycle import (
    TEST_MAX_OVERFLOW,
    TEST_POOL_SIZE,
    LostTestDatabaseLockError,
    ProtectedTestDatabase,
    hold_shared_lock,
    lock_modes,
)
from pydantic import SecretStr
from sqlalchemy import Connection, text

from app.config import Settings
from app.test_database_guard import (
    INTEGRATION_TEST_LOCK_KEY,
    TEST_DATABASE,
    TEST_ROLE,
    UnsafeTestDatabaseError,
    connect_to_test_database,
)

FAKE_CREDENTIAL = "Synthetic-Cred-7f3a9c"
GOOD = f"postgresql://ato_test:{FAKE_CREDENTIAL}@localhost:5433/against_the_odds_test"
DEV = f"postgresql://ato_dev:{FAKE_CREDENTIAL}@localhost:5433/against_the_odds"
GOOD_IDENTITY = (TEST_DATABASE, TEST_ROLE, TEST_ROLE, "127.0.0.1", 5433, "off")
ORDINARY_ROLE = (False, False, False, False, False, 0)


def loopback_resolver(_host: str, _port: int) -> list[str]:
    return ["127.0.0.1"]


def fake_settings() -> Settings:
    return Settings(_env_file=None, app_env="test", test_database_url=SecretStr(GOOD), database_url=SecretStr(DEV))


class FakeLockSession:
    """A lock session that answers each query from a script and records the order of events."""

    def __init__(self, events: list[str], *, privileges: tuple[Any, ...] = ORDINARY_ROLE, shared: bool = True) -> None:
        self.events = events
        self.privileges = privileges
        self.shared = shared
        self.modes = "ExclusiveLock"
        self.fail_with: Exception | None = None
        self.rows: list[tuple[Any, ...] | None] = []

    def execute(self, query: LiteralString, params: Sequence[object] | None = None, /) -> FakeLockSession:
        if self.fail_with is not None:
            raise self.fail_with
        if "pg_stat_activity" in query:  # checked first: it also mentions current_database()
            row: tuple[Any, ...] | None = (0,)
        elif "current_database()" in query:
            row = GOOD_IDENTITY
        elif "pg_try_advisory_lock_shared" in query:
            row = (self.shared,)
        elif "pg_try_advisory_lock(" in query:
            row = (True,)
        elif "pg_roles" in query:
            row = self.privileges
        elif "pg_advisory_unlock" in query:
            self.modes = "ShareLock" if self.shared else ""
            row = (True,)
        elif "pg_locks" in query:
            row = (self.modes,)
        else:
            raise AssertionError(f"unexpected query: {query}")
        self.rows.append(row)
        return self

    def fetchone(self) -> tuple[Any, ...] | None:
        return self.rows.pop(0)

    def close(self) -> None:
        self.events.append("lock session closed")


class FakeEngine:
    class FakePool:
        def checkedout(self) -> int:
            return 0

    def __init__(self, events: list[str]) -> None:
        self.events = events
        self.pool = self.FakePool()

    def dispose(self) -> None:
        self.events.append("engine disposed")


def fake_lifecycle(
    events: list[str], session: FakeLockSession, engine_factory: Callable[..., Any] | None = None
) -> ProtectedTestDatabase:
    def connect(_url: str) -> FakeLockSession:
        events.append("lock session opened")
        return session

    def factory(_settings: Settings, **options: Any) -> FakeEngine:
        events.append(f"engine created (pool {options['pool_size']} + {options['max_overflow']})")
        assert callable(options["on_connect"])
        assert callable(options["on_checkout"])
        return FakeEngine(events)

    return ProtectedTestDatabase(
        fake_settings(),
        connect_lock_session=connect,
        engine_factory=engine_factory or factory,
        environ={},
        resolve=loopback_resolver,
    )


# ---- Unit tests with fake sessions ----


def test_the_lock_is_claimed_and_held_in_shared_mode_before_the_engine_exists() -> None:
    events: list[str] = []
    session = FakeLockSession(events)
    lifecycle = fake_lifecycle(events, session)
    lifecycle.start()

    assert events == ["lock session opened", f"engine created (pool {TEST_POOL_SIZE} + {TEST_MAX_OVERFLOW})"]
    assert session.modes == "ShareLock"
    lifecycle.ensure_lock_held()

    lifecycle.stop()
    assert events[-2:] == ["engine disposed", "lock session closed"]  # connections first, then the lock


def test_the_shared_lock_is_taken_before_the_exclusive_claim_is_released() -> None:
    queries: list[str] = []

    class Recorder(FakeLockSession):
        def execute(self, query: LiteralString, params: Sequence[object] | None = None, /) -> FakeLockSession:
            queries.append(query)
            return super().execute(query, params)

    hold_shared_lock(Recorder([]))
    assert ["shared" in query for query in queries[:2]] == [True, False]
    assert "pg_advisory_unlock" in queries[1]


@pytest.mark.parametrize(
    ("session_options", "match"),
    [
        ({"privileges": (False, False, True, False, False, 0)}, "administrative privileges"),
        ({"shared": False}, "could not be held in shared mode"),
    ],
)
def test_a_failed_initialisation_closes_the_lock_session_and_creates_no_engine(
    session_options: dict[str, Any], match: str
) -> None:
    events: list[str] = []
    lifecycle = fake_lifecycle(events, FakeLockSession(events, **session_options))
    with pytest.raises(UnsafeTestDatabaseError, match=match):
        lifecycle.start()
    assert events == ["lock session opened", "lock session closed"]


def test_an_engine_failure_releases_the_lock() -> None:
    events: list[str] = []

    def failing_factory(_settings: Settings, **_options: Any) -> FakeEngine:
        raise RuntimeError("engine could not be created")

    lifecycle = fake_lifecycle(events, FakeLockSession(events), failing_factory)
    with pytest.raises(RuntimeError, match="engine could not be created"):
        lifecycle.start()
    assert events == ["lock session opened", "lock session closed"]


def test_a_lifecycle_cannot_start_twice() -> None:
    events: list[str] = []
    lifecycle = fake_lifecycle(events, FakeLockSession(events))
    lifecycle.start()
    with pytest.raises(UnsafeTestDatabaseError, match="already started"):
        lifecycle.start()
    lifecycle.stop()


@pytest.mark.parametrize("failure", ["dropped connection", "lock not held"])
def test_losing_the_lock_session_is_detected_and_never_forgiven(failure: str) -> None:
    events: list[str] = []
    session = FakeLockSession(events)
    lifecycle = fake_lifecycle(events, session)
    lifecycle.start()

    if failure == "dropped connection":
        session.fail_with = psycopg.OperationalError("server closed the connection unexpectedly")
    else:
        session.modes = ""
    with pytest.raises(LostTestDatabaseLockError, match="Lost the test database lock session"):
        lifecycle.ensure_lock_held()

    # Even if the session answered again, a lost lock is not trusted for the rest of the run.
    session.fail_with, session.modes = None, "ShareLock"
    with pytest.raises(LostTestDatabaseLockError):
        lifecycle.ensure_lock_held()
    lifecycle.stop()


def test_new_connections_and_checkouts_are_refused_once_the_lock_is_lost() -> None:
    events: list[str] = []
    session = FakeLockSession(events)
    lifecycle = fake_lifecycle(events, session)
    lifecycle.start()
    connection = FakeLockSession([])
    lifecycle._prepare_new_connection(connection)  # takes its own shared lock
    connection.modes = "ShareLock"
    lifecycle._check_out_connection(connection)

    session.modes = ""
    with pytest.raises(LostTestDatabaseLockError):
        lifecycle._prepare_new_connection(FakeLockSession([]))
    with pytest.raises(LostTestDatabaseLockError):
        lifecycle._check_out_connection(connection)
    lifecycle.stop()


def test_a_connection_that_cannot_share_the_lock_is_refused() -> None:
    events: list[str] = []
    lifecycle = fake_lifecycle(events, FakeLockSession(events))
    lifecycle.start()
    with pytest.raises(UnsafeTestDatabaseError, match="Another test run holds the test database lock"):
        lifecycle._prepare_new_connection(FakeLockSession([], shared=False))
    lifecycle.stop()


def test_a_checked_out_connection_without_its_own_lock_is_refused() -> None:
    events: list[str] = []
    lifecycle = fake_lifecycle(events, FakeLockSession(events))
    lifecycle.start()
    without_lock = FakeLockSession([])
    without_lock.modes = ""
    with pytest.raises(LostTestDatabaseLockError):
        lifecycle._check_out_connection(without_lock)
    lifecycle.stop()


def test_the_run_stops_when_the_lock_is_lost() -> None:
    events: list[str] = []
    session = FakeLockSession(events)
    lifecycle = fake_lifecycle(events, session)
    lifecycle.start()
    stop_run_if_lock_lost(lifecycle)  # held: nothing happens

    session.modes = ""
    with pytest.raises(pytest.exit.Exception, match="Lost the test database lock session"):
        stop_run_if_lock_lost(lifecycle)
    lifecycle.stop()


def test_the_reset_never_runs_after_the_lock_is_lost(monkeypatch: pytest.MonkeyPatch) -> None:
    events: list[str] = []
    session = FakeLockSession(events)
    lifecycle = fake_lifecycle(events, session)
    lifecycle.start()

    class FakeDatabase:
        @contextmanager
        def transaction(self) -> Iterator[Any]:
            yield object()

    resets: list[object] = []
    monkeypatch.setattr(ProtectedTestDatabase, "database", property(lambda _self: FakeDatabase()))
    monkeypatch.setattr(
        ProtectedTestDatabase, "verify_before_destructive_setup", lambda self, _c: self.ensure_lock_held()
    )
    monkeypatch.setattr(ProtectedTestDatabase, "_run_reset", lambda _self, connection: resets.append(connection))

    lifecycle.reset_schema()
    assert len(resets) == 1

    session.modes = ""
    with pytest.raises(LostTestDatabaseLockError):
        lifecycle.reset_schema()
    assert len(resets) == 1  # the destructive step did not run again
    lifecycle.stop()


# ---- Standalone tests on the real test database (non-destructive) ----


def claim_from_another_run(settings: Settings) -> bool:
    """Tries to claim the database as another test run would (Express and the guard claim exclusively)."""
    try:
        session = connect_to_test_database(
            settings, lambda url: psycopg.connect(url, autocommit=True, options="-c default_transaction_read_only=on")
        )
    except UnsafeTestDatabaseError as error:
        if "holds the test database lock" not in str(error):
            raise
        return False
    session.close()  # releases the claim at once
    return True


@pytest.fixture
def lifecycle(database_settings: Settings) -> Iterator[ProtectedTestDatabase]:
    protected = ProtectedTestDatabase(database_settings)
    protected.start()
    try:
        yield protected
    finally:
        protected.stop()
    # Afterwards another run could claim the database: nothing of this lifecycle is left behind.
    assert claim_from_another_run(database_settings)


def backend_pid(connection: Connection) -> int:
    return int(connection.execute(text("SELECT pg_backend_pid()")).scalar_one())


@pytest.mark.database
@pytest.mark.standalone_database
def test_every_connection_holds_the_lock_in_shared_mode_and_other_runs_are_refused(
    lifecycle: ProtectedTestDatabase, database_settings: Settings
) -> None:
    assert lock_modes(lifecycle.lock_session) == "ShareLock"
    with lifecycle.database.connect() as first, lifecycle.database.connect() as second:
        assert backend_pid(first) != backend_pid(second)
        for connection in (first, second):
            raw: Any = connection.connection.dbapi_connection
            assert lock_modes(raw) == "ShareLock"
            row = connection.execute(text("SELECT current_database(), current_user, inet_server_port()")).one()
            assert tuple(row) == (TEST_DATABASE, TEST_ROLE, 5433)
        assert not claim_from_another_run(database_settings)


@pytest.mark.database
@pytest.mark.standalone_database
def test_a_second_lifecycle_is_refused_and_leaves_nothing_open(
    lifecycle: ProtectedTestDatabase, database_settings: Settings
) -> None:
    second = ProtectedTestDatabase(database_settings)
    with pytest.raises(UnsafeTestDatabaseError, match="holds the test database lock"):
        second.start()
    with lifecycle.database.connect() as connection:
        sessions = connection.execute(
            text("SELECT count(*) FROM pg_stat_activity WHERE datname = current_database()")
        ).scalar_one()
    assert sessions == 2  # the lock session and this connection: the refused attempt was closed


@pytest.mark.database
@pytest.mark.standalone_database
def test_losing_the_lock_session_stops_protected_work_while_the_database_stays_claimed(
    lifecycle: ProtectedTestDatabase, database_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    resets: list[object] = []
    monkeypatch.setattr(ProtectedTestDatabase, "_run_reset", lambda _self, connection: resets.append(connection))

    with lifecycle.database.connect() as connection:
        lock_pid = lifecycle.lock_session.execute("SELECT pg_backend_pid()").fetchone()
        assert lock_pid is not None
        # A role may end its own sessions: this simulates the lock connection dropping mid-run.
        connection.execute(text("SELECT pg_terminate_backend(:pid)"), {"pid": lock_pid[0]})
        connection.rollback()

        with pytest.raises(LostTestDatabaseLockError):
            lifecycle.ensure_lock_held()
        # The connection that is still open holds its own shared lock, so no other run can start
        # resetting the database underneath it.
        assert not claim_from_another_run(database_settings)

    # No further checkout, new connection or reset is allowed.
    with pytest.raises(LostTestDatabaseLockError), lifecycle.database.connect():
        pass
    with pytest.raises(LostTestDatabaseLockError):
        lifecycle.reset_schema()
    assert resets == []
    assert lifecycle.database.engine.pool.checkedout() == 0  # type: ignore[attr-defined]
    with pytest.raises(pytest.exit.Exception):
        stop_run_if_lock_lost(lifecycle)


@pytest.mark.database
@pytest.mark.standalone_database
def test_a_failed_initialisation_releases_the_lock(database_settings: Settings) -> None:
    def failing_factory(_settings: Settings, **_options: Any) -> Any:
        raise RuntimeError("synthetic engine failure")

    with pytest.raises(RuntimeError, match="synthetic engine failure"):
        ProtectedTestDatabase(database_settings, engine_factory=failing_factory).start()
    assert claim_from_another_run(database_settings)


@pytest.mark.database
@pytest.mark.standalone_database
def test_pghost_and_pgport_cannot_redirect_test_connections(
    database_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    # This project's shell sets PGPORT=5432 (the EnterpriseDB server); try worse values too.
    for name, value in {
        "PGHOST": "db.invalid",
        "PGPORT": "5432",
        "PGDATABASE": "postgres",
        "PGUSER": "ato_dev",
    }.items():
        monkeypatch.setenv(name, value)
    protected = ProtectedTestDatabase(database_settings)
    protected.start()
    try:
        with protected.database.connect() as connection:
            row = connection.execute(text("SELECT current_database(), current_user, inet_server_port()")).one()
        assert tuple(row) == (TEST_DATABASE, TEST_ROLE, 5433)
    finally:
        protected.stop()


@pytest.mark.database
@pytest.mark.standalone_database
def test_a_rejected_password_reveals_no_credential(database_settings: Settings) -> None:
    assert database_settings.test_database_url is not None
    url = database_settings.test_database_url.get_secret_value()
    user_and_password, _, rest = url.partition("@")
    wrong = Settings(
        _env_file=None,
        app_env="test",
        test_database_url=SecretStr(f"postgresql://ato_test:{FAKE_CREDENTIAL}@{rest}"),
        database_url=database_settings.database_url,
    )
    with pytest.raises(psycopg.OperationalError) as caught:
        ProtectedTestDatabase(wrong).start()
    shown = str(caught.value)
    assert "password authentication failed" in shown
    assert FAKE_CREDENTIAL not in shown
    assert user_and_password.partition(":")[2] not in shown
    assert claim_from_another_run(database_settings)


def test_the_integration_test_lock_key_is_split_as_postgresql_stores_it() -> None:
    from database_lifecycle import LOCK_CLASSID, LOCK_OBJID

    assert (LOCK_CLASSID << 32) | LOCK_OBJID == INTEGRATION_TEST_LOCK_KEY
    assert (LOCK_CLASSID, LOCK_OBJID) == (0x41544F5F, 0x54455354)
