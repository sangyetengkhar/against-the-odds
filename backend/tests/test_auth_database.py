"""Registration, login, logout and the current user against the protected test database.

Ports the eight authentication tests of server/tests/api.test.js (the ninth, malformed JSON,
is in test_api_http.py) and adds concurrency, caching, timing and log-safety checks. Synthetic
users only; the tables are emptied (in against_the_odds_test only) before each test.
"""

import logging
import threading
from collections.abc import Iterator
from typing import Any

import bcrypt
import pytest
from api_support import JWT_SECRET, START_MS, RecordingTransport, api_settings
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.auth import passwords
from app.auth.tokens import TokenService
from app.db.engine import Database
from app.main import create_app

pytestmark = pytest.mark.database

ALICE = {"name": "Alice Tester", "email": "alice@example.com", "password": "secret123"}


def checked_out(database: Database) -> int:
    pool: Any = database.engine.pool
    return int(pool.checkedout())


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def client(database: Database) -> Iterator[TestClient]:
    with database.transaction() as connection:
        connection.execute(text("DELETE FROM predictions"))
        connection.execute(text("DELETE FROM matches"))
        connection.execute(text("DELETE FROM users"))
    transport = RecordingTransport()
    app = create_app(api_settings(), database=database, http_client=transport.client(), clock=lambda: START_MS)
    with TestClient(app) as client:
        yield client
    assert checked_out(database) == 0, "a request kept a connection"
    assert transport.requests == []


def register_alice(client: TestClient) -> dict[str, Any]:
    response = client.post("/api/auth/register", json=ALICE)
    assert response.status_code == 201
    body: dict[str, Any] = response.json()
    return body


# ---- Ports of the Express tests ----


def test_register_validates_input(client: TestClient) -> None:
    response = client.post("/api/auth/register", json={"name": "A", "email": "bad", "password": "short"})
    assert response.status_code == 400
    assert set(response.json()["error"]["details"]) == {"name", "email", "password"}


def test_register_creates_a_user_and_never_returns_the_password_hash(client: TestClient, database: Database) -> None:
    response = client.post("/api/auth/register", json={**ALICE, "email": "  Alice@Example.com "})
    assert response.status_code == 201
    body = response.json()
    assert list(body["data"]) == ["user", "token"]
    user = body["data"]["user"]
    assert list(user) == ["id", "name", "email", "createdAt"]
    assert (user["name"], user["email"]) == ("Alice Tester", "alice@example.com")
    assert "password" not in response.text
    assert response.headers["cache-control"] == "no-store"
    tokens = TokenService(JWT_SECRET, "7d", clock=lambda: START_MS)
    assert tokens.verify(body["data"]["token"]) == user["id"]
    assert body["data"]["token"] == tokens.sign(user["id"])

    with database.connect() as connection:
        stored = connection.execute(
            text("SELECT password_hash FROM users WHERE email = :email"), {"email": ALICE["email"]}
        )
        password_hash = stored.scalar_one()
    assert password_hash != ALICE["password"]
    assert password_hash.startswith("$2b$12$")
    assert bcrypt.checkpw(ALICE["password"].encode(), password_hash.encode())


def test_a_duplicate_email_in_any_case_is_409(client: TestClient) -> None:
    register_alice(client)
    response = client.post("/api/auth/register", json={**ALICE, "email": "ALICE@example.com"})
    assert (response.status_code, response.json()) == (
        409,
        {"error": {"message": "An account with this email already exists"}},
    )


def test_a_wrong_password_and_an_unknown_email_get_the_same_401(client: TestClient) -> None:
    register_alice(client)
    wrong = client.post("/api/auth/login", json={"email": ALICE["email"], "password": "wrongpass1"})
    unknown = client.post("/api/auth/login", json={"email": "nobody@example.com", "password": "whatever1"})
    for response in (wrong, unknown):
        assert (response.status_code, response.json()) == (401, {"error": {"message": "Incorrect email or password"}})
        assert "cache-control" not in response.headers


