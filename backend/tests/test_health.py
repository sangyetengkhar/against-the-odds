import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.config import AppEnv, Settings
from app.main import create_app


def client_for(app_env: AppEnv) -> TestClient:
    # _env_file=None: tests never read a developer's backend/.env.
    return TestClient(create_app(Settings(_env_file=None, app_env=app_env)))


def test_health_reports_the_process_is_running() -> None:
    response = client_for("test").get("/api/health")

    assert response.status_code == 200
    assert response.json() == {"data": {"status": "ok"}}


def test_api_docs_are_available_outside_production() -> None:
    client = client_for("development")

    assert client.get("/docs").status_code == 200
    assert client.get("/openapi.json").status_code == 200


@pytest.mark.parametrize("path", ["/docs", "/redoc", "/openapi.json"])
def test_api_docs_are_disabled_in_production(path: str) -> None:
    assert client_for("production").get(path).status_code == 404


def test_app_env_is_read_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_ENV", "production")

    assert Settings(_env_file=None).is_production


def test_unknown_app_env_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_ENV", "staging")

    with pytest.raises(ValidationError):
        Settings(_env_file=None)
