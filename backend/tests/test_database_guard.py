"""Tests for the safeguards that keep database tests on the dedicated local test database.

Every URL and credential here is synthetic. Only the test marked `database` opens a real
connection, and only to the approved local test database, read-only.
"""

import os
import subprocess
import sys
import traceback
from collections.abc import Sequence
from pathlib import Path
from typing import Any, LiteralString

import psycopg
import pytest
from pydantic import SecretStr

from app.config import BACKEND_DIR, AppEnv, Settings
from app.test_database_guard import (
    INTEGRATION_TEST_LOCK_KEY,
    TEST_DATABASE,
    TEST_ROLE,
    UNSAFE_LIBPQ_VARIABLES,
    DatabaseTarget,
    UnsafeTestDatabaseError,
    claim_exclusive_test_database,
    connect_to_test_database,
    parse_test_database_url,
    validate_test_database,
    verify_connected_identity,
)

# A synthetic credential: it must never appear in an error message or traceback.
FAKE_CREDENTIAL = "Synthetic-Cred-7f3a9c"
GOOD = f"postgresql://ato_test:{FAKE_CREDENTIAL}@localhost:5433/against_the_odds_test"
DEV = f"postgresql://ato_dev:{FAKE_CREDENTIAL}@localhost:5433/against_the_odds"
GOOD_IDENTITY = (TEST_DATABASE, TEST_ROLE, TEST_ROLE, "127.0.0.1", 5433, "off")


def loopback_resolver(_host: str, _port: int) -> list[str]:
    return ["127.0.0.1", "::1"]


def make_settings(test_url: str | None = GOOD, *, app_env: AppEnv = "test", database_url: str | None = DEV) -> Settings:
    # Explicit values take priority over the environment and _env_file=None skips backend/.env,
    # so these tests never depend on the developer's own configuration.
    return Settings(
        _env_file=None,
        app_env=app_env,
        test_database_url=None if test_url is None else SecretStr(test_url),
        database_url=None if database_url is None else SecretStr(database_url),
    )


def validate(test_url: str | None = GOOD, *, environ: dict[str, str] | None = None, **options: Any) -> DatabaseTarget:
    return validate_test_database(make_settings(test_url, **options), environ=environ or {}, resolve=loopback_resolver)


def assert_reveals_nothing(error: BaseException) -> None:
    # The message must not quote the URL, and no chained exception (for example libpq's own
    # parser error) may be printed with it.
    shown = "".join(traceback.format_exception_only(error))
    assert FAKE_CREDENTIAL not in shown
    assert "@" not in shown  # no user@host part of a URL
    assert error.__cause__ is None
    assert error.__context__ is None or error.__suppress_context__


def rejects(test_url: str | None, match: str, **options: Any) -> None:
    with pytest.raises(UnsafeTestDatabaseError, match=match) as caught:
        validate(test_url, **options)
    assert_reveals_nothing(caught.value)


class FakeSession:
    """Stands in for a psycopg connection: returns the given rows in order and records queries."""

    def __init__(self, *rows: tuple[Any, ...] | None) -> None:
        self.rows = list(rows)
        self.queries: list[str] = []
        self.closed = False

    def execute(self, query: LiteralString, params: Sequence[object] | None = None, /) -> FakeSession:
        self.queries.append(query)
        return self

    def fetchone(self) -> tuple[Any, ...] | None:
        return self.rows.pop(0)

    def close(self) -> None:
        self.closed = True


# ---- Reading connection URLs (JavaScript: describeDatabaseUrl) ----


def test_parse_reads_the_parameters_libpq_will_use_without_the_password() -> None:
    assert parse_test_database_url(GOOD) == {
        "user": "ato_test",
        "host": "localhost",
        "port": "5433",
        "dbname": "against_the_odds_test",
    }


def test_parse_reads_ipv6_loopback_and_socket_directories() -> None:
    assert parse_test_database_url("postgresql://ato_test@[::1]:5433/against_the_odds_test")["host"] == "::1"
    assert parse_test_database_url("postgresql:///against_the_odds_test?host=%2Ftmp")["host"] == "/tmp"  # noqa: S108 (a socket path being parsed, not a temporary file)


