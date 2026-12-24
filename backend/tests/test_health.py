"""GET /, GET /api/health, GET /api/provider and the development-only docs (no database).

The expected bodies are the Express contracts (healthController.js, app.js), with the
football-data.org provider and synthetic settings. The database part of the health check
runs against PostgreSQL in test_api_database.py.
"""

import json
from collections.abc import Iterator

import pytest
from api_support import START_MS, ApiHarness, FakeDatabase, api_settings, build_app
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.api.middleware import CONTENT_SECURITY_POLICY
from app.config import AppEnv, Settings
from app.main import create_app
from app.test_database_guard import UnsafeTestDatabaseError

PROVIDER_INFO = {
    "id": "football-data",
    "name": "football-data.org",
    "url": "https://www.football-data.org",
    "attribution": "Football data provided by the Football-Data.org API",
    "competition": "PL",
    "leagueId": 2021,
    "season": 2026,
    "configured": True,
}


@pytest.fixture
def harness() -> ApiHarness:
    return build_app()


@pytest.fixture
def client(harness: ApiHarness) -> Iterator[TestClient]:
    with TestClient(harness.app) as client:
        yield client


def test_root_describes_the_api(client: TestClient) -> None:
    response = client.get("/")

    assert response.status_code == 200
    assert response.content == b'{"data":{"name":"Against the Odds API","docs":"/api/health"}}'


def test_provider_describes_the_active_provider_and_its_attribution(client: TestClient) -> None:
    response = client.get("/api/provider")

    assert response.status_code == 200
    assert json.dumps(response.json()) == json.dumps({"data": PROVIDER_INFO})  # key order too


def test_health_reports_the_database_and_the_provider(client: TestClient, harness: ApiHarness) -> None:
    response = client.get("/api/health")

    assert response.status_code == 200
    expected = {
        "data": {
            "status": "ok",
            "database": "ok",
            "football": {
                **PROVIDER_INFO,
                "cacheTtlMinutes": 60,
                "rateLimit": {
                    "limitPerMinute": 10,
                    "usedThisMinute": 0,
                    "providerRemainingThisMinute": None,
                    "blockedForSeconds": 0,
                },
                "lastError": None,
            },
            "uptimeSeconds": 12,  # 112.4 - 100.0, rounded as Math.round rounds
            "timestamp": "2026-11-30T00:53:20.123Z",  # START_MS, UTC with milliseconds
        }
    }
    assert json.dumps(response.json()) == json.dumps(expected)
    assert harness.database.connects == 1  # one SELECT 1 per request, none before


def test_uptime_rounds_halves_up() -> None:
    with TestClient(build_app(uptime_seconds=(10.0, 22.5)).app) as client:
        assert client.get("/api/health").json()["data"]["uptimeSeconds"] == 13


def test_the_timestamp_comes_from_the_clock() -> None:
    with TestClient(build_app(clock_ms=START_MS + 1).app) as client:
        assert client.get("/api/health").json()["data"]["timestamp"] == "2026-11-30T00:53:20.124Z"


def test_health_is_503_degraded_when_the_database_is_unavailable() -> None:
    harness = build_app(database=FakeDatabase(available=False))
    with TestClient(harness.app) as client:
        response = client.get("/api/health")

    assert response.status_code == 503
    data = response.json()["data"]
    assert (data["status"], data["database"]) == ("degraded", "unavailable")
    assert list(data) == ["status", "database", "football", "uptimeSeconds", "timestamp"]


def test_health_does_not_hide_other_failures(caplog: pytest.LogCaptureFixture) -> None:
    # As decided in Stage 3B: only database errors count as "unavailable".
    harness = build_app(database=FakeDatabase(failure=RuntimeError("synthetic")))
    with TestClient(harness.app) as client:
        response = client.get("/api/health")

    assert response.status_code == 500
    assert caplog.messages == ["[api] GET /api/health failed: RuntimeError"]


def test_a_lost_test_database_lock_is_never_reported_as_unavailable() -> None:
    harness = build_app(database=FakeDatabase(failure=UnsafeTestDatabaseError("The lock was lost")))
    with TestClient(harness.app) as client, pytest.raises(UnsafeTestDatabaseError):
        client.get("/api/health")


def test_neither_route_contacts_the_provider_or_synchronises(client: TestClient, harness: ApiHarness) -> None:
    for path in ("/", "/api/health", "/api/provider", "/api/health"):
        client.get(path)

    assert harness.transport.requests == []


def test_head_works_on_the_health_check(client: TestClient) -> None:
    head = client.head("/api/health")

    assert head.status_code == 200
    assert head.content == b""


# ---- Documentation (development only) ----


def client_for(app_env: AppEnv) -> TestClient:
    # _env_file=None: tests never read a developer's backend/.env. No lifespan: the docs routes
    # need no resources.
    return TestClient(create_app(Settings(_env_file=None, app_env=app_env), database=FakeDatabase()))


def test_api_docs_are_available_in_development() -> None:
    client = client_for("development")

    assert client.get("/docs").status_code == 200
    assert client.get("/redoc").status_code == 200
    assert client.get("/openapi.json").status_code == 200


@pytest.mark.parametrize("app_env", ["test", "production"])
@pytest.mark.parametrize("path", ["/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect"])
def test_api_docs_are_disabled_outside_development(app_env: AppEnv, path: str) -> None:
    response = client_for(app_env).get(path)

    assert response.status_code == 404
    assert response.json() == {"error": {"message": f"Route not found: GET {path}"}}


def test_the_docs_pages_get_a_narrow_policy_of_their_own() -> None:
    client = client_for("development")
    swagger = client.get("/docs").headers["content-security-policy"]
    redoc = client.get("/redoc").headers["content-security-policy"]
    schema = client.get("/openapi.json").headers["content-security-policy"]

    script_sources = swagger.split("script-src ")[1].split(";")[0]
    assert script_sources.startswith("'self' https://cdn.jsdelivr.net 'sha256-")
    assert "unsafe-inline" not in script_sources
    assert "unsafe-eval" not in swagger
    assert "script-src 'self' https://cdn.jsdelivr.net;" in redoc  # ReDoc has no inline script
    assert "https://cdn.redoc.ly" in redoc  # ReDoc's logo, on the ReDoc page only
    assert "https://cdn.redoc.ly" not in swagger
    assert schema == CONTENT_SECURITY_POLICY  # every other response keeps Helmet's policy
    assert client.get("/docs").headers["x-frame-options"] == "SAMEORIGIN"


def test_app_env_is_read_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_ENV", "production")

    assert Settings(_env_file=None).is_production


def test_unknown_app_env_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_ENV", "staging")

    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_the_test_settings_are_synthetic() -> None:
    settings = api_settings()

    assert settings.football_sync_enabled is False
    assert settings.client_origins == ("http://localhost:5173", "https://app.example.test")
