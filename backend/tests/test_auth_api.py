"""The authentication endpoints without a database: startup checks, requireAuth, the login rate
limit, proxy headers, caching and log safety. Flows that read or write users are in
test_auth_database.py."""

import logging
from collections.abc import Iterator
from typing import Any

import pytest
from api_support import (
    JWT_SECRET,
    SENTINEL_JWT,
    SENTINEL_PASSWORD,
    START_MS,
    FakeDatabase,
    RecordingTransport,
    api_settings,
    build_app,
    raw_request,
)
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.auth.tokens import TokenService
from app.config import ConfigurationError
from app.main import create_app

LOGIN_REQUIRED = {"error": {"message": "Please log in to continue"}}
SESSION_EXPIRED = {"error": {"message": "Your session has expired. Please log in again"}}
TOO_MANY = {"error": {"message": "Too many attempts. Please wait a few minutes and try again"}}
BAD_LOGIN = {"email": "", "password": ""}


def token_for(user_id: int, *, now_ms: float = START_MS, expires_in: str = "7d") -> str:
    return TokenService(JWT_SECRET, expires_in, clock=lambda: now_ms).sign(user_id)


@pytest.fixture
def client() -> Iterator[TestClient]:
    harness = build_app()
    with TestClient(harness.app) as client:
        yield client
    assert harness.transport.requests == []


# ---- Startup ----


@pytest.mark.parametrize("secret", [None, "x" * 31])
def test_startup_requires_a_jwt_secret_of_32_bytes(secret: str | None) -> None:
    settings = api_settings(jwt_secret=None if secret is None else SecretStr(secret))
    harness = build_app(settings)
    with pytest.raises(ConfigurationError, match="JWT_SECRET") as raised, TestClient(harness.app):
        pass
    if secret is not None:
        assert secret not in str(raised.value)
    assert harness.database.connects == 0


def test_creating_the_app_needs_no_secret() -> None:
    build_app(api_settings(jwt_secret=None))  # importing or creating the app checks nothing yet


# ---- requireAuth ----


@pytest.mark.parametrize(
    ("headers", "expected"),
    [
        ({}, LOGIN_REQUIRED),
        ({"Authorization": ""}, LOGIN_REQUIRED),
        ({"Authorization": "Bearer"}, LOGIN_REQUIRED),
        ({"Authorization": "Bearer  token"}, LOGIN_REQUIRED),  # an empty second part
        ({"Authorization": "bearer " + "x"}, LOGIN_REQUIRED),
        ({"Authorization": "Basic dXNlcjpwYXNz"}, LOGIN_REQUIRED),
        ({"Authorization": "Bearer not.a.token"}, SESSION_EXPIRED),
        ({"Authorization": f"Bearer {SENTINEL_JWT}"}, SESSION_EXPIRED),
    ],
)
@pytest.mark.parametrize(("method", "path"), [("GET", "/api/auth/me"), ("POST", "/api/auth/logout")])
def test_protected_routes_refuse_missing_or_invalid_tokens(
    client: TestClient, method: str, path: str, headers: dict[str, str], expected: dict[str, Any]
) -> None:
    response = client.request(method, path, headers=headers)
    assert response.status_code == 401
    assert response.json() == expected
    assert "cache-control" not in response.headers


def test_expired_tokens_and_tokens_for_other_secrets_are_refused(client: TestClient) -> None:
    expired = token_for(1, now_ms=START_MS - 7 * 86_400_000)
    other = TokenService("another-synthetic-secret-of-32-bytes!", "7d", clock=lambda: START_MS).sign(1)
    for token in (expired, other):
        response = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
        assert (response.status_code, response.json()) == (401, SESSION_EXPIRED)


def test_logout_with_a_valid_token_is_204_and_private(client: TestClient) -> None:
    response = client.post("/api/auth/logout", headers={"Authorization": f"Bearer {token_for(3)}"})
    assert response.status_code == 204
    assert response.content == b""
    assert response.headers["cache-control"] == "private, no-cache"
    assert "ratelimit" not in response.headers  # only registration and login are limited


@pytest.mark.parametrize("condition", [{"If-None-Match": "*"}, {"If-Modified-Since": "Fri, 01 Jan 2100 00:00:00 GMT"}])
def test_conditional_requests_never_skip_authentication(client: TestClient, condition: dict[str, str]) -> None:
    for method in ("GET", "HEAD"):
        response = client.request(method, "/api/auth/me", headers=condition)
        assert response.status_code == 401


