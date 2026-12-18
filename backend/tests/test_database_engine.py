"""The application's database engine, without a database: validation, URL, pool and lifecycle.

Every URL and credential here is synthetic, and the autouse fixture in conftest.py fails any
test that tries to open a connection.
"""

import traceback
from collections.abc import Sequence
from typing import Any, LiteralString

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.config import AppEnv, Settings
from app.db import engine as engine_module
from app.db.engine import (
    APPLICATION_NAME,
    CONNECT_TIMEOUT_SECONDS,
    MAX_OVERFLOW,
    POOL_SIZE,
    POOL_TIMEOUT_SECONDS,
    Database,
    DatabaseConfigurationError,
    connection_parameters,
    create_database_engine,
    engine_url,
    open_application_database,
)
from app.db.safety import (
    SESSION_FORMAT_VARIABLES,
    UNSAFE_LIBPQ_VARIABLES,
    verify_identity,
    verify_role_privileges,
)
from app.main import create_app
from app.test_database_guard import UnsafeTestDatabaseError

FAKE_CREDENTIAL = "Synthetic-Cred-7f3a9c"
DEV = f"postgresql://ato_dev:{FAKE_CREDENTIAL}@localhost:5433/against_the_odds"
TEST = f"postgresql://ato_test:{FAKE_CREDENTIAL}@localhost:5433/against_the_odds_test"
DEV_IDENTITY = ("against_the_odds", "ato_dev", "ato_dev", "127.0.0.1", 5433, "off")
ORDINARY_ROLE = (False, False, False, False, False, 0)


def loopback_resolver(_host: str, _port: int) -> list[str]:
    return ["127.0.0.1", "::1"]


def make_settings(
    app_env: AppEnv = "development", *, database_url: str | None = DEV, test_url: str | None = TEST
) -> Settings:
    return Settings(
        _env_file=None,
        app_env=app_env,
        database_url=None if database_url is None else SecretStr(database_url),
        test_database_url=None if test_url is None else SecretStr(test_url),
        jwt_secret=SecretStr("synthetic-jwt-secret-for-engine-tests-only"),
    )


def parameters(settings: Settings, environ: dict[str, str] | None = None) -> dict[str, str]:
    return connection_parameters(settings, environ=environ or {}, resolve=loopback_resolver)


def assert_reveals_nothing(error: BaseException) -> None:
    shown = "".join(traceback.format_exception(error))
    assert FAKE_CREDENTIAL not in shown
    assert "@localhost" not in shown


def refuses(url: str | None, match: str, environ: dict[str, str] | None = None) -> None:
    with pytest.raises(DatabaseConfigurationError, match=match) as caught:
        parameters(make_settings(database_url=url), environ)
    assert_reveals_nothing(caught.value)


class FakeSession:
    """Stands in for a psycopg connection: returns the given rows in order."""

    def __init__(self, *rows: tuple[Any, ...] | None) -> None:
        self.rows = list(rows)

    def execute(self, query: LiteralString, params: Sequence[object] | None = None, /) -> FakeSession:
        return self

    def fetchone(self) -> tuple[Any, ...] | None:
        return self.rows.pop(0)

    def close(self) -> None:
        pass


# ---- Development: DATABASE_URL must be explicit, local and the development database ----


def test_development_accepts_the_local_development_database() -> None:
    params = parameters(make_settings())
    assert {key: params[key] for key in ("host", "port", "dbname", "user")} == {
        "host": "localhost",
        "port": "5433",
        "dbname": "against_the_odds",
        "user": "ato_dev",
    }


@pytest.mark.parametrize("url", [None, "", "  "])
def test_development_requires_database_url(url: str | None) -> None:
    refuses(url, "DATABASE_URL is required")


