"""Production settings and the production database rules, without any database or network.

Every URL, host and credential here is synthetic (the .example domain is reserved and never
resolves), and the autouse fixture in conftest.py fails any test that tries to connect. The real
TLS connection is rehearsed against a disposable local server (tests/release_rehearsal).
"""

import traceback
from collections.abc import Sequence
from pathlib import Path
from typing import Any, LiteralString

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.api import lifespan as lifespan_module
from app.config import ConfigurationError, Settings, check_production_settings, load_settings, production_problems
from app.db import production as production_module
from app.db.engine import (
    PRODUCTION_POOL_RECYCLE_SECONDS,
    DatabaseConfigurationError,
    _connect_arguments,
    connection_parameters,
    create_database_engine,
    engine_url,
)
from app.db.production import (
    ProductionDatabaseError,
    ProductionTarget,
    production_parameters,
    system_certificate_bundle,
    verify_production_identity,
)
from app.main import create_app

FAKE_CREDENTIAL = "Synthetic-Prod-Cred-41d8"
HOST = "ep-quiet-river-a1b2c3.us-east-1.aws.neon.example"
POOLED_HOST = "ep-quiet-river-a1b2c3-pooler.us-east-1.aws.neon.example"
NEON = f"postgresql://app_owner:{FAKE_CREDENTIAL}@{HOST}/appdb?sslmode=verify-full&channel_binding=require"
JWT_SECRET = "synthetic-jwt-secret-for-production-tests-only"  # noqa: S105 - synthetic
ORIGIN = "https://againsttheodds.vercel.app"


