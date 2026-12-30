"""Shared pytest configuration and fixtures.

Unit tests need no database: any attempt to open a PostgreSQL connection or a network socket
outside a test marked `database` fails the test. Tests marked `local_network` may connect to
loopback addresses only, for the servers they start themselves.

Tests marked `database` take the `database_settings` fixture: it skips them unless APP_ENV=test
is set. With APP_ENV=test, TEST_DATABASE_URL is required and every check in
app.test_database_guard must pass before a connection is opened. They then use either:

- `test_database` / `database`: one protected lifecycle for the whole run
  (tests/database_lifecycle.py). It holds the shared integration test lock from before the
  first connection until after the last one closes, and resets the application tables once.
- their own ProtectedTestDatabase (tests marked `standalone_database`). These run before any
  test that uses the shared lifecycle, because a second lifecycle cannot start while the first
  holds the lock.
"""

import ipaddress
import socket
from collections.abc import Iterator
from importlib.util import find_spec

import psycopg
import pytest
from canonical_support import empty_canonical_tables
from database_lifecycle import LostTestDatabaseLockError, ProtectedTestDatabase

from app.canonical.load_reference import load_reference
from app.config import Settings
from app.db.engine import Database

# The tests of the offline experiments need the dependency group `research`, which nothing else here may need.
collect_ignore_glob = [] if find_spec("numpy") and find_spec("scipy") else ["test_research_*.py"]


def pytest_configure(config: pytest.Config) -> None:
    # --showlocals prints every local variable in a traceback, which would include the
    # connection string while it is being validated. Refuse it when real URLs may be present.
    if config.getoption("showlocals") and Settings().app_env == "test":
        raise pytest.UsageError(
            "--showlocals is disabled when APP_ENV=test because it would print database connection strings."
        )


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    # Stable sort: standalone lifecycle tests first, everything else keeps its order.
    items.sort(key=lambda item: item.get_closest_marker("standalone_database") is None)


_ORIGINAL_SOCKET_CONNECT = socket.socket.connect
_ORIGINAL_CREATE_CONNECTION = socket.create_connection


def _is_loopback(address: object) -> bool:
    host = address[0] if isinstance(address, tuple) and address else None
    try:
        return isinstance(host, str) and ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


@pytest.fixture(autouse=True)
def no_unexpected_connections(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """Unit tests may not open database connections or network sockets.

    Tests marked `local_network` may connect to loopback IP addresses only (servers they start
    themselves); every other address, and the database, stay refused.
    """
    if request.node.get_closest_marker("database") is not None:
        return

    def refuse(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("a unit test tried to open a database or network connection")

    # libpq opens its own sockets, so psycopg is blocked separately from Python's socket module.
    monkeypatch.setattr(psycopg, "connect", refuse)
    monkeypatch.setattr(psycopg.Connection, "connect", refuse)
    if request.node.get_closest_marker("local_network") is None:
        monkeypatch.setattr(socket.socket, "connect", refuse)
        monkeypatch.setattr(socket, "create_connection", refuse)
        return

    def connect_loopback(sock: socket.socket, address: object) -> None:
        if not _is_loopback(address):
            raise AssertionError("a local_network test tried to connect outside this machine")
        _ORIGINAL_SOCKET_CONNECT(sock, address)  # type: ignore[arg-type]

    def create_loopback(address: tuple[str, int], *args: object, **kwargs: object) -> socket.socket:
        if not _is_loopback(address):
            raise AssertionError("a local_network test tried to connect outside this machine")
        return _ORIGINAL_CREATE_CONNECTION(address, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(socket.socket, "connect", connect_loopback)
    monkeypatch.setattr(socket, "create_connection", create_loopback)


@pytest.fixture(scope="session")
def database_settings() -> Settings:
    settings = Settings()  # the environment first, then backend/.env
    if settings.app_env != "test":
        pytest.skip("database tests run only with APP_ENV=test and TEST_DATABASE_URL set")
    return settings


@pytest.fixture(scope="session")
def test_database(database_settings: Settings) -> Iterator[ProtectedTestDatabase]:
    lifecycle = ProtectedTestDatabase(database_settings)
    lifecycle.start()
    try:
        lifecycle.reset_schema()
        yield lifecycle
    finally:
        lifecycle.stop()


def stop_run_if_lock_lost(lifecycle: ProtectedTestDatabase) -> None:
    try:
        lifecycle.ensure_lock_held()
    except LostTestDatabaseLockError as error:
        pytest.exit(str(error), returncode=1)


@pytest.fixture
def database(test_database: ProtectedTestDatabase) -> Iterator[Database]:
    """The protected test database, checked before and after each test."""
    stop_run_if_lock_lost(test_database)
    yield test_database.database
    stop_run_if_lock_lost(test_database)


@pytest.fixture
def reference(database: Database) -> Iterator[Database]:
    """The database with the canonical reference data loaded and committed, and emptied afterwards."""
    empty_canonical_tables(database)
    load_reference(database, apply=True)
    yield database
    empty_canonical_tables(database)
