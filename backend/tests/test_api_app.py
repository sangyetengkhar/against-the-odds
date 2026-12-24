"""Application lifecycle, resource ownership, settings errors and the shared request helpers."""

import logging
import traceback
from collections.abc import Callable
from typing import Any

import pytest
from api_support import (
    JWT_SECRET,
    SENTINEL_PASSWORD,
    FakeDatabase,
    RecordingTransport,
    api_settings,
    build_app,
)
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError

import app.api.lifespan as lifespan_module
from app.api.request_values import bearer_token, node_header
from app.config import Settings
from app.db.engine import DatabaseConfigurationError
from app.football.service import FootballService
from app.main import create_app


class Recorder:
    def __init__(self) -> None:
        self.events: list[str] = []

    def closer(self, name: str, error: Exception | None = None) -> Callable[[], None]:
        def close() -> None:
            self.events.append(f"close {name}")
            if error is not None:
                raise error

        return close


@pytest.fixture
def owned(monkeypatch: pytest.MonkeyPatch) -> tuple[Recorder, FakeDatabase, RecordingTransport]:
    """Makes the application create fakes for the resources it owns, and records their closing."""
    recorder = Recorder()
    database = FakeDatabase()
    transport = RecordingTransport()
    client = transport.client()
    database.dispose = recorder.closer("database")  # type: ignore[method-assign]
    original_close = client.close

    def close_client() -> None:
        recorder.events.append("close HTTP client")
        original_close()

    client.close = close_client  # type: ignore[method-assign]
    monkeypatch.setattr(lifespan_module, "open_application_database", lambda _settings: database)
    monkeypatch.setattr(lifespan_module, "create_http_client", lambda: client)
    return recorder, database, transport


def test_creating_the_application_opens_nothing() -> None:
    database = FakeDatabase()
    transport = RecordingTransport()
    create_app(api_settings(), database=database, http_client=transport.client())

    assert database.connects == 0
    assert transport.requests == []


def test_startup_connects_to_nothing_and_shutdown_closes_in_reverse_order(
    owned: tuple[Recorder, FakeDatabase, RecordingTransport],
) -> None:
    recorder, database, transport = owned
    app = create_app(api_settings(app_env="development"))

    with TestClient(app):
        assert database.connects == 0
        assert transport.requests == []
        assert app.state.resources.database is database
        assert recorder.events == []

    assert recorder.events == ["close HTTP client", "close database"]
    assert not hasattr(app.state, "resources")


def test_resources_given_by_the_caller_are_not_closed() -> None:
    harness = build_app()
    with TestClient(harness.app) as client:
        client.get("/api/health")

    assert harness.database.disposed == 0
    # The injected HTTP client is still open: the caller closes it.
    assert harness.http_client.is_closed is False


