"""The HTTP API against the protected test database (marker `database`, shared lifecycle).

Ports Express's "GET /api/health reports database ok" (server/tests/api.test.js) and checks
that real PostgreSQL errors reach clients and logs only as their SQLSTATE mapping: the
psycopg text (with its DETAIL line naming the email) never leaves the server.
"""

from collections.abc import Iterator
from typing import Any

import pytest
from api_support import SENTINEL_EMAIL, SENTINEL_HASH, START_MS, RecordingTransport, api_settings
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.api.responses import JsonResponse, data_response
from app.auth import repository as users
from app.db.engine import Database
from app.main import create_app
from app.predictions import repository as predictions

pytestmark = pytest.mark.database

NOT_AN_OUTCOME: Any = "WIN"  # bypasses the type hint, as a request body could


def checked_out(database: Database) -> int:
    pool: Any = database.engine.pool
    return int(pool.checkedout())


@pytest.fixture
def client(database: Database) -> Iterator[TestClient]:
    with database.transaction() as connection:
        connection.execute(text("DELETE FROM predictions"))
        connection.execute(text("DELETE FROM matches"))
        connection.execute(text("DELETE FROM users"))
    transport = RecordingTransport()
    app = create_app(api_settings(), database=database, http_client=transport.client(), clock=lambda: START_MS)

    # Test-only routes that make PostgreSQL itself raise each constraint error.
    @app.post("/test/duplicate-user")
    def duplicate_user() -> JsonResponse:
        for _ in range(2):
            users.create_user(database, name="Sentinel", email=SENTINEL_EMAIL, password_hash=SENTINEL_HASH)
        return data_response(None)

    @app.post("/test/missing-user")
    def missing_user() -> JsonResponse:
        predictions.create_prediction(database, user_id=2_000_000_000, match_id=2_000_000_000, predicted_outcome="HOME")
        return data_response(None)

    @app.post("/test/bad-outcome")
    def bad_outcome() -> JsonResponse:
        user = users.create_user(database, name="Sentinel", email=SENTINEL_EMAIL, password_hash=SENTINEL_HASH)
        predictions.create_prediction(database, user_id=user["id"], match_id=1, predicted_outcome=NOT_AN_OUTCOME)
        return data_response(None)

    @app.post("/test/null-name")
    def null_name() -> JsonResponse:
        bad_name: Any = None
        users.create_user(database, name=bad_name, email=SENTINEL_EMAIL, password_hash=SENTINEL_HASH)
        return data_response(None)

    with TestClient(app) as client:
        yield client
    assert checked_out(database) == 0, "a request kept a connection"
    assert transport.requests == []


def test_health_reports_database_ok(client: TestClient) -> None:
    response = client.get("/api/health")

    assert response.status_code == 200
    assert response.json()["data"]["database"] == "ok"
    assert response.json()["data"]["status"] == "ok"


@pytest.mark.parametrize(
    ("path", "status", "message"),
    [
        ("/test/duplicate-user", 409, "That record already exists"),
        ("/test/missing-user", 400, "The request breaks a data rule"),
        ("/test/bad-outcome", 400, "The request breaks a data rule"),
    ],
)
def test_constraint_errors_from_postgresql_are_mapped_without_their_text(
    client: TestClient, caplog: pytest.LogCaptureFixture, path: str, status: int, message: str
) -> None:
    response = client.post(path)

    assert response.status_code == status
    assert response.json() == {"error": {"message": message}}
    assert caplog.messages == []
    for sentinel in (SENTINEL_EMAIL, SENTINEL_HASH):
        assert sentinel not in response.text


def test_other_postgresql_errors_are_logged_only_by_sqlstate(
    client: TestClient, caplog: pytest.LogCaptureFixture, capfd: pytest.CaptureFixture[str]
) -> None:
    response = client.post("/test/null-name")

    assert response.status_code == 500
    assert response.json() == {"error": {"message": "Something went wrong on our side"}}
    assert caplog.messages == [
        "[api] POST /test/null-name failed: IntegrityError (NotNullViolation) sqlstate=23502 constraint=None"
    ]
    captured = capfd.readouterr()
    for text_ in (response.text, caplog.text, captured.out, captured.err):
        assert SENTINEL_EMAIL not in text_  # psycopg's DETAIL line holds the failing row
        assert SENTINEL_HASH not in text_