def test_parse_uses_query_string_parameters_as_libpq_does() -> None:
    params = parse_test_database_url(
        "postgresql://?host=localhost&hostaddr=127.0.0.1&port=5433&dbname=against_the_odds_test&user=ato_test"
    )
    assert params == {
        "host": "localhost",
        "hostaddr": "127.0.0.1",
        "port": "5433",
        "dbname": "against_the_odds_test",
        "user": "ato_test",
    }


# ---- Validating the configuration (JavaScript: assertSafeTestDatabase) ----


@pytest.mark.parametrize(
    "url",
    [
        GOOD,
        "postgresql://ato_test@127.0.0.1:5433/against_the_odds_test",
        "postgres://ato_test@[::1]:5433/against_the_odds_test",
        "postgresql://ato_test@localhost:5433/against_the_odds_test?hostaddr=127.0.0.1&connect_timeout=5",
        "postgresql://?host=localhost&port=5433&dbname=against_the_odds_test&user=ato_test",
    ],
)
def test_accepts_the_dedicated_local_test_database(url: str) -> None:
    target = validate(url)
    assert (target.port, target.dbname, target.user) == ("5433", TEST_DATABASE, TEST_ROLE)


@pytest.mark.parametrize("url", [None, "", "   "])
def test_requires_test_database_url_and_never_falls_back_to_database_url(url: str | None) -> None:
    rejects(url, "TEST_DATABASE_URL is required", database_url=GOOD)


@pytest.mark.parametrize(
    ("url", "match"),
    [
        (
            f"postgresql://ato_test:{FAKE_CREDENTIAL}@ep-x.us-east-2.aws.neon.tech:5433/{TEST_DATABASE}",
            "on this machine",
        ),
        (f"postgresql://ato_test@192.168.1.20:5433/{TEST_DATABASE}", "on this machine"),
        (f"postgresql://ato_test@0.0.0.0:5433/{TEST_DATABASE}", "on this machine"),
        (f"postgresql://?host=db.example.com&port=5433&dbname={TEST_DATABASE}&user=ato_test", "on this machine"),
        (f"postgresql://ato_test@localhost:5433/{TEST_DATABASE}?hostaddr=10.0.0.5", "not a loopback address"),
    ],
)
def test_rejects_remote_hosts_and_addresses(url: str, match: str) -> None:
    rejects(url, match)


@pytest.mark.parametrize(
    ("dbname", "match"),
    [
        ("against_the_odds", "names the development database"),
        ("test_against_the_odds", f"must name the database {TEST_DATABASE}"),
        ("another_test", f"must name the database {TEST_DATABASE}"),
        ("", "must set dbname explicitly"),
    ],
)
def test_rejects_every_database_except_the_test_database(dbname: str, match: str) -> None:
    rejects(f"postgresql://ato_test@localhost:5433/{dbname}", match)


@pytest.mark.parametrize(
    ("url", "match"),
    [
        (f"postgresql:///{TEST_DATABASE}?port=5433&user=ato_test", "must set host explicitly"),
        (f"postgresql:///{TEST_DATABASE}?host=%2Ftmp&port=5433&user=ato_test", "not through a Unix socket"),
        (f"postgresql:///{TEST_DATABASE}?host=%40abstract&port=5433&user=ato_test", "not through a Unix socket"),
        (f"mysql://ato_test@localhost:5433/{TEST_DATABASE}", "must be a postgresql:// URL"),
        (f"host=localhost port=5433 dbname={TEST_DATABASE} user=ato_test", "must be a postgresql:// URL"),
        (f" {GOOD}", "must be a postgresql:// URL"),
        ("not a url", "must be a postgresql:// URL"),
        (f"postgresql://ato_test:{FAKE_CREDENTIAL}@localhost:5433/{TEST_DATABASE}?nonsense=1", "not a valid"),
    ],
)
def test_rejects_missing_hosts_unix_sockets_and_malformed_urls(url: str, match: str) -> None:
    rejects(url, match)


