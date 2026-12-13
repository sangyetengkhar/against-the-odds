"""Checks the HTTP client (HTTPX2) behaves as the football provider and the tests will rely on.

Every response is synthetic: requests go to httpx2.MockTransport, and opening a real socket
fails the test. Nothing here contacts football-data.org or any other server.
"""

import socket
import ssl
import warnings

import httpx2
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

BASE_URL = "https://football-data.invalid/v4"


@pytest.fixture(autouse=True)
def no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("a test tried to open a network connection")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)


def test_starlette_test_client_uses_httpx2_without_deprecation_warnings() -> None:
    app = FastAPI()

    @app.get("/ping")
    def ping() -> dict[str, str]:
        return {"data": "pong"}

    with warnings.catch_warnings():
        warnings.simplefilter("error")
        response = TestClient(app).get("/ping")
    assert isinstance(response, httpx2.Response)
    assert response.json() == {"data": "pong"}


def test_a_synchronous_request_reaches_the_mock_transport_with_headers_and_query() -> None:
    seen: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        return httpx2.Response(
            200, json={"matches": []}, headers={"x-requests-available-minute": "9", "x-requestcounter-reset": "41"}
        )

    with httpx2.Client(transport=httpx2.MockTransport(handler), timeout=httpx2.Timeout(10.0)) as client:
        url = f"{BASE_URL}/competitions/PL/matches"
        response = client.get(url, params={"season": 2026}, headers={"X-Auth-Token": "t"})

    assert response.status_code == 200
    assert response.json() == {"matches": []}
    assert response.headers["x-requests-available-minute"] == "9"
    assert str(seen[0].url) == f"{BASE_URL}/competitions/PL/matches?season=2026"
    assert seen[0].headers["X-Auth-Token"] == "t"


@pytest.mark.parametrize("status", [403, 429, 500])
def test_error_statuses_are_returned_not_raised(status: int) -> None:
    # The provider adapter reads the status itself (as Express does), so the client must not raise.
    def handler(_request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(status, json={"message": "synthetic"})

    with httpx2.Client(transport=httpx2.MockTransport(handler)) as client:
        assert client.get(BASE_URL).status_code == status


@pytest.mark.parametrize(
    ("raised", "expected"),
    [
        (httpx2.ReadTimeout("synthetic"), httpx2.TimeoutException),
        (httpx2.ConnectTimeout("synthetic"), httpx2.TimeoutException),
        (httpx2.ConnectError("synthetic"), httpx2.TransportError),
    ],
)
def test_timeouts_and_connection_failures_raise_distinguishable_errors(
    raised: httpx2.TransportError, expected: type[httpx2.TransportError]
) -> None:
    def handler(_request: httpx2.Request) -> httpx2.Response:
        raise raised

    with httpx2.Client(transport=httpx2.MockTransport(handler)) as client, pytest.raises(expected):
        client.get(BASE_URL)


def test_a_non_json_body_raises_a_value_error_when_parsed() -> None:
    def handler(_request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(502, text="<html>Bad gateway</html>")

    with httpx2.Client(transport=httpx2.MockTransport(handler)) as client:
        response = client.get(BASE_URL)
    with pytest.raises(ValueError, match=r"Expecting value"):
        response.json()


def test_the_default_client_verifies_certificates_against_the_system_trust_store() -> None:
    # Building a client opens no connection. Production must confirm on Render that the
    # operating system's certificates are found (recorded as a release requirement).
    with httpx2.Client() as client:
        context = client._transport._pool._ssl_context  # type: ignore[attr-defined]
    assert type(context).__module__.startswith("truststore")
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname is True