def test_a_failed_startup_closes_what_was_already_created(
    owned: tuple[Recorder, FakeDatabase, RecordingTransport], monkeypatch: pytest.MonkeyPatch
) -> None:
    recorder, _database, _transport = owned

    def failing_service(*_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("the football service could not start")

    monkeypatch.setattr(lifespan_module, "FootballService", failing_service)
    app = create_app(api_settings(app_env="development"))

    with pytest.raises(RuntimeError, match="could not start"), TestClient(app):
        pass
    assert recorder.events == ["close HTTP client", "close database"]
    assert not hasattr(app.state, "resources")


def test_every_cleanup_runs_even_if_one_fails(
    owned: tuple[Recorder, FakeDatabase, RecordingTransport],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    recorder, database, _transport = owned
    database.dispose = recorder.closer("database")  # type: ignore[method-assign]

    class FailingClose(FootballService):
        def close(self) -> None:
            recorder.events.append("close football service")
            raise RuntimeError(f"cleanup failed {SENTINEL_PASSWORD}")

    monkeypatch.setattr(lifespan_module, "FootballService", FailingClose)
    with TestClient(create_app(api_settings(app_env="development"))):
        pass

    assert recorder.events == ["close football service", "close HTTP client", "close database"]
    assert caplog.messages == ["[api] closing the football service failed: RuntimeError"]
    assert SENTINEL_PASSWORD not in caplog.text


def test_applications_are_independent() -> None:
    first = build_app(api_settings(football_provider="fixtures"))
    second = build_app()
    with TestClient(first.app) as one, TestClient(second.app) as two:
        assert one.get("/api/provider").json()["data"]["id"] == "fixtures"
        assert two.get("/api/provider").json()["data"]["id"] == "football-data"
        assert first.app.state.resources.football is not second.app.state.resources.football
        one.get("/api/health")

    assert (first.database.connects, second.database.connects) == (1, 0)
    assert first.transport.requests == second.transport.requests == []


def test_the_test_environment_never_opens_its_own_database() -> None:
    transport = RecordingTransport()
    app = create_app(api_settings(), http_client=transport.client())  # APP_ENV=test, no database given

    with pytest.raises(DatabaseConfigurationError, match="protected test lifecycle"), TestClient(app):
        pass


def test_a_failed_startup_reports_no_connection_details(monkeypatch: pytest.MonkeyPatch) -> None:
    url = f"postgresql://ato_dev:{SENTINEL_PASSWORD}@db.example.test:5433/against_the_odds"
    settings = Settings(
        _env_file=None, app_env="development", database_url=SecretStr(url), jwt_secret=SecretStr(JWT_SECRET)
    )
    app = create_app(settings, http_client=RecordingTransport().client())

    with pytest.raises(DatabaseConfigurationError) as raised, TestClient(app):
        pass
    formatted = "".join(traceback.format_exception(raised.value))
    assert SENTINEL_PASSWORD not in formatted
    assert "db.example.test" not in formatted


def test_settings_errors_never_repeat_the_rejected_value(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    for name in ("FOOTBALL_SEASON", "APP_ENV", "FOOTBALL_PROVIDER", "FOOTBALL_SYNC_ENABLED"):
        monkeypatch.setenv(name, SENTINEL_PASSWORD)
    with pytest.raises(ValidationError) as raised:
        Settings(_env_file=None)
    logging.getLogger("test").error("startup failed", exc_info=raised.value)

    formatted = "".join(traceback.format_exception(raised.value))
    assert len(raised.value.errors()) == 4
    for text in (str(raised.value), repr(raised.value), formatted, caplog.text):
        assert SENTINEL_PASSWORD not in text


def test_sync_stays_disabled_by_default() -> None:
    assert Settings(_env_file=None).football_sync_enabled is False


@pytest.mark.parametrize(
    ("value", "origins"),
    [
        (None, ("http://localhost:5173",)),
        ("https://a.example, https://b.example", ("https://a.example", "https://b.example")),
        (" https://a.example ,, ", ("https://a.example",)),
    ],
)
def test_client_origins_are_split_as_express_splits_them(
    monkeypatch: pytest.MonkeyPatch, value: str | None, origins: tuple[str, ...]
) -> None:
    if value is not None:
        monkeypatch.setenv("CLIENT_ORIGIN", value)

    assert Settings(_env_file=None).client_origins == origins


def scope_with(*headers: tuple[str, str]) -> dict[str, object]:
    return {"headers": [(name.encode(), value.encode()) for name, value in headers]}


def test_headers_are_read_as_node_reads_them() -> None:
    scope = scope_with(
        ("Origin", "https://a.example"),
        ("origin", "https://b.example"),
        ("authorization", "Bearer first"),
        ("Authorization", "Bearer second"),
        ("cookie", "a=1"),
        ("cookie", "b=2"),
    )

    assert node_header(scope, "origin") == "https://a.example, https://b.example"  # joined
    assert node_header(scope, "authorization") == "Bearer first"  # duplicates dropped
    assert node_header(scope, "cookie") == "a=1; b=2"
    assert node_header(scope, "if-none-match") is None


@pytest.mark.parametrize(
    ("header", "token"),
    [
        ("Bearer abc.def.ghi", "abc.def.ghi"),
        ("Bearer a b", "a"),  # Express ignores the rest
        ("Bearer  abc", None),  # two spaces: the token is empty
        ("Bearer ", None),
        ("Bearer", None),
        ("bearer abc", None),  # the scheme is case-sensitive
        ("Basic abc", None),
        ("", None),
        (None, None),
    ],
)
def test_bearer_tokens_are_read_as_express_reads_them(header: str | None, token: str | None) -> None:
    assert bearer_token(header) == token