@pytest.mark.parametrize(
    ("url", "database_url", "match"),
    [
        (GOOD, GOOD, "are the same"),
        (GOOD, f"postgresql://other@127.0.0.1:5433/{TEST_DATABASE}", "names the test database too"),
        (GOOD, "postgresql://ato_test@localhost:5433/against_the_odds", "use the same role"),
        (f"postgresql://ato_dev@localhost:5433/{TEST_DATABASE}", DEV, "development role"),
        (f"postgresql://postgres@localhost:5433/{TEST_DATABASE}", DEV, f"must connect as the role {TEST_ROLE}"),
        (f"postgresql://localhost:5433/{TEST_DATABASE}", DEV, "must set user explicitly"),
    ],
)
def test_rejects_the_development_database_and_role(url: str, database_url: str, match: str) -> None:
    rejects(url, match, database_url=database_url)


@pytest.mark.parametrize(
    ("port", "match"),
    [
        (":5432", "must use port 5433"),
        (":6543", "must use port 5433"),
        (":05433", "must use port 5433"),
        ("", "must set port explicitly"),
    ],
)
def test_rejects_every_port_except_5433(port: str, match: str) -> None:
    # Stricter than the Express guard, which allowed any local port.
    rejects(f"postgresql://ato_test@localhost{port}/{TEST_DATABASE}", match)


# ---- Checking the live connection (JavaScript: assertConnectedToTestDatabase) ----


def test_identity_check_passes_for_the_test_database_and_role() -> None:
    verify_connected_identity(FakeSession(GOOD_IDENTITY))


@pytest.mark.parametrize(
    ("identity", "match"),
    [
        (("against_the_odds", *GOOD_IDENTITY[1:]), "database other than"),
        ((TEST_DATABASE, "ato_dev", "ato_dev", *GOOD_IDENTITY[3:]), "role other than"),
        ((TEST_DATABASE, TEST_ROLE, "sangyetenphel", *GOOD_IDENTITY[3:]), "role other than"),
        ((*GOOD_IDENTITY[:5], "on"), "superuser"),
        ((*GOOD_IDENTITY[:3], None, None, "off"), "over TCP to a loopback address"),
        ((*GOOD_IDENTITY[:3], "192.168.1.20", 5433, "off"), "over TCP to a loopback address"),
        ((*GOOD_IDENTITY[:4], 5432, "off"), "not connected to port 5433"),
        (None, "could not be read"),
    ],
)
def test_identity_check_refuses_any_other_connection(identity: tuple[Any, ...] | None, match: str) -> None:
    with pytest.raises(UnsafeTestDatabaseError, match=match):
        verify_connected_identity(FakeSession(identity))


# ---- Loading the configuration in a separate process (JavaScript: env.js in test mode) ----

GUARD_SCRIPT = (
    "from app.config import Settings\n"
    "from app.test_database_guard import validate_test_database\n"
    "validate_test_database(Settings(_env_file=None))\n"
    "print('configuration accepted')\n"
)


