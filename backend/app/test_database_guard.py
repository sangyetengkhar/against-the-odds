"""Safety checks for the database used by database tests.

Database tests will drop and recreate tables, so they must only ever reach the dedicated
local test database. The configuration is checked before any connection is opened, and the
identity of the live connection is checked again before destructive setup may begin.

The rules are deliberately strict and specific to this project's local setup: TCP to the
loopback interface, PostgreSQL on port 5433, database against_the_odds_test and role
ato_test. Anything missing, ambiguous or different is refused rather than interpreted.

Error messages never include the connection string or values taken from it, because the
string contains a password.
"""

import os
from collections.abc import Callable, Mapping
from typing import LiteralString

import psycopg
from psycopg.conninfo import conninfo_to_dict

from app.config import Settings
from app.db.safety import (
    ALLOWED_PARAMETERS,
    IDENTITY_QUERY,
    LOCAL_PORT,
    LOOPBACK_HOSTS,
    REQUIRED_PARAMETERS,
    UNSAFE_LIBPQ_VARIABLES,
    URL_PREFIXES,
    Cursor,
    DatabaseSession,
    DatabaseTarget,
    Resolver,
    check_local_target,
    parse_connection_url,
    reject_variables,
    resolve_host,
    verify_identity,
)

# Re-exported: the tests and the test database lifecycle import them from here.
__all__ = [
    "ALLOWED_PARAMETERS",
    "DEVELOPMENT_DATABASE",
    "DEVELOPMENT_ROLE",
    "IDENTITY_QUERY",
    "INTEGRATION_TEST_LOCK_KEY",
    "LOOPBACK_HOSTS",
    "REQUIRED_PARAMETERS",
    "TEST_DATABASE",
    "TEST_PORT",
    "TEST_ROLE",
    "UNSAFE_LIBPQ_VARIABLES",
    "URL_PREFIXES",
    "Cursor",
    "DatabaseSession",
    "DatabaseTarget",
    "Resolver",
    "UnsafeTestDatabaseError",
    "claim_exclusive_test_database",
    "connect_to_test_database",
    "parse_test_database_url",
    "resolve_host",
    "validate_test_database",
    "verify_connected_identity",
]

TEST_DATABASE = "against_the_odds_test"
TEST_ROLE = "ato_test"
TEST_PORT = LOCAL_PORT
DEVELOPMENT_DATABASE = "against_the_odds"
DEVELOPMENT_ROLE = "ato_dev"

# Session-level advisory lock that marks the shared test database as in use by an integration
# test run. PostgreSQL releases it automatically when the connection closes, even after a crash.
# The key is a fixed constant ("ATO_TEST" in ASCII) so the Express tests could take the same lock.
INTEGRATION_TEST_LOCK_KEY = 0x41544F5F54455354


class UnsafeTestDatabaseError(RuntimeError):
    """The configured database might not be the dedicated local test database."""


TEST_DATABASE_URL = "TEST_DATABASE_URL"


def parse_test_database_url(url: str) -> dict[str, str]:
    """Returns the connection parameters libpq takes from `url`, without the password."""
    params = parse_connection_url(url, name=TEST_DATABASE_URL, purpose="database tests", error=UnsafeTestDatabaseError)
    params.pop("password", None)
    return params


def _check_target(params: Mapping[str, str], resolve: Resolver) -> DatabaseTarget:
    target = check_local_target(params, name=TEST_DATABASE_URL, resolve=resolve, error=UnsafeTestDatabaseError)

    if target.dbname == DEVELOPMENT_DATABASE:
        raise UnsafeTestDatabaseError(
            f"TEST_DATABASE_URL names the development database. Database tests only use {TEST_DATABASE}."
        )
    if target.dbname != TEST_DATABASE:
        raise UnsafeTestDatabaseError(f"TEST_DATABASE_URL must name the database {TEST_DATABASE}.")
    if target.user == DEVELOPMENT_ROLE:
        raise UnsafeTestDatabaseError(
            f"TEST_DATABASE_URL connects as the development role. Database tests only use {TEST_ROLE}."
        )
    if target.user != TEST_ROLE:
        raise UnsafeTestDatabaseError(f"TEST_DATABASE_URL must connect as the role {TEST_ROLE}.")

    return target