def test_login_succeeds_and_me_returns_the_user(client: TestClient) -> None:
    registered = register_alice(client)["data"]["user"]
    login = client.post("/api/auth/login", json={"email": " ALICE@example.com", "password": ALICE["password"]})
    assert login.status_code == 200
    assert login.headers["cache-control"] == "no-store"
    assert login.json()["data"]["user"] == registered
    assert "password" not in login.text

    me = client.get("/api/auth/me", headers=bearer(login.json()["data"]["token"]))
    assert me.status_code == 200
    assert me.json() == {"data": {"user": registered}}
    assert me.headers["cache-control"] == "private, no-cache"


def test_protected_routes_reject_missing_or_invalid_tokens(client: TestClient) -> None:
    assert client.get("/api/auth/me").status_code == 401
    assert client.get("/api/auth/me", headers=bearer("not.a.token")).status_code == 401


def test_logout_returns_204(client: TestClient) -> None:
    token = register_alice(client)["data"]["token"]
    assert client.post("/api/auth/logout", headers=bearer(token)).status_code == 204


# ---- Beyond the Express tests ----


def test_me_for_a_deleted_account_is_404(client: TestClient, database: Database) -> None:
    token = register_alice(client)["data"]["token"]
    with database.transaction() as connection:
        connection.execute(text("DELETE FROM users"))
    response = client.get("/api/auth/me", headers=bearer(token))
    assert (response.status_code, response.json()) == (404, {"error": {"message": "This account no longer exists"}})


def test_a_304_only_follows_authentication(client: TestClient) -> None:
    token = register_alice(client)["data"]["token"]
    first = client.get("/api/auth/me", headers=bearer(token))
    etag = first.headers["etag"]
    cached = client.get("/api/auth/me", headers={**bearer(token), "If-None-Match": etag})
    assert cached.status_code == 304
    assert cached.headers["cache-control"] == "private, no-cache"
    assert client.get("/api/auth/me", headers={"If-None-Match": etag}).status_code == 401
    other = client.post("/api/auth/register", json={**ALICE, "email": "bob@example.com"}).json()["data"]["token"]
    assert client.get("/api/auth/me", headers={**bearer(other), "If-None-Match": etag}).status_code == 200


def test_unknown_emails_are_checked_against_the_dummy_hash(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    checked: list[str] = []
    real = passwords.password_matches

    def recording(password: str, password_hash: str) -> bool:
        checked.append(password_hash)
        return real(password, password_hash)

    monkeypatch.setattr("app.auth.service.password_matches", recording)
    client.post("/api/auth/login", json={"email": "nobody@example.com", "password": "whatever1"})
    assert checked == [passwords.dummy_hash()]


def test_passwords_are_hashed_without_holding_a_connection(
    client: TestClient, database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    held: list[int] = []
    real = passwords.hash_password

    def recording(password: str) -> str:
        held.append(checked_out(database))
        return real(password)

    monkeypatch.setattr("app.auth.service.hash_password", recording)
    register_alice(client)
    assert held == [0]


def test_concurrent_registrations_for_one_email_create_one_account(client: TestClient, database: Database) -> None:
    """All requests pass the duplicate check before any insert (hashing takes a while), so the
    unique index decides: one 201, the others 409 (as in Express, via SQLSTATE 23505)."""
    count = 6
    barrier = threading.Barrier(count)
    responses: list[Any] = []
    lock = threading.Lock()

    def register(index: int) -> None:
        barrier.wait()
        email = "race@example.com" if index % 2 else "RACE@Example.com"
        response = client.post("/api/auth/register", json={**ALICE, "email": email})
        with lock:
            responses.append(response)

    threads = [threading.Thread(target=register, args=(index,)) for index in range(count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    statuses = sorted(response.status_code for response in responses)
    assert statuses == [201] + [409] * (count - 1)
    messages = {response.json()["error"]["message"] for response in responses if response.status_code == 409}
    assert messages <= {"That record already exists", "An account with this email already exists"}
    with database.connect() as connection:
        assert connection.execute(text("SELECT COUNT(*) FROM users")).scalar_one() == 1


def test_nothing_sensitive_is_logged(client: TestClient, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    token = register_alice(client)["data"]["token"]
    client.post("/api/auth/register", json=ALICE)
    client.post("/api/auth/login", json={"email": ALICE["email"], "password": "wrongpass1"})
    client.get("/api/auth/me", headers=bearer(token))
    for secret in (ALICE["password"], ALICE["email"], token, "$2b$12$", JWT_SECRET):
        assert secret not in caplog.text