@pytest.mark.parametrize(
    ("url", "match"),
    [
        ("postgresql://ato_dev@localhost:5433/against_the_odds", "must include the password"),
        (f"postgresql://ato_dev:{FAKE_CREDENTIAL}@localhost/against_the_odds", "must set port explicitly"),
        (f"postgresql://ato_dev:{FAKE_CREDENTIAL}@localhost:5433", "must set dbname explicitly"),
        (f"postgresql://:{FAKE_CREDENTIAL}@localhost:5433/against_the_odds", "must set user explicitly"),
        (f"postgresql:///against_the_odds?port=5433&user=ato_dev&password={FAKE_CREDENTIAL}", "must set host"),
        (f"postgresql://ato_dev:{FAKE_CREDENTIAL}@localhost:5432/against_the_odds", "must use port 5433"),
        (f"postgresql://ato_dev:{FAKE_CREDENTIAL}@ep-x.neon.tech:5433/against_the_odds", "on this machine"),
        (f"postgresql://ato_dev:{FAKE_CREDENTIAL}@10.0.0.5:5433/against_the_odds", "on this machine"),
        (
            f"postgresql:///against_the_odds?host=%2Ftmp&port=5433&user=ato_dev&password={FAKE_CREDENTIAL}",
            "not through a Unix socket",
        ),
        (
            f"postgresql://ato_dev:{FAKE_CREDENTIAL}@localhost:5433,127.0.0.1:5433/against_the_odds",
            "more than one host",
        ),
        (f"{DEV}?host=localhost", "both in the URL and in its query string"),
        (f"{DEV}?sslmode=disable&sslmode=require", "more than once"),
        (f"{DEV}?service=ato", "do not allow: service"),
        (f"{DEV}?options=-c%20role%3Dato_test", "do not allow: options"),
        (f"{DEV}?hostaddr=10.0.0.5", "not a loopback address"),
        (f"mysql://ato_dev:{FAKE_CREDENTIAL}@localhost:5433/against_the_odds", "must be a postgresql:// URL"),
        (f"postgresql://ato_test:{FAKE_CREDENTIAL}@localhost:5433/against_the_odds_test", "the test database or role"),
        (f"postgresql://ato_test:{FAKE_CREDENTIAL}@localhost:5433/against_the_odds", "the test database or role"),
        (f"postgresql://ato_dev:{FAKE_CREDENTIAL}@localhost:5433/postgres", "must name the database against_the_odds"),
        (
            f"postgresql://postgres:{FAKE_CREDENTIAL}@localhost:5433/against_the_odds",
            "must connect as the role ato_dev",
        ),
    ],
)
def test_development_refuses_unsafe_or_ambiguous_urls(url: str, match: str) -> None:
    refuses(url, match)


@pytest.mark.parametrize("variable", [*UNSAFE_LIBPQ_VARIABLES, *SESSION_FORMAT_VARIABLES])
def test_libpq_variables_that_change_the_connection_or_its_formats_are_refused(variable: str) -> None:
    refuses(DEV, variable, environ={variable: ""})


def test_pghost_and_pgport_cannot_redirect_an_explicit_url() -> None:
    environ = {"PGHOST": "db.example.com", "PGPORT": "5432", "PGDATABASE": "postgres", "PGUSER": "postgres"}
    params = parameters(make_settings(), environ)
    assert (params["host"], params["port"], params["dbname"], params["user"]) == (
        "localhost",
        "5433",
        "against_the_odds",
        "ato_dev",
    )


def test_a_host_resolving_outside_this_machine_is_refused() -> None:
    with pytest.raises(DatabaseConfigurationError, match="resolve only to loopback"):
        connection_parameters(make_settings(), environ={}, resolve=lambda _host, _port: ["127.0.0.1", "192.168.1.9"])


# ---- Test and production ----


def test_the_test_environment_uses_only_test_database_url_through_the_guard() -> None:
    params = parameters(make_settings("test"))
    assert (params["dbname"], params["user"]) == ("against_the_odds_test", "ato_test")