def test_auth_failures_log_nothing(client: TestClient, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    client.get("/api/auth/me", headers={"Authorization": f"Bearer {SENTINEL_JWT}"})
    client.post("/api/auth/login", json={"email": "a@b.cd", "password": ""})
    client.post("/api/auth/register", json={"name": "A", "email": "bad", "password": SENTINEL_PASSWORD + "\u00e9" * 80})
    assert SENTINEL_PASSWORD not in caplog.text
    assert SENTINEL_JWT not in caplog.text
    assert "Authorization" not in caplog.text


def test_other_methods_on_auth_paths_are_not_found(client: TestClient) -> None:
    response = client.get("/api/auth/login")
    assert (response.status_code, response.json()) == (
        404,
        {"error": {"message": "Route not found: GET /api/auth/login"}},
    )
    assert "ratelimit" not in response.headers


# ---- Rate limit ----


def test_twenty_attempts_per_window_shared_by_register_and_login(client: TestClient) -> None:
    for attempt in range(20):
        path = "/api/auth/register" if attempt % 2 else "/api/auth/login"
        response = client.post(path, json=BAD_LOGIN)
        assert response.status_code == 400  # counted before validation, then validated
        assert response.headers["ratelimit-policy"] == "20;w=900"
        assert response.headers["ratelimit"] == f"limit=20, remaining={19 - attempt}, reset=900"
        assert "retry-after" not in response.headers

    refused = client.post("/api/auth/register", json={"name": "Alice", "email": "a@b.cd", "password": "secret123"})
    assert (refused.status_code, refused.json()) == (429, TOO_MANY)
    assert refused.headers["ratelimit"] == "limit=20, remaining=0, reset=900"
    assert refused.headers["retry-after"] == "900"
    assert refused.headers["x-content-type-options"] == "nosniff"
    assert (
        client.post("/api/auth/login", content=b"{oops", headers={"Content-Type": "application/json"}).status_code
        == 400
    )


def test_the_limit_ends_with_the_window() -> None:
    clock = [float(START_MS)]
    app = create_app(
        api_settings(), database=FakeDatabase(), http_client=RecordingTransport().client(), clock=lambda: clock[0]
    )
    with TestClient(app) as client:
        for _ in range(20):
            client.post("/api/auth/login", json=BAD_LOGIN)
        clock[0] += 15 * 60 * 1000 - 1
        assert client.post("/api/auth/login", json=BAD_LOGIN).headers["ratelimit"] == "limit=20, remaining=0, reset=1"
        clock[0] += 1
        response = client.post("/api/auth/login", json=BAD_LOGIN)
        assert response.status_code == 400
        assert response.headers["ratelimit"] == "limit=20, remaining=19, reset=900"


def test_spoofed_forwarded_headers_do_not_change_the_counted_address(client: TestClient) -> None:
    for attempt in range(21):
        spoof = {"X-Forwarded-For": f"198.51.100.{attempt}", "Forwarded": f"for=198.51.100.{attempt}"}
        response = client.post("/api/auth/login", json=BAD_LOGIN, headers=spoof)
    assert response.status_code == 429


def test_a_trusted_proxy_hop_counts_the_address_the_proxy_added() -> None:
    harness = build_app(api_settings(trusted_proxy_hops=1))
    with TestClient(harness.app, client=("10.0.0.1", 40000)) as client:
        for _ in range(20):
            headers = {"X-Forwarded-For": "1.1.1.1, 203.0.113.1"}
            assert client.post("/api/auth/login", json=BAD_LOGIN, headers=headers).status_code == 400
        # The client can change its own part of the header, but not the proxy's entry.
        assert (
            client.post(
                "/api/auth/login", json=BAD_LOGIN, headers={"X-Forwarded-For": "9.9.9.9, 203.0.113.1"}
            ).status_code
            == 429
        )
        assert (
            client.post("/api/auth/login", json=BAD_LOGIN, headers={"X-Forwarded-For": "203.0.113.2"}).status_code
            == 400
        )


def test_ipv6_clients_in_one_slash_56_share_a_counter(client: TestClient) -> None:
    body = b'{"email":"","password":""}'
    headers = [("Content-Type", "application/json")]

    def attempt(address: str) -> int:
        return raw_request(client, "POST", "/api/auth/login", headers, body, peer=(address, 1)).status

    for index in range(20):
        assert attempt(f"2001:db8:1:1{index:02x}::{index + 1}") == 400
    assert attempt("2001:db8:1:1ff::abcd") == 429  # the same /56
    assert attempt("2001:db8:1:200::1") == 400  # the next /56
    for _ in range(20):
        assert attempt("::ffff:192.0.2.1") == 400
    assert attempt("192.0.2.1") == 429  # an IPv4-mapped address counts as its IPv4 address