def production_settings(database_url: str | None = NEON, **overrides: Any) -> Settings:
    # Every setting the checks read is given explicitly: CI exports TEST_DATABASE_URL (and APP_ENV)
    # for the database tests, and pydantic would otherwise read them from the environment.
    values: dict[str, Any] = {
        "app_env": "production",
        "test_database_url": None,
        "database_url": None if database_url is None else SecretStr(database_url),
        "jwt_secret": SecretStr(JWT_SECRET),
        "client_origin": ORIGIN,
        "trusted_proxy_hops": 1,
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


def params(url: str = NEON, environ: dict[str, str] | None = None, **overrides: Any) -> dict[str, str]:
    return production_parameters(production_settings(url, **overrides), environ or {})


def assert_reveals_nothing(error: BaseException) -> None:
    shown = "".join(traceback.format_exception(error))
    assert FAKE_CREDENTIAL not in shown
    assert HOST not in shown
    assert "neon.example" not in shown


# ---- Accepted URLs ----


def test_a_neon_url_with_verified_tls_is_accepted_with_explicit_defaults() -> None:
    result = params()
    assert result["host"] == HOST
    assert result["port"] == "5432"  # explicit, so PGPORT can never fill it in
    assert (result["dbname"], result["user"]) == ("appdb", "app_owner")
    assert result["sslmode"] == "verify-full"
    assert result["sslrootcert"] == system_certificate_bundle()  # the operating system's CA bundle
    assert result["channel_binding"] == "require"


def test_this_machine_has_a_system_certificate_bundle() -> None:
    # Also true on CI's Ubuntu, like Render's: /etc/ssl/certs/ca-certificates.crt or Python's default.
    bundle = system_certificate_bundle()
    assert bundle is not None
    assert Path(bundle).is_file()


def test_sslrootcert_system_is_resolved_to_the_bundle_file() -> None:
    # psycopg's binary libpq would look for "system" in its own build directory, which does not exist.
    assert params(f"{NEON}&sslrootcert=system")["sslrootcert"] == system_certificate_bundle()


def test_the_bundle_is_the_first_existing_candidate(tmp_path: Path) -> None:
    second = tmp_path / "second.pem"
    second.write_text("synthetic")
    assert system_certificate_bundle((str(tmp_path / "missing.pem"), str(second))) == str(second)
    assert system_certificate_bundle((str(tmp_path / "missing.pem"),)) is None


def test_without_a_system_bundle_production_refuses_to_connect(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(production_module, "system_certificate_bundle", lambda: None)
    with pytest.raises(ProductionDatabaseError, match="No system CA certificate bundle"):
        params()


def test_an_absolute_certificate_file_may_replace_the_system_store(tmp_path: Path) -> None:
    bundle = tmp_path / "roots.pem"
    bundle.write_text("synthetic")
    assert params(f"{NEON}&sslrootcert={bundle}")["sslrootcert"] == str(bundle)


def test_a_server_on_another_local_port_is_allowed_for_the_release_rehearsal() -> None:
    url = f"postgresql://rehearsal_owner:{FAKE_CREDENTIAL}@localhost:5434/rehearsal?sslmode=verify-full"
    assert params(url)["port"] == "5434"


def test_libpq_variables_for_the_port_or_tls_cannot_weaken_an_explicit_url() -> None:
    # The URL fixes sslmode, and sslrootcert and the port are filled in explicitly.
    environ = {"PGSSLMODE": "disable", "PGPORT": "5433", "PGSSLROOTCERT": "/nonexistent/other.pem"}
    result = params(environ=environ)
    assert (result["sslmode"], result["port"], result["sslrootcert"]) == (
        "verify-full",
        "5432",
        system_certificate_bundle(),
    )


# ---- Refused URLs and settings ----


@pytest.mark.parametrize(
    ("url", "match"),
    [
        (NEON.replace("sslmode=verify-full", "sslmode=require"), "sslmode=verify-full"),
        (NEON.replace("sslmode=verify-full", "sslmode=verify-ca"), "sslmode=verify-full"),
        (NEON.replace("sslmode=verify-full", "sslmode=prefer"), "sslmode=verify-full"),
        (NEON.replace("sslmode=verify-full", "sslmode=disable"), "sslmode=verify-full"),
        (NEON.replace("sslmode=verify-full&", ""), "sslmode=verify-full"),
        (f"{NEON}&sslrootcert=roots.pem", "sslrootcert"),
        (f"{NEON}&sslrootcert=/nonexistent/roots.pem", "sslrootcert"),
        (NEON.replace("channel_binding=require", "channel_binding=disable"), "channel_binding"),
        (NEON.replace(HOST, "203.0.113.7"), "not an IP address"),
        (NEON.replace(HOST, "[2001:db8::1]"), "not an IP address"),
        (f"{NEON}&host=/var/run/postgresql", "both in the URL and in its query string"),
        (NEON.replace(f"@{HOST}/appdb", "@/appdb") + "&host=/var/run/postgresql", "Unix socket"),
        (NEON.replace(HOST, f"{HOST},{POOLED_HOST}"), "more than one host"),
        (NEON.replace(HOST, "localhost:5433"), "on this machine"),
        (NEON.replace(HOST, "127.0.0.1:5432"), "not an IP address"),
        (NEON.replace(HOST, "localhost"), "on this machine"),  # the default port 5432 is the local EDB server
        (NEON.replace("/appdb", "/against_the_odds"), "local development or test"),
        (NEON.replace("/appdb", "/against_the_odds_test"), "local development or test"),
        (NEON.replace("app_owner", "ato_dev"), "local development or test"),
        (NEON.replace("app_owner", "ato_test"), "local development or test"),
        (NEON.replace(f":{FAKE_CREDENTIAL}", ""), "password"),
        (NEON.replace("/appdb", "/"), "dbname"),
        (NEON.replace(HOST, f"{HOST}:abc"), "numeric port"),
        (NEON.replace(HOST, f"{HOST}:70000"), "numeric port"),
        (f"{NEON}&options=-c%20TimeZone%3DUTC", "do not allow: options"),
        (f"{NEON}&target_session_attrs=any", "do not allow: target_session_attrs"),
        (f"{NEON}&sslcert=/tmp/client.pem", "do not allow: sslcert"),
        (f"{NEON}&sslmode=verify-full", "more than once"),
        ("mysql://app_owner@db.example/appdb", "postgresql://"),
        (f" {NEON}", "postgresql://"),
    ],
)
def test_unsafe_or_unverified_production_urls_are_refused(url: str, match: str) -> None:
    with pytest.raises(ProductionDatabaseError, match=match) as caught:
        params(url)
    assert_reveals_nothing(caught.value)


@pytest.mark.parametrize("url", [None, "", "   "])
def test_production_requires_database_url(url: str | None) -> None:
    with pytest.raises(ProductionDatabaseError, match="DATABASE_URL is required"):
        params(url)  # type: ignore[arg-type]


def test_production_refuses_to_run_while_a_test_database_url_is_set() -> None:
    with pytest.raises(ProductionDatabaseError, match="TEST_DATABASE_URL must not be set") as caught:
        params(test_database_url=SecretStr(f"postgresql://ato_test:{FAKE_CREDENTIAL}@localhost:5433/x"))
    assert_reveals_nothing(caught.value)


@pytest.mark.parametrize("variable", ["PGHOSTADDR", "PGSERVICE", "PGSERVICEFILE", "PGSYSCONFDIR", "PGOPTIONS"])
def test_libpq_variables_that_could_redirect_the_connection_are_refused(variable: str) -> None:
    with pytest.raises(ProductionDatabaseError, match=variable):
        params(environ={variable: ""})


@pytest.mark.parametrize("variable", ["PGTZ", "PGDATESTYLE", "PGCLIENTENCODING"])
def test_production_keeps_the_servers_own_time_zone_and_formats(variable: str) -> None:
    # Prediction responses carry PostgreSQL's own timestamp text, as Express returns it.
    with pytest.raises(DatabaseConfigurationError, match=variable):
        connection_parameters(production_settings(), environ={variable: "UTC"})


# ---- The engine ----


def test_the_production_engine_keeps_tls_settings_and_opens_no_connection() -> None:
    engine = create_database_engine(production_settings(), environ={})
    try:
        url = engine.url
        assert url.host == HOST
        assert url.port == 5432
        assert url.database == "appdb"
        assert url.query["sslmode"] == "verify-full"
        assert url.query["sslrootcert"] == system_certificate_bundle()
        assert url.query["channel_binding"] == "require"
        assert FAKE_CREDENTIAL not in str(url)
        assert FAKE_CREDENTIAL not in repr(url)
        assert engine.pool._recycle == PRODUCTION_POOL_RECYCLE_SECONDS
        assert engine.pool.checkedout() == 0  # type: ignore[attr-defined]
    finally:
        engine.dispose()


def test_prepared_statements_are_off_only_for_the_pooled_endpoint() -> None:
    pooled = production_parameters(production_settings(NEON.replace(HOST, POOLED_HOST)), {})
    direct = production_parameters(production_settings(), {})
    assert _connect_arguments(production_settings(), pooled) == {"prepare_threshold": None}
    assert _connect_arguments(production_settings(), direct) == {}
    assert _connect_arguments(Settings(_env_file=None), direct) == {}
    assert ProductionTarget(POOLED_HOST, "5432", "appdb", "app_owner").pooled
    assert not ProductionTarget(HOST, "5432", "appdb", "app_owner").pooled
    assert not ProductionTarget("pooler.example", "5432", "appdb", "app_owner").pooled


def test_engine_errors_never_reveal_the_url() -> None:
    with pytest.raises(DatabaseConfigurationError) as caught:
        create_database_engine(production_settings(NEON.replace("verify-full", "require")), environ={})
    assert_reveals_nothing(caught.value)
    assert caught.value.__suppress_context__


def test_the_engine_url_for_production_has_no_hostaddr_or_unknown_parameters() -> None:
    url = engine_url(params())
    assert set(url.query) == {"sslmode", "sslrootcert", "channel_binding", "connect_timeout", "application_name"}


# ---- Each new connection ----


class FakePgconn:
    def __init__(self, ssl_in_use: bool) -> None:
        self.ssl_in_use = ssl_in_use


class FakeSession:
    def __init__(self, row: tuple[Any, ...] | None, *, tls: bool = True) -> None:
        self.row = row
        self.pgconn = FakePgconn(tls)

    def execute(self, query: LiteralString, params: Sequence[object] | None = None, /) -> FakeSession:
        return self

    def fetchone(self) -> tuple[Any, ...] | None:
        return self.row

    def close(self) -> None:
        pass


TARGET = ProductionTarget(HOST, "5432", "appdb", "app_owner")


def test_a_connection_to_the_named_database_and_role_over_tls_is_accepted() -> None:
    verify_production_identity(FakeSession(("appdb", "app_owner", "app_owner", "off")), TARGET, refusal="Refusing")


@pytest.mark.parametrize(
    ("session", "match"),
    [
        (FakeSession(("appdb", "app_owner", "app_owner", "off"), tls=False), "does not use TLS"),
        (FakeSession(None), "could not be read"),
        (FakeSession(("otherdb", "app_owner", "app_owner", "off")), "database other than"),
        (FakeSession(("appdb", "someone", "app_owner", "off")), "role other than"),
        (FakeSession(("appdb", "app_owner", "someone", "off")), "role other than"),
        (FakeSession(("appdb", "app_owner", "app_owner", "on")), "superuser"),
    ],
)
def test_any_other_connection_is_refused(session: FakeSession, match: str) -> None:
    with pytest.raises(ProductionDatabaseError, match=match):
        verify_production_identity(session, TARGET, refusal="Refusing")


# ---- Production settings ----


def test_complete_production_settings_have_no_problems() -> None:
    assert production_problems(production_settings()) == []
    check_production_settings(production_settings())


def test_other_environments_are_not_checked() -> None:
    assert production_problems(Settings(_env_file=None)) == []


@pytest.mark.parametrize(
    ("overrides", "problem"),
    [
        ({"database_url": None}, "DATABASE_URL must be set"),
        ({"test_database_url": SecretStr("postgresql://x@localhost:5433/y")}, "TEST_DATABASE_URL must not be set"),
        ({"jwt_secret": None}, "JWT_SECRET must be set"),
        ({"client_origin": "http://againsttheodds.vercel.app"}, "CLIENT_ORIGIN must list origins"),
        ({"client_origin": f"{ORIGIN}/"}, "CLIENT_ORIGIN must list origins"),
        ({"client_origin": "https://*.vercel.app"}, "CLIENT_ORIGIN must list origins"),
        ({"client_origin": " , "}, "CLIENT_ORIGIN must list origins"),
        ({"football_provider": "fixtures"}, "FOOTBALL_PROVIDER must be football-data"),
        ({"football_data_org_base_url": "http://api.football-data.org/v4"}, "FOOTBALL_DATA_ORG_BASE_URL"),
        ({"football_sync_enabled": True}, "FOOTBALL_DATA_ORG_TOKEN must be set"),
    ],
)
def test_incomplete_production_settings_are_refused(overrides: dict[str, Any], problem: str) -> None:
    values = {"database_url": SecretStr(NEON), **overrides}
    settings = production_settings(**values) if "database_url" in overrides else production_settings(**overrides)
    assert any(problem in item for item in production_problems(settings))
    with pytest.raises(ConfigurationError, match="Production settings are incomplete") as caught:
        check_production_settings(settings)
    assert_reveals_nothing(caught.value)
    assert "vercel.app" not in str(caught.value)
    assert "football-data.org/v4" not in str(caught.value)


def test_the_client_origin_and_proxy_hops_must_be_chosen_explicitly() -> None:
    settings = Settings(
        _env_file=None,
        app_env="production",
        test_database_url=None,
        database_url=SecretStr(NEON),
        jwt_secret=SecretStr(JWT_SECRET),
    )
    problems = production_problems(settings)
    assert "CLIENT_ORIGIN must be set to the frontend's origin" in problems
    assert any("TRUSTED_PROXY_HOPS must be set explicitly" in problem for problem in problems)
    # Choosing 0 deliberately is allowed: the setting only has to be made on purpose.
    assert production_problems(production_settings(trusted_proxy_hops=0)) == []


@pytest.mark.parametrize(
    "origins",
    [
        "https://againsttheodds.vercel.app",
        "https://againsttheodds.vercel.app,https://www.example.app:8443",
        "https://againsttheodds.vercel.app, http://localhost:5173",  # the release rehearsal
        "http://127.0.0.1:4173",
        "http://[::1]:5173",
    ],
)
def test_https_origins_and_local_rehearsal_origins_are_accepted(origins: str) -> None:
    assert production_problems(production_settings(client_origin=origins)) == []


def test_sync_with_a_token_is_complete() -> None:
    settings = production_settings(football_sync_enabled=True, football_data_org_token=SecretStr("synthetic-token"))
    assert production_problems(settings) == []


# ---- Startup ----


def test_incomplete_production_settings_stop_startup_before_anything_is_opened(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    opened: list[object] = []
    monkeypatch.setattr(lifespan_module, "open_application_database", lambda settings: opened.append(settings))
    app = create_app(production_settings(client_origin="http://againsttheodds.vercel.app"))
    with pytest.raises(ConfigurationError, match="CLIENT_ORIGIN"), TestClient(app):
        pass
    assert opened == []


def test_a_complete_production_app_starts_without_connecting_and_hides_the_docs() -> None:
    app = create_app(production_settings())
    with TestClient(app) as client:
        assert client.get("/").status_code == 200
        for path in ("/docs", "/redoc", "/openapi.json"):
            assert client.get(path).status_code == 404
        database = app.state.resources.database
        assert database.engine.url.query["sslmode"] == "verify-full"
        assert database.engine.pool.checkedout() == 0


def test_production_never_reads_the_env_file(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(f"TEST_DATABASE_URL={NEON}\nJWT_SECRET={JWT_SECRET}\nCLIENT_ORIGIN={ORIGIN}\n")
    monkeypatch.setitem(Settings.model_config, "env_file", env_file)
    for name in ("APP_ENV", "TEST_DATABASE_URL", "JWT_SECRET", "CLIENT_ORIGIN", "DATABASE_URL"):
        monkeypatch.delenv(name, raising=False)

    development = load_settings({})
    assert development.test_database_url is not None  # development and tests do read it

    monkeypatch.setenv("APP_ENV", "production")
    production = load_settings({"APP_ENV": "production"})
    assert production.app_env == "production"
    assert (production.test_database_url, production.jwt_secret) == (None, None)
    assert "client_origin" not in production.model_fields_set