def test_the_test_environment_never_falls_back_to_database_url() -> None:
    with pytest.raises(UnsafeTestDatabaseError, match="never fall back to DATABASE_URL"):
        parameters(make_settings("test", test_url=None))


def test_the_test_environment_refuses_the_development_database() -> None:
    with pytest.raises(UnsafeTestDatabaseError, match="development database"):
        parameters(make_settings("test", test_url=DEV))


def test_production_connections_are_not_enabled_yet() -> None:
    with pytest.raises(DatabaseConfigurationError, match="approved release") as caught:
        parameters(make_settings("production", database_url=DEV.replace("localhost", "ep-x.neon.tech")))
    assert_reveals_nothing(caught.value)


# ---- The engine URL and pool ----


def test_the_engine_url_is_built_from_explicit_parameters() -> None:
    url = engine_url(parameters(make_settings()))
    assert url.drivername == "postgresql+psycopg"
    assert (url.host, url.port, url.database, url.username) == ("localhost", 5433, "against_the_odds", "ato_dev")
    assert url.password == FAKE_CREDENTIAL
    assert dict(url.query) == {"connect_timeout": str(CONNECT_TIMEOUT_SECONDS), "application_name": APPLICATION_NAME}


def test_url_settings_for_timeout_and_name_are_kept() -> None:
    url = engine_url(parameters(make_settings(database_url=f"{DEV}?connect_timeout=3&sslmode=disable")))
    assert dict(url.query) == {"connect_timeout": "3", "sslmode": "disable", "application_name": APPLICATION_NAME}


def test_the_engine_url_never_shows_the_password() -> None:
    url = engine_url(parameters(make_settings()))
    assert FAKE_CREDENTIAL not in str(url)
    assert FAKE_CREDENTIAL not in repr(url)


def test_the_engine_uses_the_approved_pool_settings_and_opens_no_connection() -> None:
    # The autouse fixture fails the test if anything tries to connect.
    engine = create_database_engine(make_settings(), environ={}, resolve=loopback_resolver)
    try:
        pool: Any = engine.pool
        assert (POOL_SIZE, MAX_OVERFLOW, POOL_TIMEOUT_SECONDS) == (5, 5, 10)
        assert (pool.size(), pool._max_overflow, pool._timeout, pool._pre_ping) == (5, 5, 10, True)
        assert pool.checkedout() == 0
        assert engine.hide_parameters is True
        assert FAKE_CREDENTIAL not in repr(engine)
    finally:
        engine.dispose()


def test_a_smaller_pool_can_be_requested() -> None:
    engine = create_database_engine(make_settings(), pool_size=2, max_overflow=1, environ={}, resolve=loopback_resolver)
    pool: Any = engine.pool
    assert (pool.size(), pool._max_overflow) == (2, 1)
    engine.dispose()


def test_invalid_settings_never_create_an_engine(monkeypatch: pytest.MonkeyPatch) -> None:
    created: list[object] = []
    monkeypatch.setattr(engine_module, "create_engine", lambda *args, **kwargs: created.append(args))
    with pytest.raises(DatabaseConfigurationError):
        create_database_engine(make_settings(database_url=DEV.replace("5433", "5432")), environ={})
    assert created == []


# ---- Identity and privileges of every new connection ----


def test_identity_checks_accept_the_development_database() -> None:
    verify_identity(
        FakeSession(DEV_IDENTITY),
        database="against_the_odds",
        role="ato_dev",
        refusal="Refusing",
        error=DatabaseConfigurationError,
    )
    verify_role_privileges(FakeSession(ORDINARY_ROLE), refusal="Refusing", error=DatabaseConfigurationError)