def _reject_development_database(target: DatabaseTarget, test_url: str, development_url: str | None) -> None:
    if not development_url or not development_url.strip():
        return
    if development_url == test_url:
        raise UnsafeTestDatabaseError(
            "TEST_DATABASE_URL and DATABASE_URL are the same. Use the separate test database."
        )
    try:
        development = conninfo_to_dict(development_url)
    except psycopg.Error, ValueError:
        return  # An unreadable DATABASE_URL cannot be compared; the checks above still hold.
    if development.get("dbname") == target.dbname:
        raise UnsafeTestDatabaseError(
            "DATABASE_URL names the test database too. Development must use its own database."
        )
    if development.get("user") == target.user:
        raise UnsafeTestDatabaseError(
            "TEST_DATABASE_URL and DATABASE_URL use the same role. Tests need their own role."
        )


def validate_test_database(
    settings: Settings,
    *,
    environ: Mapping[str, str] = os.environ,
    resolve: Resolver = resolve_host,
) -> DatabaseTarget:
    """Checks the test database configuration without connecting. Raises UnsafeTestDatabaseError."""
    if settings.app_env != "test":
        raise UnsafeTestDatabaseError(f"Database tests require APP_ENV=test (APP_ENV is {settings.app_env}).")

    test_url = settings.test_database_url.get_secret_value() if settings.test_database_url else ""
    if not test_url.strip():
        raise UnsafeTestDatabaseError(
            "TEST_DATABASE_URL is required when APP_ENV=test. Database tests never fall back to DATABASE_URL."
        )

    reject_variables(
        environ,
        UNSAFE_LIBPQ_VARIABLES,
        reason="They can change which server or database libpq connects to, so database tests refuse to run. "
        "Unset them for the test run.",
        error=UnsafeTestDatabaseError,
    )

    target = _check_target(parse_test_database_url(test_url), resolve)
    development_url = settings.database_url.get_secret_value() if settings.database_url else None
    _reject_development_database(target, test_url, development_url)
    return target


def verify_connected_identity(session: DatabaseSession) -> None:
    """Confirms over the live connection that it reached the test database as the test role."""
    verify_identity(
        session,
        database=TEST_DATABASE,
        role=TEST_ROLE,
        refusal="Refusing test database setup",
        error=UnsafeTestDatabaseError,
    )


# For sessions of other roles, PostgreSQL hides backend_type (it reads as NULL) but still shows
# datname, so hidden sessions count as well. This fails safe: a rare autovacuum worker on the
# test database can cause a refusal, and running the tests again succeeds.
OTHER_SESSIONS_QUERY: LiteralString = (
    "SELECT count(*) FROM pg_stat_activity "
    "WHERE datname = current_database() AND pid <> pg_backend_pid() "
    "AND (backend_type = 'client backend' OR backend_type IS NULL)"
)


def claim_exclusive_test_database(session: DatabaseSession) -> None:
    """Takes the integration test lock and refuses to continue while anything else uses the database."""
    locked = session.execute("SELECT pg_try_advisory_lock(%s)", (INTEGRATION_TEST_LOCK_KEY,)).fetchone()
    if locked is None or locked[0] is not True:
        raise UnsafeTestDatabaseError(
            "Another test run holds the test database lock. Wait for it to finish before running database tests."
        )
    # Clients that do not take this lock (psql, or anything else) must not be connected either.
    others = session.execute(OTHER_SESSIONS_QUERY).fetchone()
    if others is None or others[0] != 0:
        raise UnsafeTestDatabaseError(
            "Other sessions are connected to the test database (for example the Express tests). "
            "Database tests do not run while anything else uses it."
        )


def connect_to_test_database[S: DatabaseSession](
    settings: Settings,
    connect: Callable[[str], S],
    *,
    environ: Mapping[str, str] = os.environ,
    resolve: Resolver = resolve_host,
) -> S:
    """Validates the configuration, connects, verifies the live identity and claims the database.

    `connect` receives the validated URL (for example `psycopg.connect`). It is only called
    after every configuration check has passed. The connection is closed if a later check fails.
    """
    validate_test_database(settings, environ=environ, resolve=resolve)
    if settings.test_database_url is None:  # already enforced above; repeated for the type checker
        raise UnsafeTestDatabaseError("TEST_DATABASE_URL is required when APP_ENV=test.")

    session = connect(settings.test_database_url.get_secret_value())
    try:
        verify_connected_identity(session)
        claim_exclusive_test_database(session)
    except BaseException:
        session.close()
        raise
    return session
