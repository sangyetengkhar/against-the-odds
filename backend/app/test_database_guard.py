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

import ipaddress
import os
import socket
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, LiteralString, Protocol
from urllib.parse import parse_qsl, urlsplit

import psycopg
from psycopg.conninfo import conninfo_to_dict

from app.config import Settings

TEST_DATABASE = "against_the_odds_test"
TEST_ROLE = "ato_test"
TEST_PORT = "5433"
LOOPBACK_HOSTS = ("localhost", "127.0.0.1", "::1")
DEVELOPMENT_DATABASE = "against_the_odds"
DEVELOPMENT_ROLE = "ato_dev"

# Session-level advisory lock that marks the shared test database as in use by an integration
# test run. PostgreSQL releases it automatically when the connection closes, even after a crash.
# The key is a fixed constant ("ATO_TEST" in ASCII) so the Express tests could take the same lock.
INTEGRATION_TEST_LOCK_KEY = 0x41544F5F54455354

URL_PREFIXES = ("postgresql://", "postgres://")

# The only connection parameters a test URL may contain. Anything else (service, options,
# target_session_attrs, ...) could change where or how libpq connects, so it is refused.
ALLOWED_PARAMETERS = frozenset(
    {"host", "hostaddr", "port", "dbname", "user", "password", "connect_timeout", "application_name", "sslmode"}
)
# The URL must set these itself, so libpq never falls back to PGHOST, PGPORT, PGDATABASE,
# PGUSER or its built-in defaults (a Unix socket and port 5432, the EnterpriseDB server here).
REQUIRED_PARAMETERS = ("host", "port", "dbname", "user")

# libpq variables that could still change the connection even when the URL sets host, port,
# database and user: a host address, a service definition (which can supply any parameter)
# and extra server options. Their mere presence is refused, because libpq uses even an
# empty value. PGHOST, PGPORT, PGDATABASE and PGUSER only fill in parameters the URL leaves
# out, which it may not, so they cannot take effect.
UNSAFE_LIBPQ_VARIABLES = ("PGHOSTADDR", "PGSERVICE", "PGSERVICEFILE", "PGSYSCONFDIR", "PGOPTIONS")


class UnsafeTestDatabaseError(RuntimeError):
    """The configured database might not be the dedicated local test database."""


@dataclass(frozen=True)
class DatabaseTarget:
    """Where a validated TEST_DATABASE_URL connects. Never holds the password."""

    host: str
    hostaddr: str | None
    port: str
    dbname: str
    user: str


class Cursor(Protocol):
    def fetchone(self) -> tuple[Any, ...] | None: ...


class DatabaseSession(Protocol):
    """The part of a psycopg connection the identity checks use (a fake in unit tests)."""

    def execute(self, query: LiteralString, params: Sequence[object] | None = ..., /) -> Cursor: ...

    def close(self) -> None: ...


type Resolver = Callable[[str, int], Sequence[str]]


def resolve_host(host: str, port: int) -> list[str]:
    """The addresses libpq would try for `host` (a resolver lookup; it opens no connection)."""
    return [str(info[4][0]) for info in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)]


def _is_loopback_address(value: str) -> bool:
    try:
        return ipaddress.ip_address(value).is_loopback
    except ValueError:
        return False


def _reject_ambiguous_url(url: str) -> None:
    """Refuses URLs where libpq would silently pick one of several values."""
    try:
        parts = urlsplit(url)
    except ValueError:
        raise UnsafeTestDatabaseError("TEST_DATABASE_URL is not a valid PostgreSQL connection URL.") from None

    if "," in parts.netloc:
        raise UnsafeTestDatabaseError("TEST_DATABASE_URL lists more than one host. Use a single host.")

    query_keys = [key for key, _ in parse_qsl(parts.query, keep_blank_values=True)]
    repeated = sorted({key for key in query_keys if query_keys.count(key) > 1})
    if repeated:
        raise UnsafeTestDatabaseError(f"TEST_DATABASE_URL sets {', '.join(repeated)} more than once.")

    userinfo, _, hostport = parts.netloc.rpartition("@")
    in_authority = set()
    if userinfo.partition(":")[0]:
        in_authority.add("user")
    if hostport.startswith("["):
        host, _, rest = hostport[1:].partition("]")
        port = rest.removeprefix(":")
    else:
        host, _, port = hostport.partition(":")
    if host:
        in_authority.add("host")
    if port:
        in_authority.add("port")
    if parts.path.strip("/"):
        in_authority.add("dbname")

    overlap = sorted(in_authority & set(query_keys))
    if overlap:
        raise UnsafeTestDatabaseError(
            f"TEST_DATABASE_URL sets {', '.join(overlap)} both in the URL and in its query string. Set each only once."
        )


def parse_test_database_url(url: str) -> dict[str, str]:
    """Returns the connection parameters libpq takes from `url`, without the password."""
    if not url.startswith(URL_PREFIXES) or url != url.strip():
        raise UnsafeTestDatabaseError("TEST_DATABASE_URL must be a postgresql:// URL.")
    try:
        params = conninfo_to_dict(url)
    except psycopg.Error, ValueError:
        # libpq's own message can quote part of the string, so it is not passed on.
        raise UnsafeTestDatabaseError("TEST_DATABASE_URL is not a valid PostgreSQL connection URL.") from None

    _reject_ambiguous_url(url)

    unsupported = sorted(set(params) - ALLOWED_PARAMETERS)
    if unsupported:
        raise UnsafeTestDatabaseError(
            f"TEST_DATABASE_URL uses connection parameters that database tests do not allow: {', '.join(unsupported)}."
        )
    params.pop("password", None)
    return {key: str(value) for key, value in params.items()}