@pytest.mark.parametrize(
    ("identity", "match"),
    [
        (None, "could not be read"),
        (("against_the_odds_test", *DEV_IDENTITY[1:]), "database other than against_the_odds"),
        (("against_the_odds", "ato_test", "ato_test", "127.0.0.1", 5433, "off"), "role other than ato_dev"),
        (("against_the_odds", "ato_dev", "postgres", "127.0.0.1", 5433, "off"), "role other than ato_dev"),
        ((*DEV_IDENTITY[:5], "on"), "superuser"),
        (("against_the_odds", "ato_dev", "ato_dev", None, 5433, "off"), "loopback"),
        (("against_the_odds", "ato_dev", "ato_dev", "10.0.0.5", 5433, "off"), "loopback"),
        (("against_the_odds", "ato_dev", "ato_dev", "127.0.0.1", 5432, "off"), "port 5433"),
    ],
)
def test_identity_checks_refuse_any_other_connection(identity: tuple[Any, ...] | None, match: str) -> None:
    with pytest.raises(DatabaseConfigurationError, match=match):
        verify_identity(
            FakeSession(identity),
            database="against_the_odds",
            role="ato_dev",
            refusal="Refusing",
            error=DatabaseConfigurationError,
        )


@pytest.mark.parametrize(
    "privileges",
    [
        (True, False, False, False, False, 0),
        (False, True, False, False, False, 0),
        (False, False, True, False, False, 0),
        (False, False, False, True, False, 0),
        (False, False, False, False, True, 0),
        (False, False, False, False, False, 1),
        None,
    ],
)
def test_roles_with_extra_privileges_or_memberships_are_refused(privileges: tuple[Any, ...] | None) -> None:
    with pytest.raises(DatabaseConfigurationError, match="administrative privileges"):
        verify_role_privileges(FakeSession(privileges), refusal="Refusing", error=DatabaseConfigurationError)


def test_connection_checks_end_their_transaction_even_when_they_fail() -> None:
    class Recorder:
        rolled_back = False

        def rollback(self) -> None:
            self.rolled_back = True

    def failing_check(_session: Any) -> None:
        raise DatabaseConfigurationError("refused")

    recorder = Recorder()
    with pytest.raises(DatabaseConfigurationError):
        engine_module._run_hooks(recorder, (failing_check,))
    assert recorder.rolled_back


# ---- Application lifecycle ----


def test_importing_the_application_opens_no_connection() -> None:
    # Re-imported deliberately, while the autouse fixture blocks every connection.
    import importlib

    import app.main

    importlib.reload(app.main)


def test_the_application_creates_its_engine_at_startup_and_disposes_it_at_shutdown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    disposed: list[Database] = []
    original_dispose = Database.dispose

    def record_dispose(self: Database) -> None:
        disposed.append(self)
        original_dispose(self)

    monkeypatch.setattr(Database, "dispose", record_dispose)
    for variable in (*UNSAFE_LIBPQ_VARIABLES, *SESSION_FORMAT_VARIABLES):
        monkeypatch.delenv(variable, raising=False)
    app = create_app(make_settings())
    assert not hasattr(app.state, "resources")  # nothing exists before startup

    with TestClient(app) as client:
        database = app.state.resources.database
        assert isinstance(database, Database)
        assert client.get("/").status_code == 200  # /api/health would connect (blocked in unit tests)
        assert database.engine.pool.checkedout() == 0  # type: ignore[attr-defined]
    assert disposed == [database]


def test_a_supplied_database_is_used_and_left_to_its_owner(monkeypatch: pytest.MonkeyPatch) -> None:
    database = Database(create_database_engine(make_settings(), environ={}, resolve=loopback_resolver))
    disposed: list[Database] = []
    monkeypatch.setattr(Database, "dispose", lambda self: disposed.append(self))
    app = create_app(make_settings("test"), database=database)
    with TestClient(app):
        assert app.state.resources.database is database
    assert disposed == []


@pytest.mark.parametrize(
    ("app_env", "match"), [("test", "protected test lifecycle"), ("production", "approved release")]
)
def test_the_application_never_opens_its_own_test_or_production_database(app_env: AppEnv, match: str) -> None:
    with pytest.raises(DatabaseConfigurationError, match=match):
        open_application_database(make_settings(app_env))