def run_guard_in_subprocess(tmp_path: Path, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    # A clean environment (no PG* variables, no backend/.env) and an empty working directory.
    clean_env = {"PATH": os.environ["PATH"], "PYTHONPATH": str(BACKEND_DIR), "APP_ENV": "test", **env}
    return subprocess.run(
        [sys.executable, "-c", GUARD_SCRIPT],
        cwd=tmp_path,
        env=clean_env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def test_configuration_fails_before_connecting_when_test_database_url_is_missing(tmp_path: Path) -> None:
    result = run_guard_in_subprocess(tmp_path, {"DATABASE_URL": DEV})
    assert result.returncode != 0
    assert "TEST_DATABASE_URL is required" in result.stderr
    assert FAKE_CREDENTIAL not in result.stderr + result.stdout


def test_configuration_fails_for_a_remote_database(tmp_path: Path) -> None:
    remote = f"postgresql://ato_test:{FAKE_CREDENTIAL}@ep-x.neon.tech:5433/{TEST_DATABASE}"
    result = run_guard_in_subprocess(tmp_path, {"TEST_DATABASE_URL": remote})
    assert result.returncode != 0
    assert "on this machine" in result.stderr
    assert FAKE_CREDENTIAL not in result.stderr + result.stdout


def test_configuration_accepts_the_local_test_database(tmp_path: Path) -> None:
    result = run_guard_in_subprocess(tmp_path, {"DATABASE_URL": DEV, "TEST_DATABASE_URL": GOOD})
    assert result.returncode == 0, result.stderr
    assert "configuration accepted" in result.stdout


def test_pytest_refuses_showlocals_in_test_mode() -> None:
    # --showlocals would print the connection string from the guard's local variables.
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "--showlocals", "-p", "no:cacheprovider", "tests/test_health.py"],
        cwd=BACKEND_DIR,
        env={"PATH": os.environ["PATH"], "APP_ENV": "test", "TEST_DATABASE_URL": GOOD},
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == pytest.ExitCode.USAGE_ERROR
    assert "--showlocals is disabled when APP_ENV=test" in result.stderr
    assert FAKE_CREDENTIAL not in result.stdout + result.stderr


# ---- Python-specific checks ----


@pytest.mark.parametrize(
    ("url", "match"),
    [
        (f"{GOOD}?host=localhost", "both in the URL and in its query string"),
        (f"{GOOD}?port=5433", "both in the URL and in its query string"),
        (f"{GOOD}?dbname={TEST_DATABASE}", "both in the URL and in its query string"),
        (f"{GOOD}?user=ato_test", "both in the URL and in its query string"),
        (
            f"postgresql://?host=localhost&host=localhost&port=5433&dbname={TEST_DATABASE}&user=ato_test",
            "more than once",
        ),
        (f"postgresql://ato_test@localhost:5433,127.0.0.1:5433/{TEST_DATABASE}", "more than one host"),
        (f"postgresql://?host=localhost,127.0.0.1&port=5433&dbname={TEST_DATABASE}&user=ato_test", "more than one"),
        (f"{GOOD}?service=ato", "do not allow: service"),
        (f"{GOOD}?options=-c%20role%3Dato_dev", "do not allow: options"),
        (f"{GOOD}?target_session_attrs=any", "do not allow: target_session_attrs"),
    ],
)
def test_rejects_ambiguous_or_unsupported_connection_parameters(url: str, match: str) -> None:
    rejects(url, match)


@pytest.mark.parametrize("variable", UNSAFE_LIBPQ_VARIABLES)
@pytest.mark.parametrize("value", ["anything", ""])
def test_rejects_libpq_variables_that_could_redirect_the_connection(variable: str, value: str) -> None:
    rejects(GOOD, variable, environ={variable: value})


def test_fallback_only_libpq_variables_cannot_override_an_explicit_url() -> None:
    # PGHOST and PGPORT are set in this project's shell (PGPORT points at the EnterpriseDB
    # server). libpq only uses them for parameters the URL leaves out, and the URL must set
    # them all, so the target stays the one in the URL.
    environ = {"PGHOST": "db.example.com", "PGPORT": "5432", "PGDATABASE": "against_the_odds", "PGUSER": "ato_dev"}
    target = validate(GOOD, environ=environ)
    assert target == DatabaseTarget(host="localhost", hostaddr=None, port="5433", dbname=TEST_DATABASE, user=TEST_ROLE)


@pytest.mark.parametrize("addresses", [["127.0.0.1", "10.0.0.5"], ["192.168.1.20"], []])
def test_the_host_must_resolve_only_to_loopback_addresses(addresses: list[str]) -> None:
    with pytest.raises(UnsafeTestDatabaseError, match="resolve only to loopback"):
        validate_test_database(make_settings(), environ={}, resolve=lambda _host, _port: addresses)


def test_an_unresolvable_host_is_rejected() -> None:
    def fail(_host: str, _port: int) -> list[str]:
        raise OSError("resolver unavailable")

    with pytest.raises(UnsafeTestDatabaseError, match="could not be resolved"):
        validate_test_database(make_settings(), environ={}, resolve=fail)


@pytest.mark.parametrize("app_env", ["development", "production"])
def test_requires_app_env_test(app_env: AppEnv) -> None:
    rejects(GOOD, "require APP_ENV=test", app_env=app_env)


def test_settings_never_show_connection_strings() -> None:
    settings = make_settings()
    assert FAKE_CREDENTIAL not in repr(settings)
    assert FAKE_CREDENTIAL not in str(settings.model_dump())


def test_malformed_url_errors_hide_the_parser_message() -> None:
    # libpq's message can quote part of the URL, so it is suppressed, not chained.
    with pytest.raises(UnsafeTestDatabaseError) as caught:
        parse_test_database_url(f"postgresql://ato_test:{FAKE_CREDENTIAL}@localhost:5433/{TEST_DATABASE}?bad=1")
    assert caught.value.__suppress_context__
    assert_reveals_nothing(caught.value)


# ---- Connecting: nothing is attempted until every check passes ----


@pytest.mark.parametrize(
    ("options", "environ"),
    [
        ({"test_url": None}, {}),
        ({"test_url": f"postgresql://ato_test@ep-x.neon.tech:5433/{TEST_DATABASE}"}, {}),
        ({"test_url": "postgresql://ato_test@localhost:5432/against_the_odds_test"}, {}),
        ({"test_url": f"postgresql://ato_dev@localhost:5433/{TEST_DATABASE}"}, {}),
        ({"test_url": f"postgresql:///{TEST_DATABASE}?host=%2Ftmp&port=5433&user=ato_test"}, {}),
        ({"app_env": "development"}, {}),
        ({}, {"PGHOSTADDR": "10.0.0.5"}),
    ],
)
def test_unsafe_configurations_never_attempt_a_connection(options: dict[str, Any], environ: dict[str, str]) -> None:
    attempts: list[str] = []

    def connect(url: str) -> FakeSession:
        attempts.append(url)
        return FakeSession(GOOD_IDENTITY, (True,), (0,))

    with pytest.raises(UnsafeTestDatabaseError) as caught:
        connect_to_test_database(make_settings(**options), connect, environ=environ, resolve=loopback_resolver)
    assert attempts == []
    assert_reveals_nothing(caught.value)


def test_a_safe_configuration_connects_once_then_verifies_and_claims_the_database() -> None:
    session = FakeSession(GOOD_IDENTITY, (True,), (0,))
    attempts: list[str] = []

    def connect(url: str) -> FakeSession:
        attempts.append(url)
        return session

    assert connect_to_test_database(make_settings(), connect, environ={}, resolve=loopback_resolver) is session
    assert attempts == [GOOD]
    assert ["current_database()" in session.queries[0], "pg_try_advisory_lock" in session.queries[1]] == [True, True]
    assert not session.closed


@pytest.mark.parametrize(
    ("rows", "match"),
    [
        ((("against_the_odds", *GOOD_IDENTITY[1:]),), "database other than"),
        ((GOOD_IDENTITY, (False,)), "holds the test database lock"),
        ((GOOD_IDENTITY, (True,), (1,)), "Other sessions are connected"),
    ],
)
def test_the_connection_is_closed_when_a_live_check_fails(rows: tuple[tuple[Any, ...], ...], match: str) -> None:
    session = FakeSession(*rows)
    with pytest.raises(UnsafeTestDatabaseError, match=match):
        connect_to_test_database(make_settings(), lambda _url: session, environ={}, resolve=loopback_resolver)
    assert session.closed


def test_the_claim_uses_the_shared_advisory_lock_key() -> None:
    session = FakeSession((True,), (0,))
    claim_exclusive_test_database(session)
    assert "pg_try_advisory_lock" in session.queries[0]
    assert INTEGRATION_TEST_LOCK_KEY == 0x41544F5F54455354


# ---- The real local test database (read-only) ----


@pytest.mark.database
@pytest.mark.standalone_database  # claims the lock itself, so it runs before the shared lifecycle
def test_the_local_test_database_passes_every_check(database_settings: Settings) -> None:
    session = connect_to_test_database(
        database_settings,
        # Read-only: Stage 1 never changes the test database.
        lambda url: psycopg.connect(url, autocommit=True, options="-c default_transaction_read_only=on"),
    )
    try:
        row = session.execute(
            "SELECT current_database(), current_user, current_setting('default_transaction_read_only')"
        ).fetchone()
        assert row == (TEST_DATABASE, TEST_ROLE, "on")
    finally:
        session.close()