def _check_target(params: Mapping[str, str], resolve: Resolver) -> DatabaseTarget:
    missing = [name for name in REQUIRED_PARAMETERS if not params.get(name)]
    if missing:
        raise UnsafeTestDatabaseError(
            f"TEST_DATABASE_URL must set {', '.join(missing)} explicitly, so libpq never falls back to "
            "PGHOST, PGPORT, PGDATABASE, PGUSER or its defaults."
        )
    host, port, dbname, user = (params[name] for name in REQUIRED_PARAMETERS)
    hostaddr = params.get("hostaddr")

    if any("," in value for value in (host, port, hostaddr or "")):
        raise UnsafeTestDatabaseError("TEST_DATABASE_URL lists more than one host or port. Use a single host.")
    if host.startswith(("/", "@")):
        raise UnsafeTestDatabaseError(
            "TEST_DATABASE_URL must connect over TCP to localhost, 127.0.0.1 or ::1, not through a Unix socket."
        )
    if host not in LOOPBACK_HOSTS:
        raise UnsafeTestDatabaseError(
            "TEST_DATABASE_URL must point to a database on this machine: host must be localhost, 127.0.0.1 or ::1."
        )
    if hostaddr is not None and not _is_loopback_address(hostaddr):
        raise UnsafeTestDatabaseError("TEST_DATABASE_URL sets hostaddr to an address that is not a loopback address.")
    if port != TEST_PORT:
        raise UnsafeTestDatabaseError(f"TEST_DATABASE_URL must use port {TEST_PORT}, the project's PostgreSQL server.")

    if hostaddr is None:
        # libpq connects to whatever the name resolves to, so every address must be loopback.
        try:
            addresses = resolve(host, int(port))
        except OSError:
            raise UnsafeTestDatabaseError("The TEST_DATABASE_URL host could not be resolved.") from None
        if not addresses or not all(_is_loopback_address(address) for address in addresses):
            raise UnsafeTestDatabaseError("The TEST_DATABASE_URL host does not resolve only to loopback addresses.")

    if dbname == DEVELOPMENT_DATABASE:
        raise UnsafeTestDatabaseError(
            f"TEST_DATABASE_URL names the development database. Database tests only use {TEST_DATABASE}."
        )
    if dbname != TEST_DATABASE:
        raise UnsafeTestDatabaseError(f"TEST_DATABASE_URL must name the database {TEST_DATABASE}.")
    if user == DEVELOPMENT_ROLE:
        raise UnsafeTestDatabaseError(
            f"TEST_DATABASE_URL connects as the development role. Database tests only use {TEST_ROLE}."
        )
    if user != TEST_ROLE:
        raise UnsafeTestDatabaseError(f"TEST_DATABASE_URL must connect as the role {TEST_ROLE}.")

    return DatabaseTarget(host=host, hostaddr=hostaddr, port=port, dbname=dbname, user=user)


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

    unsafe_variables = [name for name in UNSAFE_LIBPQ_VARIABLES if name in environ]
    if unsafe_variables:
        raise UnsafeTestDatabaseError(
            f"These libpq environment variables are set: {', '.join(unsafe_variables)}. They can change which "
            "server or database libpq connects to, so database tests refuse to run. Unset them for the test run."
        )

    target = _check_target(parse_test_database_url(test_url), resolve)
    development_url = settings.database_url.get_secret_value() if settings.database_url else None
    _reject_development_database(target, test_url, development_url)
    return target


IDENTITY_QUERY: LiteralString = (
    "SELECT current_database(), current_user, session_user, host(inet_server_addr()), inet_server_port(), "
    "current_setting('is_superuser')"
)


def verify_connected_identity(session: DatabaseSession) -> None:
    """Confirms over the live connection that it reached the test database as the test role."""
    row = session.execute(IDENTITY_QUERY).fetchone()
    if row is None:
        raise UnsafeTestDatabaseError("Refusing test database setup: the connection's identity could not be read.")
    database, current_user, session_user, server_address, server_port, is_superuser = row

    if database != TEST_DATABASE:
        raise UnsafeTestDatabaseError(
            f"Refusing test database setup: connected to a database other than {TEST_DATABASE}."
        )
    if current_user != TEST_ROLE or session_user != TEST_ROLE:
        raise UnsafeTestDatabaseError(f"Refusing test database setup: connected as a role other than {TEST_ROLE}.")
    if is_superuser != "off":
        raise UnsafeTestDatabaseError("Refusing test database setup: the connection has superuser privileges.")
    # inet_server_addr() is NULL for Unix socket connections.
    if server_address is None or not _is_loopback_address(str(server_address)):
        raise UnsafeTestDatabaseError("Refusing test database setup: not connected over TCP to a loopback address.")
    if str(server_port) != TEST_PORT:
        raise UnsafeTestDatabaseError(f"Refusing test database setup: not connected to port {TEST_PORT}.")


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
    # The Express tests do not take this lock, so also refuse while any other client is connected.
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
